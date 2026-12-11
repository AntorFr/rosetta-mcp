"""Un fichier d'identifiants naît en 0600, jamais plus large même un instant : umask 000 et
`os.chmod` neutralisé, le mode vient de `os.open` seul. Couvre `write_user` (le `.tmp` avant
son remplacement), `state.key`, les callbacks google/github/withings et le refresh github."""

import json
import os
import stat

import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from rosetta.addons import _common, github, google, withings

MODS = {"google": google, "github": github, "withings": withings}
OK_TOKEN = {
    "google": httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "scope": ""}),
    "github": httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 60}),
    "withings": httpx.Response(200, json={"status": 0, "body": {
        "access_token": "a", "refresh_token": "r", "userid": 1, "expires_in": 60, "scope": ""}}),
}


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture(autouse=True)
def umask_ouvert(tmp_path, monkeypatch):
    old = os.umask(0o000)
    monkeypatch.setattr(os, "chmod", lambda *a, **k: None)  # le mode ne peut venir que d'os.open
    for var in ("GOOGLE", "GITHUB", "WITHINGS"):
        monkeypatch.setenv(f"ROSETTA_{var}_DATA", str(tmp_path / var))
        monkeypatch.setenv(f"{var}_CLIENT_ID", "cid")
        monkeypatch.setenv(f"{var}_CLIENT_SECRET", "csec")
    (tmp_path / "GOOGLE").mkdir()
    (tmp_path / "GOOGLE" / "client_secret.json").write_text(
        json.dumps({"web": {"client_id": "cid", "client_secret": "csec"}}))
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", "https://rosetta.example.com")
    yield
    os.umask(old)
    for m in MODS.values():
        m._transport = None


def test_write_user_tmp_0600_avant_remplacement(tmp_path, monkeypatch):
    vus = []
    reel = os.replace

    def espion(src, dst):
        vus.append(mode(src))
        reel(src, dst)

    monkeypatch.setattr(os, "replace", espion)
    path = str(tmp_path / "users" / "alice.json")
    _common.write_user(path, {"refresh_token": "r"})
    assert vus == [0o600]
    assert json.load(open(path)) == {"refresh_token": "r"}
    assert mode(path) == 0o600
    assert not os.path.exists(path + ".tmp")


def test_state_key_0600(tmp_path):
    key = _common.state_key(str(tmp_path / "d"))
    p = tmp_path / "d" / "state.key"
    assert mode(p) == 0o600
    assert p.read_bytes() == key and len(key) == 32
    assert _common.state_key(str(tmp_path / "d")) == key  # relu, pas régénéré


@pytest.mark.parametrize("name", ["google", "github", "withings"])
def test_callback_ecrit_en_0600(name, tmp_path):
    mod = MODS[name]
    mod._transport = httpx.MockTransport(lambda request: OK_TOKEN[name])
    c = TestClient(Starlette(routes=[Route(f"/{name}/callback", mod.callback)]))
    r = c.get(f"/{name}/callback", params={"code": "x", "state": mod._sign_state("alice")})
    assert r.status_code == 200
    fichiers = [p for p in (tmp_path / name.upper()).rglob("*") if p.is_file()]
    secrets_ = [p for p in fichiers if p.name != "client_secret.json"]
    assert any(p.parent.name == "users" for p in secrets_)
    for p in secrets_:
        assert mode(p) == 0o600, p
    assert not [p for p in fichiers if p.name.endswith(".tmp")]
    user = next(p for p in secrets_ if p.parent.name == "users")
    assert json.loads(user.read_text())["refresh_token"] == "r"


def test_github_refresh_preexistant_large_revient_en_0600(tmp_path, monkeypatch):
    """Le refresh réécrit sur place un fichier qui existe déjà (mode large hérité) : 0600 après."""
    import asyncio
    monkeypatch.undo()  # rend os.chmod ; les variables d'env sont reposées ci-dessous
    monkeypatch.setenv("ROSETTA_GITHUB_DATA", str(tmp_path / "GITHUB"))
    monkeypatch.setenv("GITHUB_CLIENT_ID", "cid")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "csec")
    f = tmp_path / "GITHUB" / "users" / os.path.basename(github._user_file("alice"))
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({"sub": "alice", "refresh_token": "old"}))
    os.chmod(f, 0o666)
    github._token_cache.clear()
    github._transport = httpx.MockTransport(lambda request: httpx.Response(
        200, json={"access_token": "t", "refresh_token": "new", "expires_in": 60}))
    assert asyncio.run(github._access_token("alice")) == "t"
    assert json.loads(f.read_text())["refresh_token"] == "new"
    assert mode(f) == 0o600
