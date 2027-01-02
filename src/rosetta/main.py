"""Rosetta hub: discovers addons, mounts each one under /<name>, serves /health.

Addon contract (a module inside the addons package):
  - module-level `mcp` = an `MCPServer` (mcp.server.mcpserver), built by
    `_common.new_server(name)`; the hub itself serves it with
    `streamable_http_path="/"`, `stateless_http=True` and DNS-rebinding
    protection off (the hub's JWT layer is the protection);
  - optional `required_env: list[str]` - keys whose absence degrades the addon
    (tools still answer, with their own explicit error messages) without ever
    blocking the hub;
  - optional `identity = "user"` - the addon refuses machine tokens: callers
    must present a token with a human subject (user-data addons);
  - optional `extra_routes: list[(suffix, endpoint, methods)]` - plain HTTP
    routes registered at /<name><suffix> (e.g. OAuth enrolment pages), and
    `open_paths: list[suffix]` - those of them exempt from the hub JWT check
    (they are browser-facing; the ingress forwardAuth guards them instead);
  - optional `background` - a coroutine function without argument, for work the
    addon does with no call: the hub runs it once every addon has started, and
    cancels it and waits for it at shutdown. It is never restarted: one that
    raises or ends leaves the addon and its tools as they were, and /health
    says so (`stopped: <class>` or `stopped`). Anything but a coroutine
    function is reported `invalid` and the addon is mounted without it;
  - module names starting with `_` are ignored (shared helpers live there).

Isolation is the design rule: an addon that fails to import (or to start) is
reported on /health and skipped - the hub and the other addons stay up.
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import inspect
import logging
import os
import pkgutil
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field

from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from . import __version__
from . import addons as default_addons_package
from .auth import MAX_REQUEST_BODY, AuthConfig, BearerJWTMiddleware, protected_resource_metadata

logger = logging.getLogger("rosetta")

_NO_BACKGROUND = object()


@dataclass
class Addon:
    name: str
    state: str  # "ok" | "degraded" | "error" | "disabled"
    detail: str | None = None
    mcp: object | None = None
    identity: str = "machine"  # "user" = machine tokens refused
    extra_routes: list = field(default_factory=list)
    open_paths: list = field(default_factory=list)
    background: object = _NO_BACKGROUND  # whatever the module declares, checked at start
    background_status: str | None = None  # set only when it is not running as declared

    @property
    def mounted(self) -> bool:
        return self.state in ("ok", "degraded")


def discover_addons(package=None, enabled: set[str] | None = None) -> list[Addon]:
    """Import every addon module, converting individual failures into statuses."""
    package = package or default_addons_package
    found: list[Addon] = []
    for info in pkgutil.iter_modules(package.__path__):
        name = info.name
        if name.startswith("_"):
            continue
        if enabled is not None and name not in enabled:
            found.append(Addon(name, "disabled", "not in ROSETTA_ADDONS"))
            continue
        try:
            # Fresh execution on every discovery: an MCPServer session manager can
            # only be started once, so a second create_app() in the same
            # process (tests) must get new instances, not cached modules.
            full = f"{package.__name__}.{name}"
            if full in sys.modules:
                module = importlib.reload(sys.modules[full])
            else:
                module = importlib.import_module(full)
        except Exception as exc:
            logger.exception("addon %s failed to import", name)
            found.append(Addon(name, "error", f"import failed: {type(exc).__name__}"))
            continue
        server = getattr(module, "mcp", None)
        if server is None:
            found.append(Addon(name, "error", "module exposes no `mcp` MCPServer instance"))
            continue
        missing = [k for k in getattr(module, "required_env", []) if not os.environ.get(k)]
        state, detail = ("degraded", f"missing env: {', '.join(missing)}") if missing else ("ok", None)
        found.append(Addon(
            name, state, detail, server,
            identity=getattr(module, "identity", "machine"),
            extra_routes=list(getattr(module, "extra_routes", [])),
            open_paths=list(getattr(module, "open_paths", [])),
            # A declared `None` is not a coroutine function either: only absence is silent.
            background=getattr(module, "background", _NO_BACKGROUND),
        ))
    return found


def _build_mounts(addons) -> tuple[list, list]:
    """(mounts, addon_routes): each mounted addon's HTTP app and extra routes."""
    mounts, addon_routes = [], []
    for addon in addons:
        if not addon.mounted:
            continue
        try:
            # Specific routes are registered before the catch-all mount so
            # /<name>/enroll wins over the MCP endpoint at /<name>/.
            for suffix, endpoint, methods in addon.extra_routes:
                addon_routes.append(Route(f"/{addon.name}{suffix}", endpoint, methods=methods))
            mounts.append(Mount(f"/{addon.name}", app=addon.mcp.streamable_http_app(
                streamable_http_path="/",
                stateless_http=True,
                max_request_body_size=MAX_REQUEST_BODY,
                # The SDK's DNS-rebinding protection only fits localhost servers and
                # would 421 any request carrying the public Host header.
                transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
            )))
        except Exception as exc:
            logger.exception("addon %s failed to build its HTTP app", addon.name)
            addon.state, addon.detail = "error", f"app build failed: {type(exc).__name__}"
    return mounts, addon_routes


def _with_addon_prefixes(auth_config: AuthConfig, addons) -> AuthConfig:
    """The auth config told which addon prefixes are user-only or open."""
    return dataclasses.replace(
        auth_config,
        user_only_prefixes=tuple(f"/{a.name}" for a in addons if a.mounted and a.identity == "user"),
        open_prefixes=tuple(f"/{a.name}{p}" for a in addons if a.mounted for p in a.open_paths),
    )


async def _run_background(addon: Addon) -> None:
    """One addon's `background`: nothing it raises reaches the hub.

    Only the class of an exception is kept, in the log as on /health: its text
    and trace may hold an address.
    """
    try:
        await addon.background()
    except BaseException as exc:  # a SystemExit left in a task would stop the event loop
        # Our own cancellation at shutdown is not a failure. A CancelledError the
        # addon raises by itself is one.
        if isinstance(exc, asyncio.CancelledError) and asyncio.current_task().cancelling():
            raise
        addon.background_status = f"stopped: {type(exc).__name__}"
        logger.error("addon %s background stopped: %s", addon.name, type(exc).__name__)
    else:
        addon.background_status = "stopped"
        logger.warning("addon %s background ended", addon.name)


def _start_backgrounds(addons) -> list[asyncio.Task]:
    tasks = []
    for addon in addons:
        if not addon.mounted or addon.background is _NO_BACKGROUND:
            continue
        if not inspect.iscoroutinefunction(addon.background):
            addon.background_status = "invalid"
            logger.error("addon %s background is not a coroutine function: not started", addon.name)
            continue
        tasks.append(asyncio.create_task(_run_background(addon), name=f"background:{addon.name}"))
    return tasks


async def _stop_backgrounds(tasks: list[asyncio.Task]) -> None:
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.wait(tasks)


def create_app(addons_package=None) -> Starlette:
    auth_config = AuthConfig.from_env()
    enabled_env = os.environ.get("ROSETTA_ADDONS", "").strip()
    enabled = {n.strip() for n in enabled_env.split(",") if n.strip()} if enabled_env else None
    addons = discover_addons(addons_package, enabled)

    mounts, addon_routes = _build_mounts(addons)
    auth_config = _with_addon_prefixes(auth_config, addons)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        # Each addon's session manager is started independently: a failure
        # downgrades that addon instead of aborting the hub startup.
        async with AsyncExitStack() as stack:
            for addon in addons:
                if not addon.mounted:
                    continue
                try:
                    await stack.enter_async_context(addon.mcp.session_manager.run())
                except Exception as exc:
                    logger.exception("addon %s failed to start", addon.name)
                    addon.state, addon.detail = "error", f"start failed: {type(exc).__name__}"
            # Pushed last, so run first on the way out: the backgrounds are gone
            # before any session manager closes.
            stack.push_async_callback(_stop_backgrounds, _start_backgrounds(addons))
            yield

    def addon_report() -> dict:
        report = {}
        for a in addons:
            entry = report[a.name] = {"state": a.state}
            if a.detail:
                entry["detail"] = a.detail
            if a.background_status:
                entry["background"] = a.background_status
        return report

    async def health(request: Request) -> JSONResponse:
        # Unauthenticated: k8s probes + humans checking partial degradation.
        states = {a.state for a in addons}
        status = "ok" if states <= {"ok", "disabled"} else "degraded"
        return JSONResponse({"status": status, "version": __version__, "addons": addon_report()})

    async def index(request: Request) -> JSONResponse:
        return JSONResponse({"service": "rosetta", "version": __version__, "addons": addon_report()})

    async def resource_metadata(request: Request) -> JSONResponse:
        addon = request.path_params.get("addon")
        return JSONResponse(protected_resource_metadata(auth_config, addon))

    routes = [
        Route("/health", health),
        Route("/", index),
        Route("/.well-known/oauth-protected-resource", resource_metadata),
        Route("/.well-known/oauth-protected-resource/{addon}", resource_metadata),
        *addon_routes,
        *mounts,
    ]

    app = Starlette(routes=routes, lifespan=lifespan)
    return BearerJWTMiddleware(app, auth_config)  # applies the body-size cap before the token check


app = create_app()
