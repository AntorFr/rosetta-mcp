"""Ticket d'inscription google/withings : identifiant à point rendu à l'identique, usage unique
(AD-dependances-5). Tout passe par la route /<addon>/callback."""

import base64
import importlib
import json
import time

import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from rosetta.addons import _common, google, withings

MODS = {"google": google, "withings": withings}
OK_TOKEN = {
    "google": {"access_token": "a", "refresh_token": "r", "scope": ""},
    "withings": {"status": 0, "body": {"access_token": "a", "refresh_token": "r", "userid": 1,
                                       "expires_in": 60, "scope": ""}},
}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    for var in ("GOOGLE", "WITHINGS"):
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


def _client(name):
    mod = MODS[name]
    appels = []

    def handler(request):
        appels.append(request)
        return httpx.Response(200, json=OK_TOKEN[name])

    mod._transport = httpx.MockTransport(handler)
    return TestClient(Starlette(routes=[Route(f"/{name}/callback", mod.callback)])), appels


def _ecrits(tmp_path, name):
    d = tmp_path / name.upper()
    return {str(p.relative_to(d)) for p in d.rglob("*") if p.is_file()} \
        - {"client_secret.json", "state.key", "state_nonces.json"}


def _enregistre(tmp_path, name):
    d = tmp_path / name.upper() / "users"
    return [json.loads(p.read_text()) for p in d.glob("*.json")] if d.exists() else []


@pytest.mark.parametrize("name", MODS)
def test_identifiant_a_point_relie_tel_quel(name, tmp_path):
    c, appels = _client(name)
    r = c.get(f"/{name}/callback", params={"code": "x", "state": MODS[name]._sign_state("jean.dupont")})
    assert r.status_code == 200
    assert [u["sub"] for u in _enregistre(tmp_path, name)] == ["jean.dupont"]


@pytest.mark.parametrize("name", MODS)
def test_meme_ticket_deux_fois_la_seconde_400_sans_rien_ecrire(name, tmp_path):
    c, appels = _client(name)
    st = MODS[name]._sign_state("jean.dupont")
    r1 = c.get(f"/{name}/callback", params={"code": "x", "state": st})
    assert r1.status_code == 200 and len(appels) == 1
    avant = {p: p.read_bytes() for p in (tmp_path / name.upper()).rglob("*") if p.is_file()}
    # un jeton d'échange différent n'y change rien : le ticket est le même
    r2 = c.get(f"/{name}/callback", params={"code": "y", "state": st})
    assert r2.status_code == 400
    assert len(appels) == 1  # pas d'échange du code
    apres = {p: p.read_bytes() for p in (tmp_path / name.upper()).rglob("*") if p.is_file()}
    assert apres == avant
    # même page que l'expiré
    expire = c.get(f"/{name}/callback", params={"code": "x", "state": "pas-un-ticket"})
    assert expire.status_code == 400 and r2.text == expire.text


@pytest.mark.parametrize("name", MODS)
def test_ticket_presente_une_fois_relie_comme_avant_et_deux_tickets_independants(name, tmp_path):
    c, appels = _client(name)
    for _ in range(2):
        assert c.get(f"/{name}/callback",
                     params={"code": "x", "state": MODS[name]._sign_state("alice")}).status_code == 200
    assert len(appels) == 2


@pytest.mark.parametrize("name", MODS)
def test_nonce_consomme_survit_au_rechargement_du_module(name, tmp_path):
    c, _ = _client(name)
    st = MODS[name]._sign_state("alice")
    assert c.get(f"/{name}/callback", params={"code": "x", "state": st}).status_code == 200
    nonce = base64.urlsafe_b64decode(st).decode().split(".")[1]
    lu = json.loads((tmp_path / name.upper() / "state_nonces.json").read_text())
    assert nonce in lu
    importlib.reload(_common)
    importlib.reload(MODS[name])
    c2, appels2 = _client(name)
    assert c2.get(f"/{name}/callback", params={"code": "x", "state": st}).status_code == 400
    assert appels2 == []


@pytest.mark.parametrize("name", MODS)
def test_ticket_refuse_ne_consomme_pas_le_nonce(name, tmp_path):
    """Un retour d'un autre navigateur (403) ne grille pas le ticket de l'intéressé."""
    c, appels = _client(name)
    st = MODS[name]._sign_state("alice")
    assert c.get(f"/{name}/callback", params={"code": "x", "state": st},
                 headers={"Remote-User": "bob"}).status_code == 403
    assert c.get(f"/{name}/callback", params={"code": "x", "state": st},
                 headers={"Remote-User": "alice"}).status_code == 200


def test_consume_state_purge_les_echus_et_ecrit_en_0600(tmp_path):
    import os
    import stat
    key = b"k" * 32
    p = tmp_path / "state_nonces.json"
    p.write_text(json.dumps({"vieux": int(time.time()) - 5, "vivant": int(time.time()) + 100}))
    assert _common.consume_state(_common.sign_state("a", key), key, str(tmp_path)) is True
    lu = json.loads(p.read_text())
    assert "vieux" not in lu and "vivant" in lu and len(lu) == 2
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert not list(tmp_path.glob("*.tmp"))


def test_consume_state_registre_abime_vaut_vide_et_ticket_invalide_refuse(tmp_path):
    key = b"k" * 32
    (tmp_path / "state_nonces.json").write_text("{pas du json")
    st = _common.sign_state("a", key)
    assert _common.consume_state(st, key, str(tmp_path)) is True
    assert _common.consume_state(st, key, str(tmp_path)) is False
    assert _common.consume_state("n'importe quoi", key, str(tmp_path)) is False
    assert _common.consume_state(st, b"z" * 32, str(tmp_path)) is False
