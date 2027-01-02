"""Stub hub of `youtube`: the real hub, its token check included, with the fake Google behind the addon (AD-playlists-3).

    python tests/hub_youtube_bouchon.py <port>     # then open http://127.0.0.1:<port>/bouchon

Not collected by pytest, not in the image. What it adds is outside the hub's code, under `/bouchon`: every
state of E-1 and E-2, a local consent page, two invented holders, their tokens and the switches of the fake.
The history trial plays whole from `/youtube/history`: the export is ready after a minute, its archive is invented.
The store is a fresh temporary folder, unless ROSETTA_YOUTUBE_DATA names one. Nothing leaves the machine.
"""

from __future__ import annotations

import html
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

import httpx
import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route

sys.path.insert(0, str(Path(__file__).parent))

import archives_youtube  # noqa: E402
from google_simule import GoogleSimule, entry, playlist, video  # noqa: E402

ISSUER = "https://sso.exemple.test"
HOLDERS = {"camille": "sujet-opaque-camille", "dominique": "sujet-opaque-dominique"}
COOKIE = "bouchon_qui"
# name -> (state of the addon's table, its arguments)
STATES = {
    "playlists": ("playlists", {}),
    "historique": ("historique", {"half": "history", "until": 1813831200.0}),  # 24 juin 2027
    "duree": ("duree", {"half": "history"}),
    "refus": ("refus", {}),
    "expire": ("expire", {}),
    "erreur": ("erreur", {"code": "server_error"}),
    "erreur-longue": ("erreur", {"code": "code_invente_de_quarante_caracteres_123456"[:40]}),
    "autre": ("autre", {}),
    "absente": ("absente", {}),
    "sans-sso": ("sans-sso", {}),
}


def trials() -> dict:
    """E-2: name -> the trial kept, all invented. The summary is the one of an invented archive, plus a long line."""
    from rosetta.addons import _youtube_trial as trial
    from rosetta.addons._youtube_archive import summarize

    summary = summarize([archives_youtube.archive("fr")]).text().splitlines()
    long_line = "90 608 YouTube | YouTube | YouTube watch history | – | adresse watch | « Watched » (vu, en)"
    words = ("Mots de Google : admin_policy_enforced — " + "Cette application inventée est bloquée par Google. " * 5
             + "reference_inventee_" * 12)[:520]
    return {
        "essai-aucun": None,
        "essai-cours": {"job": "export-invente", "requested_at": 1813831200},
        "essai-ouvert": trial.ended(trial.OPEN, "Export prêt, au plus 2 h 05 après la demande.", *summary, long_line),
        "essai-refuse": trial.ended(trial.REFUSED, words),
        "essai-sans-verdict": trial.ended(trial.UNDECIDED, "Mots de Google : PERMISSION_DENIED — API inventée non activée",
                                          trial._OVERSIGHTS["SERVICE_DISABLED"]),
    }


def jwks_server(key) -> str:
    """The identity provider's key set, served on a port of its own: the hub fetches it while it serves a request."""
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    body = json.dumps({"keys": [{**public, "kid": "bouchon", "use": "sig", "alg": "RS256"}]}).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/jwks.json"


def build(port: int):
    """The ASGI app of the stub: `/bouchon` here, everything else to the real hub."""
    base = f"http://127.0.0.1:{port}"
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    data = Path(os.environ.get("ROSETTA_YOUTUBE_DATA") or tempfile.mkdtemp(prefix="bouchon-youtube-"))
    os.environ.update(ROSETTA_AUTH="oidc", ROSETTA_ISSUER=ISSUER, ROSETTA_EXTERNAL_URL=base,
                      ROSETTA_JWKS_URI=jwks_server(key), ROSETTA_YOUTUBE_DATA=str(data),
                      ROSETTA_GOOGLE_DATA=str(data / "google"))
    for name in ("ROSETTA_AUDIENCE", "ROSETTA_TRUSTED_ISSUERS", "ROSETTA_ADDONS"):
        os.environ.pop(name, None)

    from rosetta.addons import _youtube_export as export
    from rosetta.main import app as hub

    google = GoogleSimule([archives_youtube.archive("fr")])
    google.export_seconds = 60.0
    google.playlists["camille"] = [playlist("PL-voile", "Voile", "private", 12), playlist("PL-pain", "Pain au levain", "unlisted", 3),
                                   playlist("PL-jardin", "Jardin", "public", 1)]
    google.playlists["camille"] += [playlist(f"PL-{n}", f"Liste inventée {n}", "private", n) for n in range(4, 54)]
    google.playlists["dominique"] = [playlist("PL-velo", "Vélo", "private", 2)]

    google.videos = {"aaaaaaaaaaa": video("Le levain pas à pas", "Fournil inventé"),
                     "bbbbbbbbbbb": video("Pain de seigle & graines", "Fournil inventé"),
                     "ccccccccccc": video("Deleted video", None),
                     "ddddddddddd": video("Nœud de chaise", "Matelot inventé")}
    google.entries["PL-pain"] = [entry("E-1", "aaaaaaaaaaa"), entry("E-2", "ccccccccccc"), entry("E-3", "aaaaaaaaaaa")]
    google.entries["PL-voile"] = [entry(f"E-voile-{n}", "ddddddddddd") for n in range(1, 13)]
    google.entries["PL-jardin"] = [entry("E-jardin", "bbbbbbbbbbb")]

    def handle(request: httpx.Request) -> httpx.Response:
        google.time = time.time()
        return google.handle(request)

    # After the app: discovering the addons reloads their modules.
    export._transport = httpx.MockTransport(handle)
    export.AUTH_URL = f"{base}/bouchon/consentement"
    youtube = sys.modules["rosetta.addons.youtube"]
    client_file = data / "google" / "client_secret.json"
    client_file.parent.mkdir(parents=True, exist_ok=True)

    def put_client_file() -> None:
        client_file.write_text(json.dumps({"web": {"client_id": "client-invente.apps.example", "client_secret": "secret-invente"}}))

    put_client_file()

    def token(sub: str, username: str | None = None) -> str:
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": base, "iat": now, "exp": now + 12 * 3600, "sub": sub}
        if username:
            claims["preferred_username"] = username
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "bouchon"})

    def page(title: str, body: str) -> HTMLResponse:
        return HTMLResponse(f'<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                            f"<title>{title}</title><h1>{title}</h1>{body}")

    def links(pairs) -> str:
        return "<ul>" + "".join(f'<li><a href="{html.escape(href)}">{html.escape(text)}</a></li>' for href, text in pairs) + "</ul>"

    async def index(request):
        return page("Hub simulé de youtube", "<p>Connecté : " + html.escape(request.cookies.get(COOKIE) or "personne") + "</p>"
                    + "<h2>Personnes</h2>" + links([(f"/bouchon/qui/{n}", f"Se connecter : {n}") for n in HOLDERS] + [("/bouchon/qui/personne", "Se déconnecter")])
                    + "<h2>Accord</h2>" + links([("/youtube/enroll", "Donner l'accord des playlists"),
                                                 ("/youtube/history", "Essai de l'historique"), ("/bouchon/jetons", "Jetons")])
                    + "<h2>États de E-1</h2>" + links([(f"/bouchon/etats/{n}", n) for n in STATES])
                    + "<h2>États de E-2</h2>" + links([(f"/bouchon/etats/{n}", n) for n in trials()])
                    + "<h2>Interrupteurs</h2>" + links([(f"/bouchon/retirer/{n}", f"Retirer l'accord chez Google : {n}") for n in HOLDERS]
                                                       + [("/bouchon/fichier-client/absent", "Retirer le fichier client"),
                                                          ("/bouchon/fichier-client/present", "Reposer le fichier client"),
                                                          ("/bouchon/quota/jour", "Épuiser le quota du jour"),
                                                          ("/bouchon/quota/recherches", "Épuiser le quota des recherches"),
                                                          ("/bouchon/quota/retabli", "Rétablir les quotas")]))

    async def state(request):
        kept = trials()
        if request.path_params["name"] in kept:
            return youtube.trial_page(kept[request.path_params["name"]])
        if request.path_params["name"] not in STATES:
            return HTMLResponse("état inconnu", 404)
        name, arguments = STATES[request.path_params["name"]]
        return youtube.result_page(name, **arguments)

    async def consent(request):
        account = request.cookies.get(COOKIE) or next(iter(HOLDERS))
        back = request.query_params["redirect_uri"]
        state_ = request.query_params["state"]
        accepted = google.authorize(str(request.url), account)
        answers = [("Accepter", accepted), ("Refuser", {"error": "access_denied", "state": state_}),
                   ("Faire échouer Google", {"error": "server_error", "state": state_}),
                   ("application bloquée par Google", {"error": "admin_policy_enforced", "state": state_})]
        return page("Consentement simulé", f"<p>Compte Google : {html.escape(account)}</p>"
                    + links([(f"{back}?{urlencode(query)}", text) for text, query in answers]))

    async def who(request):
        name = request.path_params["name"]
        response = RedirectResponse("/bouchon", 303)
        if name in HOLDERS:
            response.set_cookie(COOKIE, name)
        else:
            response.delete_cookie(COOKIE)
        return response

    async def tokens(request):
        out = {name: {"complet": token(sub, name), "sujet_seul": token(sub)} for name, sub in HOLDERS.items()}
        return JSONResponse({**out, "machine": token("oauth2:client:robot-invente")})

    async def withdraw(request):
        google.withdraw(request.path_params["name"])
        return page("Accord retiré chez Google", links([("/bouchon", "Retour")]))

    async def client(request):
        if request.path_params["presence"] == "absent":
            client_file.unlink(missing_ok=True)
        else:
            put_client_file()
        return page("Fichier client : " + request.path_params["presence"], links([("/bouchon", "Retour")]))

    async def quota(request):
        which = request.path_params["which"]
        if which == "retabli":
            google.quota_spent = google.search_quota_spent = False
        elif which == "jour":
            google.quota_spent = True
        elif which == "recherches":
            google.search_quota_spent = True
        else:
            return HTMLResponse("quota inconnu", 404)
        return page("Quota : " + which, links([("/bouchon", "Retour")]))

    bouchon = Starlette(routes=[
        Route("/bouchon", index), Route("/bouchon/etats/{name}", state), Route("/bouchon/consentement", consent),
        Route("/bouchon/qui/{name}", who), Route("/bouchon/jetons", tokens), Route("/bouchon/retirer/{name}", withdraw),
        Route("/bouchon/fichier-client/{presence}", client), Route("/bouchon/quota/{which}", quota),
    ])

    async def app(scope, receive, send):
        if scope["type"] != "http":
            await hub(scope, receive, send)
            return
        if scope["path"].startswith("/bouchon"):
            await bouchon(scope, receive, send)
            return
        # What the SSO in front would set, from the holder chosen for this browser.
        cookies = dict(scope["headers"]).get(b"cookie", b"").decode("latin-1")
        chosen = next((part.split("=", 1)[1] for part in cookies.split("; ") if part.startswith(f"{COOKIE}=")), None)
        if chosen in HOLDERS:
            headers = [(k, v) for k, v in scope["headers"] if k != b"remote-user"]
            scope = {**scope, "headers": [*headers, (b"remote-user", chosen.encode())]}
        await hub(scope, receive, send)

    return app


if __name__ == "__main__":
    port = int(sys.argv[1])
    uvicorn.run(build(port), host="127.0.0.1", port=port, log_level="warning")
