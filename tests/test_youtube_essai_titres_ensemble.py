"""« Ni titre, ni chaîne » (B-19, AD-14), seen by the operator: the whole command against the fake Google.

A closed value equal to the title or channel of any record, or holding one of at least 10 characters, is shown as
« valeur inattendue »; « YouTube » and « YouTube Music » stay. Every expected line is written by hand.
"""

from __future__ import annotations

import re
import unicodedata

import archives_youtube
import pytest
from test_youtube_essai_ensemble import Trial, ending, lines

_W = {
    "fr": {"watched": "Vous avez regardé", "searched": "Vous avez recherché", "subscribed": "Vous vous êtes abonné à",
           "history": "Historique des vidéos regardées", "kind": "vu"},
    "en": {"watched": "Watched", "searched": "Searched for", "subscribed": "Subscribed to",
           "history": "YouTube watch history", "kind": "vu"},
}
HIDDEN = "valeur inattendue"


@pytest.fixture
def trial(tmp_path):
    return Trial(tmp_path)


def rec(language: str, title: str, *, channel: str = "Canal Neutre", label: str = "watched", **fields) -> dict:
    return {
        "header": "YouTube",
        "title": f"{_W[language][label]} {title}",
        "titleUrl": "https://www.youtube.com/watch?v=inv00000001",
        "subtitles": [{"name": channel, "url": "https://www.youtube.com/channel/UCinvente"}],
        "time": "2020-05-04T10:00:00Z",
        "products": ["YouTube"],
        "activityControls": [_W[language]["history"]],
        **fields,
    }


def line(language: str, *, header="YouTube", products="YouTube", activity=None, details="–") -> str:
    words = _W[language]
    return (f"{header} | {products} | {activity or words['history']} | {details} | adresse watch | "
            f"« {words['watched']} » (vu, {language})")


def poisoned(language: str, values: list[str]) -> list[dict]:
    """Four ordinary-looking records, each with one closed field set to one of `values`."""
    header, product, control, detail = values
    return [rec(language, "Entretien A", header=header), rec(language, "Entretien B", products=[product]),
            rec(language, "Entretien C", activityControls=[control]), rec(language, "Entretien D", details=[{"name": detail}])]


def poisoned_lines(language: str) -> dict[str, int]:
    return {line(language, header=HIDDEN): 1, line(language, products=HIDDEN): 1,
            line(language, activity=HIDDEN): 1, line(language, details=HIDDEN): 1}


def run(trial, *archives: list[dict]) -> str:
    code, out, _ = trial.run([archives_youtube.archive("fr", items) for items in archives])
    assert code == 0, out
    assert ending(out).startswith("ACCÈS OUVERT"), out
    return out


def absent(out: str, *private: str) -> None:
    def flat(text: str) -> str:
        return "".join(unicodedata.normalize("NFKC", text).replace("’", "'").casefold().split())

    assert not [p for p in private if flat(p) in flat(out)], out


TITLES = ["Calfatage du Goéland", "Matelotage d'hiver", "Gréement aurique neuf", "Bordé à clins riveté"]
CHANNELS = ["Chantier Margouillat", "Voilerie Ornithorynque", "Forge du Bernique", "Scierie Pangolin"]


@pytest.mark.parametrize("language", ["fr", "en"])
@pytest.mark.parametrize("source", ["titre", "chaine"])
def test_valeur_egale_au_titre_ou_a_la_chaine_d_un_autre_reste_cachee(trial, language, source):
    if source == "titre":
        victims, private = [rec(language, t) for t in TITLES], TITLES
    else:
        victims, private = [rec(language, f"Sortie {n}", channel=c) for n, c in enumerate(CHANNELS)], CHANNELS
    out = run(trial, victims + poisoned(language, private))
    absent(out, *private)
    assert lines(out) == {line(language): 4, **poisoned_lines(language)}, out


@pytest.mark.parametrize("source", ["titre", "chaine"])
def test_valeur_qui_contient_le_titre_ou_la_chaine_d_un_autre_reste_cachee(trial, source):
    # « Calfatages » is 10 characters, the shortest text looked for inside a value.
    if source == "titre":
        victims, private = [rec("fr", "Calfatages")], "Calfatages"
    else:
        victims, private = [rec("fr", "Sortie", channel="Calfatages")], "Calfatages"
    values = [f"Vu : {private}", f"{private} (copie)", f"Lot {private} 2", f"Sur {private}"]
    out = run(trial, victims + poisoned("fr", values))
    absent(out, private)
    assert lines(out) == {line("fr"): 1, **poisoned_lines("fr")}, out


def test_titre_de_neuf_caracteres_contenu_reste_affiche_mais_pas_egal(trial):
    # « Goelettes » is 9 characters.
    records = [rec("fr", "Goelettes"),
               rec("fr", "Entretien A", details=[{"name": "Lot Goelettes"}]),
               rec("fr", "Entretien B", details=[{"name": "Goelettes"}])]
    out = run(trial, records)
    assert lines(out) == {line("fr"): 1, line("fr", details="Lot Goelettes"): 1, line("fr", details=HIDDEN): 1}, out


@pytest.mark.parametrize("value", ["L’ATELIER  DU  BOIS", "l'atelier\u00a0du bois",
                                   unicodedata.normalize("NFD", "L'Atelier du Bois")],
                         ids=["casse_espaces_apostrophe", "insecable", "decompose"])
def test_meme_titre_ecrit_autrement_reste_cache(trial, value):
    out = run(trial, [rec("fr", "L'Atelier du Bois"), rec("fr", "Entretien", details=[{"name": value}])])
    absent(out, "atelier du bois")
    assert lines(out) == {line("fr"): 1, line("fr", details=HIDDEN): 1}, out


@pytest.mark.parametrize("victim_first", [True, False], ids=["titre_avant", "titre_apres"])
def test_le_titre_d_une_autre_archive_du_meme_export_reste_cache(trial, victim_first):
    victim = [rec("fr", "Calfatage du Goéland", channel="Chantier Margouillat")]
    carrier = [rec("fr", "Entretien", details=[{"name": "Calfatage du Goéland"}], products=["Chantier Margouillat"])]
    out = run(trial, *([victim, carrier] if victim_first else [carrier, victim]))
    absent(out, "Calfatage", "Margouillat")
    assert lines(out) == {line("fr"): 1, line("fr", products=HIDDEN, details=HIDDEN): 1}, out


def test_tout_enregistrement_compte_recherche_abonnement_publicite_sans_date_seconde_chaine(trial):
    searched = rec("fr", "carénage à la cire", label="searched")
    subscribed = rec("fr", "Voilerie Ornithorynque", label="subscribed", subtitles=[])
    advert = rec("fr", "Réclame Bernique", details=[{"name": "Annonce neutre"}])
    undated = rec("fr", "Scierie Pangolin")
    del undated["time"]
    two = rec("fr", "Sortie", subtitles=[{"name": "Canal Neutre"}, {"name": "Forge Tatou Bleu"}])
    private = ["carénage à la cire", "Voilerie Ornithorynque", "Réclame Bernique", "Scierie Pangolin", "Forge Tatou Bleu"]
    carriers = [rec("fr", f"Entretien {n}", details=[{"name": value}]) for n, value in enumerate(private)]
    out = run(trial, [searched, subscribed, advert, undated, two, *carriers])
    absent(out, *private)
    assert lines(out)[line("fr", details=HIDDEN)] == 5, out


def test_noms_des_services_restent_affiches(trial):
    records = [
        rec("fr", "YouTube Music", channel="YouTube"),
        rec("fr", "Entretien A", header="YouTube", channel="YouTube Music"),
        rec("fr", "Entretien B", header="YouTube Music", products=["YouTube Music"]),
        rec("fr", "Entretien C", activityControls=["Historique YouTube Music"]),
        rec("fr", "Entretien D", details=[{"name": "Via YouTube"}]),
    ]
    out = run(trial, records)
    assert lines(out) == {
        line("fr"): 2,
        line("fr", header="YouTube Music", products="YouTube Music"): 1,
        line("fr", activity="Historique YouTube Music"): 1,
        line("fr", details="Via YouTube"): 1,
    }, out


def test_nom_de_champ_simple_reste_affiche_texte_libre_jamais(trial):
    records = [rec("fr", "Calfatage du Goéland", channel="Chantier Margouillat"),
               rec("fr", "Entretien", Calfatage=1, details=[{"name": "Annonce neutre", "Chantier Margouillat": 1}])]
    out = run(trial, records)
    absent(out, "Calfatage du Goéland", "Margouillat")
    assert re.search(r"^Champs inconnus : Calfatage 1\b", ending(out), re.M), out
