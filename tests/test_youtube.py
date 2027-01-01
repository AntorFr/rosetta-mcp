"""`youtube` : l'accord des playlists, `playlist_list` et E-1, par le hub et ses vrais jetons.

Écrit depuis le critère de la tâche `rosetta-youtube-playlists-accord`, `docs/ecrans.md` (E-1) et
AD-playlists-1 à 4 et 6. Google est simulé (`google_simule`) ; les attendus sont des littéraux.
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from google_simule import GoogleSimule, playlist, youtube_error
from starlette.testclient import TestClient

from rosetta import auth as auth_module
from rosetta.addons import _common
from rosetta.main import create_app

HOTE = "https://rosetta.test"
ADRESSE = f"{HOTE}/youtube/enroll"
ISSUER = "https://issuer.test"
PORTEE = "https://www.googleapis.com/auth/youtube"
SUJETS = {"camille": "sujet-opaque-camille", "dominique": "sujet-opaque-dominique"}
MCP = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


@pytest.fixture(scope="module")
def cle():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Maison:
    """Le hub réel, l'identité de la maison et le faux Google."""

    def __init__(self, client, google, cle, dossier: Path):
        self.client, self.google, self.cle, self.dossier = client, google, cle, dossier

    def jeton(self, sub: str, nom: str | None = None) -> str:
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": HOTE, "iat": now, "exp": now + 3600, "sub": sub}
        if nom:
            claims["preferred_username"] = nom
        return jwt.encode(claims, self.cle, algorithm="RS256")

    def http(self, jeton: str, page: str | None = None):
        arguments = {} if page is None else {"page": page}
        return self.client.post("/youtube/", headers={**MCP, "Authorization": f"Bearer {jeton}"}, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "playlist_list", "arguments": arguments}})

    def liste(self, nom: str = "camille", page: str | None = None, jeton: str | None = None) -> dict:
        reponse = self.http(jeton or self.jeton(SUJETS.get(nom, f"sujet-{len(nom)}"), nom), page)
        assert reponse.status_code == 200, reponse.text
        texte = reponse.text
        if texte.startswith(("event:", "data:")):
            texte = next(line[5:] for line in texte.splitlines() if line.startswith("data:"))
        resultat = json.loads(texte)["result"]
        assert not resultat.get("isError"), resultat
        return json.loads(resultat["content"][0]["text"])

    def navigateur(self, chemin: str, qui: str | None, **params):
        entetes = {} if qui is None else {"Remote-User": qui.encode()}
        return self.client.get(chemin, params=params, headers=entetes, follow_redirects=False)

    def depart(self, nom: str = "camille") -> str:
        reponse = self.navigateur("/youtube/enroll", nom)
        assert reponse.status_code == 302, reponse.text
        return reponse.headers["location"]

    def accorder(self, nom: str = "camille"):
        return self.navigateur("/google/callback", nom, **self.google.authorize(self.depart(nom), nom))

    def ticket(self, nom: str = "camille") -> str:
        return parse_qs(urlsplit(self.depart(nom)).query)["state"][0]

    def fiche(self, nom: str = "camille") -> Path:
        return self.dossier / "users" / f"{_common.safe(nom)}.json"


@pytest.fixture
def maison(monkeypatch, tmp_path, cle):
    for name, value in {"ROSETTA_AUTH": "oidc", "ROSETTA_ISSUER": ISSUER, "ROSETTA_EXTERNAL_URL": HOTE,
                        "ROSETTA_YOUTUBE_DATA": str(tmp_path), "ROSETTA_GOOGLE_DATA": str(tmp_path / "google")}.items():
        monkeypatch.setenv(name, value)
    for name in ("ROSETTA_AUDIENCE", "ROSETTA_ADDONS", "ROSETTA_TRUSTED_ISSUERS", "TZ"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(auth_module.BearerJWTMiddleware, "_signing_key", lambda self, token: cle.public_key())
    (tmp_path / "google").mkdir()
    (tmp_path / "google" / "client_secret.json").write_text(
        json.dumps({"web": {"client_id": "client-invente", "client_secret": "secret-invente-91"}}))
    google = GoogleSimule()
    google.time = time.time()
    google.install(monkeypatch)
    google.playlists["camille"] = [playlist("PL-voile", "Voile inventée", "private", 12),
                                   playlist("PL-pain", "Pain au levain", "unlisted", 3),
                                   playlist("PL-jardin", "Jardin secret", "public", 0)]
    with TestClient(create_app()) as client:
        yield Maison(client, google, cle, tmp_path)


def adresse_seule(reponse: dict) -> None:
    assert set(reponse) == {"error"}
    assert ADRESSE in reponse["error"]


# ---------- le parcours ----------

def test_sans_accord_l_outil_rend_l_adresse_a_ouvrir(maison):
    adresse_seule(maison.liste())
    assert maison.google.requests == []


def test_le_depart_ne_demande_que_la_portee_youtube(maison):
    url = urlsplit(maison.depart())
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert (url.netloc, url.path) == ("accounts.google.com", "/o/oauth2/v2/auth")
    assert query["scope"] == PORTEE
    assert query["access_type"] == "offline"
    assert query["prompt"] == "consent"
    assert query["redirect_uri"] == f"{HOTE}/google/callback"
    assert query["client_id"] == "client-invente"
    assert "include_granted_scopes" not in query


def test_l_accord_donne_les_playlists_sont_listees(maison):
    page = maison.accorder()
    assert page.status_code == 200
    assert "Playlists ouvertes" in page.text
    assert maison.liste() == {"playlists": [
        {"id": "PL-voile", "title": "Voile inventée", "visibility": "private", "count": 12},
        {"id": "PL-pain", "title": "Pain au levain", "visibility": "unlisted", "count": 3},
        {"id": "PL-jardin", "title": "Jardin secret", "visibility": "public", "count": 0},
    ], "total": 3, "next_page": None}


@pytest.mark.parametrize("nombre,seconde", [(0, 0), (50, 0), (51, 1), (103, 53)])
def test_au_dela_de_cinquante_la_suite_vient_par_la_page_suivante(maison, nombre, seconde):
    maison.google.playlists["camille"] = [playlist(f"PL{n}", f"Liste {n}") for n in range(nombre)]
    maison.accorder()
    premiere = maison.liste()
    assert premiere["total"] == nombre
    assert [p["id"] for p in premiere["playlists"]] == [f"PL{n}" for n in range(min(nombre, 50))]
    if not seconde:
        assert premiere["next_page"] is None
        return
    suite = maison.liste(page=premiere["next_page"])
    ids = [p["id"] for p in suite["playlists"]]
    assert ids[0] == "PL50"
    assert len(ids) == min(seconde, 50)


def test_une_seconde_identite_n_obtient_que_l_adresse(maison):
    maison.accorder()
    assert maison.liste()["total"] == 3
    adresse_seule(maison.liste("dominique"))


def test_une_machine_est_refusee(maison):
    maison.accorder()
    assert maison.http(maison.jeton("oauth2:client:robot-invente")).status_code == 403
    assert maison.http("pas-un-jeton").status_code == 401


def test_le_sujet_opaque_seul_retrouve_l_accord_apres_un_jeton_aux_deux_noms(maison):
    maison.accorder()
    opaque = maison.jeton(SUJETS["camille"])
    adresse_seule(maison.liste(jeton=opaque))  # le pont n'a encore rien appris
    assert maison.liste()["total"] == 3
    assert maison.liste(jeton=opaque)["total"] == 3
    adresse_seule(maison.liste(jeton=maison.jeton(SUJETS["dominique"])))


def test_un_nom_accentue_s_enrole_et_se_retrouve(maison):
    nom = unicodedata.normalize("NFD", "Zoé")  # tapé décomposé au navigateur
    maison.google.playlists[nom] = [playlist("PL-z", "Z")]
    maison.accorder(nom)
    assert maison.liste("Zoé", jeton=maison.jeton("sujet-zoe", "Zoé"))["total"] == 1


# ---------- ce que Google retire ou refuse ----------

def test_accord_retire_chez_google_l_adresse_revient_meme_avec_un_jeton_en_memoire(maison):
    maison.accorder()
    assert maison.liste()["total"] == 3
    avant = maison.fiche().read_bytes()
    maison.google.withdraw("camille")
    adresse_seule(maison.liste())
    adresse_seule(maison.liste())
    assert maison.fiche().read_bytes() == avant  # rien n'est effacé
    maison.accorder()
    assert maison.liste()["total"] == 3


def test_jeton_d_acces_perime_chez_google_est_renouvele_sans_rien_demander(maison):
    maison.accorder()
    maison.liste()
    for token in list(maison.google.tokens):
        maison.google.tokens[token] = 0  # Google ne le prend plus, l'accord tient
    assert maison.liste()["total"] == 3


def test_compte_sans_chaine_la_reponse_le_dit_sans_adresse(maison):
    maison.accorder()
    maison.google.no_channel.add("camille")
    erreur = maison.liste()["error"]
    assert "chaîne YouTube" in erreur
    assert "http" not in erreur


def test_droits_insuffisants_rendent_l_adresse(maison):
    maison.accorder()
    maison.google.youtube_error = youtube_error(403, "insufficientPermissions")
    adresse_seule(maison.liste())


@pytest.mark.parametrize("reponse,mot", [
    (youtube_error(403, "accessNotConfigured"), "non provisionné"),
    ((403, {"error": {"code": 403, "details": [{"reason": "SERVICE_DISABLED"}]}}), "non provisionné"),
    (youtube_error(403, "accountClosed"), "fermé ou suspendu"),
    (youtube_error(403, "quotaExceeded"), "quotaExceeded"),
    (youtube_error(500, "backendError"), "réessayer"),
    (youtube_error(503, "backendError"), "réessayer"),
])
def test_ce_qu_un_accord_ne_guerit_pas_se_dit_sans_adresse(maison, reponse, mot):
    maison.accorder()
    maison.google.youtube_error = reponse
    erreur = maison.liste()["error"]
    assert mot in erreur
    assert "/youtube/enroll" not in erreur


def test_google_injoignable_la_reponse_dit_de_reessayer_sans_adresse(maison):
    maison.accorder()
    maison.google.outage = (-1e12, 1e12)
    erreur = maison.liste()["error"]
    assert "réessayer" in erreur
    assert "/youtube/enroll" not in erreur


@pytest.mark.parametrize("contenu", [None, "pas du json", '{"web": {}}'])
def test_sans_fichier_client_non_provisionne_et_le_reste_du_hub_marche(maison, contenu):
    maison.accorder()
    fichier = maison.dossier / "google" / "client_secret.json"
    fichier.unlink()
    if contenu is not None:
        fichier.write_text(contenu)
    erreur = maison.liste()["error"]
    assert "non provisionné" in erreur
    assert "/youtube/enroll" not in erreur
    sante = maison.client.get("/health").json()
    assert sante["addons"]["youtube"] == {"state": "ok"}
    assert sante["addons"]["maps"]["state"] in ("ok", "degraded")
    depart = maison.navigateur("/youtube/enroll", "camille")
    assert (depart.status_code, "Configuration absente" in depart.text) == (500, True)


# ---------- le retour : l'accord précédent reste intact ----------

def _retour(maison, cas: str, monkeypatch):
    """Un retour qui ne doit rien changer : (réponse, statut attendu, texte attendu)."""
    google = maison.google
    if cas == "refus":
        google.consent = "declined"
        return maison.accorder(), 400, "Accord non donné"
    if cas == "case-non-cochee":
        google.consent = "without_box"
        return maison.accorder(), 400, "Accord non donné"
    if cas == "sans-jeton-durable":
        google.no_refresh_token = True
        return maison.accorder(), 502, "sans_jeton"
    if cas == "erreur-navigateur":
        return maison.navigateur("/google/callback", "camille", state=maison.ticket(), error="server_error"), 502, "server_error"
    if cas == "erreur-illisible":
        page = maison.navigateur("/google/callback", "camille", state=maison.ticket(), error="<script>x</script>")
        assert "<script>" not in page.text
        return page, 502, "inconnu"
    if cas == "erreur-de-41-caracteres":
        return maison.navigateur("/google/callback", "camille", state=maison.ticket(), error="a" * 41), 502, "inconnu"
    if cas == "ni-code-ni-erreur":
        return maison.navigateur("/google/callback", "camille", state=maison.ticket()), 502, "inconnu"
    if cas == "echange-refuse":
        google.token_error = (400, {"error": "invalid_client"})
        return maison.accorder(), 502, "invalid_client"
    if cas == "echange-503":
        google.token_error = (503, {})
        return maison.accorder(), 502, "HTTP 503"
    if cas == "echange-injoignable":
        retour = google.authorize(maison.depart(), "camille")
        google.outage = (-1e12, 1e12)
        return maison.navigateur("/google/callback", "camille", **retour), 502, "injoignable"
    if cas == "sans-ticket":
        return maison.navigateur("/google/callback", "camille", code="x"), 400, "Flux invalide ou expiré"
    if cas == "ticket-altere":
        return maison.navigateur("/google/callback", "camille", code="x", state=maison.ticket()[:-4] + "AAAA"), 400, "Lien expiré"
    if cas in ("ticket-autre-moitie", "ticket-sans-moitie"):
        half = "history" if cas == "ticket-autre-moitie" else None
        sign = _common.state_codec(lambda: str(maison.dossier), half)[0]
        return maison.navigateur("/google/callback", "camille", code="x", state="youtube-playlists." + sign("camille")), 400, "Lien expiré"
    if cas == "ticket-de-plus-de-dix-minutes":
        now = time.time
        with monkeypatch.context() as m:
            m.setattr(time, "time", lambda: now() - 602)
            retour = google.authorize(maison.depart(), "camille")
        return maison.navigateur("/google/callback", "camille", **retour), 400, "Lien expiré"
    if cas == "autre-personne":
        retour = google.authorize(maison.depart(), "camille")
        return (maison.navigateur("/google/callback", "dominique", **retour), 403,
                "Ce retour n'appartient pas à la personne connectée.")
    if cas == "personne-connectee-absente":
        retour = google.authorize(maison.depart(), "camille")
        return maison.navigateur("/google/callback", None, **retour), 403, "Cette page passe par le SSO"
    raise AssertionError(cas)


@pytest.mark.parametrize("cas", [
    "refus", "case-non-cochee", "sans-jeton-durable", "erreur-navigateur", "erreur-illisible",
    "erreur-de-41-caracteres", "ni-code-ni-erreur", "echange-refuse", "echange-503", "echange-injoignable",
    "sans-ticket", "ticket-altere", "ticket-autre-moitie", "ticket-sans-moitie",
    "ticket-de-plus-de-dix-minutes", "autre-personne", "personne-connectee-absente",
])
def test_un_retour_qui_echoue_laisse_l_accord_precedent_intact(maison, monkeypatch, cas):
    maison.accorder()
    avant = maison.fiche().read_bytes()
    page, statut, texte = _retour(maison, cas, monkeypatch)
    assert page.status_code == statut
    assert texte in page.text
    assert maison.fiche().read_bytes() == avant
    assert sorted(p.name for p in (maison.dossier / "users").iterdir()) == [maison.fiche().name]


def test_un_ticket_deja_servi_est_refuse_et_n_ecrit_rien(maison):
    retour = maison.google.authorize(maison.depart(), "camille")
    assert maison.navigateur("/google/callback", "camille", **retour).status_code == 200
    avant = maison.fiche().read_bytes()
    rejeu = maison.google.authorize(f"{HOTE}/x?state={retour['state']}&scope={PORTEE}", "camille")
    page = maison.navigateur("/google/callback", "camille", **rejeu)
    assert (page.status_code, "Lien expiré" in page.text) == (400, True)
    assert f'href="{ADRESSE}"' in page.text
    assert maison.fiche().read_bytes() == avant


def test_un_retour_d_un_autre_ne_brule_pas_le_ticket(maison):
    retour = maison.google.authorize(maison.depart(), "camille")
    assert maison.navigateur("/google/callback", "dominique", **retour).status_code == 403
    assert maison.navigateur("/google/callback", "camille", **retour).status_code == 200


def test_sans_personne_connectee_le_depart_est_refuse(maison):
    page = maison.navigateur("/youtube/enroll", None)
    assert page.status_code == 403
    assert "Cette page passe par le SSO de la maison — pas par la porte de service." in page.text


@pytest.mark.parametrize("pendant_l_echange", [False, True])
def test_l_accord_d_historique_deja_au_fichier_est_garde(maison, monkeypatch, pendant_l_echange):
    """Déjà là au départ, ou écrit par l'autre moitié pendant que Google répond (AD-playlists-1)."""
    histoire = {"refresh_token": "rafraichissement-histoire", "scopes": ["x"], "enrolled_at": 1, "expires_at": 2}

    def poser():
        maison.fiche().parent.mkdir(exist_ok=True)
        maison.fiche().write_text(json.dumps({"sub": "camille", "grants": {"history": histoire}}))

    if pendant_l_echange:
        normal = maison.google._token

        def token(request):
            poser()
            return normal(request)

        monkeypatch.setattr(maison.google, "_token", token)
    else:
        poser()
    assert maison.accorder().status_code == 200
    grants = json.loads(maison.fiche().read_text())["grants"]
    assert grants["history"] == histoire
    assert grants["playlists"]["refresh_token"] == "rafraichissement-youtube-1"
    assert grants["playlists"]["scopes"] == [PORTEE]
    assert isinstance(grants["playlists"]["enrolled_at"], int)
    assert maison.fiche().stat().st_mode & 0o777 == 0o600


# ---------- journaux et santé ----------

def test_ni_jeton_ni_titre_dans_les_journaux_ni_dans_health(maison, caplog):
    caplog.set_level(logging.INFO)
    maison.accorder()
    maison.liste()
    maison.google.youtube_error = youtube_error(403, "forbidden", "Voile inventée jeton-invente-1")
    maison.liste()
    maison.google.youtube_error = None
    maison.google.withdraw("camille")
    maison.liste()
    maison.google.token_error = (400, {"error": "invalid_grant", "error_description": "code-youtube-2"})
    maison.accorder()
    # Les lignes de l'addon et de ses appels sortants (le client de test journalise ses propres adresses).
    journal = "\n".join(r.getMessage() for r in caplog.records
                        if not (r.name.startswith("httpx") and "testserver" in r.getMessage()))
    sante = maison.client.get("/health").text
    assert "forbidden" in journal  # l'outil, le statut et la raison y sont bien
    for interdit in ["Voile", "Pain au levain", "Jardin", "jeton-invente", "rafraichissement", "code-youtube",
                     "secret-invente", "camille"]:
        assert interdit not in journal, interdit
        assert interdit not in sante, interdit


# ---------- E-1 : chaque état à son adresse du hub simulé ----------

_FIN = " Cette page peut être fermée."
ETATS = [
    ("playlists", 200, "Playlists ouvertes",
     "Vos playlists YouTube sont désormais accessibles à vos agents." + _FIN, None),
    ("historique", 200, "Historique ouvert",
     "Rosetta demandera votre historique chaque jour, jusqu'au 24 juin 2027. "
     "Le premier relevé peut prendre plusieurs heures." + _FIN, None),
    ("duree", 400, "Durée à revoir",
     "Google n'a ouvert l'accès que pour une fois. Choisir « 180 jours » la prochaine fois.", "/youtube/history/enroll"),
    ("refus", 400, "Accord non donné",
     "Rien n'a été changé. Pour ouvrir l'accès, accepter sur la page de Google, en cochant la case si elle s'affiche.",
     "/youtube/enroll"),
    ("expire", 400, "Lien expiré", "Ce lien n'est valable que dix minutes et une seule fois.", "/youtube/enroll"),
    ("erreur", 502, "Google n'a pas répondu comme prévu",
     "Rien n'a été changé. Réessayer plus tard. Code : server_error.", None),
    ("erreur-longue", 502, "Google n'a pas répondu comme prévu",
     "Rien n'a été changé. Réessayer plus tard. Code : code_invente_de_quarante_caracteres_1234.", None),
    ("autre", 403, "Accès refusé", "Ce retour n'appartient pas à la personne connectée.", None),
    ("absente", 500, "Configuration absente",
     "Le client Google de cet addon n'est pas installé : c'est à l'administrateur de le faire.", None),
    ("sans-sso", 403, "Accès refusé", "Cette page passe par le SSO de la maison — pas par la porte de service.", None),
]


@pytest.fixture(scope="module")
def hub_simule(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "ROSETTA_YOUTUBE_DATA": str(tmp_path_factory.mktemp("bouchon")), "TZ": "Europe/Paris"}
    processus = subprocess.Popen([sys.executable, str(Path(__file__).parent / "hub_youtube_bouchon.py"), str(port)], env=env)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(200):
            try:
                httpx.get(f"{base}/health", timeout=1)
                break
            except httpx.TransportError:
                assert processus.poll() is None, "le hub simulé s'est arrêté"
                time.sleep(0.1)
        yield base
    finally:
        processus.terminate()
        processus.wait(timeout=10)


@pytest.mark.parametrize("nom,statut,titre,texte,recommencer", ETATS, ids=[e[0] for e in ETATS])
def test_e1_chaque_etat_a_son_adresse(hub_simule, nom, statut, titre, texte, recommencer):
    page = httpx.get(f"{hub_simule}/bouchon/etats/{nom}")
    assert page.status_code == statut
    assert "<title>rosetta — YouTube</title>" in page.text
    assert "<h1>Rosetta · YouTube</h1>" in page.text
    assert f"<h2>{titre}</h2>" in page.text
    corps = re.search(r"<p>(.*?)</p>", page.text, re.S).group(1)
    liens = re.findall(r'<a href="([^"]*)"[^>]*>([^<]*)</a>', corps)
    lisible = re.sub(r"<[^>]+>", "", re.sub(r"<a .*?</a>", "", corps)).replace("&#x27;", "'").strip()
    assert lisible == texte
    assert liens == ([] if recommencer is None else [(f"{hub_simule}{recommencer}", "Recommencer")])
    assert "<script" not in page.text


def test_hub_simule_accord_retrait_et_fichier_client(hub_simule):
    """Le parcours par le hub simulé en HTTP réel, interrupteurs compris."""
    with httpx.Client(base_url=hub_simule) as navigateur:
        jetons = navigateur.get("/bouchon/jetons").json()

        def liste(jeton):
            reponse = httpx.post(f"{hub_simule}/youtube/", headers={**MCP, "Authorization": f"Bearer {jeton}"}, json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "playlist_list", "arguments": {}}})
            texte = reponse.text
            if texte.startswith(("event:", "data:")):
                texte = next(line[5:] for line in texte.splitlines() if line.startswith("data:"))
            return json.loads(json.loads(texte)["result"]["content"][0]["text"])

        assert "/youtube/enroll" in liste(jetons["camille"]["complet"])["error"]
        navigateur.get("/bouchon/qui/camille")
        consentement = navigateur.get(navigateur.get("/youtube/enroll").headers["location"]).text
        accepter = re.search(r'<a href="([^"]*)">Accepter</a>', consentement).group(1).replace("&amp;", "&")
        assert "Playlists ouvertes" in navigateur.get(accepter).text
        assert liste(jetons["camille"]["complet"])["total"] == 53
        assert liste(jetons["camille"]["sujet_seul"])["total"] == 53
        navigateur.get("/bouchon/retirer/camille")
        assert "/youtube/enroll" in liste(jetons["camille"]["complet"])["error"]
        navigateur.get("/bouchon/fichier-client/absent")
        assert "non provisionné" in liste(jetons["camille"]["complet"])["error"]
        navigateur.get("/bouchon/fichier-client/present")
