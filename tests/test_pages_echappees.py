"""Pages d'enrôlement : le nom d'utilisateur et le détail d'erreur d'un fournisseur
sont échappés avant d'être insérés (google, github, withings, quotas) ; une page sans
caractère spécial reste identique octet pour octet. Tout passe par la route."""

import json

import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from rosetta.addons import github, google, quotas, withings
from rosetta.addons._common import enrol_page

HOSTILE = "<script>alert(1)</script>"
ESCAPED = "&lt;script&gt;alert(1)&lt;/script&gt;"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    for var in ("GOOGLE", "GITHUB", "WITHINGS", "QUOTAS"):
        monkeypatch.setenv(f"ROSETTA_{var}_DATA", str(tmp_path / var))
    for svc in ("GOOGLE", "GITHUB", "WITHINGS"):
        monkeypatch.setenv(f"{svc}_CLIENT_ID", "cid")
        monkeypatch.setenv(f"{svc}_CLIENT_SECRET", "csec")
    (tmp_path / "GOOGLE").mkdir()
    (tmp_path / "GOOGLE" / "client_secret.json").write_text(
        json.dumps({"web": {"client_id": "cid", "client_secret": "csec"}}))
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", "https://rosetta.example.com")
    quotas._token_cache.clear()
    quotas._usage_cache.clear()
    quotas._locks.clear()
    yield
    for m in (google, github, withings, quotas):
        m._transport = None


def _client(path, handler, methods=("GET",)):
    return TestClient(Starlette(routes=[Route(path, handler, methods=list(methods))]))


def _callback(mod, name, reply):
    mod._transport = httpx.MockTransport(lambda request: reply)
    return mod, _client(f"/{name}/callback", mod.callback)


OK_TOKEN = {
    "google": httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "scope": ""}),
    "github": httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 60}),
    "withings": httpx.Response(200, json={"status": 0, "body": {
        "access_token": "a", "refresh_token": "r", "userid": 1, "expires_in": 60, "scope": ""}}),
}
MODS = {"google": google, "github": github, "withings": withings}


@pytest.mark.parametrize("name", ["google", "github", "withings"])
def test_nom_du_state_echappe_sur_la_page_enrolee(name):
    mod, c = _callback(MODS[name], name, OK_TOKEN[name])
    r = c.get(f"/{name}/callback", params={"code": "x", "state": mod._sign_state(HOSTILE)})
    assert r.status_code == 200
    assert "<script>" not in r.text and ESCAPED in r.text


@pytest.mark.parametrize("name", ["google", "github", "withings"])
def test_page_sans_caractere_special_inchangee_octet_pour_octet(name):
    mod, c = _callback(MODS[name], name, OK_TOKEN[name])
    r = c.get(f"/{name}/callback", params={"code": "x", "state": mod._sign_state("sebastien")})
    label = {"google": "Google", "github": "GitHub", "withings": "Withings"}[name]
    glyph = "⚖️" if name == "withings" else "🔏"
    attendu = enrol_page(label, glyph, "Compte enrôlé",
                         f"Le compte {label} de <b>sebastien</b> est désormais au service de la maison. "
                         "Cette page peut être fermée.")
    assert r.content == attendu.body


ERREURS = {
    "google": httpx.Response(400, json={"error": HOSTILE}),
    "github": httpx.Response(200, headers={"content-type": "application/json"},
                             json={"error_description": HOSTILE}),
    "withings": httpx.Response(200, json={"status": 503, "error": HOSTILE}),
}


@pytest.mark.parametrize("name", ["google", "github", "withings"])
def test_detail_d_erreur_du_fournisseur_echappe(name):
    mod, c = _callback(MODS[name], name, ERREURS[name])
    r = c.get(f"/{name}/callback", params={"code": "x", "state": mod._sign_state("sebastien")})
    assert r.status_code == 502
    assert "<script>" not in r.text and ESCAPED in r.text


@pytest.mark.parametrize("name", ["google", "github", "withings"])
def test_detail_d_erreur_sans_caractere_special_inchange(name):
    reponses = {
        "google": httpx.Response(400, json={"error": "invalid_grant"}),
        "github": httpx.Response(200, headers={"content-type": "application/json"},
                                 json={"error": "bad_verification_code"}),
        "withings": httpx.Response(200, json={"status": 503, "error": "invalid_grant"}),
    }
    detail = {"google": "invalid_grant", "github": "bad_verification_code",
              "withings": "invalid_grant"}[name]
    label = {"google": "Google", "github": "GitHub", "withings": "Withings"}[name]
    mod, c = _callback(MODS[name], name, reponses[name])
    r = c.get(f"/{name}/callback", params={"code": "x", "state": mod._sign_state("sebastien")})
    attendu = enrol_page(label, "🛑", f"Échange refusé par {label}",
                         f"Détail : {detail}. Reprendre depuis /{name}/enroll.", 502)
    assert r.content == attendu.body


def test_quotas_formulaire_echappe_le_nom():
    c = _client("/quotas/enroll", quotas.enroll, ("GET", "POST"))
    r = c.get("/quotas/enroll", headers={"Remote-User": HOSTILE})
    assert r.status_code == 200
    assert "<script>" not in r.text and ESCAPED in r.text
    assert "<form" in r.text  # le balisage de l'addon (extra) reste brut


def test_quotas_formulaire_nom_ordinaire_inchange():
    c = _client("/quotas/enroll", quotas.enroll, ("GET", "POST"))
    r = c.get("/quotas/enroll", headers={"Remote-User": "sebastien"})
    attendu = enrol_page("quotas", "📊", "Enrôler un abonnement pour « sebastien »",
                         "Collez le jeton de renouvellement d'un login Claude. Il reste sur le "
                         "serveur : les agents ne le voient jamais.", extra=quotas.FORM)
    assert r.content == attendu.body


def test_quotas_erreur_de_sonde_echappe_le_nom():
    """La sonde cite le nom (jeton révoqué) : il doit sortir échappé."""
    quotas._transport = httpx.MockTransport(
        lambda request: httpx.Response(400, json={"error": "invalid_grant"}))
    c = _client("/quotas/enroll", quotas.enroll, ("GET", "POST"))
    r = c.post("/quotas/enroll", headers={"Remote-User": HOSTILE}, data={"refresh_token": "rt"})
    assert r.status_code == 400
    assert "<script>" not in r.text and ESCAPED in r.text
    assert "<form" in r.text
