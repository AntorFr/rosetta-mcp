"""La connexion Google commune, feature assemblée : P-6 (étapes 1 à 3), P-7, P-8 (étape 1), E-1 et E-2.

Écrit depuis la fiche `rosetta-youtube-connexion`, `docs/parcours.md` et `docs/ecrans.md`. Google est
simulé ; le hub, ses jetons, ses routes et son magasin sont les vrais. Les attendus sont des littéraux.
"""
# ruff: noqa: F811 - les fixtures viennent de `test_youtube` et `test_youtube_playlists_ensemble`
from __future__ import annotations

import asyncio
import html
import json
import re
import sys
from urllib.parse import parse_qs, urlsplit

import archives_youtube
import httpx
import pytest
from google_simule import api_error
from starlette.testclient import TestClient
from test_youtube import HOTE, cle, maison  # noqa: F401
from test_youtube_playlists_ensemble import carte, lance  # noqa: F401

from rosetta.addons import _google_oauth, google
from rosetta.main import create_app

RETOUR = "/google/callback"
DEPART_ESSAI = f"{HOTE}/youtube/history/enroll"


# ---------- la connexion prêtée, au hub lancé ----------

def test_les_deux_accords_youtube_partent_du_client_de_la_maison_et_cohabitent(lance):
    vus = {}
    with lance.navigateur("camille") as nav:
        for usage, depart in (("playlists", "/youtube/enroll"), ("historique", "/youtube/history/enroll")):
            accord = nav.get(depart)
            assert accord.status_code == 302, accord.text
            demande = {k: v[0] for k, v in parse_qs(urlsplit(accord.headers["location"]).query).items()}
            page = nav.get(accord.headers["location"])
            liens = {t: html.unescape(h) for h, t in re.findall(r'<a href="([^"]*)">([^<]*)</a>', page.text)}
            assert urlsplit(liens["Accepter"]).path == RETOUR
            nav.get(liens["Accepter"])
            vus[usage] = demande
        essai = nav.get("/youtube/history")
    for demande in vus.values():
        assert demande["client_id"] == "client-invente.apps.example"
        assert demande["redirect_uri"] == f"{lance.base}/google/callback"
        assert "include_granted_scopes" not in demande
    assert vus["playlists"]["scope"] == "https://www.googleapis.com/auth/youtube"
    assert vus["historique"]["scope"] == "https://www.googleapis.com/auth/dataportability.myactivity.youtube"
    assert carte(essai.text)[0] == "Export en préparation"
    # L'accord de l'historique, donné après, ne prend pas la place de celui des playlists.
    assert lance.outil("playlist_list")["total"] == 53


# ---------- l'essai depuis le hub, à sa porte ----------

def depart(m, qui: str = "camille") -> str:
    reponse = m.navigateur("/youtube/history/enroll", qui)
    assert reponse.status_code == 302, reponse.text
    return reponse.headers["location"]


def retour(m, qui: str = "camille", **remplace):
    parametres = m.google.authorize(depart(m, qui), qui)
    return m.navigateur(RETOUR, qui, **{**parametres, **remplace})


def essai(m) -> tuple[str, str, str]:
    """Titre et texte de E-2, et la page entière."""
    page = m.navigateur("/youtube/history", "camille")
    assert page.status_code == 200, page.text
    titre = html.unescape(re.search(r"<h2>(.*?)</h2>", page.text, re.S).group(1)).strip()
    corps = re.search(r'<div class="card">(.*)', page.text, re.S).group(1)
    return titre, html.unescape(re.sub(r"<[^>]+>", "\n", corps)), page.text


def lien_recommencer(page: str) -> list[tuple[str, str]]:
    return [(h, html.unescape(t)) for h, t in re.findall(r'<a href="([^"]*)"[^>]*>(.*?)</a>', page)]


def a_la_place(m, monkeypatch, fragment: str, reponse):
    """Le faux Google, sauf pour les appels dont l'adresse contient `fragment`."""
    export = sys.modules["rosetta.addons._youtube_export"]

    def repond(requete):
        return reponse(requete) if fragment in str(requete.url) else m.google.handle(requete)

    monkeypatch.setattr(export, "_transport", httpx.MockTransport(repond))


def sans_reponse(requete):
    raise httpx.ConnectError("coupure inventée", request=requete)


def verdict_sans(m, titre_attendu: str, phrase: str):
    titre, texte, page = essai(m)
    assert titre == titre_attendu, texte
    assert phrase in texte, texte
    assert lien_recommencer(page) == [(DEPART_ESSAI, "Recommencer l'essai")]


def test_sans_reponse_a_la_demande(maison, monkeypatch):
    a_la_place(maison, monkeypatch, "portabilityArchive:initiate", sans_reponse)
    assert retour(maison).status_code == 302
    verdict_sans(maison, "Sans verdict", "Google n'a pas répondu à la demande d'export : recommencer plus tard.")
    assert "Mots de Google" not in essai(maison)[1]


DEMANDE = {
    "api-non-activee": (api_error(403, "PERMISSION_DENIED", "API inventee fermee.", reason="SERVICE_DISABLED"),
                        "La « Data Portability API » n'est pas activée dans le projet Google : l'activer, puis recommencer."),
    "portee-absente": (api_error(403, "PERMISSION_DENIED", "Portee inventee.", reason="ACCESS_TOKEN_SCOPE_INSUFFICIENT"),
                       "L'accord ne porte pas sur l'historique : recommencer en cochant sa case."),
    "deja-demande-sans-numero": (api_error(429, "RESOURCE_EXHAUSTED", "Quota invente."),
                                 "Un export a déjà été demandé depuis moins de 24 h : recommencer demain."),
    "autre": (api_error(400, "INVALID_ARGUMENT", "Demande inventee."),
              "Mots de Google : INVALID_ARGUMENT — Demande inventee."),
}


@pytest.mark.parametrize("cas", list(DEMANDE))
def test_la_demande_d_export_en_echec_dit_sa_cause_sans_parler_de_refus(maison, cas):
    erreur, phrase = DEMANDE[cas]
    maison.google.initiate_error = erreur
    assert retour(maison).status_code == 302
    verdict_sans(maison, "Sans verdict", phrase)
    assert f"Mots de Google : {erreur[1]['error']['status']} — {erreur[1]['error']['message']}" in essai(maison)[1]


def test_un_numero_d_export_de_forme_inattendue(maison, monkeypatch):
    a_la_place(maison, monkeypatch, "portabilityArchive:initiate",
               lambda requete: httpx.Response(200, json={"archiveJobId": "../autre chose"}))
    assert retour(maison).status_code == 302
    verdict_sans(maison, "Sans verdict", "Google a rendu un numéro d'export d'une forme inattendue.")


def test_un_export_en_echec_apres_ses_relances(maison):
    maison.google.failures = 10
    assert retour(maison).status_code == 302
    for _ in range(6):
        maison.google.time += 1900
        if essai(maison)[0] != "Export en préparation":
            break
    verdict_sans(maison, "Sans verdict", "L'export a échoué ou a été annulé chez Google : recommencer après 24 h.")


def test_un_accord_retire_pendant_l_export(maison):
    assert retour(maison).status_code == 302
    maison.google.withdrawn.add("rafraichissement-youtube-1")
    maison.google.time += 4000
    verdict_sans(maison, "Sans verdict", "L'accord a été retiré ou a expiré : recommencer.")


def test_sans_verdict_l_essai_se_recommence(maison):
    maison.google.initiate_error = api_error(400, "INVALID_ARGUMENT", "Panne inventee.")
    assert retour(maison).status_code == 302
    assert essai(maison)[0] == "Sans verdict"
    maison.google.initiate_error = None
    assert retour(maison).status_code == 302
    titre, texte, _ = essai(maison)
    assert titre == "Export en préparation", texte
    assert "Panne inventee" not in texte


def test_un_export_de_moins_de_24_h_est_suivi_sans_heure_de_depart(maison):
    maison.google.jobs["export-d-avant"] = maison.google.time - 3600
    maison.google.export_seconds = 7200
    maison.google.initiate_error = api_error(429, "RESOURCE_EXHAUSTED", "Quota invente.",
                                             metadata={"previous_job_ids": "export-d-avant"})
    assert retour(maison).status_code == 302
    titre, texte, _ = essai(maison)
    assert titre == "Export en préparation", texte
    assert "Google prépare l'export. Cela peut prendre plusieurs heures." in texte
    maison.google.export_seconds = 0
    maison.google.time += 120
    assert essai(maison)[0] == "Accès ouvert"


def test_l_export_en_cours_reste_dit_si_google_ne_repond_plus(maison, monkeypatch):
    assert retour(maison).status_code == 302
    a_la_place(maison, monkeypatch, "googleapis.com", sans_reponse)
    maison.google.time += 4000
    assert essai(maison)[0] == "Export en préparation"


# ---------- accès ouvert, archive sans résumé complet ----------

STOCKAGE = "https://storage.googleapis.com/invente/0"


@pytest.mark.parametrize("adresses, cle_attendue", [
    ([], "none"),
    (["http://storage.googleapis.com/invente/0"], "address"),
    (["https://ailleurs.example/invente"], "host"),
], ids=["aucune", "adresse", "hote"])
def test_archive_non_recue_dit_sa_raison(maison, adresses, cle_attendue):
    maison.google.urls = adresses
    assert retour(maison).status_code == 302
    maison.google.time += 45 * 60
    titre, texte, _ = essai(maison)
    assert titre == "Accès ouvert", texte
    assert "Export prêt, au plus 45 min après la demande." in texte, texte
    assert f"Archive non reçue ({cle_attendue})." in texte, texte
    assert "ailleurs.example" not in texte and "storage.googleapis.com" not in texte


def test_archive_refusee_par_le_stockage_dit_le_statut(maison, monkeypatch):
    maison.google.archives = [archives_youtube.archive("fr")]
    assert retour(maison).status_code == 302
    a_la_place(maison, monkeypatch, "storage.googleapis.com", lambda requete: httpx.Response(403))
    maison.google.time += 45 * 60
    titre, texte, _ = essai(maison)
    assert titre == "Accès ouvert", texte
    assert "Archive non reçue (refused, HTTP 403)." in texte, texte


def test_archive_au_dela_de_la_limite_de_reception(maison, monkeypatch):
    maison.google.archives = [archives_youtube.archive("fr")]
    assert retour(maison).status_code == 302
    monkeypatch.setattr(sys.modules["rosetta.addons._youtube_export"], "MAX_RECEIVED_BYTES", 10)
    maison.google.time += 45 * 60
    titre, texte, _ = essai(maison)
    assert titre == "Accès ouvert", texte
    assert "Archive non reçue (too_large)." in texte, texte


def test_archive_recue_mais_dont_la_lecture_echoue_dit_la_seule_sorte_d_erreur(maison, monkeypatch):
    maison.google.archives = [archives_youtube.archive("fr")]
    assert retour(maison).status_code == 302

    def casse(archives):
        raise MemoryError("Coque numéro 1")

    monkeypatch.setattr(sys.modules["rosetta.addons._youtube_trial"], "summarize", casse)
    maison.google.time += 45 * 60
    titre, texte, _ = essai(maison)
    assert titre == "Accès ouvert", texte
    assert "Archive reçue, non lue (MemoryError)." in texte, texte
    assert "Coque" not in texte


@pytest.mark.parametrize("archive, phrase", [
    (archives_youtube.html_archive("fr"), "Archive au format HTML, et non JSON : son activité n'est pas lue."),
    (archives_youtube.archive("fr")[:200], "Archive illisible : tronquée ou abîmée."),
    (b"\x89PNG\r\n\x1a\n" + b"x" * 64, "Archive d'un type inconnu : ni ZIP ni JSON."),
    (archives_youtube.zipped({"notes/lisez-moi.txt": b"rien"}), "Aucun fichier d'activité reconnu dans l'archive."),
], ids=["html", "abimee", "inconnue", "sans-activite"])
def test_archive_qui_n_est_pas_une_activite_lisible_dit_pourquoi(maison, archive, phrase):
    maison.google.archives = [archive]
    assert retour(maison).status_code == 302
    maison.google.time += 125 * 60
    titre, texte, _ = essai(maison)
    assert titre == "Accès ouvert", texte
    assert "Export prêt, au plus 2 h 05 après la demande." in texte, texte
    assert phrase in texte and "Format : " in texte, texte


# ---------- les autres retours de l'accord d'historique : E-1, et aucun essai écrit ----------

REFUS = ("Accord non donné", "Rien n'a été changé. Pour ouvrir l'accès, accepter sur la page de Google, en cochant "
         "la case si elle s'affiche.")
DUREE = ("Durée à revoir", "Google n'a ouvert l'accès que pour une fois. Choisir « 180 jours » la prochaine fois.")


@pytest.mark.parametrize("reglage, code, attendu", [
    ({"consent": "declined"}, 400, REFUS),
    ({"consent": "without_box"}, 400, REFUS),
    ({"no_refresh_token": True}, 400, DUREE),
    ({"token_error": (400, {"error": "invalid_scope", "error_description": "invente"})}, 502,
     ("Google n'a pas répondu comme prévu", "Rien n'a été changé. Réessayer plus tard. Code : invalid_scope.")),
], ids=["decline", "case-non-cochee", "une-seule-fois", "echange-refuse"])
def test_un_accord_d_historique_rate_montre_e1_sans_essai_et_garde_l_accord_d_avant(maison, reglage, code, attendu):
    assert retour(maison).status_code == 302
    avant = json.loads(maison.fiche().read_text())
    for nom, valeur in reglage.items():
        setattr(maison.google, nom, valeur)
    page = retour(maison)
    assert (page.status_code, carte(page.text)) == (code, attendu), page.text
    assert "<h1>Rosetta · YouTube</h1>" in page.text
    if code == 400:
        assert f'href="{DEPART_ESSAI}"' in page.text
    assert json.loads(maison.fiche().read_text()) == avant


# ---------- qui voit l'essai ----------

def test_l_essai_ne_se_montre_qu_a_sa_personne_et_derriere_le_sso(maison):
    assert retour(maison).status_code == 302
    autre = maison.navigateur("/youtube/history", "dominique")
    assert autre.status_code == 200
    assert carte(autre.text)[0] == "Essai de l'historique"
    for chemin in ("/youtube/history", "/youtube/history/enroll"):
        page = maison.navigateur(chemin, None)
        assert (page.status_code, carte(page.text)[1]) == (
            403, "Cette page passe par le SSO de la maison — pas par la porte de service."), chemin
        assert "Export en préparation" not in page.text


@pytest.mark.parametrize("cas, code, attendu", [
    ("autre-personne", 403, ("Accès refusé", "Ce retour n'appartient pas à la personne connectée.")),
    ("client-absent", 500, ("Configuration absente",
                            "Le client Google de la maison n'est pas installé : c'est à l'administrateur de le faire.")),
])
def test_un_retour_d_historique_qui_ne_peut_aboutir_n_ecrit_aucun_essai(maison, cas, code, attendu):
    parametres = maison.google.authorize(depart(maison), "camille")
    qui = "dominique" if cas == "autre-personne" else "camille"
    if cas == "client-absent":
        (maison.dossier / "google" / "client_secret.json").unlink()
    page = maison.navigateur(RETOUR, qui, **parametres)
    assert (page.status_code, carte(page.text)) == (code, attendu), page.text
    assert list(maison.dossier.glob("users/*.json")) == []
    assert maison.google.requests == []


# ---------- AD-9 : `google` emprunte la connexion au même endroit que les autres ----------

def test_google_suit_le_fichier_client_et_le_retour_de_la_connexion_commune(monkeypatch, tmp_path):
    """On déplace le retour et on change le client du côté de `_google_oauth` : l'addon `google` suit,
    au départ de l'accord, à l'échange du code et au rafraîchissement. Les anciennes valeurs restent
    posées sur le disque et dans l'environnement : un `google` qui les relit de son côté les enverrait."""
    (tmp_path / "client_secret.json").write_text(
        json.dumps({"web": {"client_id": "client-du-disque", "client_secret": "secret-du-disque"}}))
    for name, value in {"ROSETTA_AUTH": "oidc", "ROSETTA_ISSUER": "https://sso.exemple.test",
                        "ROSETTA_EXTERNAL_URL": HOTE, "ROSETTA_GOOGLE_DATA": str(tmp_path)}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("ROSETTA_ADDONS", raising=False)
    monkeypatch.setattr(_google_oauth, "CALLBACK", "/google/retour-deplace")
    monkeypatch.setattr(_google_oauth, "oauth_client",
                        lambda: {"client_id": "client-commun", "client_secret": "secret-commun"})
    echanges = []

    def faux_google(requete):
        echanges.append({k: v[0] for k, v in parse_qs(requete.content.decode()).items()})
        return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600})

    camille = {"Remote-User": "camille"}
    with TestClient(create_app()) as client:
        # Après `create_app`, qui recharge les addons : posé avant, le faux Google serait effacé.
        monkeypatch.setattr(google, "_transport", httpx.MockTransport(faux_google))
        monkeypatch.setattr(google, "_token_cache", {})
        depart = client.get("/google/enroll", headers=camille, follow_redirects=False)
        assert depart.status_code == 302, depart.text
        demande = {k: v[0] for k, v in parse_qs(urlsplit(depart.headers["location"]).query).items()}
        retour = client.get("/google/callback", params={"code": "abc", "state": demande["state"]}, headers=camille)
        assert retour.status_code == 200, retour.text
    assert asyncio.run(google._access_token("camille")) == "at"

    deplace = f"{HOTE}/google/retour-deplace"
    assert (demande["client_id"], demande["redirect_uri"]) == ("client-commun", deplace)
    code, rafraichi = echanges
    assert (code["grant_type"], code["client_id"], code["client_secret"], code["redirect_uri"]) == (
        "authorization_code", "client-commun", "secret-commun", deplace)
    assert (rafraichi["grant_type"], rafraichi["client_id"], rafraichi["client_secret"]) == (
        "refresh_token", "client-commun", "secret-commun")
