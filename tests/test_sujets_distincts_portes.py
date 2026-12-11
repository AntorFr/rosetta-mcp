"""Revue de sécurité, tâche rouverte « sujets distincts », vue de la porte d'enrôlement.

Besoin (plan de la feature, critère de la tâche) : « Sébastien » et « Sàbastien » n'ont
pas le même fichier d'identifiants ; un fichier déjà enrôlé sous l'ancien nom (replié :
`S_bastien.json`) reste lu pour le sujet qui l'a enrôlé, et pour lui seul. Joué par la
route réelle `/github/callback` (create_app, base de fichiers réelle) ; seul le réseau
sortant est remplacé.
"""
import json
import os
import time

import httpx
import jwt  # noqa: F401  (même environnement que les tests de portes)
import pytest
from starlette.testclient import TestClient

from rosetta import auth as auth_module  # noqa: F401
from rosetta.addons import github
from rosetta.main import create_app


@pytest.fixture
def donnees(tmp_path, monkeypatch):
    monkeypatch.setenv("ROSETTA_GITHUB_DATA", str(tmp_path / "github"))
    monkeypatch.setenv("GITHUB_CLIENT_ID", "cid")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "csec")
    monkeypatch.setenv("ROSETTA_AUTH", "none")
    monkeypatch.setenv("ROSETTA_ADDONS", "github")
    users = tmp_path / "github" / "users"
    users.mkdir(parents=True)
    return users


def _enroler(sub: str, refresh: str):
    """Le retour OAuth de `sub`, connecté sous son propre nom (en-tête en latin-1, comme l'ingress)."""
    state = github._sign_state(sub)
    app = create_app()
    github._transport = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"access_token": "at", "refresh_token": refresh}))
    try:
        with TestClient(app) as c:
            return c.get(f"/github/callback?state={state}&code=c",
                         headers={"Remote-User": sub.encode("latin-1")})
    finally:
        github._transport = None


def _ancien(users):
    f = users / "S_bastien.json"
    f.write_text(json.dumps({"sub": "Sébastien", "refresh_token": "rt-ancien",
                             "enrolled_at": int(time.time())}))
    return f


def test_homonyme_replie_n_ecrase_pas_le_fichier_du_premier(donnees):
    # Panne visée : le fichier replié servi à n'importe quel nom qui se replie pareil.
    ancien = _ancien(donnees)
    r = _enroler("Sàbastien", "rt-autre")
    assert r.status_code == 200
    assert json.loads(ancien.read_text())["refresh_token"] == "rt-ancien"
    assert json.loads(ancien.read_text())["sub"] == "Sébastien"
    nouveaux = [p for p in donnees.iterdir() if p.name != "S_bastien.json"]
    assert len(nouveaux) == 1
    rec = json.loads(nouveaux[0].read_text())
    assert rec["sub"] == "Sàbastien" and rec["refresh_token"] == "rt-autre"
    assert nouveaux[0].name.startswith("S_bastien-") and nouveaux[0].name.endswith(".json")


def test_le_sujet_d_origine_se_reenrole_dans_son_ancien_fichier(donnees):
    # Panne visée : un compte déjà enrôlé perdu (nouveau fichier créé à côté de l'ancien).
    ancien = _ancien(donnees)
    r = _enroler("Sébastien", "rt-neuf")
    assert r.status_code == 200
    assert json.loads(ancien.read_text())["refresh_token"] == "rt-neuf"
    assert [p.name for p in donnees.iterdir()] == ["S_bastien.json"]
    assert oct(os.stat(ancien).st_mode & 0o777) == "0o600"


def test_les_deux_homonymes_coexistent_apres_deux_enrolements(donnees):
    _ancien(donnees)
    assert _enroler("Sàbastien", "rt-a").status_code == 200
    assert _enroler("Sébastien", "rt-b").status_code == 200
    recs = {json.loads(p.read_text())["sub"]: json.loads(p.read_text())["refresh_token"]
            for p in donnees.iterdir()}
    assert recs == {"Sébastien": "rt-b", "Sàbastien": "rt-a"}
