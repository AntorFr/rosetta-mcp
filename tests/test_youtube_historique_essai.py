"""L'essai de l'historique par le hub : `/youtube/history`, son accord et la connexion Google commune.

Google est simulé (`google_simule`) ; les attendus sont des littéraux.
"""
from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import archives_youtube
import pytest
from google_simule import api_error
from test_youtube import HOTE, cle, maison  # noqa: F401

from rosetta.addons import _youtube_export as export

RETOUR = f"{HOTE}/google/callback"
PORTEE_HISTORIQUE = "https://www.googleapis.com/auth/dataportability.myactivity.youtube"


@pytest.fixture
def m(maison):  # noqa: F811
    return maison


def adresse(m, chemin: str, nom: str = "camille") -> dict:
    reponse = m.navigateur(chemin, nom)
    assert reponse.status_code == 302, reponse.text
    return {k: v[0] for k, v in parse_qs(urlsplit(reponse.headers["location"]).query).items()}


def commencer(m, nom: str = "camille"):
    depart = m.navigateur("/youtube/history/enroll", nom).headers["location"]
    return m.navigateur("/google/callback", nom, **m.google.authorize(depart, nom))


def page(m, nom: str = "camille") -> str:
    reponse = m.navigateur("/youtube/history", nom)
    assert reponse.status_code == 200, reponse.text
    return reponse.text


def demandes(m) -> int:
    return sum(url.endswith("portabilityArchive:initiate") for _, url in m.google.requests)


def test_les_trois_accords_reviennent_a_la_meme_adresse_chacun_avec_sa_portee(m):
    gmail, playlists, historique = (adresse(m, c) for c in ("/google/enroll", "/youtube/enroll", "/youtube/history/enroll"))
    assert {gmail["redirect_uri"], playlists["redirect_uri"], historique["redirect_uri"]} == {RETOUR}
    assert {gmail["client_id"], playlists["client_id"], historique["client_id"]} == {"client-invente"}
    assert historique["scope"] == PORTEE_HISTORIQUE
    assert playlists["scope"] == "https://www.googleapis.com/auth/youtube"
    assert "youtube" not in gmail["scope"]
    assert all("include_granted_scopes" not in d for d in (gmail, playlists, historique))


def test_l_essai_va_jusqu_a_l_acces_ouvert_sans_montrer_un_titre(m):
    m.google.archives = [archives_youtube.archive("fr")]
    assert "Commencer l'essai" in page(m)
    retour = commencer(m)
    assert (retour.status_code, retour.headers["location"]) == (302, f"{HOTE}/youtube/history")
    assert "Export en préparation" in page(m)
    m.google.time += 1900
    texte = page(m)
    assert "Accès ouvert" in texte
    fiche = json.loads(m.fiche().read_text())
    assert fiche["trial"]["verdict"] == "ouvert"
    assert "youtube.com/watch" not in json.dumps(fiche["trial"])
    appels = len(m.google.requests)
    assert "Accès ouvert" in page(m)
    assert len(m.google.requests) == appels


def test_la_page_rechargee_ne_demande_qu_un_export_et_interroge_google_une_fois_par_minute(m):
    commencer(m)
    page(m)
    appels = len(m.google.requests)
    page(m)
    page(m)
    assert len(m.google.requests) == appels
    commencer(m)
    assert demandes(m) == 1


def test_les_deux_accords_youtube_cohabitent(m):
    m.accorder()
    commencer(m)
    assert set(json.loads(m.fiche().read_text())["grants"]) == {"playlists", "history"}
    assert m.liste()["playlists"]


@pytest.mark.parametrize("erreur, titre, mot", [
    (api_error(403, "PERMISSION_DENIED", "scope restreint"), "Accès refusé par Google", "scope restreint"),
    (api_error(403, "PERMISSION_DENIED", "API absente", reason="SERVICE_DISABLED"), "Sans verdict", "Data Portability API"),
    ((503, {}), "Sans verdict", "recommencer plus tard"),
])
def test_ce_que_google_repond_a_la_demande_devient_le_verdict(m, erreur, titre, mot):
    m.google.initiate_error = erreur
    commencer(m)
    texte = page(m)
    assert titre in texte and mot in texte and "Recommencer" in texte


def test_un_export_deja_demande_est_suivi(m):
    m.google.initiate_error = api_error(429, "RESOURCE_EXHAUSTED", "déjà", metadata={"previous_job_ids": "[export-ancien]"})
    commencer(m)
    assert json.loads(m.fiche().read_text())["trial"]["job"] == "export-ancien"
    assert demandes(m) == 1


def test_l_application_bloquee_est_un_refus_et_le_refus_de_la_personne_n_en_est_pas_un(m):
    m.google.consent = "declined"
    assert "Accord non donné" in commencer(m).text
    assert not m.fiche().exists()
    m.google.consent = "blocked"
    assert commencer(m).status_code == 302
    assert "Accès refusé par Google" in page(m)


def test_un_accord_pour_une_seule_fois_est_a_refaire(m):
    m.google.no_refresh_token = True
    retour = commencer(m)
    assert retour.status_code == 400 and "Durée à revoir" in retour.text
    assert "/youtube/history/enroll" in retour.text
    assert demandes(m) == 0


def test_un_ticket_ne_vaut_que_pour_son_usage_et_sa_personne(m):
    ticket = adresse(m, "/youtube/enroll")["state"].partition(".")[2]
    for etat in (f"youtube-history.{ticket}", f"youtube-inconnu.{ticket}", ticket):
        assert m.navigateur("/google/callback", "camille", code="x", state=etat).status_code == 400
    historique = adresse(m, "/youtube/history/enroll", "camille")["state"]
    assert m.navigateur("/google/callback", "dominique", code="x", state=historique).status_code == 403
    assert not m.fiche().exists()


def test_chacun_ne_voit_que_son_essai_et_sans_sso_rien(m):
    commencer(m, "camille")
    assert "Export en préparation" in page(m, "camille")
    assert "Export en préparation" not in page(m, "dominique")
    assert m.navigateur("/youtube/history", None).status_code == 403


def test_une_lecture_qui_a_tue_le_hub_n_est_pas_recommencee(m, monkeypatch):
    m.google.archives = [archives_youtube.archive("fr")]
    commencer(m)
    fiche = json.loads(m.fiche().read_text())
    fiche["trial"]["reading"] = True  # ce que laisse un hub tué pendant la lecture
    m.fiche().write_text(json.dumps(fiche))
    m.google.time += 1900
    texte = page(m)
    assert "Accès ouvert" in texte and "déjà été interrompue" in texte
    assert not any("storage.googleapis.com" in url for _, url in m.google.requests)


def test_un_stockage_en_panne_se_relit_a_la_visite_suivante(m, monkeypatch):
    m.google.archives = [archives_youtube.archive("fr")]
    commencer(m)
    m.google.time += 1900

    async def panne(_adresses):
        raise export.Unreachable

    with monkeypatch.context() as coupure:
        coupure.setattr(export, "download", panne)
        assert "Export en préparation" in page(m)
    m.google.time += 120
    assert "déjà été interrompue" not in page(m)
    assert "Accès ouvert" in page(m)
