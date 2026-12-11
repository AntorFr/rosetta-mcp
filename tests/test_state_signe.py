"""`state` OAuth signé (famille « state ») : google et withings, une seule implémentation (AD-nettoyage-2)."""
import base64
import hashlib
import hmac
import os
import re
import stat
import time
from pathlib import Path

import pytest

from rosetta.addons import _common, github, google, withings


def _ancien_sign(sub, key, now=None):
    """Le ticket d'avant (expiry.sub.sig), recopié : le nouveau code ne le lit plus."""
    payload = f"{int(now or time.time()) + 600}.{sub}"
    sig = hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}.{sig}".encode()).decode()


def _nouveau(expiry, nonce, sub, key, sig=None):
    """Un ticket du nouveau format, construit à la main : expiry.nonce.b64(sub).sig, base64 externe."""
    sub64 = base64.urlsafe_b64encode(sub.encode()).decode()
    payload = f"{expiry}.{nonce}.{sub64}"
    sig = sig or hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}.{sig}".encode()).decode()


KEY = b"k" * 32
SUBS = ["alice", "é-ü", "", "x" * 300, "jean.dupont", "a.b.c", ".", "..x.."]


@pytest.mark.parametrize("sub", SUBS)
def test_identifiant_rendu_a_l_identique(sub):
    assert _common.verify_state(_common.sign_state(sub, KEY), KEY) == sub


def test_ticket_construit_a_la_main_accepte():
    assert _common.verify_state(_nouveau(int(time.time()) + 300, "ab12", "jean.dupont", KEY), KEY) == "jean.dupont"


@pytest.mark.parametrize("sub", ["alice", "jean.dupont"])
def test_ancien_format_refuse(sub):
    assert _common.verify_state(_ancien_sign(sub, KEY), KEY) is None


def test_deux_tickets_du_meme_sujet_different_par_le_nonce():
    assert _common.sign_state("alice", KEY) != _common.sign_state("alice", KEY)


def test_expire_refuse():
    assert _common.verify_state(_nouveau(int(time.time()) - 1, "n", "alice", KEY), KEY) is None
    assert _common.verify_state(_nouveau(int(time.time()) + 590, "n", "alice", KEY), KEY) == "alice"


def test_altere_ou_autre_cle_refuse():
    s = _common.sign_state("alice", KEY)
    raw = base64.urlsafe_b64decode(s).decode()
    exp, nonce, sub64, sig = raw.split(".")
    bob64 = base64.urlsafe_b64encode(b"bob").decode()
    for champ in (f"{exp}.{nonce}.{bob64}.{sig}",
                  f"{exp}.{'0' * len(nonce)}.{sub64}.{sig}",
                  f"{int(exp) + 9999}.{nonce}.{sub64}.{sig}"):
        forged = base64.urlsafe_b64encode(champ.encode()).decode()
        assert _common.verify_state(forged, KEY) is None
    assert _common.verify_state(s, b"z" * 32) is None
    assert _common.verify_state(s[:-4], KEY) is None
    for junk in ["", "!!!", "bm9wZQ==", base64.urlsafe_b64encode(b"1.2").decode()]:
        assert _common.verify_state(junk, KEY) is None


def test_expiry_non_numerique_signe_refuse():
    assert _common.verify_state(_nouveau("abc", "n", "alice", KEY), KEY) is None


def test_verify_state_ne_consomme_rien(tmp_path):
    s = _common.sign_state("alice", KEY)
    assert _common.verify_state(s, KEY) == "alice"
    assert _common.verify_state(s, KEY) == "alice"
    assert not (tmp_path / "state_nonces.json").exists()


def test_state_key_cree_0600_et_stable(tmp_path):
    d = tmp_path / "neuf" / "sous"
    k = _common.state_key(str(d))
    p = d / "state.key"
    assert len(k) == 32 and p.read_bytes() == k
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert _common.state_key(str(d)) == k


def test_state_key_existante_lue_telle_quelle(tmp_path):
    (tmp_path / "state.key").write_bytes(b"ancienne-cle")
    assert _common.state_key(str(tmp_path)) == b"ancienne-cle"


ENV = {google: "ROSETTA_GOOGLE_DATA", withings: "ROSETTA_WITHINGS_DATA"}


@pytest.mark.parametrize("mod", [google, withings])
def test_addon_utilise_le_repertoire_courant_et_la_meme_cle(mod, tmp_path, monkeypatch):
    monkeypatch.setenv(ENV[mod], str(tmp_path / "a"))
    s = mod._sign_state("alice")
    key = (tmp_path / "a" / "state.key").read_bytes()
    assert _common.verify_state(s, key) == "alice"
    assert mod._verify_state(_common.sign_state("bob", key)) == "bob"
    assert mod._verify_state(s + "x") is None
    # le répertoire est relu à chaque usage (variable changée après import)
    monkeypatch.setenv(ENV[mod], str(tmp_path / "b"))
    assert mod._verify_state(s) is None


def test_google_et_withings_partagent_la_cle_sous_le_meme_repertoire(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV[google], str(tmp_path))
    monkeypatch.setenv(ENV[withings], str(tmp_path))
    assert withings._verify_state(google._sign_state("alice")) == "alice"


def test_plus_de_def_state_hors_github():
    src = Path(_common.__file__).parent
    trouves = {p.name for p in src.glob("*.py") if re.search(r"def _(sign|verify)_state", p.read_text())}
    assert trouves == {"github.py"}


def test_github_garde_son_state(monkeypatch):
    monkeypatch.setattr(github, "_oauth_client", lambda: None)
    s = github._sign_state("alice")
    assert "|" in base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode()
    assert github._verify_state(s) == "alice"
