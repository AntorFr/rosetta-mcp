"""E-2 au hub simulé lancé (`hub_youtube_bouchon.py`) : ses cinq états à leur adresse, et le parcours
d'essai depuis la page de Google simulée. Attendus tirés de `docs/ecrans.md`, en littéraux.

Le rendu à 390 et 1280 px et la minute d'attente de l'export se jouent au navigateur
(`ecrans_youtube.mjs`, hors de la suite).
"""
from __future__ import annotations

import html
import re

import httpx
import pytest
from test_youtube_playlists_ensemble import carte, lance  # noqa: F401

COMMENCER, RECOMMENCER = "Commencer l'essai", "Recommencer l'essai"

E2 = [
    ("essai-aucun", "🗓️", "Essai de l'historique",
     "Un essai dira si Google accepte d'ouvrir votre historique YouTube à Rosetta. Sur la page de Google, cocher "
     "l'historique et choisir une durée, pas « une seule fois ».", COMMENCER),
    ("essai-cours", "⏳", "Export en préparation",
     r"Google prépare l'export depuis \d\d:\d\d. Cela peut prendre plusieurs heures. Cette page peut être fermée et "
     r"rouverte plus tard, elle se relit toute seule toutes les cinq minutes.", None),
    ("essai-ouvert", "✅", "Accès ouvert", None, None),
    ("essai-refuse", "🛑", "Accès refusé par Google", None, RECOMMENCER),
    ("essai-sans-verdict", "❔", "Sans verdict", None, RECOMMENCER),
]


@pytest.mark.parametrize("etat, glyphe, titre, texte, lien", E2, ids=[e[0] for e in E2])
def test_chaque_etat_d_e2_a_son_adresse(lance, etat, glyphe, titre, texte, lien):  # noqa: F811
    page = httpx.get(f"{lance.base}/bouchon/etats/{etat}")
    assert page.status_code == 200
    rendu = html.unescape(page.text)
    assert "Rosetta · YouTube" in rendu and f'<div class="glyph">{glyphe}</div>' in rendu
    vu_titre, vu_texte = carte(page.text)
    assert html.unescape(vu_titre) == titre
    vu_texte = html.unescape(vu_texte).strip()
    if etat == "essai-cours":
        assert re.fullmatch(texte.replace(".", r"\."), vu_texte), vu_texte
    elif texte:
        assert vu_texte == texte
    liens = re.findall(r'<a href="([^"]*)"[^>]*>(.*?)</a>', rendu)
    assert liens == ([(f"{lance.base}/youtube/history/enroll", lien)] if lien else [])
    if lien:  # la carte d'E-1 : le lien suit le texte à la ligne, sans ligne vide avant lui
        assert len(re.findall(r"<br\s*/?>", re.search(r"(?:<br\s*/?>|\s)*(?=<a )", rendu).group())) == 1
    if etat == "essai-ouvert":
        assert vu_texte.startswith("Export prêt, au plus 2 h 05 après la demande.Format : ")
        assert "Visionnages estimés : " in vu_texte
    if etat == "essai-refuse":
        assert vu_texte.startswith("Mots de Google : admin_policy_enforced")
    if etat == "essai-sans-verdict":
        assert "La « Data Portability API » n'est pas activée dans le projet Google : l'activer, puis recommencer." in vu_texte


@pytest.mark.parametrize("reponse, titre", [
    ("Accepter", "Export en préparation"),
    ("application bloquée par Google", "Accès refusé par Google"),
])
def test_l_essai_part_de_la_page_et_y_revient(lance, reponse, titre):  # noqa: F811
    with lance.navigateur("camille") as nav:
        depart = nav.get("/youtube/history/enroll")
        assert depart.status_code == 302, depart.text
        accord = nav.get(depart.headers["location"])
        liens = {texte: html.unescape(href) for href, texte in re.findall(r'<a href="([^"]*)">([^<]*)</a>', accord.text)}
        retour = nav.get(liens[reponse])
        assert (retour.status_code, retour.headers["location"]) == (302, f"{lance.base}/youtube/history")
        page = html.unescape(nav.get("/youtube/history").text)
    assert f"<h2>{titre}</h2>" in page
    if titre == "Accès refusé par Google":
        assert "Mots de Google : admin_policy_enforced" in page
