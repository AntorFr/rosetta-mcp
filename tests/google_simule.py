"""The fake Google of the suite (AD-essai-6): consent, token, Data Portability and storage, with its own clock.

    google = GoogleSimule([archives_youtube.archive("fr")])
    google.install(monkeypatch)          # transport, clock, wait and browser of `_youtube_export`
    code = command.main(["--client", str(google.client_file(tmp_path))])

Nothing leaves the machine but the consent's answer, sent to the command on the loopback.
Set the attributes before running; `requests`, `answers` and `opened` record what happened.
"""

from __future__ import annotations

import http.client
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from rosetta.addons import _youtube_export as export

CLIENT_ID = "client-invente.apps.example"
CLIENT_SECRET = "secret-invente-9f3a"
CODE = "code-invente-41c7"
REFRESH_TOKEN = "rafraichissement-invente-77b2"
START = datetime(2026, 1, 15, 9, 35, tzinfo=UTC).timestamp()


def api_error(status: int, name: str, message: str, *, reason: str | None = None, metadata: dict | None = None) -> tuple[int, dict]:
    """An error as Google's APIs answer it."""
    error = {"code": status, "status": name, "message": message}
    if reason or metadata:
        error["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason or "", "metadata": metadata or {}}]
    return status, {"error": error}


class GoogleSimule:
    def __init__(self, archives: list[bytes] | None = None) -> None:
        self.time = START
        # "accepted", "declined", "blocked", "without_box", "silent" (no answer comes back)
        self.consent = "accepted"
        self.forged_state = False  # first send an answer with a wrong `state`
        self.token_error: tuple[int, dict] | None = None  # answered to the code exchange
        self.initiate_error: tuple[int, dict] | None = None  # see `api_error`
        self.state_error: tuple[int, dict] | None = None
        self.export_seconds = 1800.0  # from the request to COMPLETE (or FAILED)
        self.failures = 0  # this many jobs end FAILED before one completes
        self.outage: tuple[float, float] | None = None  # seconds after START during which nothing answers
        self.archives = list(archives or [])
        self.urls: list[str] | None = None  # None: one storage address per archive
        self.redirect: str | None = None  # the storage answers 302 to this address
        self.jobs: dict[str, float] = {}  # number -> time of its request
        self.failed: set[str] = set()
        self.tokens: dict[str, float] = {}  # access token -> expiry
        self.requests: list[tuple[str, str]] = []  # (method, address)
        self.answers: list[tuple[int, str]] = []  # what the command answered to the browser
        self.opened: list[str] = []

    # --- hooks ---------------------------------------------------------------

    def install(self, monkeypatch) -> None:
        monkeypatch.setattr(export, "_transport", httpx.MockTransport(self.handle))
        monkeypatch.setattr(export, "_now", self.now)
        monkeypatch.setattr(export, "_sleep", self.sleep)
        monkeypatch.setattr(export, "_open_browser", self.open_browser)

    def now(self) -> float:
        return self.time

    async def sleep(self, seconds: float) -> None:
        if seconds <= 1:  # the wait for the consent's answer: leave the listening thread the time to take it
            time.sleep(0.01)
        self.time += seconds

    def client_file(self, folder: Path) -> Path:
        path = Path(folder) / "client_secret_invente.json"
        path.write_text(json.dumps({"web": {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}}))
        return path

    # --- the consent screen --------------------------------------------------

    def open_browser(self, url: str) -> bool:
        self.opened.append(url)
        if self.consent == "silent":
            return True
        asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        answer = {"declined": {"error": "access_denied"}, "blocked": {"error": "admin_policy_enforced"}}.get(self.consent, {"code": CODE})
        if self.forged_state:
            self._come_back(asked["redirect_uri"], {**answer, "state": "faux"})
        self._come_back(asked["redirect_uri"], {**answer, "state": asked["state"]})
        return True

    def _come_back(self, redirect_uri: str, query: dict) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", urlsplit(redirect_uri).port, timeout=10)
        try:
            connection.request("GET", "/?" + urlencode(query))
            response = connection.getresponse()
            self.answers.append((response.status, response.read().decode()))
        finally:
            connection.close()

    # --- the APIs ------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, str(request.url)))
        if self.outage and self.outage[0] <= self.time - START < self.outage[1]:
            raise httpx.ConnectError("coupure inventée", request=request)
        if request.url.host == "oauth2.googleapis.com" and request.url.path == "/token":
            return self._token(request)
        if request.url.host == "dataportability.googleapis.com":
            return self._portability(request)
        if request.url.host == "storage.googleapis.com":
            if self.redirect:
                return httpx.Response(302, headers={"Location": self.redirect})
            return httpx.Response(200, content=self.archives[int(request.url.path.rsplit("/", 1)[-1])])
        return httpx.Response(404, json={})

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if form.get("grant_type") == "authorization_code" and self.token_error:
            return httpx.Response(self.token_error[0], json=self.token_error[1])
        token = f"jeton-invente-{len(self.tokens) + 1}"
        self.tokens[token] = self.time + 3600
        body = {"access_token": token, "expires_in": 3599}
        if form.get("grant_type") == "authorization_code":
            body["refresh_token"] = REFRESH_TOKEN
            body["scope"] = "openid" if self.consent == "without_box" else export.SCOPE
        return httpx.Response(200, json=body)

    def _portability(self, request: httpx.Request) -> httpx.Response:
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if self.time >= self.tokens.get(token, 0):
            status, body = api_error(401, "UNAUTHENTICATED", "Request had invalid authentication credentials.")
            return httpx.Response(status, json=body)
        path = request.url.path.removeprefix("/v1")
        if path == "/portabilityArchive:initiate":
            if self.initiate_error:
                return httpx.Response(self.initiate_error[0], json=self.initiate_error[1])
            return httpx.Response(200, json={"archiveJobId": self._new_job(), "accessType": "ACCESS_TYPE_ONE_TIME"})
        job = path.removeprefix("/archiveJobs/").split("/")[0].removesuffix(":retry")
        if self.state_error:
            return httpx.Response(self.state_error[0], json=self.state_error[1])
        if job not in self.jobs:
            status, body = api_error(404, "NOT_FOUND", "Requested entity was not found.")
            return httpx.Response(status, json=body)
        if path.endswith(":retry"):
            return httpx.Response(200, json={"archiveJobId": self._new_job()})
        return httpx.Response(200, json=self._state(job))

    def _new_job(self) -> str:
        job = f"export-invente-{len(self.jobs) + 1}"
        self.jobs[job] = self.time
        if len(self.failed) < self.failures:
            self.failed.add(job)
        return job

    def _state(self, job: str) -> dict:
        asked = self.jobs[job]
        if self.time - asked < self.export_seconds:
            return {"state": "IN_PROGRESS"}
        if job in self.failed:
            return {"state": "FAILED"}
        urls = self.urls
        if urls is None:
            urls = [f"https://storage.googleapis.com/invente/{n}?X-Goog-Signature=signature-inventee" for n in range(len(self.archives))]
        export_time = datetime.fromtimestamp(asked, UTC).isoformat().replace("+00:00", "Z")
        return {"state": "COMPLETE", "urls": urls, "exportTime": export_time}
