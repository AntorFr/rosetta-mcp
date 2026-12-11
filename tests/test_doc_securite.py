"""`rosetta-revue-securite-doc` : ARCHITECTURE.md porte, sous `### Security`, la fiche des quatre surfaces relues sans entrée ouverte."""
import re
from pathlib import Path

ARCH = (Path(__file__).resolve().parent.parent / "ARCHITECTURE.md").read_text()

SURFACES = {
    "Identity gate": ["jwks-cache"],
    "Outbound requests of addons": ["verbatim-ssrf", "github-chemins"],
    "Secrets and logs": ["health-detail", "secrets-0600"],
    "Enrolment pages": ["pages-echappees"],
}
AUTRES = ["enroll-origine", "callback-sujet", "sujets-distincts", "pdf-borne"]


def _securite():
    m = re.search(r"^### Security\n(.*?)(?=^### )", ARCH, re.S | re.M)
    assert m, "section `### Security` absente"
    return m.group(1)


def _titres_securite():
    return re.findall(r"^#### (.+)$", _securite(), re.M)


def _surface(titre):
    m = re.search(rf"^#### {re.escape(titre)}\n(.*?)(?=^####? |\Z)", _securite(), re.S | re.M)
    assert m, f"sous-titre `#### {titre}` absent sous Security"
    return m.group(1)


def test_quatre_sous_titres_sous_security():
    for titre in SURFACES:
        _surface(titre)


def test_chaque_surface_a_reviewed_threat_verdict():
    for titre in SURFACES:
        corps = _surface(titre)
        for debut in ("Reviewed:", "Threat:", "Verdict:"):
            assert re.search(rf"^- {debut}|^{debut}", corps, re.M), (titre, debut)


def _verdict(titre):
    corps = _surface(titre)
    m = re.search(r"Verdict:(.*?)(?=\n- [A-Z][a-z]+:|\Z)", corps, re.S)
    return m.group(1)


def test_chaque_correctif_est_nomme_au_verdict_de_sa_surface():
    for titre, taches in SURFACES.items():
        verdict = _verdict(titre)
        assert "fixed by" in verdict, titre
        for t in taches:
            assert f"rosetta-revue-securite-{t}" in verdict, (titre, t)


def test_un_correctif_n_est_pas_nomme_sous_une_autre_surface():
    for titre in SURFACES:
        for autre, ts in SURFACES.items():
            if autre == titre:
                continue
            for t in ts:
                assert t not in _surface(titre), (titre, t)


def test_fenetre_anonyme_citee_comme_decision_acceptee():
    assert re.search(r"accepted, see AD-doc-3", _verdict("Identity gate"))


def test_limite_du_rebond_dns_de_verbatim_ecrite():
    corps = _surface("Outbound requests of addons")
    assert re.search(r"DNS rebind", corps)
    assert re.search(r"not covered", corps)


def test_les_quatre_autres_taches_sont_nommees_au_verdict_de_leur_surface():
    # Critère amendé (Monsieur, 10/12) : plus aucune surface n'attend une décision, chaque correctif a sa fiche.
    verdicts = " ".join(re.sub(r"\s+", " ", _verdict(t)) for t in _titres_securite())
    for t in AUTRES:
        assert f"`rosetta-revue-securite-{t}`" in verdicts, t


def test_pas_de_liste_de_securite_dans_le_texte_ajoute():
    texte = "\n".join(_surface(t) for t in SURFACES)
    assert "Liste de sécurité" not in texte
