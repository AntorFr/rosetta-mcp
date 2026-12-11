"""Ensemble, feature rosetta-revue-securite, critère amendé (Monsieur, 10/12) :

1. ARCHITECTURE.md (section sécurité) dit, pour chaque surface relue, ce qui a été relu, la menace et le
   verdict (sain, ou corrigé par telle tâche) ; elle ne décrit aucune faille non corrigée.
3. Une faille non corrigée va à la liste de sécurité du produit, au magasin, jamais dans le dépôt.
"""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ARCH = (ROOT / "ARCHITECTURE.md").read_text()

# Les dix défauts corrigés par la feature : chacun doit être nommé au verdict d'une surface.
CORRECTIFS = [
    "verbatim-ssrf", "github-chemins", "health-detail", "jwks-cache", "pages-echappees",
    "enroll-origine", "callback-sujet", "secrets-0600", "sujets-distincts", "pdf-borne",
]


def _securite():
    m = re.search(r"^### Security\n(.*?)(?=^### )", ARCH, re.S | re.M)
    assert m, "section `### Security` absente"
    return m.group(1)


def _surfaces():
    """{titre: corps} des sous-sections `#### …` de la section sécurité."""
    morceaux = re.split(r"^#### (.+)\n", _securite(), flags=re.M)
    return dict(zip(morceaux[1::2], morceaux[2::2], strict=True))


def test_la_section_securite_a_au_moins_une_surface():
    assert _surfaces()


def test_chaque_surface_dit_relu_menace_verdict():
    # Panne visée : une surface relue sans menace ou sans verdict.
    for titre, corps in _surfaces().items():
        for debut in ("Reviewed:", "Threat:", "Verdict:"):
            assert re.search(rf"^- {debut}", corps, re.M), (titre, debut)


def test_chaque_verdict_est_sain_ou_corrige_par_une_tache():
    # Panne visée : un verdict « laissé ouvert », « en attente », sans correctif ni « sound ».
    for titre, corps in _surfaces().items():
        m = re.search(r"- Verdict:(.*?)(?=\n- [A-Z][a-z]+:|\Z)", corps, re.S)
        assert m, titre
        v = m.group(1)
        assert "fixed by `rosetta-revue-securite-" in v or re.search(r"\bsound\b", v), titre


@pytest.mark.parametrize("tache", CORRECTIFS)
def test_chaque_faille_corrigee_est_nommee_a_un_verdict(tache):
    # Panne visée : un correctif de la feature sans fiche de sécurité (surface « attend Monsieur »).
    verdicts = ""
    for corps in _surfaces().values():
        m = re.search(r"- Verdict:(.*?)(?=\n- [A-Z][a-z]+:|\Z)", corps, re.S)
        verdicts += m.group(1) if m else ""
    assert f"`rosetta-revue-securite-{tache}`" in re.sub(r"\s+", " ", verdicts), tache


# Ce qui dit qu'une faille attend une décision : cela vit au magasin, pas dans le dépôt.
_MOTIFS_LISTE = [
    "liste de " + "sécurité",
    "security " + "list",
    r"attend\w* (monsieur|l'operator|l'opérateur)",
    r"(awaits?|waiting for) (monsieur|the operator)",
]


def _fichiers_suivis_hors_tests():
    sortie = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    for nom in sortie.decode().split("\0"):
        if nom and not nom.startswith("tests/") and (ROOT / nom).is_file():
            yield nom


def test_aucun_fichier_suivi_ne_renvoie_a_la_liste_de_securite_ni_a_une_decision_attendue():
    # Panne visée : un état, une doc ou un commentaire du dépôt qui dit qu'une entrée de sécurité attend Monsieur.
    trouves = []
    for nom in _fichiers_suivis_hors_tests():
        try:
            texte = (ROOT / nom).read_text()
        except UnicodeDecodeError:
            continue
        for motif in _MOTIFS_LISTE:
            if re.search(motif, texte, re.I):
                trouves.append((nom, motif))
    assert trouves == []
