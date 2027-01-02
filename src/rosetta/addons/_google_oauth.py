"""The one connection to Google, lent by the `google` addon to the others.

One OAuth client (`client_secret.json` under ROSETTA_GOOGLE_DATA) and one return address,
`/google/callback`, for every addon that speaks to Google. What stays apart is the holder's
grant: one per use, each asked with its own scopes (Google forbids mixing the YouTube
history's with any other).

An addon that borrows the connection registers its uses here. The name of the use travels in
front of the signed `state` (`<use>.<ticket>`) and only says who must finish the grant: the
ticket is signed with that use's own key, so a changed name opens nothing.
"""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable

from starlette.requests import Request
from starlette.responses import Response

from ._common import google_client

CALLBACK = "/google/callback"

Finish = Callable[[Request, str], Awaitable[Response]]
_uses: dict[str, Finish] = {}


def oauth_client() -> dict | str:
    """client_id/client_secret of the shared client file, or why not."""
    folder = os.environ.get("ROSETTA_GOOGLE_DATA", "/data/google")
    return google_client(os.path.join(folder, "client_secret.json"))


def callback_address() -> str:
    return os.environ.get("ROSETTA_EXTERNAL_URL", "").rstrip("/") + CALLBACK


def register(use: str, finish: Finish) -> None:
    """`finish(request, ticket)` ends the grants of `use`; it does every check of the ticket."""
    _uses[use] = finish


def state_for(use: str, ticket: str) -> str:
    return f"{use}.{ticket}"


async def finish_borrowed(request: Request) -> Response | None:
    """The answer of the addon that began this grant, or None when it is the `google` addon's own."""
    use, dot, ticket = request.query_params.get("state", "").partition(".")
    finish = _uses.get(use) if dot else None
    return await finish(request, ticket) if finish else None
