"""POST /quotas/enroll : un autre site ne peut pas déclencher l'enrôlement."""
import json

import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from rosetta.addons import quotas

HUB = "https://rosetta.example.com"
SSO = {"Remote-User": "sebastien"}
USAGE = {"five_hour": {"utilization": 42.0, "resets_at": "2099-01-01T20:00:00+00:00"}}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ROSETTA_QUOTAS_DATA", str(tmp_path))
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", HUB)
    quotas._token_cache.clear()
    quotas._usage_cache.clear()
    quotas._locks.clear()
    yield tmp_path
    quotas._transport = None


def api():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/oauth/token":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        if request.url.path == "/api/oauth/usage":
            return httpx.Response(200, json=USAGE)
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


def _enrol_client():
    app = Starlette(routes=[Route("/quotas/enroll", quotas.enroll, methods=["GET", "POST"])])
    return TestClient(app)


def _post(headers=None, token="rt-new"):
    quotas._transport = api()
    return _enrol_client().post("/quotas/enroll", headers={**SSO, **(headers or {})},
                                data={"refresh_token": token})


def _stored(root):
    f = root / "users" / "sebastien.json"
    return json.loads(f.read_text()) if f.exists() else None


@pytest.mark.parametrize("headers", [
    {"Origin": "https://evil.example"},
    {"Origin": "null"},
    {"Origin": "http://rosetta.example.com"},            # autre schéma
    {"Origin": "https://rosetta.example.com:8443"},      # autre port
    {"Origin": "https://rosetta.example.com.evil.example"},
    {"Origin": "https://evil.example", "Referer": HUB + "/quotas/enroll"},  # Origin prime
    {"Referer": "https://evil.example/page"},            # à défaut, Referer
])
def test_a_foreign_origin_is_refused_and_writes_nothing(isolated, headers):
    r = _post(headers)
    assert r.status_code == 403
    assert _stored(isolated) is None


@pytest.mark.parametrize("headers", [
    {"Origin": HUB},
    {"Origin": HUB.upper()},
    {"Referer": HUB + "/quotas/enroll"},
    {"Origin": HUB, "Referer": "https://evil.example/x"},  # Origin prime
    {},                                                      # client non navigateur
])
def test_the_hub_form_or_a_headerless_client_still_enrols(isolated, headers):
    r = _post(headers)
    assert r.status_code == 200 and "enrôlé" in r.text
    assert _stored(isolated)["providers"]["claude"]["refresh_token"] == "rt-new"


def test_a_foreign_origin_does_not_replace_a_working_credential(isolated):
    (isolated / "users").mkdir()
    (isolated / "users" / "sebastien.json").write_text(json.dumps(
        {"providers": {"claude": {"refresh_token": "rt-1", "enrolled_at": 0}}}))
    assert _post({"Origin": "https://evil.example"}).status_code == 403
    assert _stored(isolated)["providers"]["claude"]["refresh_token"] == "rt-1"


def test_without_an_external_url_no_origin_is_checked(isolated, monkeypatch):
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", "")
    r = _post({"Origin": "https://evil.example"})
    assert r.status_code == 200
    assert _stored(isolated)["providers"]["claude"]["refresh_token"] == "rt-new"


def test_an_external_url_with_a_path_compares_on_origin(isolated, monkeypatch):
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", HUB + "/")
    assert _post({"Origin": HUB}).status_code == 200


def test_the_get_form_is_not_subject_to_the_check(isolated):
    r = _enrol_client().get("/quotas/enroll",
                            headers={**SSO, "Origin": "https://evil.example"})
    assert r.status_code == 200
