"""AD-rouge-rosetta-mcp-1-1: what the suite and the replay install, in which order.

Both scripts are played for real in a throwaway project; python3 -m venv, pip, ruff and
pytest are stand-ins that only record their calls, so nothing is downloaded and the repo's
.venv-suite is never touched.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

LOCK = "pip install --quiet --require-hashes -r requirements.lock"
PROJET = "pip install --quiet -e .[dev]"

OUTIL = """#!/usr/bin/env bash
echo "$(basename "$0") $*" >> "$JOURNAL"
if [ "$(basename "$0")" = pip ] && [ -n "${PIP_ECHOUE:-}" ]; then exit 1; fi
case " $* " in *" --collect-only "*) echo "tests/test_a.py::test_a" ;; esac
"""


def _venv(dossier):
    (dossier / "bin").mkdir(parents=True)
    (dossier / "bin" / "activate").write_text(f'export PATH="{dossier}/bin:$PATH"\n')
    for nom in ("pip", "ruff", "pytest"):
        (dossier / "bin" / nom).write_text(OUTIL)
        (dossier / "bin" / nom).chmod(0o755)


@pytest.fixture
def projet(tmp_path):
    (tmp_path / "scripts").mkdir()
    for nom in ("suite-attestee.sh", "rejouer.sh"):
        shutil.copy(ROOT / "scripts" / nom, tmp_path / "scripts" / nom)
    # `python3 -m venv X` builds the stand-in venv; any other python3 call is the real one.
    _venv(tmp_path / "modele")
    (tmp_path / "path").mkdir()
    faux = tmp_path / "path" / "python3"
    faux.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "$1 $2" = "-m venv" ]; then\n'
        '  cp -r "$MODELE" "$3"; printf \'export PATH="%s/bin:$PATH"\\n\' "$PWD/$3" > "$3/bin/activate"; exit 0\n'
        "fi\n"
        f'exec "{sys.executable}" "$@"\n'
    )
    faux.chmod(0o755)
    return tmp_path


def jouer(projet, script, *args, **env):
    journal = projet / "journal"
    journal.unlink(missing_ok=True)
    p = subprocess.run(
        ["bash", f"scripts/{script}", *args], cwd=projet, capture_output=True, text=True,
        env={**os.environ, "PATH": f"{projet / 'path'}:{os.environ['PATH']}", "JOURNAL": str(journal),
             "MODELE": str(projet / "modele"), **env},
    )
    return p, journal.read_text().splitlines() if journal.exists() else []


def installations(appels):
    return [a for a in appels if a.startswith("pip ")]


def test_la_suite_installe_le_verrou_avant_rosetta(projet):
    p, appels = jouer(projet, "suite-attestee.sh")
    assert p.returncode == 0, p.stderr
    assert installations(appels) == [LOCK, PROJET]
    assert appels[:2] == [LOCK, PROJET]


def test_le_rejeu_sans_venv_installe_le_verrou_avant_rosetta(projet):
    p, appels = jouer(projet, "rejouer.sh", "test_a")
    assert p.returncode == 0, p.stderr
    assert installations(appels) == [LOCK, PROJET]


def test_le_rejeu_sur_un_venv_incomplet_le_refait_au_verrou(projet):
    (projet / ".venv-suite" / "bin").mkdir(parents=True)
    p, appels = jouer(projet, "rejouer.sh", "test_a")
    assert p.returncode == 0, p.stderr
    assert installations(appels) == [LOCK, PROJET]


def test_le_rejeu_sur_un_venv_present_remet_le_verrou_sans_reinstaller_rosetta(projet):
    _venv(projet / ".venv-suite")
    p, appels = jouer(projet, "rejouer.sh", "test_a")
    assert p.returncode == 0, p.stderr
    assert installations(appels) == [LOCK]
    assert appels[0] == LOCK


@pytest.mark.parametrize("script,args,present", [
    ("suite-attestee.sh", (), False),
    ("rejouer.sh", ("test_a",), False),
    ("rejouer.sh", ("test_a",), True),
])
def test_un_verrou_qui_ne_s_installe_pas_ne_joue_aucun_test(projet, script, args, present):
    if present:
        _venv(projet / ".venv-suite")
    p, appels = jouer(projet, script, *args, PIP_ECHOUE="1")
    assert p.returncode != 0
    assert appels == [LOCK]
