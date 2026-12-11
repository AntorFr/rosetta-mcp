"""Un retour OAuth n'est accepté que de la personne qui l'a commencé : un `state` valide
de A présenté avec `Remote-User: B` est refusé (403) et n'écrit aucun fichier
d'identifiants ; avec `Remote-User: A` ou sans l'en-tête, le retour aboutit comme avant.
Tout passe par la route (google, github, withings)."""

import json

import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from rosetta.addons import github, google, withings

MODS = {"google": google, "github": github, "withings": withings}
OK_TOKEN = {
    "google": httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "scope": ""}),
    "github": httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 60}),
    "withings": httpx.Response(200, json={"status": 0, "body": {
        "access_token": "a", "refresh_token": "r", "userid": 1, "expires_in": 60, "scope": ""}}),
}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    for var in ("GOOGLE", "GITHUB", "WITHINGS"):
        monkeypatch.setenv(f"ROSETTA_{var}_DATA", str(tmp_path / var))
        monkeypatch.setenv(f"{var}_CLIENT_ID", "cid")
        monkeypatch.setenv(f"{var}_CLIENT_SECRET", "csec")
    (tmp_path / "GOOGLE").mkdir()
    (tmp_path / "GOOGLE" / "client_secret.json").write_text(
        json.dumps({"web": {"client_id": "cid", "client_secret": "csec"}}))
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", "https://rosetta.example.com")
    yield
    for m in MODS.values():
        m._transport = None


def _appel(name, sub, headers, tmp_path):
    mod = MODS[name]
    appels = []

    def handler(request):
        appels.append(request)
        return OK_TOKEN[name]

    mod._transport = httpx.MockTransport(handler)
    c = TestClient(Starlette(routes=[Route(f"/{name}/callback", mod.callback)]))
    r = c.get(f"/{name}/callback", params={"code": "x", "state": mod._sign_state(sub)},
              headers=headers)
    ecrits = {p.name for p in (tmp_path / name.upper()).rglob("*") if p.is_file()} \
        - {"client_secret.json", "state.key"}
    return r, appels, ecrits


@pytest.mark.parametrize("name", ["google", "github", "withings"])
def test_autre_remote_user_refuse_sans_ecriture(name, tmp_path):
    r, appels, ecrits = _appel(name, "alice", {"Remote-User": "bob"}, tmp_path)
    assert r.status_code == 403
    assert ecrits == set()
    assert appels == []  # le code n'est même pas échangé


@pytest.mark.parametrize("name", ["google", "github", "withings"])
@pytest.mark.parametrize("headers", [{"Remote-User": "alice"}, {}])
def test_meme_sujet_ou_sans_en_tete_aboutit(name, headers, tmp_path):
    r, appels, ecrits = _appel(name, "alice", headers, tmp_path)
    assert r.status_code == 200
    assert len(appels) == 1
    assert ecrits  # identifiants écrits


@pytest.mark.parametrize("name", ["google", "github", "withings"])
def test_remote_user_accentue_du_meme_sujet_aboutit(name, tmp_path):
    """Authelia émet de l'UTF-8 lu en latin-1 : le sujet récupéré doit rester égal."""
    brut = "Sébastien".encode("utf-8").decode("latin-1")
    r, _, ecrits = _appel(name, "Sébastien", {"Remote-User": brut.encode("latin-1")}, tmp_path)
    assert r.status_code == 200 and ecrits


@pytest.mark.parametrize("name", ["google", "github", "withings"])
def test_casse_differente_refusee(name, tmp_path):
    r, _, ecrits = _appel(name, "alice", {"Remote-User": "Alice"}, tmp_path)
    assert r.status_code == 403 and ecrits == set()
