"""The views of an export, kept once and found again by words and dates (B-15, B-16, B-18, AD-12, AD-historique-3 to 5).

Written from the exit criterion of `rosetta-youtube-historique-base`; every archive is invented.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import archives_youtube as fake
import pytest

from rosetta.addons import _youtube_history as history
from rosetta.addons._youtube_archive import UnreadableArchive, View, read_views

OLDEST = 1_393_747_200_000_000  # 2014-03-02 08:00 UTC, `fake.OLDEST`
DAY = 86_400_000_000


def _user(tmp_path: Path, name: str = "lea") -> str:
    return str(tmp_path / "users" / f"{name}.json")


def _base(tmp_path: Path) -> history.History:
    return history.open_history(_user(tmp_path), create=True)


def _receive(base: history.History, job: str, views: list[View], until: int = OLDEST + 500 * DAY) -> int:
    return base.record_export(base.start_export(job, until), until, views)


def _view(day: int, title: str, channel: str | None = "Atelier Inventé", video: str | None = "x") -> View:
    return View(OLDEST + day * DAY, f"{video}{day}" if video else None, title, channel)


def _everything(language: str) -> list[dict]:
    return [*fake.records(language), fake.search(language, "gouvernail secret"), fake.subscription(language),
            fake.address_only(language)]


def _dump(base: history.History) -> tuple[str, set[str]]:
    """Every row of every table, and every term of the search index."""
    db = sqlite3.connect(base.path)
    try:
        rows = repr([db.execute(f"SELECT * FROM {table}").fetchall() for table in ("view", "export")])
        db.execute("CREATE VIRTUAL TABLE temp.terms USING fts5vocab(main, view_words, 'row')")
        return rows, {term for (term,) in db.execute("SELECT term FROM temp.terms")}
    finally:
        db.close()


# --- what is kept ------------------------------------------------------------


@pytest.mark.parametrize(("language", "removed"), [
    ("fr", "Vous avez regardé une vidéo qui a été supprimée"),
    ("en", "Watched a video that has been removed"),
])
def test_seuls_les_visionnages_sont_dans_la_base_et_son_index(tmp_path, language, removed):
    base = _base(tmp_path)
    read = read_views([fake.archive(language, _everything(language))])

    assert (read.records, len(read.views), read.dropped) == (108, 102, 6)
    assert _receive(base, "job-1", read.views) == 102
    assert base.figures() == (102, OLDEST)

    rows, terms = _dump(base)
    # Like (inv00000100), ad, Music, unknown label, search, subscription.
    for absent in ("inv00000100", "Réclame", "Chanson", "Voile", "gouvernail", "UCinvente", "search_query", "results"):
        assert absent not in rows
    assert not terms & {"reclame", "chanson", "voile", "gouvernail", "secret"}
    found, more = base.search(start=OLDEST + 99 * DAY + 1, limit=100)
    assert more is False
    address = "https://www.youtube.com/watch?v=inv00000107"
    assert found == [
        View(OLDEST + 107 * DAY, "inv00000107", address, None),
        View(OLDEST + 104 * DAY, None, removed, None),
    ]
    assert base.search(start=OLDEST, end=OLDEST)[0] == [View(OLDEST, "inv00000000", "Coque numéro 0", "Atelier Inventé")]


@pytest.mark.parametrize(("url", "video_id"), [
    ("https://www.youtube.com/shorts/inventeShort", "inventeShort"),
    ("https://www.youtube.com/live/inventeLive", "inventeLive"),
    ("https://youtu.be/inventeCourt", "inventeCourt"),
])
def test_chaque_forme_d_adresse_d_une_video_donne_un_visionnage(url, video_id):
    item = fake.record("en", "watched", "Quille inventée")
    item["titleUrl"] = url

    assert [(v.video_id, v.title) for v in read_views([fake.archive("en", [item])]).views] == [(video_id, "Quille inventée")]


@pytest.mark.parametrize("change", [
    {"titleUrl": "https://www.youtube.com/playlist?list=PLinvente"},
    {"titleUrl": "https://music.youtube.com/watch?v=inv00000001"},
    {"titleUrl": "https://exemple.test/watch?v=inv00000001"},
    {"time": "pas une date"},
    {"header": "YouTube Music"},
], ids=["playlist", "music", "autre-site", "sans-date", "entete-music"])
def test_un_enregistrement_qui_n_est_pas_un_visionnage_youtube_est_ecarte(change):
    item = fake.record("en", "watched", "Quille inventée") | change

    read = read_views([fake.archive("en", [item])])

    assert (read.records, read.views) == (1, [])


def test_un_demi_caractere_dans_un_titre_n_empeche_pas_l_enregistrement(tmp_path):
    base = _base(tmp_path)
    item = fake.record("en", "watched", "Quille x")
    item["title"] = "Watched Quille \ud800"
    data = fake.zipped({"MyActivity.json": json.dumps([item]).encode()})

    assert _receive(base, "job-1", read_views([data]).views) == 1
    assert base.search("quille")[0][0].title == "Quille ?"


# --- once --------------------------------------------------------------------


def test_la_meme_archive_recue_deux_fois_n_ajoute_rien(tmp_path):
    base = _base(tmp_path)
    data = fake.archive("fr", _everything("fr"))
    _receive(base, "job-1", read_views([data]).views)

    assert _receive(base, "job-2", read_views([data]).views) == 0
    assert base.figures() == (102, OLDEST)
    assert len(base.search("coque 42")[0]) == 1


def test_une_video_qui_a_perdu_son_adresse_entre_temps_n_ajoute_rien(tmp_path):
    base = _base(tmp_path)
    seen = fake.record("fr", "watched", "Quille inventée", number=3)
    gone = fake.record("fr", "removed", "", number=3)
    gone["title"] = "Vous avez regardé une vidéo qui a été supprimée"
    del gone["titleUrl"], gone["subtitles"]
    _receive(base, "job-1", read_views([fake.archive("fr", [seen])]).views)

    assert _receive(base, "job-2", read_views([fake.archive("fr", [gone])]).views) == 0
    assert base.figures() == (1, OLDEST + 3 * DAY)
    assert base.search("supprimee") == ([], False)


def test_la_meme_video_revue_a_un_autre_instant_est_un_autre_visionnage(tmp_path):
    base = _base(tmp_path)
    views = [View(OLDEST, "v", "Quille", None), View(OLDEST + 1, "v", "Quille", None)]

    assert _receive(base, "job-1", views) == 2


# --- search ------------------------------------------------------------------


@pytest.fixture
def shelf(tmp_path) -> history.History:
    base = _base(tmp_path)
    _receive(base, "job-1", [
        _view(1, "Réparer l'étrave en chêne", "Chantier Éole"),
        _view(2, "Le nœud de chaise", "Matelotage Inventé"),
        _view(3, "Étrave neuve", "Atelier Inventé"),
        _view(4, "Voile et gréement", None),
    ])
    return base


def _days(result: tuple[list[View], bool]) -> list[int]:
    return [(view.watched_at - OLDEST) // DAY for view in result[0]]


@pytest.mark.parametrize(("words", "days"), [
    ("etrave", [3, 1]),
    ("ÉTRA", [3, 1]),
    ("eole", [1]),  # the channel, without its accent
    ("chene eole", [1]),  # one word of the title, one of the channel
    ("etrave matelotage", []),  # every word is required
    ("trave", []),  # the beginning of a word only
    ("noeud", [2]),
    ("Nœu", [2]),
    ("greem", [4]),
    ('l\'étrave "chêne" (', [1]),  # punctuation is no search syntax
])
def test_mots_du_titre_ou_de_la_chaine_par_leur_debut(shelf, words, days):
    assert _days(shelf.search(words)) == days


@pytest.mark.parametrize(("start", "end", "words", "days"), [
    (2, None, "", [4, 3, 2]),
    (None, 2, "", [2, 1]),
    (2, 3, "", [3, 2]),
    (3, 3, "", [3]),
    (2, None, "etrave", [3]),
    (None, 2, "etrave", [1]),
    (2, 2, "etrave", []),
])
def test_periode_bornes_comprises_avec_ou_sans_mots(shelf, start, end, words, days):
    instant = lambda day: None if day is None else OLDEST + day * DAY  # noqa: E731

    assert _days(shelf.search(words, instant(start), instant(end))) == days


@pytest.mark.parametrize(("limit", "days", "more"), [
    (3, [4, 3, 2], True),
    (4, [4, 3, 2, 1], False),
    (0, [4], True),
])
def test_du_plus_recent_au_plus_ancien_en_disant_s_il_en_reste(shelf, limit, days, more):
    result = shelf.search(limit=limit)

    assert (_days(result), result[1]) == (days, more)


def test_jamais_plus_de_cent_visionnages_par_reponse(tmp_path):
    base = _base(tmp_path)
    _receive(base, "job-1", [_view(day, "Quille") for day in range(101)])

    found, more = base.search(limit=1000)

    assert (len(found), more) == (100, True)


# --- all or nothing ----------------------------------------------------------

_GOOD = fake.archive("fr")


@pytest.mark.parametrize(("archives", "problem"), [
    ([_GOOD[: len(_GOOD) // 2]], "damaged"),
    ([fake.zipped({"MonActivité.json": fake.activity_json(fake.records("fr"))[:-40]})], "damaged"),
    ([_GOOD, _GOOD[:100]], "damaged"),
    ([fake.html_archive()], "html"),
    ([b"octets quelconques"], "unknown"),
    ([fake.zipped({"photo.jpg": b"x"})], "no_activity"),
    ([], "no_activity"),
], ids=["zip-coupe", "json-coupe", "une-sur-deux", "html", "inconnu", "sans-activite", "rien-recu"])
def test_une_archive_abimee_ne_donne_aucun_visionnage(archives, problem):
    with pytest.raises(UnreadableArchive) as refused:
        read_views(archives)

    assert refused.value.problem == problem


def test_un_enregistrement_interrompu_au_milieu_n_ecrit_rien(tmp_path, monkeypatch):
    base = _base(tmp_path)
    export = base.start_export("job-1", OLDEST)
    folded = []

    def stop(text):
        folded.append(text)
        if len(folded) > 3:  # the second view is being indexed
            raise KeyboardInterrupt
        return text

    monkeypatch.setattr(history, "_fold", stop)
    with pytest.raises(KeyboardInterrupt):
        base.record_export(export, OLDEST + DAY, [_view(1, "Quille"), _view(2, "Étrave")])

    assert base.figures() == (0, None)
    assert base.last_done() is None
    assert base.running_export().until is None


def test_un_processus_tue_pendant_l_enregistrement_ne_laisse_ni_visionnage_ni_export_termine(tmp_path):
    base = _base(tmp_path)
    base.start_export("job-1", OLDEST)
    script = f"""
import os
from rosetta.addons import _youtube_history as history
from rosetta.addons._youtube_archive import View
base = history.open_history({_user(tmp_path)!r})
calls = []
def die(text):
    calls.append(text)
    if len(calls) > 4000:
        os._exit(9)
    return text
history._fold = die
views = [View(n, f"v{{n}}", "Quille " * 50, None) for n in range(5000)]
base.record_export(base.running_export().id, 1, views)
"""

    assert subprocess.run([sys.executable, "-c", script], check=False).returncode == 9

    after = history.open_history(_user(tmp_path))
    assert after.figures() == (0, None)
    assert after.search("quille") == ([], False)
    assert after.last_done() is None
    assert after.running_export().job_id == "job-1"


# --- the exports -------------------------------------------------------------


def test_le_suivi_des_exports(tmp_path):
    base = _base(tmp_path)
    assert base.last_export() is None
    first = base.start_export("job-1", 10)
    base.set_reading(first, True)
    assert base.running_export() == history.Export(first, "job-1", 10, None, None, "running", True, 0)

    base.record_export(first, 15, [])
    second = base.start_export("job-2", 20, since=5)
    base.set_reading(second, True)
    base.fail_export(second)

    done = history.Export(first, "job-1", 10, None, 15, "done", False, 0)
    assert base.last_done() == done
    assert base.export_of_job("job-1") == done
    assert base.last_export() == history.Export(second, "job-2", 20, 5, None, "failed", False, 0)
    assert base.running_export() is None
    base.fail_export(first)
    assert base.export_of_job("job-1") == done


def test_un_seul_export_en_cours_et_chaque_numero_une_fois(tmp_path):
    base = _base(tmp_path)
    first = base.start_export("job-1", 10)
    with pytest.raises(sqlite3.IntegrityError):
        base.start_export("job-2", 20)
    base.fail_export(first)
    with pytest.raises(sqlite3.IntegrityError):
        base.start_export("job-1", 30)


def test_un_export_qui_n_est_pas_en_cours_n_enregistre_rien(tmp_path):
    base = _base(tmp_path)
    export = base.start_export("job-1", 10)
    base.fail_export(export)

    with pytest.raises(ValueError):
        base.record_export(export, 15, [_view(1, "Quille")])

    assert base.figures() == (0, None)
    assert base.export_of_job("job-1").state == "failed"


# --- the file ----------------------------------------------------------------


def test_la_base_et_ses_journaux_sont_en_0600(tmp_path, monkeypatch):
    previous = os.umask(0)
    try:
        base = _base(tmp_path)
        modes = {}

        def look(text):
            for suffix in ("", "-wal", "-shm"):
                modes[suffix] = os.stat(base.path + suffix).st_mode & 0o777
            return text

        monkeypatch.setattr(history, "_fold", look)
        _receive(base, "job-1", [_view(1, "Quille")])
    finally:
        os.umask(previous)

    assert base.path == str(tmp_path / "history" / "lea.db")
    assert modes == {"": 0o600, "-wal": 0o600, "-shm": 0o600}


def test_sans_releve_aucune_base_n_est_creee_et_une_autre_personne_n_a_rien(tmp_path):
    assert history.open_history(_user(tmp_path)) is None
    assert not (tmp_path / "history").exists()

    _receive(_base(tmp_path), "job-1", [_view(1, "Quille")])

    assert history.open_history(_user(tmp_path, "max")) is None


@pytest.mark.parametrize("create", [False, True])
def test_une_base_d_une_version_plus_recente_est_refusee_et_intacte(tmp_path, create):
    path = Path(_base(tmp_path).path)
    db = sqlite3.connect(path)
    db.execute("PRAGMA user_version = 2")
    db.close()
    before = path.read_bytes()

    with pytest.raises(history.NewerHistory, match="version plus récente de Rosetta"):
        history.open_history(_user(tmp_path), create=create)

    assert path.read_bytes() == before


def test_une_base_passee_a_une_version_plus_recente_n_est_plus_ecrite(tmp_path):
    base = _base(tmp_path)
    db = sqlite3.connect(base.path)
    db.execute("PRAGMA user_version = 2")
    db.close()
    before = Path(base.path).read_bytes()

    with pytest.raises(history.NewerHistory):
        base.start_export("job-1", 10)

    assert Path(base.path).read_bytes() == before
