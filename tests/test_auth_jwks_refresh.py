"""An unknown `kid` from an unauthenticated caller must not amplify to the IdP."""

import json
import time

import fake_addons
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from starlette.testclient import TestClient

from rosetta import auth as auth_module
from rosetta.main import create_app

ISSUER = "https://issuer.test"
AUDIENCE = "https://rosetta.test"


def _jwk(key, kid):
    d = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    d.update(kid=kid, alg="RS256", use="sig")
    return jwt.PyJWK.from_dict(d)


class FakeJWKSClient:
    """Counts network fetches, like PyJWKClient (refresh on unknown kid, unbounded)."""

    instances: list = []
    served: list = []

    def __init__(self, uri, **kw):
        self.keys = list(FakeJWKSClient.served)  # what the IdP serves
        self.cache = []  # what the client holds
        self.fetches = 0
        self.refreshes = 0
        self.fail = False
        FakeJWKSClient.instances.append(self)

    def get_signing_keys(self, refresh=False):
        if refresh or self.fetches == 0:
            self.fetches += 1
            if refresh:
                self.refreshes += 1
            if self.fail:
                raise jwt.PyJWKClientConnectionError("idp down")
            self.cache = list(self.keys)
        return self.cache

    def get_signing_key_from_jwt(self, tok):
        kid = jwt.get_unverified_header(tok).get("kid")
        keys = self.get_signing_keys()
        found = next((k for k in keys if k.key_id == kid), None)
        if found is None:
            found = next((k for k in self.get_signing_keys(refresh=True)
                          if k.key_id == kid), None)
        if found is None:
            raise jwt.PyJWKClientError("no matching kid")
        return found


@pytest.fixture
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    return now


@pytest.fixture
def hub(monkeypatch, rsa_key, clock):
    monkeypatch.setenv("ROSETTA_AUTH", "oidc")
    monkeypatch.setenv("ROSETTA_ISSUER", ISSUER)
    monkeypatch.setenv("ROSETTA_EXTERNAL_URL", AUDIENCE)
    monkeypatch.delenv("ROSETTA_AUDIENCE", raising=False)
    monkeypatch.delenv("ROSETTA_ADDONS", raising=False)
    FakeJWKSClient.instances = []
    FakeJWKSClient.served = []
    monkeypatch.setattr(auth_module.jwt, "PyJWKClient", FakeJWKSClient)
    return create_app(addons_package=fake_addons)


def token(key, kid):
    claims = {"iss": ISSUER, "aud": AUDIENCE, "iat": int(time.time()),
              "exp": int(time.time()) + 300, "sub": "agent"}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def post(client, tok):
    return client.post("/ok/", headers={"Authorization": f"Bearer {tok}"})


def test_unknown_kid_flood_refreshes_at_most_once(hub, rsa_key):
    with TestClient(hub) as c:
        post(c, token(rsa_key, "known"))  # first fetch, builds the client
        fake = FakeJWKSClient.instances[0]
        fake.keys = [_jwk(rsa_key, "known")]
        for i in range(30):
            assert post(c, token(rsa_key, f"evil-{i}")).status_code == 401
    assert fake.refreshes <= 1
    assert fake.fetches <= 2


def test_flood_with_idp_down_still_bounded(hub, rsa_key, clock):
    with TestClient(hub) as c:
        post(c, token(rsa_key, "x"))
        fake = FakeJWKSClient.instances[0]
        fake.fail = True
        for i in range(30):
            assert post(c, token(rsa_key, f"evil-{i}")).status_code == 401
    assert fake.refreshes <= 1


def test_valid_token_accepted_during_flood(hub, rsa_key):
    FakeJWKSClient.served = [_jwk(rsa_key, "known")]
    with TestClient(hub) as c:
        assert post(c, token(rsa_key, "known")).status_code != 401
        fake = FakeJWKSClient.instances[0]
        for i in range(10):
            post(c, token(rsa_key, f"evil-{i}"))
        before = fake.fetches
        r = post(c, token(rsa_key, "known"))
    assert r.status_code != 401, r.text
    assert fake.fetches == before  # known kid: cache, no network


def test_refresh_allowed_again_after_window_and_rotated_key_accepted(
        hub, rsa_key, clock):
    with TestClient(hub) as c:
        post(c, token(rsa_key, "old"))
        fake = FakeJWKSClient.instances[0]
        fake.keys = [_jwk(rsa_key, "old")]
        clock[0] += 61
        fake.keys = [_jwk(rsa_key, "old"), _jwk(rsa_key, "new")]  # IdP rotated
        r = post(c, token(rsa_key, "new"))
        assert r.status_code != 401, r.text
        assert fake.refreshes == 1
        clock[0] += 5
        assert post(c, token(rsa_key, "nope")).status_code == 401
        assert fake.refreshes == 1
        clock[0] += 61
        post(c, token(rsa_key, "nope"))
        assert fake.refreshes == 2
