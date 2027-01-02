"""`youtube` : `playlist_items`, `playlist_create`, `playlist_add`, `playlist_remove` et `video_search`.

Écrit depuis le critère de la tâche `rosetta-youtube-playlists-outils` et AD-playlists-2, 4, 5 et 6, par
les outils du hub contre le Google simulé (qui accepte les doubles). Les attendus sont des littéraux.
"""
# ruff: noqa: F811 - les fixtures viennent de `test_youtube`
from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime

import httpx
import pytest
from google_simule import api_error, entry, playlist, video, youtube_error
from test_youtube import ADRESSE, MCP, SUJETS, cle, hub_simule, maison  # noqa: F401

from rosetta.addons import _youtube_export as export

LEVAIN, SEIGLE, RETIREE = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"


def url(identifiant: str) -> str:
    return f"https://www.youtube.com/watch?v={identifiant}"


ECRITURES = {"playlist_create", "playlist_add", "playlist_remove"}
# Un appel valide de chacun des six outils.
SIX = {
    "playlist_list": {},
    "playlist_items": {"playlist": "PL-pain"},
    "playlist_create": {"title": "Cuisine inventée"},
    "playlist_add": {"playlist": "PL-pain", "video": SEIGLE},
    "playlist_remove": {"playlist": "PL-pain", "video": LEVAIN},
    "video_search": {"words": "levain"},
}


@pytest.fixture
def m(maison):
    google = maison.google
    google.playlists["camille"] = [playlist("PL-pain", "Pain inventé", "private", 0),
                                   playlist("PL-voile", "Voile inventée", "private", 0)]
    google.videos = {LEVAIN: video("Le levain & l'eau", "Fournil inventé"),
                     SEIGLE: video("Pain de seigle", "Meunier inventé")}
    google.entries = {"PL-pain": [], "PL-voile": []}
    maison.accorder()
    return maison


def http(m, outil: str, jeton: str, arguments: dict):
    return m.client.post("/youtube/", headers={**MCP, "Authorization": f"Bearer {jeton}"}, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": outil, "arguments": arguments}})


def appel(m, outil: str, nom: str = "camille", **arguments) -> dict:
    reponse = http(m, outil, m.jeton(SUJETS[nom], nom), arguments)
    assert reponse.status_code == 200, reponse.text
    texte = reponse.text
    if texte.startswith(("event:", "data:")):
        texte = next(line[5:] for line in texte.splitlines() if line.startswith("data:"))
    resultat = json.loads(texte)["result"]
    assert not resultat.get("isError"), resultat
    return json.loads(resultat["content"][0]["text"])


def videos_de(m, playlist_id: str = "PL-pain") -> list[str]:
    return [e["url"] for e in appel(m, "playlist_items", playlist=playlist_id)["items"]]


def methodes(m) -> list[str]:
    return [methode for methode, adresse in m.google.requests if "/youtube/v3/" in adresse]


# ---------- le parcours ----------

def test_creer_chercher_ajouter_rajouter_retirer(m):
    cree = appel(m, "playlist_create", title="Cuisine inventée")
    assert cree == {"id": "PL-neuve-1", "title": "Cuisine inventée", "visibility": "private", "count": 0}
    assert appel(m, "playlist_items", playlist="PL-neuve-1") == {"items": [], "total": 0, "next_page": None}

    trouvees = appel(m, "video_search", words="levain")
    assert trouvees == {"videos": [{"url": url(LEVAIN), "title": "Le levain & l'eau", "channel": "Fournil inventé",
                                    "published": "2025-11-02T08:00:00Z"}]}
    premiere = appel(m, "playlist_add", playlist="PL-neuve-1", video=trouvees["videos"][0]["url"])
    assert (premiere["status"], premiere["url"], premiere["title"]) == ("ajoutée", url(LEVAIN), "Le levain & l'eau")
    appel(m, "playlist_add", playlist="PL-neuve-1", video=SEIGLE)
    attendu = [
        {"entry": premiere["entry"], "position": 1, "url": url(LEVAIN), "title": "Le levain & l'eau",
         "channel": "Fournil inventé"},
        {"entry": "entree-neuve-3", "position": 2, "url": url(SEIGLE), "title": "Pain de seigle",
         "channel": "Meunier inventé"},
    ]
    assert appel(m, "playlist_items", playlist="PL-neuve-1")["items"] == attendu

    encore = appel(m, "playlist_add", playlist="PL-neuve-1", video=LEVAIN)
    assert (encore["status"], encore["entry"]) == ("déjà présente", premiere["entry"])
    assert appel(m, "playlist_items", playlist="PL-neuve-1")["items"] == attendu

    retrait = appel(m, "playlist_remove", playlist="PL-neuve-1", video=url(LEVAIN))
    assert (retrait["status"], retrait["entry"], retrait["url"]) == ("retirée", premiere["entry"], url(LEVAIN))
    assert videos_de(m, "PL-neuve-1") == [url(SEIGLE)]
    assert appel(m, "playlist_remove", playlist="PL-neuve-1", video=LEVAIN)["status"] == "absente"
    assert appel(m, "playlist_remove", playlist="PL-neuve-1", entry=premiere["entry"])["status"] == "absente"


@pytest.mark.parametrize("visibilite", ["unlisted", "public", "private"])
def test_la_visibilite_demandee_est_posee(m, visibilite):
    cree = appel(m, "playlist_create", title="Cuisine inventée", description="Des recettes", visibility=visibilite)
    assert cree["visibility"] == visibilite
    faite = m.google.playlists["camille"][-1]
    assert faite["status"]["privacyStatus"] == visibilite
    assert faite["snippet"]["description"] == "Des recettes"


@pytest.mark.parametrize("arguments", [{"title": "  "}, {"title": "X", "visibility": "secret"}])
def test_une_creation_mal_dite_n_ecrit_rien(m, arguments):
    assert "error" in appel(m, "playlist_create", **arguments)
    assert "POST" not in methodes(m)


@pytest.mark.parametrize("forme", [
    LEVAIN, f"  {LEVAIN} ", f"https://youtu.be/{LEVAIN}", f"youtu.be/{LEVAIN}?t=12",
    f"https://www.youtube.com/shorts/{LEVAIN}", f"https://youtube.com/shorts/{LEVAIN}/?feature=share",
    f"https://m.youtube.com/watch?v={LEVAIN}&list=PL-x", f"https://music.youtube.com/watch?v={LEVAIN}",
    f"https://www.youtube.com/live/{LEVAIN}", f"https://www.youtube.com/embed/{LEVAIN}",
])
def test_la_meme_video_est_reconnue_sous_toutes_ses_formes(m, forme):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN)]
    reponse = appel(m, "playlist_add", playlist="PL-pain", video=forme)
    assert reponse == {"status": "déjà présente", "entry": "E1", "url": url(LEVAIN), "title": "Le levain & l'eau"}
    assert appel(m, "playlist_remove", playlist="PL-pain", video=forme)["status"] == "retirée"
    assert videos_de(m) == []


@pytest.mark.parametrize("fausse", [
    "", "levain", "aaaaaaaaaa", "aaaaaaaaaaaa", f"https://exemple.test/watch?v={LEVAIN}",
    f"https://youtube.com.exemple.test/watch?v={LEVAIN}", "https://youtu.be/", "https://www.youtube.com/watch?v=court",
    f"ftp://youtu.be/{LEVAIN}", "https://[", f"https://www.youtube.com/channel/{LEVAIN}",
])
def test_ce_qui_n_est_pas_une_video_est_refuse_avant_tout_appel(m, fausse):
    m.google.requests.clear()
    assert "error" in appel(m, "playlist_add", playlist="PL-pain", video=fausse)
    if fausse:
        assert "error" in appel(m, "playlist_remove", playlist="PL-pain", video=fausse)
    assert m.google.requests == []


def test_une_playlist_se_designe_aussi_par_son_adresse(m):
    adresse = "https://www.youtube.com/playlist?list=PL-pain"
    assert appel(m, "playlist_add", playlist=adresse, video=SEIGLE)["status"] == "ajoutée"
    assert videos_de(m, adresse) == [url(SEIGLE)]


# ---------- la page suivante ----------

@pytest.mark.parametrize("nombre,suite", [(50, 0), (51, 1), (120, 50)])
def test_au_dela_de_cinquante_videos_la_suite_vient_par_la_page_suivante(m, nombre, suite):
    m.google.entries["PL-pain"] = [entry(f"E{n}", LEVAIN) for n in range(1, nombre + 1)]
    premiere = appel(m, "playlist_items", playlist="PL-pain")
    assert premiere["total"] == nombre
    assert [(e["entry"], e["position"]) for e in premiere["items"]] == [(f"E{n}", n) for n in range(1, 51)]
    if not suite:
        assert premiere["next_page"] is None
        return
    seconde = appel(m, "playlist_items", playlist="PL-pain", page=premiere["next_page"])
    assert [e["position"] for e in seconde["items"]] == list(range(51, 51 + suite))


def test_la_recherche_rend_dix_videos_au_plus(m):
    m.google.videos = {f"video{n:06d}": video(f"Levain {n}") for n in range(14)}
    assert len(appel(m, "video_search", words="levain")["videos"]) == 10
    assert appel(m, "video_search", words="introuvable") == {"videos": []}
    m.google.requests.clear()
    assert "error" in appel(m, "video_search", words="   ")
    assert m.google.requests == []


# ---------- retrait : doubles, entrées, vidéos retirées ----------

def test_une_video_en_double_n_est_pas_retiree_par_son_adresse(m):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN), entry("E2", SEIGLE), entry("E3", LEVAIN)]
    reponse = appel(m, "playlist_remove", playlist="PL-pain", video=url(LEVAIN))
    assert reponse["entries"] == [{"entry": "E1", "position": 1}, {"entry": "E3", "position": 3}]
    assert "E1" in reponse["error"] and "E3" in reponse["error"]
    assert "DELETE" not in methodes(m)
    assert appel(m, "playlist_remove", playlist="PL-pain", entry="E3")["status"] == "retirée"
    assert [e["entry"] for e in appel(m, "playlist_items", playlist="PL-pain")["items"]] == ["E1", "E2"]


def test_une_entree_d_une_autre_playlist_est_refusee(m):
    m.google.entries["PL-voile"] = [entry("E9", LEVAIN)]
    reponse = appel(m, "playlist_remove", playlist="PL-pain", entry="E9")
    assert "pas de cette playlist" in reponse["error"]
    assert "DELETE" not in methodes(m)
    assert videos_de(m, "PL-voile") == [url(LEVAIN)]


@pytest.mark.parametrize("arguments", [{}, {"entry": "E1", "video": LEVAIN}, {"entry": "E1,E2"}, {"entry": " "}])
def test_entry_ou_video_un_seul_et_une_seule_entree(m, arguments):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN), entry("E2", SEIGLE)]
    m.google.requests.clear()
    assert "error" in appel(m, "playlist_remove", playlist="PL-pain", **arguments)
    assert m.google.requests == []


@pytest.mark.parametrize("par", [{"video": RETIREE}, {"entry": "E1"}])
def test_une_video_retiree_de_youtube_se_liste_sans_chaine_et_se_retire(m, par):
    m.google.entries["PL-pain"] = [entry("E1", RETIREE)]
    listee = appel(m, "playlist_items", playlist="PL-pain")["items"]
    assert listee == [{"entry": "E1", "position": 1, "url": url(RETIREE), "title": "Deleted video", "channel": None}]
    assert appel(m, "playlist_remove", playlist="PL-pain", **par)["status"] == "retirée"
    assert videos_de(m) == []


# ---------- « À regarder plus tard » ----------

@pytest.mark.parametrize("nom", [
    "WL", "wl", "HL", "À regarder plus tard", "à  regarder plus tard", "a regarder plus tard",
    "Watch Later", "https://www.youtube.com/playlist?list=WL", f"youtube.com/watch?v={LEVAIN}&list=WL",
])
def test_a_regarder_plus_tard_est_refusee_avec_sa_raison_sans_appel(m, nom):
    m.google.requests.clear()
    for outil, arguments in [("playlist_items", {}), ("playlist_add", {"video": LEVAIN}),
                             ("playlist_remove", {"video": LEVAIN}), ("playlist_remove", {"entry": "E1"})]:
        reponse = appel(m, outil, playlist=nom, **arguments)
        assert set(reponse) == {"error"}, outil
        assert "aux applications" in reponse["error"] and "YouTube ferme" in reponse["error"]
    assert m.google.requests == []


# ---------- quotas ----------

@pytest.mark.parametrize("maintenant,fuseau,heure,jour,instant", [
    ((2027, 7, 15, 12, 0), None, "09:00", "16 juillet 2027", "2027-07-16T09:00:00+02:00"),
    ((2027, 1, 15, 12, 0), None, "09:00", "16 janvier 2027", "2027-01-16T09:00:00+01:00"),
    ((2027, 3, 20, 12, 0), None, "08:00", "21 mars 2027", "2027-03-21T08:00:00+01:00"),
    ((2027, 7, 15, 6, 59), None, "09:00", "15 juillet 2027", "2027-07-15T09:00:00+02:00"),
    ((2027, 7, 15, 12, 0), "Asia/Tokyo", "16:00", "16 juillet 2027", "2027-07-16T16:00:00+09:00"),
])
def test_le_quota_du_jour_dit_l_heure_locale_de_son_retour(maison, monkeypatch, maintenant, fuseau, heure, jour,
                                                            instant):
    if fuseau:
        monkeypatch.setenv("TZ", fuseau)
    maison.google.time = datetime(*maintenant, tzinfo=UTC).timestamp()
    maison.accorder()
    maison.google.quota_spent = maison.google.search_quota_spent = True
    for outil, arguments in SIX.items():
        reponse = appel(maison, outil, **arguments)
        assert reponse["retry_at"] == instant, outil
        assert f"{heure} (heure locale)" in reponse["error"], outil
        assert jour in reponse["error"], outil


def test_le_quota_des_recherches_epuise_les_autres_outils_marchent(m):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN)]
    m.google.search_quota_spent = True
    reponse = appel(m, "video_search", words="levain")
    assert "quota du jour des recherches YouTube est épuisé" in reponse["error"] and "retry_at" in reponse
    for outil, arguments in SIX.items():
        if outil != "video_search":
            assert "error" not in appel(m, outil, **arguments), outil


@pytest.mark.parametrize("reponse,par_jour", [
    (youtube_error(403, "dailyLimitExceeded"), True),
    (api_error(429, "RESOURCE_EXHAUSTED", "x", reason="RATE_LIMIT_EXCEEDED",
               metadata={"quota_limit": "defaultPerDayPerProject"}), True),
    (api_error(429, "RESOURCE_EXHAUSTED", "x", reason="RATE_LIMIT_EXCEEDED",
               metadata={"quota_limit": "defaultPerMinutePerProject"}), False),
    (youtube_error(429, "rateLimitExceeded"), False),
    (youtube_error(403, "userRateLimitExceeded"), False),
])
def test_trop_d_appels_a_la_fois_n_est_pas_le_quota_du_jour(m, reponse, par_jour):
    m.google.youtube_error = reponse
    dit = appel(m, "playlist_items", playlist="PL-pain")
    assert ("retry_at" in dit) is par_jour
    assert ("quota du jour de YouTube pour les playlists" in dit["error"]) is par_jour
    assert ("dans une minute" in dit["error"]) is not par_jour


# ---------- écritures sans réponse ----------

@pytest.mark.parametrize("outil,arguments,verbe,conseil", [
    ("playlist_create", {"title": "Cuisine inventée"}, "POST", "playlist_list"),
    ("playlist_add", {"playlist": "PL-pain", "video": SEIGLE}, "POST", "Rappeler playlist_add"),
    ("playlist_remove", {"playlist": "PL-pain", "video": LEVAIN}, "DELETE", "Rappeler playlist_remove"),
    ("playlist_remove", {"playlist": "PL-pain", "entry": "E1"}, "DELETE", "Rappeler playlist_remove"),
])
def test_une_ecriture_sans_reponse_n_est_pas_rejouee_et_dit_quoi_faire(m, outil, arguments, verbe, conseil):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN)]
    m.google.unanswered_writes = True
    reponse = appel(m, outil, **arguments)
    assert "peut-être" in reponse["error"] and conseil in reponse["error"]
    assert methodes(m).count(verbe) == 1


@pytest.mark.parametrize("statut", [500, 503])
def test_une_ecriture_en_erreur_de_google_n_est_pas_rejouee(m, monkeypatch, statut):
    normal = m.google._youtube

    def youtube(request):
        if request.method == "GET":
            return normal(request)
        return httpx.Response(statut, json=youtube_error(statut, "backendError")[1])

    monkeypatch.setattr(m.google, "_youtube", youtube)
    reponse = appel(m, "playlist_add", playlist="PL-pain", video=SEIGLE)
    assert "peut-être" in reponse["error"]
    assert methodes(m).count("POST") == 1


def test_rappeler_apres_une_reponse_perdue_ne_fait_pas_de_double(m):
    m.google.unanswered_writes = True
    appel(m, "playlist_add", playlist="PL-pain", video=SEIGLE)
    m.google.unanswered_writes = False
    assert appel(m, "playlist_add", playlist="PL-pain", video=SEIGLE)["status"] == "déjà présente"
    assert videos_de(m) == [url(SEIGLE)]


def test_deux_ajouts_en_meme_temps_ne_font_pas_de_double(m, monkeypatch):
    """AD-playlists-5 : les écritures d'une personne passent une à une."""
    async def lent(request):
        await asyncio.sleep(0.02)
        return m.google.handle(request)

    monkeypatch.setattr(export, "_transport", httpx.MockTransport(lent))
    jeton = m.jeton(SUJETS["camille"], "camille")

    async def deux():
        transport = httpx.ASGITransport(app=m.client.app)
        async with httpx.AsyncClient(transport=transport, base_url="https://rosetta.test") as client:
            corps = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                     "params": {"name": "playlist_add", "arguments": {"playlist": "PL-pain", "video": SEIGLE}}}
            entetes = {**MCP, "Authorization": f"Bearer {jeton}"}
            return await asyncio.gather(*(client.post("/youtube/", headers=entetes, json=corps) for _ in range(2)))

    reponses = m.client.portal.call(deux)
    assert [r.status_code for r in reponses] == [200, 200]
    assert [e["video"] for e in m.google.entries["PL-pain"]] == [SEIGLE]


# ---------- identités, machine, fichier client ----------

@pytest.mark.parametrize("outil", SIX)
def test_une_seconde_identite_ne_lit_ni_n_ecrit_avec_l_accord_de_la_premiere(m, outil):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN)]
    m.google.requests.clear()
    reponse = appel(m, outil, "dominique", **SIX[outil])
    assert set(reponse) == {"error"} and ADRESSE in reponse["error"]
    assert m.google.requests == []


def test_avec_son_propre_accord_la_seconde_n_atteint_pas_les_listes_de_la_premiere(m):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN)]
    m.accorder("dominique")
    for outil, arguments in [("playlist_items", {}), ("playlist_add", {"video": SEIGLE}),
                             ("playlist_remove", {"video": LEVAIN})]:
        reponse = appel(m, outil, "dominique", playlist="PL-pain", **arguments)
        assert "quelqu'un d'autre" in reponse["error"], outil
    appel(m, "playlist_remove", "dominique", playlist="PL-pain", entry="E1")
    assert [e["id"] for e in m.google.entries["PL-pain"]] == ["E1"]


@pytest.mark.parametrize("outil", SIX)
def test_une_machine_est_refusee_par_chaque_outil(m, outil):
    m.google.requests.clear()
    assert http(m, outil, m.jeton("oauth2:client:robot-invente"), SIX[outil]).status_code == 403
    assert m.google.requests == []


@pytest.mark.parametrize("outil", SIX)
def test_sans_fichier_client_chaque_outil_repond_non_provisionne(m, outil):
    (m.dossier / "google" / "client_secret.json").unlink()
    m.google.requests.clear()
    reponse = appel(m, outil, **SIX[outil])
    assert "non provisionné" in reponse["error"]
    assert m.google.requests == []


# ---------- journaux, et ce qui n'est pas gardé ----------

def test_ni_titre_ni_mot_cherche_ni_adresse_dans_les_journaux_ni_au_magasin(m, caplog):
    caplog.set_level(logging.INFO)
    avant = {p.name for p in m.dossier.rglob("*")}
    for outil, arguments in SIX.items():
        appel(m, outil, **arguments)
    appel(m, "video_search", words="motsecret")
    appel(m, "playlist_add", playlist="PL-pain", video=url("zzzzzzzzzzz"))  # YouTube ne la connaît pas
    appel(m, "playlist_items", playlist="TitreSecret")
    m.google.quota_spent = m.google.search_quota_spent = True
    for outil, arguments in SIX.items():
        appel(m, outil, **arguments)
    m.google.quota_spent = m.google.search_quota_spent = False
    m.google.unanswered_writes = True
    appel(m, "playlist_create", title="TitreSecret")
    journal = "\n".join(r.getMessage() + (r.exc_text or "") for r in caplog.records
                        if not (r.name.startswith("httpx") and "testserver" in r.getMessage()))
    assert "quotaExceeded" in journal
    for interdit in ["Cuisine", "Pain", "levain", "Fournil", "motsecret", "TitreSecret", "watch?v", LEVAIN, SEIGLE,
                     "zzzzzzzzzzz", "PL-pain", "camille", "jeton-invente"]:
        assert interdit not in journal, interdit
    assert {p.name for p in m.dossier.rglob("*")} - avant <= {"identity_bridge.json"}


# ---------- le hub simulé ----------

def test_les_interrupteurs_de_quota_du_hub_simule(hub_simule):
    with httpx.Client(base_url=hub_simule) as navigateur:
        jeton = navigateur.get("/bouchon/jetons").json()["camille"]["complet"]
        navigateur.get("/bouchon/qui/camille")
        consentement = navigateur.get(navigateur.get("/youtube/enroll").headers["location"]).text
        accepter = consentement.split('">Accepter</a>')[0].rsplit('href="', 1)[1].replace("&amp;", "&")
        assert "Playlists ouvertes" in navigateur.get(accepter).text

        def outil(nom, **arguments):
            reponse = httpx.post(f"{hub_simule}/youtube/", headers={**MCP, "Authorization": f"Bearer {jeton}"}, json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": nom, "arguments": arguments}})
            texte = reponse.text
            if texte.startswith(("event:", "data:")):
                texte = next(line[5:] for line in texte.splitlines() if line.startswith("data:"))
            return json.loads(json.loads(texte)["result"]["content"][0]["text"])

        try:
            navigateur.get("/bouchon/quota/recherches")
            assert "retry_at" in outil("video_search", words="levain")
            assert "items" in outil("playlist_items", playlist="PL-pain")
            navigateur.get("/bouchon/quota/jour")
            assert "retry_at" in outil("playlist_items", playlist="PL-pain")
        finally:
            navigateur.get("/bouchon/quota/retabli")
        assert outil("video_search", words="levain")["videos"]
        assert outil("playlist_items", playlist="PL-pain")["total"] == 3
        navigateur.get("/bouchon/retirer/camille")


# ---------- retrait par entrée : la playlist donnée (AD-playlists-5) ----------

@pytest.mark.parametrize("qui,playlist_donnee,entree,dit", [
    ("dominique", "PL-pain", "E2", "appartient à quelqu'un d'autre"),
    ("dominique", "PL-inconnue", "E2", "ne connaît pas cette playlist"),
    ("dominique", "PL-pain", "E-nulle", "appartient à quelqu'un d'autre"),
    ("camille", "PL-inconnue", "E2", "ne connaît pas cette playlist"),
    ("camille", "PL-inconnue", "E-nulle", "ne connaît pas cette playlist"),
])
def test_par_entree_une_playlist_inconnue_ou_d_autrui_est_dite(m, qui, playlist_donnee, entree, dit):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN), entry("E2", SEIGLE)]
    m.accorder("dominique")
    m.google.requests.clear()
    reponse = appel(m, "playlist_remove", qui, playlist=playlist_donnee, entry=entree)
    assert set(reponse) == {"error"}
    assert dit in reponse["error"]
    assert "DELETE" not in methodes(m)
    assert [e["id"] for e in m.google.entries["PL-pain"]] == ["E1", "E2"]


@pytest.mark.parametrize("contenu", [[], [("E1", LEVAIN)]])
def test_par_entree_disparue_d_une_playlist_a_soi_la_reponse_est_absente(m, contenu):
    m.google.entries["PL-pain"] = [entry(*e) for e in contenu]
    reponse = appel(m, "playlist_remove", playlist="PL-pain", entry="E-nulle")
    assert reponse == {"status": "absente", "entry": "E-nulle", "url": None, "title": None}
    assert "DELETE" not in methodes(m)


def test_par_entree_d_autrui_dans_sa_propre_playlist_rien_n_est_dit_ni_retire(m):
    m.google.entries["PL-pain"] = [entry("E1", LEVAIN)]
    m.google.playlists["dominique"] = [playlist("PL-velo", "Vélo inventé", "private", 0)]
    m.accorder("dominique")
    reponse = appel(m, "playlist_remove", "dominique", playlist="PL-velo", entry="E1")
    assert reponse == {"status": "absente", "entry": "E1", "url": None, "title": None}
    assert "DELETE" not in methodes(m)
    assert [e["id"] for e in m.google.entries["PL-pain"]] == ["E1"]


@pytest.mark.parametrize("panne,dit", [
    ((500, youtube_error(500, "backendError")[1]), "réessayer plus tard"),
    ((403, youtube_error(403, "quotaExceeded")[1]), "quota du jour"),
    (None, "réessayer plus tard"),
])
@pytest.mark.parametrize("entree", ["E-nulle", "E9"])
def test_par_entree_si_la_playlist_ne_se_lit_pas_la_reponse_n_est_ni_absente_ni_un_verdict(
        m, monkeypatch, panne, dit, entree):
    m.google.entries["PL-voile"] = [entry("E9", LEVAIN)]
    normal = m.google._youtube

    def youtube(request):
        if "playlistId" not in request.url.params:
            return normal(request)
        if panne is None:
            raise httpx.ReadTimeout("coupure inventée", request=request)
        return httpx.Response(panne[0], json=panne[1])

    monkeypatch.setattr(m.google, "_youtube", youtube)
    reponse = appel(m, "playlist_remove", playlist="PL-pain", entry=entree)
    assert "status" not in reponse
    assert dit in reponse["error"] and "pas de cette playlist" not in reponse["error"]
    assert "peut-être" not in reponse["error"]  # rien n'a été écrit
    assert "DELETE" not in methodes(m)
