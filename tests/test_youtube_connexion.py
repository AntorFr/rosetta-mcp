"""La connexion Google commune à `google`, aux playlists et à l'historique (AD-9, AD-connexion-1).

Écrit depuis le critère de la tâche `rosetta-youtube-connexion-reprise`. Google est simulé ; les
attendus sont des littéraux.
"""
from __future__ import annotations

import json
import logging
import sys
import time
from urllib.parse import parse_qs, urlsplit

import archives_youtube
import httpx
import pytest
from google_simule import api_error
from test_youtube import HOTE, cle, maison  # noqa: F401

DEPARTS = {"google": "/google/enroll", "youtube-playlists": "/youtube/enroll",
           "youtube-history": "/youtube/history/enroll"}


@pytest.fixture
def m(maison, monkeypatch):  # noqa: F811
    """La maison, avec en plus le Google simulé de l'addon `google` ; ses appels sont comptés."""
    maison.echanges_google = []

    def repond(request):
        maison.echanges_google.append(str(request.url))
        return httpx.Response(200, json={"access_token": "acces-gmail", "refresh_token": "lasting-gmail", "scope": ""})

    monkeypatch.setattr(sys.modules["rosetta.addons.google"], "_transport", httpx.MockTransport(repond))
    return maison


def depart(m, usage: str, nom: str = "camille") -> str:
    reponse = m.navigateur(DEPARTS[usage], nom)
    assert reponse.status_code == 302, reponse.text
    return reponse.headers["location"]


def retour_de(m, usage: str, nom: str = "camille") -> dict:
    """Ce que Google renvoie à `/google/callback` après l'accord de cet usage."""
    adresse = depart(m, usage, nom)
    if usage == "google":
        return {"code": "code-gmail", "state": parse_qs(urlsplit(adresse).query)["state"][0]}
    return m.google.authorize(adresse, nom)


def ecrit(m) -> dict:
    """Tout ce que les addons ont écrit, clés de signature mises à part (créées au premier ticket)."""
    return {str(p.relative_to(m.dossier)): p.read_bytes() for p in m.dossier.rglob("*")
            if p.is_file() and p.name not in ("state.key", "client_secret.json")}


def faux_noms(usage: str, etat: str) -> list[str]:
    ticket = etat if usage == "google" else etat.removeprefix(f"{usage}.")
    assert usage == "google" or ticket != etat
    autres = [f"{nom}.{ticket}" for nom in ("youtube-playlists", "youtube-history") if nom != usage]
    inconnus = [f"{nom}.{ticket}" for nom in ("inconnu", "google", "youtube", "", "!!!")]
    nu = [] if usage == "google" else [ticket]  # nom ôté ; celui de `google` n'en porte pas
    return autres + inconnus + nu


@pytest.mark.parametrize("usage", list(DEPARTS))
def test_un_ticket_sous_un_autre_nom_est_refuse_sans_rien_ecrire_et_sert_encore(m, usage):
    retour = retour_de(m, usage)
    avant = ecrit(m)
    for etat in faux_noms(usage, retour["state"]):
        page = m.navigateur("/google/callback", "camille", code=retour["code"], state=etat)
        assert page.status_code == 400, (etat, page.status_code, page.text)
        assert ecrit(m) == avant, etat
    assert m.google.requests == [] and m.echanges_google == []
    bon = m.navigateur("/google/callback", "camille", **retour)
    assert bon.status_code == (302 if usage == "youtube-history" else 200), bon.text
    assert ecrit(m) != avant


def test_l_enrolement_google_aboutit_a_cote_de_youtube(m):
    page = m.navigateur("/google/callback", "camille", **retour_de(m, "google"))
    assert page.status_code == 200 and "Compte enrôlé" in page.text
    assert json.loads((m.dossier / "google" / "users" / "camille.json").read_text())["refresh_token"] == "lasting-gmail"
    assert m.google.requests == []  # rien n'est parti vers le Google de youtube
    assert not m.fiche().exists()


def test_l_ancien_retour_de_youtube_ne_mene_plus_a_aucun_accord(m):
    retour = retour_de(m, "youtube-playlists")
    ticket = retour["state"].partition(".")[2]
    for etat in (retour["state"], ticket):
        assert m.navigateur("/youtube/callback", "camille", code=retour["code"], state=etat).status_code == 401
    assert not m.fiche().exists()
    assert m.google.requests == []


def test_le_fichier_client_propre_a_youtube_n_est_plus_lu(m):
    (m.dossier / "google" / "client_secret.json").rename(m.dossier / "client_secret.json")
    reponse = m.liste()
    assert "non provisionné" in reponse["error"]
    for chemin in ("/youtube/enroll", "/youtube/history/enroll"):
        page = m.navigateur(chemin, "camille")
        assert page.status_code == 500, chemin
        assert "Le client Google de la maison n" in page.text
    # E-2 sans essai se montre sans fichier client ; son lien mène à « Configuration absente ».
    page = m.navigateur("/youtube/history", "camille")
    assert page.status_code == 200 and "Essai de l'historique" in page.text
    assert f'href="{HOTE}/youtube/history/enroll"' in page.text


def test_une_autre_erreur_de_google_au_retour_n_est_pas_un_verdict(m):
    etat = retour_de(m, "youtube-history")["state"]
    page = m.navigateur("/google/callback", "camille", state=etat, error="server_error")
    assert page.status_code == 502 and "Accord non donné" not in page.text and ">server_error</span>" in page.text
    assert not m.fiche().exists()


def test_le_refus_est_ecrit_pour_la_personne_meme_si_le_ticket_expire_entre_temps(m, monkeypatch):
    youtube = sys.modules["rosetta.addons.youtube"]
    etat = retour_de(m, "youtube-history")["state"]
    consume = youtube._HISTORY.consume
    maintenant = time.time

    def puis_le_temps_passe(ticket):
        servi = consume(ticket)
        monkeypatch.setattr(time, "time", lambda: maintenant() + 700)
        return servi

    monkeypatch.setattr(youtube, "_HISTORY", youtube._HISTORY._replace(consume=puis_le_temps_passe))
    page = m.navigateur("/google/callback", "camille", state=etat, error="admin_policy_enforced")
    assert page.status_code == 302
    assert [p.name for p in (m.dossier / "users").iterdir()] == ["camille.json"]
    essai = json.loads(m.fiche().read_text())["trial"]
    assert (essai["verdict"], essai["lines"]) == ("refusé", ["Mots de Google : admin_policy_enforced"])


# ---------- ni titre, ni adresse, ni jeton (AD-essai-7) ----------

INTERDITS = ("Coque numéro", "Réclame inventée", "Chanson inventée", "Voile inventée", "Atelier Inventé",
             "youtube.com/", "youtu.be/", "storage.googleapis.com", "jeton-invente", "rafraichissement-youtube",
             "secret-invente")
# Les mots de Google, s'ils citent un jeton et des adresses.
BAVARD = ("refus de jeton-invente-1 et rafraichissement-youtube-1 sur https://www.youtube.com/watch?v=inv00000001 "
          "puis youtu.be/inv00000002 et https://storage.googleapis.com/seau/0?signature=abc")


def essai(m, nom: str = "camille") -> None:
    assert m.navigateur("/google/callback", nom, **retour_de(m, "youtube-history", nom)).status_code == 302


def sans_rien_de_prive(m, caplog, titre: str) -> None:
    page = m.navigateur("/youtube/history", "camille")
    assert page.status_code == 200 and titre in page.text
    fiche = json.dumps(json.loads(m.fiche().read_text())["trial"], ensure_ascii=False)
    journaux = "\n".join(f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records)
    for interdit in INTERDITS:
        assert interdit not in page.text, f"page : {interdit}"
        assert interdit not in fiche, f"fiche : {interdit}"
        assert interdit not in journaux, f"journaux : {interdit}"


@pytest.mark.parametrize("cas", ["ouvert", "archive-non-recue", "refus-a-la-demande", "refus-au-suivi"])
def test_ni_titre_ni_adresse_ni_jeton_dans_la_page_la_fiche_et_les_journaux(m, caplog, cas):
    caplog.set_level(logging.INFO)
    m.google.archives = [archives_youtube.archive("fr")]
    if cas == "refus-a-la-demande":
        m.google.initiate_error = api_error(403, "PERMISSION_DENIED", BAVARD)
    if cas == "archive-non-recue":
        m.google.redirect = "https://www.youtube.com/watch?v=inv00000003"
    essai(m)
    if cas == "refus-au-suivi":
        # Au suivi, l'appel porte un jeton neuf : c'est celui-là que Google pourrait citer.
        m.google.state_error = api_error(403, "PERMISSION_DENIED", BAVARD.replace("jeton-invente-1", "jeton-invente-2"))
    m.google.time += 1900
    titre = {"ouvert": "Accès ouvert", "archive-non-recue": "Archive non reçue (redirect",
             "refus-a-la-demande": "Accès refusé par Google", "refus-au-suivi": "Sans verdict"}[cas]
    sans_rien_de_prive(m, caplog, titre)
    if cas == "ouvert":
        assert any("storage.googleapis.com" in url for _, url in m.google.requests)  # l'archive a bien été lue
        assert "Visionnages estimés : " in m.navigateur("/youtube/history", "camille").text
    if cas.startswith("refus"):
        assert "Mots de Google : PERMISSION_DENIED — refus de [masqué]" in m.navigateur("/youtube/history", "camille").text


def test_la_page_d_un_export_en_cours_se_relit_seule(m):
    essai(m)
    page = m.navigateur("/youtube/history", "camille")
    assert "Export en préparation" in page.text
    assert page.headers["refresh"] == "300"
