"""Revue de `rosetta-dependances-figees` : ce que le lock et l'image excluent (AD-dependances-1). Hors ligne."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _noms_du_lock():
    texte = (ROOT / "requirements.lock").read_text().replace("\\\n", " ")
    return {re.sub(r"[-_.]+", "-", m.group(1)).lower()
            for m in re.finditer(r"^([A-Za-z0-9._-]+)==", texte, re.M)}


def test_le_lock_ne_porte_aucune_dependance_de_developpement():
    noms = _noms_du_lock()
    for dev in ("pytest", "pytest-cov", "coverage", "ruff"):
        assert dev not in noms, dev


def test_le_lock_porte_les_extras_des_dependances_directes():
    # uvicorn[standard] et PyJWT[crypto] : leurs paquets d'extra sont transitifs de production
    noms = _noms_du_lock()
    for extra in ("cryptography", "httptools", "uvloop", "watchfiles", "websockets", "pyyaml", "python-dotenv"):
        assert extra in noms, extra


def test_chaque_distribution_a_un_hash_sha256_complet_et_unique():
    texte = (ROOT / "requirements.lock").read_text().replace("\\\n", " ")
    for ligne in texte.splitlines():
        if re.match(r"^[A-Za-z0-9._-]+==", ligne):
            hashes = re.findall(r"--hash=(\S+)", ligne)
            assert hashes and len(set(hashes)) == len(hashes), ligne[:60]
            assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", h) for h in hashes), ligne[:60]


def test_le_dockerfile_installe_le_lock_avant_le_projet_et_le_copie_avant():
    d = (ROOT / "Dockerfile").read_text().replace("\\\n", " ")
    copie = d.index("COPY requirements.lock")
    lock = d.index("--require-hashes -r requirements.lock")
    projet = d.index("--no-deps .")
    assert copie < lock < projet
    assert d.count("pip install") == 2


def test_r3_option_b_accepted_tableau_et_recommandation_alignes():
    doc = (ROOT / "docs" / "recommandations.md").read_text()
    ligne = next(x for x in doc.splitlines() if x.startswith("| R-3 "))
    assert "| B " in ligne
    corps = doc[doc.index("## R-3"):doc.index("## R-4")]
    assert re.search(r"\*\*Recommendation\.\*\* B\b", corps)
    assert re.search(r"\*\*Status\.\*\* `accepted`", corps)
