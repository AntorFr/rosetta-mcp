"""Revérification de `rosetta-dependances` : ARCHITECTURE.md dit le ticket d'inscription tel que le code le signe.

Constat rouvert : « ARCHITECTURE.md:314 affirme le ticket expiry.sub.sig alors que le code est
expiry.nonce.sub64.sig ». Attendus en dur : la forme du ticket est `expiry.nonce.base64url(sub).sig`.
"""
import base64
import re
from pathlib import Path

from rosetta.addons import _common

ARCH = (Path(__file__).resolve().parent.parent / "ARCHITECTURE.md").read_text()


def _paragraphe_state():
    debut = ARCH.index("- **Signed OAuth `state`**")
    fin = ARCH.index("\n- **", debut + 5)
    return ARCH[debut:fin]


def test_architecture_nomme_le_ticket_expiry_nonce_sub64_sig():
    assert "`expiry.nonce.base64url(sub).sig`" in _paragraphe_state()


def test_architecture_ne_decrit_plus_le_ticket_expiry_sub_sig_comme_courant():
    assert "expiry.sub.sig" not in _paragraphe_state()


def test_le_code_signe_un_ticket_a_quatre_champs_dont_sub_encode():
    key = b"k" * 32
    ticket = _common.sign_state("jean.dupont", key)
    expiry, nonce, sub64, sig = base64.urlsafe_b64decode(ticket.encode()).decode().split(".")
    assert expiry.isdigit()
    assert re.fullmatch(r"[0-9a-f]+", nonce)
    assert base64.urlsafe_b64decode(sub64.encode()).decode() == "jean.dupont"
    assert re.fullmatch(r"[0-9a-f]{64}", sig)
