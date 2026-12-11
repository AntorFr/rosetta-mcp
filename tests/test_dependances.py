"""Tranche `rosetta-dependances-figees` : le lock fige les dépendances de production (AD-dependances-1). Hors ligne."""
import re
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

ROOT = Path(__file__).resolve().parent.parent


def _lock():
    return (ROOT / "requirements.lock").read_text()


def _dockerfile():
    return (ROOT / "Dockerfile").read_text()


def _norm(nom):
    return re.sub(r"[-_.]+", "-", nom).lower()


def _paquets():
    """name -> (version, [hashes]) ; chaque entrée du lock est une ligne `name==version` (marqueurs permis) puis des --hash."""
    texte = _lock().replace("\\\n", " ")
    out = {}
    for ligne in texte.splitlines():
        s = ligne.strip()
        if not s or s.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z0-9._-]+(?:\[[^\]]*\])?)==(\S+)(?: ;[^\n]*?)?((?:\s+--hash=sha256:[0-9a-f]{64})*)\s*$", s)
        assert m, f"ligne du lock non figée ou sans forme `==` + hash : {s[:80]}"
        out.setdefault(_norm(m.group(1)), []).append((m.group(2), re.findall(r"sha256:[0-9a-f]{64}", s)))
    return out


def test_chaque_ligne_du_lock_est_exacte_avec_hash():
    paquets = _paquets()
    assert paquets
    for nom, entrees in paquets.items():
        for version, hashes in entrees:
            assert hashes, nom
            Version(version)


def test_aucune_ligne_ni_option_hors_forme():
    for ligne in _lock().replace("\\\n", " ").splitlines():
        s = ligne.strip()
        assert not s or s.startswith("#") or "==" in s, s[:80]
        assert not re.search(r"(>=|<=|~=|!=|===|\s@\s|^-e\b|^git\+)", s.split(";")[0].split("--hash")[0]) or s.startswith("#"), s[:80]


def test_dependances_directes_dans_le_lock_au_dessus_du_plancher():
    projet = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    paquets = _paquets()
    assert projet["dependencies"]
    for brut in projet["dependencies"]:
        req = Requirement(brut)
        nom = _norm(req.name)
        assert nom in paquets, nom
        assert any(req.specifier.contains(Version(v), prereleases=True) for v, _ in paquets[nom]), nom


def test_la_commande_de_generation_est_en_tete():
    tete = "\n".join(_lock().splitlines()[:4])
    assert "uv pip compile pyproject.toml --universal --generate-hashes -o requirements.lock" in tete


def test_le_dockerfile_installe_depuis_le_lock_seul():
    DOCKERFILE = _dockerfile()
    assert "--require-hashes -r requirements.lock" in DOCKERFILE
    assert "COPY requirements.lock" in DOCKERFILE
    assert "--no-deps ." in DOCKERFILE
    for ligne in DOCKERFILE.replace("\\\n", " ").splitlines():
        if "pip install" in ligne:
            assert "--require-hashes -r requirements.lock" in ligne or "--no-deps ." in ligne, ligne
    assert not re.search(r"pip install(?! [^\n]*(--no-deps|-r requirements\.lock))[^\n]* \.(\s|$)", DOCKERFILE.replace("\\\n", " "))
