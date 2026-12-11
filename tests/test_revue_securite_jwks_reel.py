"""Revue de sécurité de Rosetta : la porte d'identité avec un vrai JWKS servi en HTTP.

Besoin (fiche rosetta-revue-securite, « Livre », surface « la porte d'identité » : émetteurs
de confiance, algorithmes, dates). Les tests de portes existants remplacent la recherche de
clé ; ici elle est réelle : un serveur HTTP local sert le JWKS de l'émetteur de confiance,
et un second joue un émetteur inconnu qui ne doit jamais être interrogé. Les attendus sont
écrits en dur depuis le besoin : un jeton qui n'est pas signé par la clé de l'émetteur de
confiance, avec l'algorithme attendu, est refusé (401).
"""

import base64
import hashlib
import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from rosetta.main import create_app

AUDIENCE = "https://rosetta.test"


class _Serveur:
    def __init__(self, corps: bytes):
        self.vus: list[str] = []
        vus = self.vus

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                vus.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(corps)

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _jwk(cle, kid):
    d = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(cle.public_key()))
    d.update({"kid": kid, "use": "sig", "alg": "RS256"})
    return d


@pytest.fixture(scope="module")
def cle():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def monde(monkeypatch, tmp_path, cle):
    idp = _Serveur(json.dumps({"keys": [_jwk(cle, "k1")]}).encode())
    inconnu = _Serveur(json.dumps({"keys": [_jwk(cle, "k1")]}).encode())
    monkeypatch.setenv("ROSETTA_AUTH", "oidc")
    monkeypatch.setenv("ROSETTA_ISSUER", idp.url)
    monkeypatch.setenv("ROSETTA_JWKS_URI", idp.url + "/jwks.json")
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", AUDIENCE)
    monkeypatch.delenv("ROSETTA_AUDIENCE", raising=False)
    monkeypatch.delenv("ROSETTA_TRUSTED_ISSUERS", raising=False)
    monkeypatch.setenv("ROSETTA_ADDONS", "meteo")
    monkeypatch.setenv("ROSETTA_GITHUB_DATA", str(tmp_path))
    yield idp, inconnu, create_app()
    idp.close()
    inconnu.close()


def _claims(iss, **sur):
    c = {"iss": iss, "aud": AUDIENCE, "iat": int(time.time()),
         "exp": int(time.time()) + 300, "sub": "Léa"}
    c.update(sur)
    return c


def _appel(app, token):
    with TestClient(app) as c:
        return c.post("/meteo/", headers={"Authorization": f"Bearer {token}"}, json={})


def test_jeton_signe_par_la_cle_de_l_emetteur_passe(monde, cle):
    idp, _, app = monde
    t = jwt.encode(_claims(idp.url), cle, algorithm="RS256", headers={"kid": "k1"})
    assert _appel(app, t).status_code not in (401, 403)


def test_jeton_signe_par_une_autre_cle_sous_le_meme_kid_est_401(monde):
    idp, _, app = monde
    autre = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    t = jwt.encode(_claims(idp.url), autre, algorithm="RS256", headers={"kid": "k1"})
    assert _appel(app, t).status_code == 401


def _hs256(cle_hmac: bytes, claims: dict, kid="k1") -> str:
    def b64(b):
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    tete = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": kid}).encode())
    corps = b64(json.dumps(claims).encode())
    sig = hmac.new(cle_hmac, f"{tete}.{corps}".encode(), hashlib.sha256).digest()
    return f"{tete}.{corps}.{b64(sig)}"


def test_confusion_d_algorithme_hs256_signe_de_la_cle_publique_est_401(monde, cle):
    idp, _, app = monde
    pem = cle.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    assert _appel(app, _hs256(pem, _claims(idp.url))).status_code == 401


def test_hs256_signe_d_un_secret_quelconque_est_401(monde):
    idp, _, app = monde
    assert _appel(app, _hs256(b"x" * 32, _claims(idp.url))).status_code == 401


def test_emetteur_inconnu_n_est_jamais_interroge(monde, cle):
    idp, inconnu, app = monde
    t = jwt.encode(_claims(inconnu.url), cle, algorithm="RS256", headers={"kid": "k1"})
    assert _appel(app, t).status_code == 401
    assert inconnu.vus == []


def test_jeton_pas_encore_valide_nbf_est_401(monde, cle):
    idp, _, app = monde
    t = jwt.encode(_claims(idp.url, nbf=int(time.time()) + 3600), cle,
                   algorithm="RS256", headers={"kid": "k1"})
    assert _appel(app, t).status_code == 401
