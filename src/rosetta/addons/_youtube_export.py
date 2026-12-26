"""Google's side of a YouTube activity export: consent, tokens, the export job, its archive.

Data Portability API with a grant held in memory only (AD-essai-2 to AD-essai-5).
The `youtube` addon takes its consent address, code exchange and renewal here (AD-playlists-1).
Nothing here prints, writes to disk or revokes: at Google, revoking a token withdraws
the whole project's access for that account, hence Gmail and Calendar too (AD-9).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import secrets
import time
import webbrowser
from dataclasses import dataclass, field
from urllib.parse import quote, urlencode

import httpx

from ._common import http_client
from ._youtube_archive import MAX_RECEIVED_BYTES

# At INFO, httpx logs the addresses it calls, signed archive addresses included.
logging.getLogger("httpx").setLevel(logging.WARNING)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://dataportability.googleapis.com/v1"
SCOPE = "https://www.googleapis.com/auth/dataportability.myactivity.youtube"
RESOURCE = "myactivity.youtube"
STORAGE_HOST = "storage.googleapis.com"

# Test hooks, replaced together by the suite's fake Google (AD-essai-6).
_transport = None
_now = time.time
_sleep = asyncio.sleep
_open_browser = webbrowser.open


class Unreachable(Exception):
    """A network failure or a passing failure of Google: worth asking again. Carries no text,
    only the status Google answered, None when it did not answer."""

    def __init__(self, status: int | None = None) -> None:
        super().__init__()
        self.status = status


class GoogleError(Exception):
    """A refusal Google answered, in its own words. Never print the exception itself."""

    def __init__(self, status: int, code: str, message: str = "", details: list | None = None) -> None:
        super().__init__(status)
        self.status = status
        self.code = code  # OAuth `error`, or the API's `status`
        self.message = message
        self.details = details or []

    @property
    def reasons(self) -> set[str]:
        return {d["reason"] for d in self.details if isinstance(d, dict) and isinstance(d.get("reason"), str)}

    def detail(self, key: str) -> object:
        """The value of `key` wherever the error's details carry it."""
        pending: list = list(self.details)
        while pending:
            item = pending.pop(0)
            if isinstance(item, dict):
                if item.get(key):
                    return item[key]
                pending.extend(item.values())
            elif isinstance(item, list):
                pending.extend(item)
        return None

    @classmethod
    def read(cls, status: int, data: object) -> GoogleError:
        data = data if isinstance(data, dict) else {}
        error = data.get("error")
        if isinstance(error, dict):  # the APIs
            details = error.get("details")
            return cls(status, str(error.get("status") or ""), str(error.get("message") or ""),
                       details if isinstance(details, list) else [])
        return cls(status, str(error or f"HTTP {status}"), str(data.get("error_description") or ""))


def _client(timeout: float = 30.0) -> httpx.AsyncClient:
    return http_client(_transport, timeout=timeout)


async def _call(method: str, url: str, **kwargs) -> dict:
    try:
        async with _client() as http:
            response = await http.request(method, url, **kwargs)
    except httpx.HTTPError:
        raise Unreachable from None
    if response.status_code >= 500 or response.status_code == 408:
        raise Unreachable(response.status_code)
    try:
        data = response.json()
    except ValueError:
        data = None
    if response.status_code != 200:
        raise GoogleError.read(response.status_code, data)
    if not isinstance(data, dict):
        raise Unreachable(response.status_code)
    return data


# --- consent and tokens -----------------------------------------------------


def pkce() -> tuple[str, str]:
    """A PKCE verifier and its S256 challenge."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def consent_url(client_id: str, redirect_uri: str, state: str, challenge: str | None = None, *, scope: str = SCOPE) -> str:
    # One scope only, and never `include_granted_scopes`: Google forbids mixing the history's with others (AD-8).
    params = {
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": scope,
        "access_type": "offline", "prompt": "consent", "state": state,
    }
    if challenge:
        params |= {"code_challenge": challenge, "code_challenge_method": "S256"}
    return AUTH_URL + "?" + urlencode(params)


@dataclass
class Grant:
    """The tokens of one consent, in memory only."""

    client: dict = field(repr=False)
    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    expires_at: float
    scopes: frozenset[str]
    issued: list[str] = field(default_factory=list, repr=False)  # every token received, to blank them out

    def __post_init__(self) -> None:
        self.issued += [value for value in (self.access_token, self.refresh_token) if value]

    async def token(self, *, renew: bool = False) -> str:
        """A live access token, renewed from the refresh token a minute before it ends."""
        if (renew or _now() >= self.expires_at - 60) and self.refresh_token:
            data = await _call("POST", TOKEN_URL, data={
                "grant_type": "refresh_token", "refresh_token": self.refresh_token,
                "client_id": self.client["client_id"], "client_secret": self.client["client_secret"],
            })
            self.access_token = str(data.get("access_token") or "")
            self.issued.append(self.access_token)
            self.expires_at = _now() + _lifetime(data)
        return self.access_token


def _lifetime(data: dict) -> float:
    try:
        return float(data.get("expires_in", 3600))
    except (TypeError, ValueError):
        return 3600.0


async def exchange_code(client: dict, code: str, verifier: str | None, redirect_uri: str, *, scope: str = SCOPE) -> Grant:
    form = {
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
        "client_id": client["client_id"], "client_secret": client["client_secret"],
    }
    if verifier:
        form["code_verifier"] = verifier
    data = await _call("POST", TOKEN_URL, data=form)
    if not data.get("access_token"):
        raise GoogleError(200, "réponse sans jeton d'accès")
    # An answer that names no scope granted what was asked.
    scopes = frozenset(str(data["scope"]).split()) if "scope" in data else frozenset({scope})
    refresh = data.get("refresh_token")
    return Grant(client, str(data["access_token"]), str(refresh) if refresh else None, _now() + _lifetime(data), scopes)


# --- the export job ---------------------------------------------------------


async def _api(grant: Grant, method: str, path: str, **kwargs) -> dict:
    async def once(token: str) -> dict:
        return await _call(method, f"{API}{path}", headers={"Authorization": f"Bearer {token}"}, **kwargs)

    try:
        return await once(await grant.token())
    except GoogleError as error:
        if error.status != 401 or not grant.refresh_token:
            raise
        return await once(await grant.token(renew=True))


def _job_id(data: dict) -> str:
    job = data.get("archiveJobId")
    if not isinstance(job, str) or not job:
        raise GoogleError(200, "réponse sans numéro d'export")
    return job


async def initiate(grant: Grant) -> str:
    """Ask for an export of the whole YouTube activity; returns the job's number."""
    return _job_id(await _api(grant, "POST", "/portabilityArchive:initiate", json={"resources": [RESOURCE]}))


async def archive_state(grant: Grant, job: str) -> dict:
    """`state`, `urls` and `exportTime` of a job."""
    return await _api(grant, "GET", f"/archiveJobs/{quote(job, safe='')}/portabilityArchiveState")


async def retry(grant: Grant, job: str) -> str:
    """Ask a failed job again; returns the new number."""
    return _job_id(await _api(grant, "POST", f"/archiveJobs/{quote(job, safe='')}:retry", json={}))


# --- the archive ------------------------------------------------------------


@dataclass
class Received:
    """The archives of one export, or why they were not received: never an address, at most a host."""

    archives: list[bytes] = field(default_factory=list, repr=False)
    problem: str | None = None  # none, address, host, redirect, refused, too_large
    host: str | None = None
    status: int | None = None
    size: int | None = None  # bytes, when known


def _storage_url(address: object) -> tuple[httpx.URL | None, str, str]:
    """(address if it may be called, problem, host): read by the parser that would send the request."""
    try:
        url = httpx.URL(str(address))
        host = url.host
    except (httpx.InvalidURL, ValueError):
        return None, "address", ""
    if host != STORAGE_HOST:
        return None, "host" if host else "address", host
    if url.scheme != "https" or url.port not in (None, 443) or url.userinfo:
        return None, "address", host
    return url, "", host


async def download(addresses: list) -> Received:
    """Receive every archive of one export in memory, from Google's storage only, without following a redirect."""
    if not addresses:
        return Received(problem="none")
    checked = [_storage_url(address) for address in addresses]
    for url, problem, host in checked:  # all of them first: nothing is received from a doubtful export
        if url is None:
            return Received(problem=problem, host=host)
    result = Received()
    total = 0
    try:
        async with _client(timeout=120.0) as http:
            for url, _, _ in checked:
                async with http.stream("GET", url, headers={"Accept-Encoding": "identity"}, follow_redirects=False) as response:
                    if response.is_redirect:
                        return Received(problem="redirect", host=_redirect_host(response), status=response.status_code)
                    if response.status_code >= 500 or response.status_code == 408:
                        raise Unreachable
                    if response.status_code != 200:
                        return Received(problem="refused", status=response.status_code)
                    declared = response.headers.get("content-length", "")
                    content = bytearray()
                    async for chunk in response.aiter_bytes(64 * 1024):
                        total += len(chunk)
                        if total > MAX_RECEIVED_BYTES:
                            return Received(problem="too_large", size=int(declared) if declared.isdigit() else None)
                        content += chunk
                    result.archives.append(bytes(content))
    except httpx.HTTPError:
        raise Unreachable from None
    result.size = total
    return result


def _redirect_host(response: httpx.Response) -> str:
    try:
        return httpx.URL(response.headers.get("location", "")).host
    except (httpx.InvalidURL, ValueError):
        return ""
