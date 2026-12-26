"""Lecture d'une archive d'activité YouTube et résumé sans son contenu (B-19, AD-14, AD-essai-5).

Les attendus sont écrits en dur, tirés du critère de la tâche et de la conception.
"""

import builtins
import io
import os
import struct
import zipfile

import pytest
from archives_youtube import activity_json, archive, html_archive, records, zipped

from rosetta.addons import _youtube_archive as lecture

PRIVES = ("Coque", "Réclame", "Chanson", "Voile", "Atelier Inventé", "inv000", "UCinvente", "youtube.com", "://",
          "MonActivité", "MyActivity", "Historique YouTube/", "YouTube history/")


def resume(*archives):
    return lecture.summarize(list(archives))


def un_enregistrement(titre="Vous avez regardé Secrète", **champs):
    base = {"header": "YouTube", "title": titre, "titleUrl": "https://www.youtube.com/watch?v=inv00000001",
            "time": "2020-01-02T10:00:00Z", "products": ["YouTube"]}
    base.update(champs)
    return base


def lignes(summary):
    return {(c.count, c.header, c.details, c.address, c.label) for c in summary.combinations}


# --- nominal --------------------------------------------------------------


@pytest.mark.parametrize(("langue", "vu", "aime", "pub"), [
    ("fr", "Vous avez regardé", "Vous avez aimé", "Provenant des annonces Google"),
    ("en", "Watched", "Liked", "From Google Ads"),
])
def test_resume_en_lignes_distinctes_avec_comptes_estimation_et_plus_ancien(langue, vu, aime, pub):
    summary = resume(archive(langue))

    assert summary.problems == []
    assert summary.records == 105
    assert lignes(summary) == {
        (100, "YouTube", (), "watch", vu),
        (1, "YouTube", (), "watch", aime),  # le like unique ne se fond pas dans les vues
        (1, "YouTube", (pub,), "watch", vu),
        (1, "YouTube Music", (), "music", vu),
        (1, "YouTube", (), "watch", None),  # libellé inconnu
        (1, "YouTube", (), "none", vu),  # vidéo retirée
    }
    assert summary.views == 102
    assert summary.oldest == "2014-03-02"
    text = summary.text()
    assert "libellé inconnu" in text and "sans adresse" in text
    assert "Visionnages estimés : 102" in text and "2014-03-02" in text
    for prive in PRIVES:
        assert prive not in text, prive


def test_estimation_shorts_comptes_et_vue_sans_date_lisible():
    items = [un_enregistrement(titleUrl="https://www.youtube.com/shorts/abc", time="2019-05-05T00:00:00Z"),
             un_enregistrement(time="pas une date"),
             un_enregistrement(titleUrl="https://www.youtube.com/channel/UCx", time="2001-01-01T00:00:00Z")]
    summary = resume(activity_json(items))

    assert (summary.views, summary.oldest, summary.undated) == (2, "2019-05-05", 1)


def test_deux_archives_d_un_meme_export_s_additionnent():
    summary = resume(archive("fr"), archive("en"))

    assert (summary.records, summary.views) == (210, 204)


# --- rien de l'archive dans le résumé ---------------------------------------


@pytest.mark.parametrize(("champ", "valeur"), [
    ("header", "Secrète"),
    ("header", "secrète"),
    ("header", "Vidéo : Secrète (HD)"),
    ("products", ["Secrète"]),
    ("activityControls", ["Secrète"]),
    ("details", [{"name": "Secrète"}]),
])
def test_champ_ferme_portant_le_nom_de_la_video_est_masque(champ, valeur):
    text = resume(activity_json([un_enregistrement(**{champ: valeur})])).text()

    assert "secrète" not in text.casefold()
    assert "valeur inattendue" in text


@pytest.mark.parametrize(("titre", "valeur"), [
    # apostrophe typographique, courante dans les titres français
    ("Vous avez regardé L’été secret", "L’été secret"),
    ("Vous avez regardé L’été secret", "Film : L’été secret"),
    ("Watched L’été secret", "L’été secret"),
    ("Watched L’été secret", "Film : L’été secret"),
    ("Vous avez survolé L’été secret", "L’été secret"),  # libellé inconnu
])
def test_nom_de_video_a_apostrophe_typographique_reste_masque(titre, valeur):
    text = resume(activity_json([un_enregistrement(titre, header=valeur)])).text()

    assert "été secret" not in text


@pytest.mark.parametrize("champs", [
    {"subtitles": [{"name": "Chaîne Cachée"}]},
    {"description": "Chaîne Cachée"},
])
def test_champ_ferme_portant_le_nom_de_chaine_ou_la_description_est_masque(champs):
    text = resume(activity_json([un_enregistrement(header="Chaîne Cachée", **champs)])).text()

    assert "Cachée" not in text


@pytest.mark.parametrize("valeur", ["https://www.youtube.com/watch?v=zzz", "youtu.be/zzz", "@compte", "x" * 61])
def test_champ_ferme_portant_une_adresse_ou_trop_long_est_masque(valeur):
    text = resume(activity_json([un_enregistrement(header=valeur)])).text()

    assert valeur not in text
    assert "valeur inattendue" in text


def test_youtube_reste_affiche_quand_un_titre_contient_le_mot():
    items = [un_enregistrement("Vous avez regardé Mon YouTube Rewind"), un_enregistrement()]
    summary = resume(activity_json(items))

    assert {(c.header, c.products) for c in summary.combinations} == {("YouTube", ("YouTube",))}
    assert "Rewind" not in summary.text()


def test_champ_ferme_a_plus_de_30_valeurs_n_en_montre_aucune():
    items = [un_enregistrement(header=f"Rubrique {n:02d}") for n in range(31)]
    text = resume(activity_json(items)).text()

    assert "header : 31 valeurs différentes, aucune montrée." in text
    assert "Rubrique" not in text


def test_nom_de_champ_en_texte_libre_compte_sans_etre_montre():
    item = un_enregistrement(subtitles=[{"name": "c", "Ma chaîne privée": 1}])
    item["Ma vidéo privée"] = 1
    item["a" * 41] = 1
    item["champNouveau"] = 1
    summary = resume(activity_json([item]))

    assert summary.unknown_fields == {"champNouveau": 1}
    assert summary.unshown_field_names == 3
    text = summary.text()
    assert "privée" not in text and "a" * 41 not in text


def test_nom_de_fichier_et_extension_libre_non_montres():
    data = zipped({"Dossier Secret/notes.secretext": b"x", "Intime.json": activity_json([un_enregistrement()])})
    summary = resume(data)

    assert summary.extensions == {"autre": 1, "json": 1}
    text = summary.text()
    assert "Intime" not in text and "Dossier" not in text and "secretext" not in text


def test_types_inattendus_se_comptent_sans_erreur():
    items = [un_enregistrement(header=12, products="abc", details=7, subtitles="x", titleUrl=5, title=None,
                               activityControls=[{}]),
             "pas un objet"]
    summary = resume(activity_json(items))

    assert summary.problems == []
    assert (summary.records, summary.undated) == (2, 1)
    assert summary.combinations[0].header == "valeur inattendue"


# --- archives fausses -------------------------------------------------------


def test_archive_html():
    summary = resume(html_archive())

    assert summary.problems == ["html"]
    assert "HTML" in summary.text()


def test_archive_html_seule():
    assert resume(b"<!DOCTYPE html><html></html>").problems == ["html"]


@pytest.mark.parametrize("coupe", [3, 40, -30])
def test_archive_zip_tronquee(coupe):
    summary = resume(archive("fr")[:coupe])

    assert summary.problems == ["damaged"]
    assert "tronquée" in summary.text()


def test_archive_json_tronquee():
    assert resume(activity_json(records("fr"))[:-10]).problems == ["damaged"]


@pytest.mark.parametrize("data", [b"", b"\x1f\x8b\x08\x00octets", b"texte"])
def test_archive_de_type_inconnu(data):
    summary = resume(data)

    assert summary.problems == ["unknown"]
    assert "inconnu" in summary.text()


def test_json_imbrique_sans_fin_ne_leve_pas():
    assert resume(b"[" * 200_000).problems == ["damaged"]


def _taille_declaree(data: bytes, taille: int) -> bytes:
    """Réécrit la taille décompressée déclarée (en-tête local et répertoire central)."""
    patched = bytearray(data)
    for signature, offset in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        at = patched.index(signature) + offset
        patched[at:at + 4] = struct.pack("<I", taille)
    return bytes(patched)


def test_taille_declaree_moindre_au_dela_de_la_limite(monkeypatch):
    monkeypatch.setattr(lecture, "MAX_EXPANDED_BYTES", 1000)
    data = _taille_declaree(zipped({"a.json": b"[" + b" " * 100_000 + b"]"}), 10)
    with zipfile.ZipFile(io.BytesIO(data)) as check:
        assert check.infolist()[0].file_size == 10

    summary = resume(data)

    assert summary.problems == ["too_large"]
    assert "dépasse la limite" in summary.text()


@pytest.mark.parametrize(("marge", "attendu"), [(0, []), (-1, ["too_large"])])
def test_limite_decompressee_au_bord_et_sur_plusieurs_archives(monkeypatch, marge, attendu):
    contenu = activity_json([un_enregistrement()])
    monkeypatch.setattr(lecture, "MAX_EXPANDED_BYTES", 2 * len(contenu) + marge)

    assert resume(zipped({"a.json": contenu}), contenu).problems == attendu


@pytest.mark.parametrize(("marge", "attendu"), [(0, []), (-1, ["too_large"])])
def test_limite_recue_au_bord_sur_le_total(monkeypatch, marge, attendu):
    data = archive("fr")
    monkeypatch.setattr(lecture, "MAX_RECEIVED_BYTES", 2 * len(data) + marge)

    assert resume(data, data).problems == attendu


def test_trop_de_membres(monkeypatch):
    monkeypatch.setattr(lecture, "MAX_MEMBERS", 1)

    assert resume(zipped({"a.txt": b"", "b.txt": b""})).problems == ["too_large"]


def test_compression_non_lue_dite_abimee():
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w", zipfile.ZIP_BZIP2) as out:
        out.writestr("a.json", activity_json([un_enregistrement()]))

    assert resume(content.getvalue()).problems == ["damaged"]


def test_archive_sans_fichier_d_activite():
    assert resume(zipped({"a.json": b'[{"name": "x"}]'})).problems == ["no_activity"]


def test_rien_n_est_ecrit_sur_le_disque(monkeypatch):
    data = archive("fr")
    ouvert = builtins.open

    def lecture_seule(file, mode="r", *args, **kwargs):
        assert not set(mode) & set("wax+"), f"écriture : {file}"
        return ouvert(file, mode, *args, **kwargs)

    def interdit(*args, **kwargs):
        raise AssertionError("écriture sur le disque")

    monkeypatch.setattr(builtins, "open", lecture_seule)
    monkeypatch.setattr(io, "open", lecture_seule)
    for nom in ("open", "mkdir", "makedirs"):
        monkeypatch.setattr(os, nom, interdit)

    assert resume(data, html_archive()).records == 105


@pytest.mark.parametrize("valeur", [
    "video.info/watch?v=zzz",
    "boutique.shop/promo/zzz",
    "regarde.video.app/zzz",
    "192.0.2.7/video/zzz",
])
def test_champ_ferme_portant_une_adresse_sans_schema_hors_extensions_courantes_est_masque(valeur):
    text = resume(activity_json([un_enregistrement(header=valeur)])).text()

    assert valeur not in text
    assert "valeur inattendue" in text


@pytest.mark.parametrize("valeur", [
    "192.0.2.7",
    "[2001:db8::1]/video",
    "exemple.xn--p1ai/zzz",
    "regarder?v=zzz",
])
def test_champ_ferme_portant_une_ip_ou_un_parametre_est_masque(valeur):
    text = resume(activity_json([un_enregistrement(header=valeur)])).text()

    assert valeur not in text
    assert "valeur inattendue" in text


@pytest.mark.parametrize(("langue", "attendus"), [
    ("fr", ("YouTube Music", "Historique des vidéos regardées", "Activité sur le Web et les applications",
            "Provenant des annonces Google")),
    ("en", ("YouTube Music", "YouTube watch history", "Web & App Activity", "From Google Ads")),
])
def test_valeurs_fermees_de_google_restent_affichees(langue, attendus):
    """La reconnaissance d'adresse, large, ne doit pas masquer les valeurs attendues."""
    text = resume(archive(langue)).text()

    for attendu in attendus:
        assert attendu in text, attendu
    assert "valeur inattendue" not in text


@pytest.mark.parametrize("titre", ["Vous avez regardé Secrète", "Watched Secrète", "Vous avez survolé Secrète"])
def test_champ_ferme_portant_le_titre_entier_est_masque(titre):
    text = resume(activity_json([un_enregistrement(titre, header=titre)])).text()

    assert "Secrète" not in text


def test_libelle_a_apostrophe_typographique_et_espace_insecable_reconnu():
    items = [un_enregistrement("Vous n’avez pas aimé Secrète"), un_enregistrement("Vous\u00a0avez\u202faimé Secrète")]
    summary = resume(activity_json(items))

    assert {(c.label, c.kind, c.language) for c in summary.combinations} == {
        ("Vous n'avez pas aimé", "disliked", "fr"), ("Vous avez aimé", "liked", "fr")}
    assert "Secrète" not in summary.text()


# --- le titre ou la chaîne d'un AUTRE enregistrement (rosetta-youtube-essai-titres) ---------

CHAMPS_FERMES = {
    "header": lambda v: {"header": v},
    "products": lambda v: {"products": [v]},
    "activityControls": lambda v: {"activityControls": [v]},
    "details": lambda v: {"details": [{"name": v}]},
}


def porteur(champ, valeur):
    """Un enregistrement dont aucun texte propre ne parle de la valeur qu'il porte."""
    return un_enregistrement("Vous avez regardé Sans rapport", **CHAMPS_FERMES[champ](valeur))


def autre(titre="Vous avez regardé Autre chose", chaine=None):
    champs = {"subtitles": [{"name": chaine}]} if chaine else {}
    return un_enregistrement(titre, **champs)


def montrees(summary):
    """Toutes les valeurs fermées que le résumé affiche."""
    return {v for c in summary.combinations
            for v in (c.header, *c.products, *c.activity_controls, *c.details) if v is not None}


@pytest.mark.parametrize("champ", CHAMPS_FERMES)
@pytest.mark.parametrize(("valeur", "voisin", "secret"), [
    ("Lagune", autre("Vous avez regardé Lagune"), "Lagune"),
    ("Lagune", autre("Watched Lagune"), "Lagune"),
    ("Lagune", autre(chaine="Lagune"), "Lagune"),
    ("Sur Lagune bleue ici", autre("Vous avez aimé Lagune bleue"), "Lagune bleue"),
    ("Sur Lagune bleue ici", autre(chaine="Lagune bleue"), "Lagune bleue"),
], ids=["titre-fr", "titre-en", "chaine", "contient-titre", "contient-chaine"])
@pytest.mark.parametrize("voisin_dabord", [True, False])
def test_titre_ou_chaine_d_un_autre_enregistrement_masque(champ, valeur, voisin, secret, voisin_dabord):
    items = [porteur(champ, valeur), voisin]
    summary = resume(activity_json(items[::-1] if voisin_dabord else items))

    assert "valeur inattendue" in montrees(summary)
    assert secret.casefold() not in summary.text().casefold()


@pytest.mark.parametrize(("titre", "valeur"), [
    ("Vous avez regardé La   Marée d’Équinoxe", "la marée d'ÉQUINOXE"),
    ("Vous avez regardé La Marée d'Équinoxe", "Sur LAMARÉE D’ÉQUINOXE"),
    ("Titre sans libellé connu", "Titre sans libellé connu"),
])
def test_casse_espaces_et_apostrophe_ignores_entre_enregistrements(titre, valeur):
    summary = resume(activity_json([porteur("header", valeur), autre(titre)]))

    assert {c.header for c in summary.combinations} == {"YouTube", "valeur inattendue"}


def test_enregistrement_d_une_autre_archive_du_meme_export_compte_aussi():
    summary = resume(activity_json([porteur("details", "Lagune")]), archive("en", [autre(chaine="Lagune")]))

    assert "Lagune" not in summary.text()


@pytest.mark.parametrize("champ", CHAMPS_FERMES)
@pytest.mark.parametrize(("titre", "valeur", "affichee"), [
    ("Abcdefghi", "Menu Abcdefghi", True),  # 9 caractères
    ("Abcde fghi", "Menu Abcde fghi", True),  # 10 bruts, 9 après pliage
    ("Abcde fghij", "Menu Abcde fghij", False),  # 10 après pliage
    ("Abcdefghi", "Abcdefghi", False),  # égale : quelle que soit la longueur
    ("Ab", "Ab", False),
])
def test_seuil_des_10_caracteres_apres_pliage(champ, titre, valeur, affichee):
    summary = resume(activity_json([porteur(champ, valeur), autre(f"Vous avez regardé {titre}")]))

    assert (valeur in montrees(summary)) is affichee
    assert ("valeur inattendue" in montrees(summary)) is not affichee


def test_titre_court_porte_par_son_propre_enregistrement_reste_masque():
    items = [un_enregistrement("Vous avez regardé Abc", header="Menu Abc"), autre()]

    assert "Menu Abc" not in resume(activity_json(items)).text()


@pytest.mark.parametrize("champ", CHAMPS_FERMES)
@pytest.mark.parametrize("service", ["YouTube", "YouTube Music"])
@pytest.mark.parametrize("valeur", ["{}", "Application {} mobile"], ids=["nom-seul", "plus-longue"])
@pytest.mark.parametrize("ou", ["autre-titre", "autre-chaine", "propre-titre", "propre-chaine"])
def test_noms_des_services_restent_affiches(champ, service, valeur, ou):
    valeur = valeur.format(service)
    item = porteur(champ, valeur)
    if ou == "propre-titre":
        item["title"] = f"Vous avez consulté {service}"
    elif ou == "propre-chaine":
        item["subtitles"] = [{"name": service}]
    voisin = {"autre-titre": autre(f"Vous avez consulté {service}"), "autre-chaine": autre(chaine=service)}.get(ou, autre())

    assert valeur in montrees(resume(activity_json([item, voisin])))


def test_un_nom_de_service_n_ouvre_pas_la_porte_au_titre_qui_le_contient():
    items = [porteur("header", "YouTube Music au fil de l'eau"), autre("Vous avez regardé YouTube Music au fil de l'eau")]

    assert "fil de l'eau" not in resume(activity_json(items)).text()


def test_valeur_neutre_reste_affichee_a_cote_d_une_valeur_masquee():
    items = [un_enregistrement(details=[{"name": "Lagune"}, {"name": "Depuis une annonce"}]), autre(chaine="Lagune")]

    assert {"Depuis une annonce", "valeur inattendue"} <= montrees(resume(activity_json(items)))


def test_titre_d_un_autre_masque_parmi_beaucoup_d_enregistrements():
    items = [autre(f"Vous avez regardé Film numéro {n}") for n in range(2000)]
    items += [porteur("header", "Film numéro 1999")]

    assert "Film numéro" not in resume(activity_json(items)).text()
