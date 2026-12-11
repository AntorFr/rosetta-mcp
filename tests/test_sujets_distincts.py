"""Deux noms d'utilisateur distincts n'ont plus le même fichier d'identifiants."""
import json
import os

import pytest

from rosetta.addons import _common, github, google, quotas, withings

ADDONS = {
    "google": (google, "ROSETTA_GOOGLE_DATA"),
    "github": (github, "ROSETTA_GITHUB_DATA"),
    "quotas": (quotas, "ROSETTA_QUOTAS_DATA"),
    "withings": (withings, "ROSETTA_WITHINGS_DATA"),
}


@pytest.fixture(params=sorted(ADDONS))
def addon(request, tmp_path, monkeypatch):
    mod, env = ADDONS[request.param]
    monkeypatch.setenv(env, str(tmp_path))
    return mod, tmp_path


def test_deux_noms_accentues_ont_deux_fichiers(addon):
    mod, _ = addon
    a, b = mod._user_file("Sébastien"), mod._user_file("Sàbastien")
    assert a != b


def test_un_nom_sur_garde_son_nom_de_fichier(addon):
    mod, d = addon
    assert mod._user_file("sebastien") == os.path.join(str(d), "users", "sebastien.json")
    assert mod._user_file("a.b-c_D9") == os.path.join(str(d), "users", "a.b-c_D9.json")


def test_nom_de_64_sur_garde_le_nom_et_65_est_distingue(addon):
    mod, d = addon
    n64 = "a" * 64
    assert mod._user_file(n64).endswith(f"{n64}.json")
    f65, f65b = mod._user_file("a" * 65), mod._user_file("a" * 64 + "b")
    assert f65 != f65b and f65 != mod._user_file(n64)


def test_fichier_replie_reste_dans_users_et_sur(addon):
    mod, d = addon
    for nom in ("../../etc/passwd", "a/b", "Sébastien", "x" * 200, "é" * 100):
        p = mod._user_file(nom)
        assert os.path.dirname(p) == os.path.join(str(d), "users")
        assert len(os.path.basename(p)) <= 64 + len(".json")


def test_ancien_fichier_encore_lu_pour_son_sujet(addon):
    mod, d = addon
    (d / "users").mkdir()
    ancien = d / "users" / "S_bastien.json"
    ancien.write_text(json.dumps({"sub": "Sébastien"}))
    assert mod._user_file("Sébastien") == str(ancien)


def test_ancien_fichier_tronque_encore_lu(addon):
    mod, d = addon
    (d / "users").mkdir()
    nom = "x" * 80
    ancien = d / "users" / ("x" * 64 + ".json")
    ancien.write_text(json.dumps({"sub": nom}))
    assert mod._user_file(nom) == str(ancien)


def test_le_nouveau_fichier_prime_sur_l_ancien(addon):
    mod, d = addon
    (d / "users").mkdir()
    (d / "users" / "S_bastien.json").write_text("{}")
    nouveau = d / "users" / os.path.basename(_common.safe("Sébastien") + ".json")
    nouveau.write_text("{}")
    assert mod._user_file("Sébastien") == str(nouveau)


def test_un_sujet_neuf_ecrit_sous_le_nouveau_nom_sans_toucher_l_ancien(addon):
    mod, d = addon
    (d / "users").mkdir()
    (d / "users" / "S_bastien.json").write_text("{}")
    # un sujet sûr n'est jamais redirigé.
    assert mod._user_file("S_bastien").endswith("/S_bastien.json")


def test_safe_attendu_en_dur():
    assert _common.safe("sebastien") == "sebastien"
    s1, s2 = _common.safe("Sébastien"), _common.safe("Sàbastien")
    assert s1.startswith("S_bastien-") and s2.startswith("S_bastien-") and s1 != s2
    assert len(s1) == len("S_bastien-") + 16
    assert _common.safe(s1) == s1  # idempotente : l'appelant machine retombe sur le même fichier
    assert _common.safe("x" * 100) != _common.safe("x" * 101)
    assert len(_common.safe("x" * 100)) <= 64


def test_quotas_cle_de_cache_distincte_et_stable():
    assert quotas._key("Sébastien", "claude") != quotas._key("Sàbastien", "claude")
    k = quotas._key("Sébastien", "claude")
    assert quotas._key(k[0], "claude") == k  # humain et machine : une seule clé


def test_ancien_fichier_d_un_autre_sujet_n_est_pas_lu(addon):
    mod, d = addon
    (d / "users").mkdir()
    ancien = d / "users" / "S_bastien.json"
    ancien.write_text(json.dumps({"sub": "Sébastien", "refresh_token": "secret"}))
    autre = mod._user_file("Sàbastien")
    assert autre != str(ancien)
    assert autre == os.path.join(str(d), "users", _common.safe("Sàbastien") + ".json")
    assert mod._user_file("Sébastien") == str(ancien)


def test_ancien_fichier_sub_en_nfd_reste_lu_pour_son_sujet_nfc(addon):
    import unicodedata
    mod, d = addon
    (d / "users").mkdir()
    ancien = d / "users" / "S_bastien.json"
    ancien.write_text(json.dumps({"sub": unicodedata.normalize("NFD", "Sébastien")}))
    assert mod._user_file("Sébastien") == str(ancien)


SANS_PREUVE = ["pas du json", "[]", "{}", '{"sub": 3}', '{"sub": null}', '{"sub": ["Sébastien"]}', ""]


@pytest.mark.parametrize("contenu", SANS_PREUVE)
def test_ancien_fichier_sans_sub_exploitable_n_est_pas_rendu_a_un_homonyme(addon, contenu):
    mod, d = addon
    (d / "users").mkdir()
    ancien = d / "users" / "S_bastien.json"
    ancien.write_text(contenu)
    attendu = os.path.join(str(d), "users", _common.safe("Sàbastien") + ".json")
    assert mod._user_file("Sàbastien") == attendu
    assert mod._user_file("Sébastien") == os.path.join(str(d), "users", _common.safe("Sébastien") + ".json")
    assert ancien.read_text() == contenu  # rien n'est lu ni écrasé


def test_ancien_fichier_sans_sub_d_un_nom_sur_garde_son_chemin(addon):
    mod, d = addon
    (d / "users").mkdir()
    (d / "users" / "sebastien.json").write_text("{}")
    assert mod._user_file("sebastien") == str(d / "users" / "sebastien.json")


@pytest.mark.parametrize("contenu", SANS_PREUVE)
def test_quotas_cle_sans_sub_distincte(tmp_path, monkeypatch, contenu):
    monkeypatch.setenv("ROSETTA_QUOTAS_DATA", str(tmp_path))
    (tmp_path / "users").mkdir()
    (tmp_path / "users" / "S_bastien.json").write_text(contenu)
    assert quotas._key("Sébastien", "claude") != quotas._key("Sàbastien", "claude")


def test_quotas_cle_d_un_autre_sujet_distincte_avec_ancien_fichier(tmp_path, monkeypatch):
    monkeypatch.setenv("ROSETTA_QUOTAS_DATA", str(tmp_path))
    (tmp_path / "users").mkdir()
    (tmp_path / "users" / "S_bastien.json").write_text(json.dumps({"sub": "Sébastien"}))
    assert quotas._key("Sébastien", "claude") != quotas._key("Sàbastien", "claude")
