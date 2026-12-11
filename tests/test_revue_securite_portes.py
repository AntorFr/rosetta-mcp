"""Revue de sécurité de Rosetta : les portes, vues du dehors.

Besoin (fiche rosetta-revue-securite, « Livre » et critère de sortie, point 2) : chaque
faille d'une classe nommée par Monsieur est fermée — porte d'identité (JWT, classes
d'identité), étanchéité entre personnes, flux OAuth liés à la personne, pages qui
recopient une entrée, secrets hors des réponses publiques, requêtes sortantes
construites depuis une entrée. Les attendus sont écrits en dur depuis ce besoin, et
joués sur l'application réelle (create_app, addons réels, base de fichiers réelle) ;
seuls le JWKS et le réseau sortant sont remplacés.
"""

import asyncio
import base64
import json
import os
import sys
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from rosetta import auth as auth_module
from rosetta.addons import _common, git, github, verbatim
from rosetta.auth import current_claims
from rosetta.main import create_app

ISSUER = "https://issuer.test"
AUDIENCE = "https://rosetta.test"
XSS = "<script>alert(1)</script>"


@pytest.fixture(scope="module")
def cle():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def donnees(tmp_path, monkeypatch):
    for nom in ("GITHUB", "GOOGLE", "WITHINGS", "QUOTAS"):
        monkeypatch.setenv(f"ROSETTA_{nom}_DATA", str(tmp_path / nom.lower()))
    monkeypatch.setenv("GITHUB_CLIENT_ID", "cid")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "csec")
    return tmp_path


@pytest.fixture
def app(monkeypatch, cle, donnees):
    monkeypatch.setenv("ROSETTA_AUTH", "oidc")
    monkeypatch.setenv("ROSETTA_ISSUER", ISSUER)
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", AUDIENCE)
    monkeypatch.delenv("ROSETTA_AUDIENCE", raising=False)
    monkeypatch.delenv("ROSETTA_TRUSTED_ISSUERS", raising=False)
    monkeypatch.setenv("ROSETTA_ADDONS", "github,meteo,quotas")
    monkeypatch.setattr(auth_module.BearerJWTMiddleware, "_signing_key",
                        lambda self, token: cle.public_key())
    return create_app()


def jeton(cle, alg="RS256", **sur):
    claims = {"iss": ISSUER, "aud": AUDIENCE, "iat": int(time.time()),
              "exp": int(time.time()) + 300, "sub": "Léa"}
    claims.update(sur)
    return jwt.encode(claims, cle if alg != "none" else None, algorithm=alg)


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


# ---- porte d'identité -------------------------------------------------------

def test_jeton_valide_passe_la_porte(app, cle):
    with TestClient(app) as c:
        r = c.post("/meteo/", headers=bearer(jeton(cle)), json={})
    assert r.status_code not in (401, 403)


@pytest.mark.parametrize("nom,sur", [
    ("audience_etrangere", {"aud": "https://autre.test"}),
    ("emetteur_inconnu", {"iss": "https://pirate.test"}),
    ("expire", {"exp": int(time.time()) - 60}),
    ("audience_d_un_autre_addon", {"aud": f"{AUDIENCE}/github"}),
])
def test_jeton_invalide_est_401(app, cle, nom, sur):
    with TestClient(app) as c:
        r = c.post("/meteo/", headers=bearer(jeton(cle, **sur)), json={})
    assert r.status_code == 401


def test_jeton_sans_signature_est_401(app, cle):
    with TestClient(app) as c:
        r = c.post("/meteo/", headers=bearer(jeton(cle, alg="none")), json={})
    assert r.status_code == 401


def test_jeton_sans_expiration_est_401(app, cle):
    claims = {"iss": ISSUER, "aud": AUDIENCE, "iat": int(time.time()), "sub": "Léa"}
    t = jwt.encode(claims, cle, algorithm="RS256")
    with TestClient(app) as c:
        assert c.post("/meteo/", headers=bearer(t), json={}).status_code == 401


def test_audience_de_l_addon_ne_vaut_que_sur_son_montage(app, cle):
    t = jeton(cle, aud=f"{AUDIENCE}/meteo")
    with TestClient(app) as c:
        assert c.post("/meteo/", headers=bearer(t), json={}).status_code not in (401, 403)
        assert c.post("/quotas/", headers=bearer(t), json={}).status_code == 401


def test_machine_refusee_par_un_addon_utilisateur_et_admise_ailleurs(app, cle):
    machine = jeton(cle, sub="oauth2:client:abc")
    with TestClient(app) as c:
        assert c.post("/github/", headers=bearer(machine), json={}).status_code == 403
        assert c.post("/meteo/", headers=bearer(machine), json={}).status_code not in (401, 403)


def test_personne_admise_par_un_addon_utilisateur(app, cle):
    with TestClient(app) as c:
        r = c.post("/github/", headers=bearer(jeton(cle)), json={})
    assert r.status_code not in (401, 403)


def test_sans_jeton_tout_est_ferme_sauf_health_et_wellknown(app):
    with TestClient(app) as c:
        assert c.post("/meteo/").status_code == 401
        assert c.get("/github/").status_code == 401
        assert c.get("/health").status_code == 200
        assert c.get("/.well-known/oauth-protected-resource").status_code == 200


def test_jeton_a_cle_inconnue_ne_refait_pas_une_recherche_de_cle_a_chaque_requete(monkeypatch, donnees):
    """Un kid inconnu ne doit pas amplifier le trafic vers l'IdP : au plus un
    rafraîchissement du JWKS par fenêtre, pour dix requêtes anonymes."""
    appels = []

    class Faux:
        def __init__(self, *a, **k):
            pass

        def get_signing_key_from_jwt(self, token):
            appels.append(1)
            raise jwt.PyJWKClientError("kid inconnu")

        def get_jwk_set(self, *a, **k):
            appels.append(1)
            return jwt.PyJWKSet([])

    monkeypatch.setattr(jwt, "PyJWKClient", Faux)
    monkeypatch.setattr(auth_module.jwt, "PyJWKClient", Faux, raising=False)
    monkeypatch.setenv("ROSETTA_AUTH", "oidc")
    monkeypatch.setenv("ROSETTA_ISSUER", ISSUER)
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", AUDIENCE)
    monkeypatch.setenv("ROSETTA_ADDONS", "meteo")
    app = create_app()
    t = jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "exp": int(time.time()) + 99, "sub": "x"},
                   "k" * 32, algorithm="HS256", headers={"kid": "inconnu"})
    with TestClient(app) as c:
        for _ in range(10):
            assert c.post("/meteo/", headers=bearer(t), json={}).status_code == 401
    assert len(appels) <= 2


# ---- secrets : ce qui sort sans identité -------------------------------------

def test_health_ne_cite_pas_le_message_d_une_exception_d_addon(monkeypatch, tmp_path):
    pkg = tmp_path / "paquet_pieges"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "casse.py").write_text("raise RuntimeError('SECRET /etc/interne 10.1.2.3')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    import paquet_pieges
    monkeypatch.setenv("ROSETTA_AUTH", "off")
    monkeypatch.delenv("ROSETTA_ADDONS", raising=False)
    app = create_app(addons_package=paquet_pieges)
    with TestClient(app) as c:
        corps = c.get("/health").text
    assert "casse" in corps
    assert "SECRET" not in corps and "10.1.2.3" not in corps and "/etc/interne" not in corps
    sys.modules.pop("paquet_pieges.casse", None)


def test_fichier_d_identifiants_nait_en_0600(donnees):
    chemin = str(donnees / "x" / "users" / "lea.json")
    _common.write_user(chemin, {"sub": "lea", "refresh_token": "rt"})
    assert oct(os.stat(chemin).st_mode & 0o777) == "0o600"


# ---- étanchéité entre personnes ---------------------------------------------

def test_deux_sujets_aux_noms_pliés_pareil_ont_deux_fichiers(donnees):
    a = github._user_file("Sébastien")
    b = github._user_file("Sàbastien")
    assert a != b
    assert github._user_file("sebastien") == str(donnees / "github" / "users" / "sebastien.json")


def test_sujet_hostile_reste_dans_le_dossier_des_utilisateurs(donnees):
    chemin = github._user_file("../../etc/passwd")
    assert os.path.dirname(chemin) == str(donnees / "github" / "users")


# ---- flux OAuth lié à la personne -------------------------------------------

def test_retour_oauth_d_une_autre_personne_est_refuse_et_n_ecrit_rien(app, donnees):
    state = github._sign_state("alice")
    with TestClient(app) as c:
        r = c.get(f"/github/callback?state={state}&code=c", headers={"Remote-User": "bob"})
    assert r.status_code == 403
    assert not (donnees / "github" / "users").exists() or not list((donnees / "github" / "users").iterdir())


def test_retour_oauth_au_state_falsifie_est_refuse(app, donnees):
    state = github._sign_state("alice")
    faux = base64.urlsafe_b64encode(base64.urlsafe_b64decode(state + "==").replace(b"alice", b"carol")).decode()
    with TestClient(app) as c:
        r = c.get(f"/github/callback?state={faux}&code=c", headers={"Remote-User": "carol"})
    assert r.status_code == 400
    assert not (donnees / "github" / "users").exists()


def test_retour_oauth_sans_state_est_refuse(app):
    with TestClient(app) as c:
        assert c.get("/github/callback?code=c").status_code == 400


def test_retour_oauth_de_la_meme_personne_enrole(app, donnees):
    state = github._sign_state("alice")

    def handler(request):
        return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt-9"})

    github._transport = httpx.MockTransport(handler)
    try:
        with TestClient(app) as c:
            r = c.get(f"/github/callback?state={state}&code=c", headers={"Remote-User": "alice"})
    finally:
        github._transport = None
    assert r.status_code == 200
    fichier = donnees / "github" / "users" / "alice.json"
    assert json.loads(fichier.read_text())["refresh_token"] == "rt-9"
    assert oct(fichier.stat().st_mode & 0o777) == "0o600"


def test_enrolement_quotas_depuis_un_autre_site_est_refuse(app, monkeypatch, donnees):
    with TestClient(app) as c:
        r = c.post("/quotas/enroll", data={"refresh_token": "rt"},
                   headers={"Remote-User": "alice", "Origin": "https://pirate.test"})
    assert r.status_code == 403
    assert not (donnees / "quotas").exists() or not list((donnees / "quotas").rglob("*.json"))


def test_enrolement_quotas_referer_etranger_est_refuse(app):
    with TestClient(app) as c:
        r = c.post("/quotas/enroll", data={"refresh_token": "rt"},
                   headers={"Remote-User": "alice", "Referer": "https://pirate.test/page"})
    assert r.status_code == 403


def test_enrolement_quotas_sans_identite_est_refuse(app):
    with TestClient(app) as c:
        assert c.get("/quotas/enroll").status_code == 403


# ---- pages qui recopient une entrée -----------------------------------------

def test_page_d_enrolement_n_execute_pas_le_nom_de_l_utilisateur(app):
    with TestClient(app) as c:
        r = c.get("/quotas/enroll", headers={"Remote-User": XSS})
    assert r.status_code == 200
    assert XSS not in r.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text


def test_page_de_retour_github_n_execute_pas_le_nom_de_l_utilisateur(app):
    state = github._sign_state(XSS)
    github._transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"access_token": "at", "refresh_token": "rt"}))
    try:
        with TestClient(app) as c:
            r = c.get(f"/github/callback?state={state}&code=c", headers={"Remote-User": XSS})
    finally:
        github._transport = None
    assert r.status_code == 200
    assert XSS not in r.text and "&lt;script&gt;" in r.text


def test_page_d_echec_github_n_execute_pas_le_detail_du_fournisseur(app):
    state = github._sign_state("alice")
    github._transport = httpx.MockTransport(
        lambda req: httpx.Response(400, json={"error_description": XSS}))
    try:
        with TestClient(app) as c:
            r = c.get(f"/github/callback?state={state}&code=c", headers={"Remote-User": "alice"})
    finally:
        github._transport = None
    assert XSS not in r.text and "&lt;script&gt;" in r.text


# ---- requêtes sortantes ------------------------------------------------------

@pytest.fixture
def espion_verbatim(monkeypatch):
    vus = {"extract": [], "http": []}
    monkeypatch.setattr(verbatim, "_extract", lambda url: vus["extract"].append(url) or
                        {"title": "t", "subtitles": {}, "automatic_captions": {}}, raising=False)
    monkeypatch.setattr(verbatim, "_transport", httpx.MockTransport(
        lambda r: vus["http"].append(str(r.url)) or httpx.Response(200, text="interne")), raising=False)
    verbatim._cache.clear()
    return vus


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8200/health",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.5/x",
    "http://[::1]/x",
    "file:///etc/passwd",
])
def test_verbatim_ne_requete_pas_le_reseau_interne(espion_verbatim, url):
    out = asyncio.run(verbatim.verbatim_fiche(url))
    assert "error" in out
    assert espion_verbatim == {"extract": [], "http": []}


@pytest.fixture
def api_github(donnees, monkeypatch):
    (donnees / "github" / "users").mkdir(parents=True)
    (donnees / "github" / "users" / "lea.json").write_text(json.dumps({"sub": "lea", "refresh_token": "r"}))
    monkeypatch.setenv("GITHUB_OWNER", "AntorFr")
    github._token_cache.clear()
    current_claims.set({"sub": "lea"})
    vus = []

    def handler(request):
        if request.url.host == "github.com":
            return httpx.Response(200, json={"access_token": "at", "expires_in": 3600})
        vus.append(request.url.raw_path.decode())
        return httpx.Response(200, json={"encoding": "base64", "content": "", "size": 0, "sha": "a"})

    github._transport = httpx.MockTransport(handler)
    yield vus
    github._transport = None


@pytest.mark.parametrize("repo,chemin,ref", [
    ("a/b/../../user", "README.md", ""),
    ("AntorFr/x?y=1", "README.md", ""),
    ("x", "../../../user/keys", ""),
    ("x", "a?b=1", "main#frag"),
    ("x", "README.md", "main?per_page=1"),
    ("x", "README.md", "../../x"),
])
def test_github_une_entree_ne_change_pas_la_route_de_l_api(api_github, repo, chemin, ref):
    try:
        out = asyncio.run(github.repo_file(repo, chemin, ref))
    except ValueError:
        out = {"error": "refusé"}
    for vu in api_github:
        chemin_vu = vu.split("?")[0]
        assert chemin_vu.startswith("/repos/AntorFr/")
        assert ".." not in chemin_vu
        assert vu.count("?") <= 1 and "#" not in vu
        assert "/user" not in chemin_vu.replace("/repos/AntorFr/", "")
    assert "error" in out or api_github


def test_github_usage_ordinaire_atteint_le_fichier_demande(api_github):
    asyncio.run(github.repo_file("AntorFr/rosetta-mcp", "docs/a b.md", "main"))
    assert api_github == ["/repos/AntorFr/rosetta-mcp/contents/docs/a%20b.md?ref=main"]
