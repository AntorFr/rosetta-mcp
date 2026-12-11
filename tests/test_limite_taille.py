"""La limite de 4 Mio du hub : 413 sur les montages d'addons, avant le jeton, sans lire le reste."""

import asyncio
import time

import fake_addons
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from rosetta import auth as auth_module
from rosetta.main import create_app

LIMITE = 4 * 1024 * 1024  # en dur : 4 Mio, pas la constante du code
CHUNK = 64 * 1024
HDRS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


def _hub(monkeypatch, auth="off"):
    monkeypatch.setenv("ROSETTA_AUTH", auth)
    monkeypatch.setenv("ROSETTA_ISSUER", "https://issuer.test")
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", "https://rosetta.test")
    monkeypatch.delenv("ROSETTA_ADDONS", raising=False)
    return create_app(addons_package=fake_addons)


def _asgi(app, path, total, *, declared, method="POST", headers=(), lifespan=True):
    """Joue une requête ASGI brute ; rend (statut, chunks tirés par l'app, corps)."""
    hdrs = [(b"content-type", b"application/json"), (b"accept", b"application/json, text/event-stream"),
            (b"host", b"rosetta.test")] + list(headers)
    if declared:
        hdrs.append((b"content-length", str(total).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
             "path": path, "raw_path": path.encode(), "query_string": b"", "headers": hdrs,
             "server": ("rosetta.test", 443), "client": ("1.2.3.4", 1), "scheme": "https"}
    sent = 0
    pulled = 0
    out = {"status": None, "body": b""}

    async def receive():
        nonlocal sent, pulled
        if sent >= total:
            return {"type": "http.disconnect"}
        pulled += 1
        n = min(CHUNK, total - sent)
        sent += n
        return {"type": "http.request", "body": b"x" * n, "more_body": sent < total}

    async def send(message):
        if message["type"] == "http.response.start":
            out["status"] = message["status"]
        elif message["type"] == "http.response.body":
            out["body"] += message.get("body", b"")

    asyncio.run((_avec_lifespan if lifespan else _runner)(app, scope, receive, send))
    return out["status"], pulled, sent, out["body"]


async def _runner(app, scope, receive, send):
    await app(scope, receive, send)


async def _avec_lifespan(app, scope, receive, send):
    """Démarre le lifespan du hub (les apps mcp en ont besoin), joue la requête, l'arrête."""
    inbox: asyncio.Queue = asyncio.Queue()
    started = asyncio.Event()

    async def ls_receive():
        return await inbox.get()

    async def ls_send(message):
        if message["type"] == "lifespan.startup.complete":
            started.set()

    task = asyncio.create_task(app({"type": "lifespan", "asgi": {"version": "3.0"}}, ls_receive, ls_send))
    await inbox.put({"type": "lifespan.startup"})
    await asyncio.wait_for(started.wait(), 10)
    try:
        await app(scope, receive, send)
    finally:
        await inbox.put({"type": "lifespan.shutdown"})
        await asyncio.wait_for(task, 10)


@pytest.mark.parametrize("declared", [True, False], ids=["content-length", "chunked"])
def test_4_mio_plus_un_octet_413_sans_lire_le_reste(monkeypatch, declared):
    app = _hub(monkeypatch)
    status, pulled, sent, body = _asgi(app, "/ok/", LIMITE + 1, declared=declared)
    assert status == 413
    if declared:
        assert pulled == 0  # refusé sur l'en-tête, aucun octet lu
    else:
        assert sent <= LIMITE + CHUNK  # arrêté à la limite, à un morceau près
    assert b"too large" in body


def test_gros_corps_declare_413_sans_lire_un_octet(monkeypatch):
    app = _hub(monkeypatch)
    status, pulled, _, _ = _asgi(app, "/ok/", 200 * 1024 * 1024, declared=True)
    assert status == 413 and pulled == 0


def test_chunked_enorme_arrete_a_la_limite(monkeypatch):
    app = _hub(monkeypatch)
    status, pulled, sent, _ = _asgi(app, "/ok/", 100 * 1024 * 1024, declared=False)
    assert status == 413
    assert sent <= LIMITE + CHUNK


@pytest.mark.parametrize("declared", [True, False], ids=["content-length", "chunked"])
def test_sans_jeton_413_et_non_401(monkeypatch, declared):
    app = _hub(monkeypatch, auth="oidc")
    # témoin : sans jeton, une petite requête est bien 401
    assert _asgi(app, "/ok/", 10, declared=True)[0] == 401
    status, _, _, _ = _asgi(app, "/ok/", LIMITE + 1, declared=declared)
    assert status == 413


@pytest.mark.parametrize("declared", [True, False], ids=["content-length", "chunked"])
def test_avec_jeton_valide_413_aussi(monkeypatch, declared):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(auth_module.BearerJWTMiddleware, "_signing_key", lambda self, t: key.public_key())
    app = _hub(monkeypatch, auth="oidc")
    tok = jwt.encode({"iss": "https://issuer.test", "aud": "https://rosetta.test", "iat": int(time.time()),
                      "exp": int(time.time()) + 300, "sub": "a"}, key, algorithm="RS256")
    status, _, _, _ = _asgi(app, "/ok/", LIMITE + 1, declared=declared,
                            headers=[(b"authorization", f"Bearer {tok}".encode())])
    assert status == 413


@pytest.mark.parametrize("declared", [True, False], ids=["content-length", "chunked"])
def test_4_mio_exactement_passe(monkeypatch, declared):
    app = _hub(monkeypatch)
    status, _, sent, _ = _asgi(app, "/ok/", LIMITE, declared=declared)
    assert status != 413
    assert status is not None


def test_4_mio_exactement_sans_jeton_est_401_pas_413(monkeypatch):
    app = _hub(monkeypatch, auth="oidc")
    assert _asgi(app, "/ok/", LIMITE, declared=True)[0] == 401


@pytest.mark.parametrize("declared", [True, False], ids=["content-length", "chunked"])
def test_git_nest_pas_refuse_par_la_couche(monkeypatch, declared):
    monkeypatch.setenv("ROSETTA_AUTH", "off")
    monkeypatch.setenv("ROSETTA_ADDONS", "git")
    app = create_app()
    status, _, _, body = _asgi(app, "/git/AntorFr/x/git-upload-pack", LIMITE + 1, declared=declared,
                                 lifespan=False)
    # la requête atteint le traitement propre de la route (qui refuse, sans identité) : pas la couche
    assert status in (401, 403) and b"git_refused" in body


def test_health_et_well_known_exemptes(monkeypatch):
    app = _hub(monkeypatch)
    for path in ("/health", "/.well-known/oauth-protected-resource"):
        _, _, _, body = _asgi(app, path, LIMITE + 1, declared=True, lifespan=False)
        assert b"request body too large" not in body, path


def test_requete_normale_via_client_http(monkeypatch):
    app = _hub(monkeypatch)
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "t", "version": "0"}}}
    with TestClient(app) as client:
        assert client.post("/ok/", json=init, headers=HDRS).status_code == 200
        big = client.post("/ok/", content=b"x" * (LIMITE + 1), headers=HDRS)
    assert big.status_code == 413


def test_limite_donnee_a_lapp_mcp(monkeypatch):
    from rosetta import main
    assert main.MAX_REQUEST_BODY == LIMITE
