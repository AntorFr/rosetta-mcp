"""Les playlists YouTube, feature assemblée : B-10 à B-14, B-18, P-6 (étapes 1 à 3), P-9 et E-1.

Écrit depuis la fiche `rosetta-youtube-playlists`, `docs/parcours.md` et `docs/ecrans.md`. Le parcours passe
par le hub simulé lancé dans son propre processus, en HTTP, avec ses vrais jetons ; les cas qui demandent des
données ou une heure choisies passent par le hub dans le processus de test. Les attendus sont des littéraux.
"""
# ruff: noqa: F811 - les fixtures viennent de `test_youtube`
from __future__ import annotations

import html
import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from google_simule import entry, playlist, video
from starlette.testclient import TestClient
from test_youtube import MCP, SUJETS, cle, maison  # noqa: F401

from rosetta.main import create_app

BOUCHON = Path(__file__).parent / "hub_youtube_bouchon.py"
OUTILS = ["playlist_add", "playlist_create", "playlist_items", "playlist_list", "playlist_remove", "video_search"]
LEVAIN = "aaaaaaaaaaa"
SEIGLE = "bbbbbbbbbbb"
NOEUD = "ddddddddddd"
SIX = {
    "playlist_list": {},
    "playlist_items": {"playlist": "PL-pain"},
    "playlist_create": {"title": "Cuisine inventée"},
    "playlist_add": {"playlist": "PL-pain", "video": SEIGLE},
    "playlist_remove": {"playlist": "PL-pain", "entry": "E-2"},
    "video_search": {"words": "levain"},
}


def url(identifiant: str) -> str:
    return f"https://www.youtube.com/watch?v={identifiant}"


def resultat(reponse) -> dict:
    assert reponse.status_code == 200, reponse.text
    texte = reponse.text
    if texte.startswith(("event:", "data:")):
        texte = next(ligne[5:] for ligne in texte.splitlines() if ligne.startswith("data:"))
    rendu = json.loads(texte)["result"]
    assert not rendu.get("isError"), rendu
    return json.loads(rendu["content"][0]["text"])


def appel_mcp(outil: str, arguments: dict) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": outil, "arguments": arguments}}


# ---------- le hub simulé, lancé ----------

class Lance:
    def __init__(self, base: str):
        self.base = base
        self.jetons = httpx.get(f"{base}/bouchon/jetons").json()

    def http(self, outil: str, jeton: str, arguments: dict, addon: str = "youtube"):
        return httpx.post(f"{self.base}/{addon}/", headers={**MCP, "Authorization": f"Bearer {jeton}"},
                          json=appel_mcp(outil, arguments), timeout=20)

    def outil(self, nom_outil: str, qui: str = "camille", **arguments) -> dict:
        return resultat(self.http(nom_outil, self.jetons[qui]["complet"], arguments))

    def navigateur(self, qui: str | None) -> httpx.Client:
        cookies = {"bouchon_qui": qui} if qui else {}  # ce que pose /bouchon/qui/<nom>
        return httpx.Client(base_url=self.base, cookies=cookies, follow_redirects=False, timeout=20)

    def consentement(self, nav: httpx.Client) -> dict:
        """Ouvre l'adresse de départ et rend les trois réponses de la page de Google simulée."""
        depart = nav.get("/youtube/enroll")
        assert depart.status_code == 302, depart.text
        page = nav.get(depart.headers["location"])
        liens = {texte: html.unescape(href) for href, texte in re.findall(r'<a href="([^"]*)">([^<]*)</a>', page.text)}
        return {nom: liens[nom] for nom in ("Accepter", "Refuser", "Faire échouer Google")}

    def accorder(self, qui: str = "camille"):
        with self.navigateur(qui) as nav:
            return nav.get(self.consentement(nav)["Accepter"])

    def interrupteur(self, chemin: str) -> None:
        assert httpx.get(f"{self.base}/bouchon/{chemin}").status_code == 200


@pytest.fixture
def lance(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "ROSETTA_YOUTUBE_DATA": str(tmp_path / "donnees")}
    env.pop("TZ", None)
    journal = tmp_path / "journal.txt"
    with journal.open("w") as sortie:
        process = subprocess.Popen([sys.executable, str(BOUCHON), str(port)], env=env, stdout=sortie, stderr=sortie)
        try:
            base = f"http://127.0.0.1:{port}"
            fin = time.time() + 30
            while True:
                try:
                    httpx.get(f"{base}/health", timeout=2)
                    break
                except httpx.HTTPError:
                    assert process.poll() is None and time.time() < fin, journal.read_text()
                    time.sleep(0.1)
            yield Lance(base)
        finally:
            process.terminate()
            process.wait(timeout=10)


def carte(page: str) -> tuple[str, str]:
    """Le titre et le texte de la carte, sans le lien « Recommencer »."""
    titre = re.search(r"<h2>(.*?)</h2>", page, re.S).group(1)
    texte = re.search(r"<p>(.*?)</p>", page, re.S).group(1)
    texte = re.sub(r"<a [^>]*>.*?</a>", "", texte)
    texte = re.sub(r"<[^>]+>", "", texte)
    return html.unescape(titre).strip(), html.unescape(texte).strip()


def lien(page: str) -> str | None:
    trouve = re.search(r'<a href="([^"]*)"[^>]*>Recommencer</a>', page)
    return html.unescape(trouve.group(1)) if trouve else None


ETATS = [
    ("playlists", 200, "🎞️", "Playlists ouvertes",
     "Vos playlists YouTube sont désormais accessibles à vos agents. Cette page peut être fermée.", None),
    ("historique", 200, "🗓️", "Historique ouvert",
     "Rosetta demandera votre historique chaque jour, jusqu'au 24 juin 2027. Le premier relevé peut prendre "
     "plusieurs heures. Cette page peut être fermée.", None),
    ("duree", 400, "⏳", "Durée à revoir",
     "Google n'a ouvert l'accès que pour une fois. Choisir « 180 jours » la prochaine fois.", "/youtube/history/enroll"),
    ("refus", 400, "✋", "Accord non donné",
     "Rien n'a été changé. Pour ouvrir l'accès, accepter sur la page de Google, en cochant la case si elle s'affiche.",
     "/youtube/enroll"),
    ("expire", 400, "⏳", "Lien expiré", "Ce lien n'est valable que dix minutes et une seule fois.", "/youtube/enroll"),
    ("erreur", 502, "🛑", "Google n'a pas répondu comme prévu",
     "Rien n'a été changé. Réessayer plus tard. Code : server_error.", None),
    ("autre", 403, "🚪", "Accès refusé", "Ce retour n'appartient pas à la personne connectée.", None),
    ("absente", 500, "🧩", "Configuration absente",
     "Le client Google de cet addon n'est pas installé : c'est à l'administrateur de le faire.", None),
    ("sans-sso", 403, "🚪", "Accès refusé",
     "Cette page passe par le SSO de la maison — pas par la porte de service.", None),
]


@pytest.mark.parametrize("etat,code,glyphe,titre,texte,suite", ETATS, ids=[e[0] for e in ETATS])
def test_e1_chaque_etat_a_son_titre_son_texte_et_son_code(lance, etat, code, glyphe, titre, texte, suite):
    page = httpx.get(f"{lance.base}/bouchon/etats/{etat}")
    assert page.status_code == code
    assert carte(page.text) == (titre, texte)
    assert glyphe in page.text
    assert "<h1>Rosetta · YouTube</h1>" in page.text
    assert "<title>rosetta — YouTube</title>" in page.text
    assert lien(page.text) == (f"{lance.base}{suite}" if suite else None)


def test_p9_par_les_outils_du_hub_lance(lance):
    # Sans accord : l'adresse à ouvrir, rien d'autre.
    avant = lance.outil("playlist_list")
    assert set(avant) == {"error"}
    assert f"{lance.base}/youtube/enroll" in avant["error"]
    assert "compte" in avant["error"].lower()  # B-14 : ce qu'il faut y choisir

    page = lance.accorder()
    assert (page.status_code, carte(page.text)[0]) == (200, "Playlists ouvertes")

    # B-10 : 53 playlists, donc une page de 50 et sa suite.
    premiere = lance.outil("playlist_list")
    assert premiere["total"] == 53
    assert len(premiere["playlists"]) == 50
    assert premiere["playlists"][0] == {"id": "PL-voile", "title": "Voile", "visibility": "private", "count": 12}
    seconde = lance.outil("playlist_list", page=premiere["next_page"])
    assert [p["title"] for p in seconde["playlists"]] == ["Liste inventée 51", "Liste inventée 52", "Liste inventée 53"]
    assert seconde["next_page"] is None

    # B-11 : privée sans autre demande.
    creee = lance.outil("playlist_create", title="Cuisine")
    assert (creee["title"], creee["visibility"], creee["count"]) == ("Cuisine", "private", 0)
    cuisine = creee["id"]
    assert lance.outil("playlist_items", playlist=cuisine)["items"] == []

    # B-13 : titre (entités décodées), chaîne, adresse.
    trouvees = lance.outil("video_search", words="seigle")["videos"]
    assert [(v["title"], v["channel"], v["url"]) for v in trouvees] == [
        ("Pain de seigle & graines", "Fournil inventé", url(SEIGLE))]

    # B-12 : ajoutée, puis déjà présente, puis retirée.
    ajout = lance.outil("playlist_add", playlist=cuisine, video=trouvees[0]["url"])
    assert (ajout["status"], ajout["url"]) == ("ajoutée", url(SEIGLE))
    lance.outil("playlist_add", playlist=cuisine, video=NOEUD)
    assert [(e["position"], e["url"]) for e in lance.outil("playlist_items", playlist=cuisine)["items"]] == [
        (1, url(SEIGLE)), (2, url(NOEUD))]
    encore = lance.outil("playlist_add", playlist=cuisine, video=f"https://youtu.be/{SEIGLE}")
    assert (encore["status"], encore["entry"]) == ("déjà présente", ajout["entry"])
    assert lance.outil("playlist_items", playlist=cuisine)["total"] == 2
    retrait = lance.outil("playlist_remove", playlist=cuisine, video=SEIGLE)
    assert (retrait["status"], retrait["url"]) == ("retirée", url(SEIGLE))
    assert [e["url"] for e in lance.outil("playlist_items", playlist=cuisine)["items"]] == [url(NOEUD)]
    assert lance.outil("playlist_remove", playlist=cuisine, video=SEIGLE)["status"] == "absente"


def test_une_seconde_identite_et_une_machine_n_obtiennent_rien(lance):
    lance.accorder("camille")
    for outil, arguments in SIX.items():
        rendu = lance.outil(outil, "dominique", **arguments)
        assert set(rendu) == {"error"}, outil
        assert f"{lance.base}/youtube/enroll" in rendu["error"], outil
        assert lance.http(outil, lance.jetons["machine"], arguments).status_code == 403, outil
    # avec son propre accord, la seconde personne ne lit ni n'écrit chez la première
    lance.accorder("dominique")
    assert [p["title"] for p in lance.outil("playlist_list", "dominique")["playlists"]] == ["Vélo"]
    for outil in ("playlist_items", "playlist_add"):
        assert set(lance.outil(outil, "dominique", **SIX[outil])) == {"error"}, outil
    retrait = lance.outil("playlist_remove", "dominique", playlist="PL-pain", entry="E-2")
    assert retrait.get("status") != "retirée" and not retrait.get("title") and not retrait.get("url")
    assert [e["entry"] for e in lance.outil("playlist_items", playlist="PL-pain")["items"]] == ["E-1", "E-2", "E-3"]


def test_une_video_en_double_ou_retiree_de_youtube(lance):
    lance.accorder()
    contenu = lance.outil("playlist_items", playlist="PL-pain")["items"]
    assert contenu[1]["channel"] is None and contenu[1]["url"] == url("ccccccccccc")
    double = lance.outil("playlist_remove", playlist="PL-pain", video=LEVAIN)
    assert {"E-1", "E-3"} <= set(re.findall(r"E-\d", json.dumps(double)))
    assert lance.outil("playlist_items", playlist="PL-pain")["total"] == 3
    etrangere = lance.outil("playlist_remove", playlist="PL-pain", entry="E-jardin")
    assert set(etrangere) == {"error"}
    assert lance.outil("playlist_items", playlist="PL-jardin")["total"] == 1
    assert lance.outil("playlist_remove", playlist="PL-pain", entry="E-3")["status"] == "retirée"
    assert lance.outil("playlist_remove", playlist="PL-pain", entry="E-2")["status"] == "retirée"
    assert [e["entry"] for e in lance.outil("playlist_items", playlist="PL-pain")["items"]] == ["E-1"]


def test_sans_fichier_client_non_provisionne_et_le_reste_du_hub_marche(lance):
    lance.accorder()
    lance.interrupteur("fichier-client/absent")
    for outil, arguments in SIX.items():
        rendu = lance.outil(outil, **arguments)
        assert set(rendu) == {"error"}, outil
        assert "non provisionné" in rendu["error"], outil
    with lance.navigateur("camille") as nav:
        page = nav.get("/youtube/enroll")
    assert (page.status_code, carte(page.text)[0]) == (500, "Configuration absente")
    sante = httpx.get(f"{lance.base}/health")
    assert sante.status_code == 200
    assert "PL-pain" not in sante.text and "Pain au levain" not in sante.text
    autre = lance.http("", lance.jetons["camille"]["complet"], {}, addon="food")
    assert autre.status_code == 200
    lance.interrupteur("fichier-client/present")
    assert lance.outil("playlist_list")["total"] == 53


def test_accord_retire_chez_google_l_adresse_revient_a_chaque_outil(lance):
    lance.accorder()
    assert lance.outil("playlist_list")["total"] == 53
    lance.interrupteur("retirer/camille")
    for outil, arguments in SIX.items():
        rendu = lance.outil(outil, **arguments)
        assert set(rendu) == {"error"}, outil
        assert f"{lance.base}/youtube/enroll" in rendu["error"], outil
    lance.accorder()
    assert lance.outil("playlist_list")["total"] == 53


def test_les_refus_au_navigateur_laissent_l_accord_precedent(lance):
    lance.accorder("camille")
    with lance.navigateur("camille") as nav:
        reponses = lance.consentement(nav)
        refus = nav.get(reponses["Refuser"])
        assert (refus.status_code, carte(refus.text)[0]) == (400, "Accord non donné")
        assert lien(refus.text) == f"{lance.base}/youtube/enroll"

        echec = nav.get(lance.consentement(nav)["Faire échouer Google"])
        assert (echec.status_code, carte(echec.text)) == (
            502, ("Google n'a pas répondu comme prévu", "Rien n'a été changé. Réessayer plus tard. Code : server_error."))

        retour = lance.consentement(nav)["Accepter"]
        assert nav.get(retour).status_code == 200
        rejoue = nav.get(retour)
        assert (rejoue.status_code, carte(rejoue.text)[0]) == (400, "Lien expiré")

        nouveau = lance.consentement(nav)["Accepter"]
    with lance.navigateur("dominique") as autre:
        vole = autre.get(nouveau)
        assert (vole.status_code, carte(vole.text)[0]) == (403, "Accès refusé")
    with lance.navigateur(None) as personne:
        for adresse in ("/youtube/enroll", nouveau):
            page = personne.get(adresse)
            assert (page.status_code, carte(page.text)[1]) == (
                403, "Cette page passe par le SSO de la maison — pas par la porte de service.")
    assert lance.outil("playlist_list")["total"] == 53
    assert set(lance.outil("playlist_list", "dominique")) == {"error"}


def test_un_code_de_google_qui_n_en_est_pas_un_ne_s_affiche_pas(lance):
    with lance.navigateur("camille") as nav:
        retour = lance.consentement(nav)["Faire échouer Google"]
        etat = parse_qs(urlsplit(retour).query)["state"][0]
        page = nav.get("/youtube/callback", params={"error": "<script>alert(1)</script>", "state": etat})
    assert page.status_code == 502
    assert "<script>" not in page.text and "alert(1)" not in page.text
    assert carte(page.text)[1] == "Rien n'a été changé. Réessayer plus tard. Code : inconnu."


def test_le_hub_expose_six_outils_et_aucun_ne_supprime_une_playlist(lance):
    reponse = httpx.post(f"{lance.base}/youtube/", headers={**MCP, "Authorization": f"Bearer {lance.jetons['camille']['complet']}"},
                         json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    texte = reponse.text
    if texte.startswith(("event:", "data:")):
        texte = next(ligne[5:] for ligne in texte.splitlines() if ligne.startswith("data:"))
    assert sorted(o["name"] for o in json.loads(texte)["result"]["tools"]) == OUTILS


# ---------- données et heure choisies ----------

@pytest.fixture
def m(maison):
    google = maison.google
    google.playlists["camille"] = [playlist("PL-pain", "Titre-prive-pain", "private", 0)]
    google.videos = {LEVAIN: video("Titre-prive-levain", "Chaine-privee"), SEIGLE: video("Titre-prive-seigle", "Chaine-privee"),
                     "eeeeeeeeeee": video("Titre-prive-neuf", "Chaine-privee")}
    google.entries = {"PL-pain": []}
    maison.accorder()
    return maison


def dedans(m, outil: str, **arguments) -> dict:
    jeton = m.jeton(SUJETS["camille"], "camille")
    return resultat(m.client.post("/youtube/", headers={**MCP, "Authorization": f"Bearer {jeton}"},
                                  json=appel_mcp(outil, arguments)))


def ecritures(m) -> list[str]:
    return [methode for methode, adresse in m.google.requests if "/youtube/v3/" in adresse and methode != "GET"]


@pytest.mark.parametrize("nom", ["WL", "wl", "À regarder plus tard", "a regarder plus tard", "Watch later",
                                 "https://www.youtube.com/playlist?list=WL", f"https://www.youtube.com/watch?v={LEVAIN}&list=WL"])
@pytest.mark.parametrize("outil,autres", [("playlist_items", {}), ("playlist_add", {"video": SEIGLE}),
                                          ("playlist_remove", {"video": SEIGLE})])
def test_a_regarder_plus_tard_est_refusee_avec_sa_raison_sans_appel(m, nom, outil, autres):
    avant = len(m.google.requests)
    rendu = dedans(m, outil, playlist=nom, **autres)
    assert set(rendu) == {"error"}
    assert "YouTube" in rendu["error"] and "ferme" in rendu["error"]
    assert [a for _, a in m.google.requests[avant:] if "/youtube/v3/" in a] == []


@pytest.mark.parametrize("forme", [
    f"https://youtu.be/{LEVAIN}?si=abc", f"https://www.youtube.com/shorts/{LEVAIN}", f"https://youtube.com/watch?v={LEVAIN}&t=42s",
    f"https://m.youtube.com/watch?v={LEVAIN}", f"https://music.youtube.com/watch?v={LEVAIN}", LEVAIN])
def test_la_meme_video_est_reconnue_sous_ses_formes(m, forme):
    assert dedans(m, "playlist_add", playlist="PL-pain", video=LEVAIN)["status"] == "ajoutée"
    rendu = dedans(m, "playlist_add", playlist="PL-pain", video=forme)
    assert (rendu["status"], rendu["url"]) == ("déjà présente", url(LEVAIN))
    assert ecritures(m) == ["POST"]


@pytest.mark.parametrize("fausse", [
    "", "aaaaaaaaaa", "aaaaaaaaaaaa", f"https://exemple.test/watch?v={LEVAIN}", f"https://youtube.com.exemple.test/watch?v={LEVAIN}",
    f"https://youtube.com@exemple.test/watch?v={LEVAIN}", "https://www.youtube.com/channel/UCinvente"])
def test_ce_qui_n_est_pas_une_video_n_ecrit_rien(m, fausse):
    assert set(dedans(m, "playlist_add", playlist="PL-pain", video=fausse)) == {"error"}
    assert ecritures(m) == []


def test_non_repertoriee_si_on_le_demande_et_une_creation_mal_dite_n_ecrit_rien(m):
    assert dedans(m, "playlist_create", title="Cuisine", visibility="unlisted")["visibility"] == "unlisted"
    assert set(dedans(m, "playlist_create", title="")) == {"error"}
    assert set(dedans(m, "playlist_create", title="Cuisine", visibility="secrète")) == {"error"}
    assert ecritures(m) == ["POST"]


@pytest.mark.parametrize("nombre,suite", [(0, 0), (50, 0), (51, 1), (103, 53)])
def test_le_contenu_au_dela_de_cinquante_vient_par_la_page_suivante(m, nombre, suite):
    m.google.entries["PL-pain"] = [entry(f"E{n}", LEVAIN) for n in range(nombre)]
    premiere = dedans(m, "playlist_items", playlist="PL-pain")
    assert premiere["total"] == nombre
    assert [e["entry"] for e in premiere["items"]] == [f"E{n}" for n in range(min(nombre, 50))]
    if not suite:
        assert premiere["next_page"] is None
        return
    seconde = dedans(m, "playlist_items", playlist="PL-pain", page=premiere["next_page"])
    assert seconde["items"][0]["entry"] == "E50"
    assert seconde["items"][0]["position"] == 51
    assert len(seconde["items"]) == min(suite, 50)


def test_la_recherche_rend_dix_videos_au_plus_et_une_liste_vide(m):
    m.google.videos = {f"v{n:010d}": video(f"Levain {n}", "Fournil inventé") for n in range(14)}
    assert len(dedans(m, "video_search", words="levain")["videos"]) == 10
    assert dedans(m, "video_search", words="introuvable")["videos"] == []


def test_l_adresse_d_une_playlist_la_designe(m):
    rendu = dedans(m, "playlist_add", playlist="https://www.youtube.com/playlist?list=PL-pain", video=LEVAIN)
    assert rendu["status"] == "ajoutée"


@pytest.mark.parametrize("maintenant,heure,instant", [
    ((2027, 7, 15, 12, 0), "09:00", datetime(2027, 7, 16, 7, 0, tzinfo=UTC)),
    ((2027, 12, 15, 12, 0), "09:00", datetime(2027, 12, 16, 8, 0, tzinfo=UTC)),
    ((2027, 11, 3, 12, 0), "08:00", datetime(2027, 11, 4, 7, 0, tzinfo=UTC)),  # l'Europe a reculé, pas la Californie
])
def test_quota_du_jour_epuise_chaque_outil_dit_l_heure_de_son_retour(maison, monkeypatch, maintenant, heure, instant):
    monkeypatch.delenv("TZ", raising=False)
    maison.google.time = datetime(*maintenant, tzinfo=UTC).timestamp()
    maison.google.playlists["camille"] = [playlist("PL-pain", "Pain inventé")]
    maison.accorder()
    maison.google.quota_spent = maison.google.search_quota_spent = True
    for outil, arguments in SIX.items():
        rendu = dedans(maison, outil, **arguments)
        assert heure in rendu["error"], outil
        assert datetime.fromisoformat(rendu["retry_at"]) == instant, outil


def test_le_quota_des_recherches_epuise_les_listes_marchent_encore(m):
    m.google.search_quota_spent = True
    assert "retry_at" in dedans(m, "video_search", words="levain")
    assert dedans(m, "playlist_add", playlist="PL-pain", video=LEVAIN)["status"] == "ajoutée"
    assert dedans(m, "playlist_list")["total"] == 1


@pytest.mark.parametrize("outil,arguments,methode", [
    ("playlist_create", {"title": "Cuisine"}, "POST"),
    ("playlist_add", {"playlist": "PL-pain", "video": SEIGLE}, "POST"),
    ("playlist_remove", {"playlist": "PL-pain", "video": LEVAIN}, "DELETE")])
def test_une_ecriture_sans_reponse_n_est_pas_rejouee(m, outil, arguments, methode):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN)]
    m.google.unanswered_writes = True
    rendu = dedans(m, outil, **arguments)
    assert set(rendu) == {"error"}
    assert ("playlist_list" if outil == "playlist_create" else "appel") in rendu["error"]
    assert ecritures(m) == [methode]


def test_les_journaux_et_health_ne_disent_ni_titre_ni_mot_cherche_ni_adresse(m, caplog):
    caplog.set_level(logging.INFO)
    dedans(m, "playlist_list")
    dedans(m, "playlist_create", title="Titre-prive-liste")
    dedans(m, "playlist_add", playlist="PL-pain", video=url(LEVAIN))
    dedans(m, "playlist_items", playlist="PL-pain")
    dedans(m, "playlist_remove", playlist="PL-pain", video=LEVAIN)
    dedans(m, "video_search", words="mot-cherche-prive")
    m.google.quota_spent = m.google.search_quota_spent = True
    dedans(m, "video_search", words="mot-cherche-prive")
    dedans(m, "playlist_add", playlist="PL-pain", video=url(SEIGLE))
    vu = caplog.text + m.client.get("/health").text
    for prive in ("Titre-prive", "Chaine-privee", "mot-cherche-prive", "watch?v=", LEVAIN, SEIGLE,
                  "jeton-invente", "rafraichissement-youtube", "secret-invente"):
        assert prive not in vu, prive


def test_une_entree_et_une_video_a_la_fois_ou_aucune_ne_retirent_rien(m):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN)]
    assert set(dedans(m, "playlist_remove", playlist="PL-pain", entry="E1", video=LEVAIN)) == {"error"}
    assert set(dedans(m, "playlist_remove", playlist="PL-pain")) == {"error"}
    assert ecritures(m) == []


def test_un_compte_sans_chaine_est_dit_sans_adresse_a_ouvrir(m):
    m.google.no_channel.add("camille")
    rendu = dedans(m, "playlist_list")
    assert set(rendu) == {"error"}
    assert "youtube.com" in rendu["error"]
    assert "/youtube/enroll" not in rendu["error"]


def test_l_accord_tient_apres_le_jeton_d_acces_et_apres_un_redemarrage(m, monkeypatch):
    assert dedans(m, "playlist_list")["total"] == 1
    m.google.time += 7200
    assert dedans(m, "playlist_list")["total"] == 1
    with TestClient(create_app()) as client:
        m.client = client
        m.google.install(monkeypatch)  # la découverte des addons recharge leurs modules
        assert dedans(m, "playlist_list")["total"] == 1


def test_un_retour_apres_plus_de_dix_minutes_est_un_lien_expire(maison, monkeypatch):
    depart = maison.depart("camille")
    retour = maison.google.authorize(depart, "camille")
    maintenant = time.time
    with monkeypatch.context() as plus_tard:
        plus_tard.setattr(time, "time", lambda: maintenant() + 601)
        page = maison.navigateur("/youtube/callback", "camille", **retour)
    assert (page.status_code, carte(page.text)[0]) == (400, "Lien expiré")
    assert not maison.fiche("camille").exists()


# ---------- retrait par entrée : la playlist donnée est inconnue, ou d'autrui (B-12, AD-playlists-5) ----------

INCONNUE = r"inconnu|ne connaît pas"
D_AUTRUI = r"autrui|quelqu'un d'autre|un autre compte|pas la vôtre|pas à vous|pas les vôtres"


@pytest.mark.parametrize("qui,liste,entree,mots", [
    ("camille", "PL-inventee-nulle-part", "E-nulle-part", INCONNUE),  # rien n'existe
    ("camille", "PL-inventee-nulle-part", "E-2", INCONNUE),           # l'entrée est à elle, la playlist n'existe pas
    ("dominique", "PL-pain", "E-nulle-part", D_AUTRUI),              # la playlist est celle de Camille
    ("dominique", "PL-pain", "E-2", D_AUTRUI),                       # la playlist et l'entrée sont celles de Camille
], ids=["inconnue", "inconnue-entree-a-soi", "autrui", "autrui-et-son-entree"])
def test_un_retrait_par_entree_dit_la_playlist_inconnue_ou_d_autrui(lance, qui, liste, entree, mots):
    lance.accorder("camille")
    lance.accorder("dominique")
    rendu = lance.outil("playlist_remove", qui, playlist=liste, entry=entree)
    assert set(rendu) == {"error"}, rendu  # ni « absente », ni « retirée »
    assert re.search(mots, rendu["error"], re.I), rendu["error"]
    for jargon in ("playlistNotFound", "playlistItemsNotAccessible", "playlistItemNotFound", "403", "404"):
        assert jargon not in rendu["error"]
    # les mêmes mots que pour un retrait par vidéo dans cette playlist
    assert rendu == lance.outil("playlist_remove", qui, playlist=liste, video=LEVAIN)
    assert [e["entry"] for e in lance.outil("playlist_items", playlist="PL-pain")["items"]] == ["E-1", "E-2", "E-3"]


def test_un_retrait_d_une_entree_disparue_d_une_playlist_a_soi_est_absente(lance):
    lance.accorder()
    assert lance.outil("playlist_remove", playlist="PL-pain", entry="E-2")["status"] == "retirée"
    assert lance.outil("playlist_remove", playlist="PL-pain", entry="E-2")["status"] == "absente"
    assert lance.outil("playlist_remove", playlist="PL-pain", entry="E-nulle-part")["status"] == "absente"
    assert [e["entry"] for e in lance.outil("playlist_items", playlist="PL-pain")["items"]] == ["E-1", "E-3"]
