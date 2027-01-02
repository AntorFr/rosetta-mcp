"""The YouTube trial seen by the operator (B-19, P-7): the command in its own process, against the fake Google.

The archives here are invented apart from those of the unit tests; every expected count is written by hand.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import archives_youtube
import pytest
from google_simule import CLIENT_SECRET, CODE, REFRESH_TOKEN, api_error

ROOT = Path(__file__).parent.parent
LAUNCHER = ROOT / "tests" / "essai_youtube_bouchon.py"

# Everything private carries one of these marks: titles, channels, searches, addresses, file names, tokens, secrets.
PRIVATE = ("Zorglub", "Fantasio", "secretmot", "inv-", "UCprive", "youtube.com/", "youtu.be/", "exemple-prive",
           "storage.googleapis.com/", "signature-inventee", "jeton-invente", CLIENT_SECRET, CODE, REFRESH_TOKEN,
           "MonDossierPrive")

_WORDS = {
    "fr": {"watched": "Vous avez regardé", "liked": "Vous avez aimé", "searched": "Vous avez recherché",
           "subscribed": "Vous vous êtes abonné à", "unknown": "Vous avez effleuré",
           "history": "Historique des vidéos regardées", "activity": "Activité sur le Web et les applications",
           "ad": "Provenant des annonces Google"},
    "en": {"watched": "Watched", "liked": "Liked", "searched": "Searched for", "subscribed": "Subscribed to",
           "unknown": "Glanced at", "history": "YouTube watch history", "activity": "Web & App Activity",
           "ad": "From Google Ads"},
}


def _record(words: dict, label: str, number: int, *, path: str = "www.youtube.com/watch?v=", **fields) -> dict:
    return {
        "header": "YouTube",
        "title": f"{words[label]} Zorglub épisode {number}",
        "titleUrl": f"https://{path}inv-{number:05d}",
        "subtitles": [{"name": "Chaîne Fantasio", "url": "https://www.youtube.com/channel/UCprive"}],
        "time": (datetime(2019, 6, 1, 12, 0, tzinfo=UTC) + timedelta(hours=number)).isoformat().replace("+00:00", "Z"),
        "products": ["YouTube"],
        "activityControls": [words["history"]],
        **fields,
    }


def history(language: str) -> list[dict]:
    """117 records: 100 views, 5 shorts, 1 like, 3 ads, 2 Music listenings, 4 unknown labels, 1 withdrawn video, 1 search.

    Estimate by AD-14's rule (watch or shorts address, no details): 100 + 5 + 1 + 4 = 110. Oldest of those: 2016-11-20
    (the ad and the Music listening older than it do not count).
    """
    words = _WORDS[language]
    views = [_record(words, "watched", n) for n in range(100)]
    views[42]["time"] = "2016-11-20T23:00:00.123Z"
    shorts = [_record(words, "watched", n, path="www.youtube.com/shorts/") for n in range(100, 105)]
    like = [_record(words, "liked", 105)]
    ads = [_record(words, "watched", n, details=[{"name": words["ad"]}], activityControls=[words["activity"]]) for n in range(106, 109)]
    music = [_record(words, "watched", n, path="music.youtube.com/watch?v=", header="YouTube Music") for n in range(109, 111)]
    unknown = [_record(words, "unknown", n) for n in range(111, 115)]
    removed = _record(words, "watched", 115)
    del removed["titleUrl"], removed["subtitles"]
    search = _record(words, "searched", 116, path="www.youtube.com/results?search_query=secretmot+")
    search["title"] = f"{words['searched']} secretmot"
    del search["subtitles"]
    ads[0]["time"] = music[0]["time"] = "2011-01-01T00:00:00Z"
    return [*views, *shorts, *like, *ads, *music, *unknown, removed, search]


def zip_of(records: list, name: str = "MonDossierPrive/activite.json") -> bytes:
    return archives_youtube.zipped({name: archives_youtube.activity_json(records)})


class Trial:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.work, self.home, self.tmp, self.harness = (folder / n for n in ("travail", "maison", "tmp", "banc"))
        for path in (self.work, self.home, self.tmp, self.harness):
            path.mkdir()
        keys = self.folder / "clés Google"  # a space and an accent, as a real folder may have
        keys.mkdir()
        self.client = keys / "client_secret.json"
        self.client.write_text(json.dumps({"web": {"client_id": "client-invente.apps.example", "client_secret": CLIENT_SECRET}}))
        self.runs = 0

    def command(self, archives: list[bytes], args: list[str], setup: dict) -> tuple[list[str], dict, Path]:
        self.runs += 1
        paths = []
        for number, data in enumerate(archives):
            path = self.harness / f"{self.runs}-{number}.bin"
            path.write_bytes(data)
            paths.append(str(path))
        config, journal = self.harness / f"{self.runs}.json", self.harness / f"{self.runs}.journal"
        config.write_text(json.dumps({"archives": paths, **setup}))
        env = {**os.environ, "HOME": str(self.home), "TMPDIR": str(self.tmp), "TZ": "UTC",
               "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"}
        return [sys.executable, str(LAUNCHER), str(config), str(journal), *args], env, journal

    def run(self, archives: list[bytes] | None = None, *, args: list[str] | None = None, cwd: Path | None = None, **setup):
        argv, env, journal = self.command(archives or [], args if args is not None else ["--client", str(self.client)], setup)
        done = subprocess.run(argv, env=env, cwd=cwd or self.work, capture_output=True, text=True, timeout=120)
        record = json.loads(journal.read_text())
        out = done.stdout + done.stderr
        self.clean(out, record)
        return done.returncode, out, record

    def clean(self, out: str, record: dict) -> None:
        """What holds whatever the ending: nothing private shown, no file left, nothing revoked."""
        # The command the operator must type again names their own client file: not Google's data.
        shown = out.replace(str(self.client), "<client>")
        assert not [mark for mark in PRIVATE if mark in shown], out
        assert record["left"] == [], out
        assert [p for folder in (self.work, self.home, self.tmp) for p in folder.rglob("*")] == [], out
        assert not [url for _, url in record["requests"] if "revoke" in url or "resetAuthorization" in url]


@pytest.fixture
def trial(tmp_path):
    return Trial(tmp_path)


def ending(out: str) -> str:
    return out.strip().rsplit("\n\n", 1)[-1]


def lines(out: str) -> dict[str, int]:
    """The combinations of the summary: what is on the line -> its count."""
    found = {}
    for line in ending(out).splitlines():
        match = re.match(r"^\s*(\d[\d\u00a0\u202f ]*?)\s{2,}(\S.*\|.*)$", line)
        if match:
            assert match[2] not in found, out
            found[match[2]] = int(re.sub(r"\D", "", match[1]))
    return found


def initiated(record: dict) -> int:
    return sum("portabilityArchive:initiate" in url for _, url in record["requests"])


def only(found: dict[str, int], *fragments: str) -> int:
    matching = [count for line, count in found.items() if all(f in line for f in fragments)]
    assert len(matching) == 1, (fragments, found)
    return matching[0]


# --- access open (B-19, exit criterion) ---------------------------------------


@pytest.mark.parametrize("language", ["fr", "en"])
def test_acces_ouvert_donne_une_ligne_et_un_compte_par_sorte_d_activite(trial, language):
    words = _WORDS[language]
    code, out, record = trial.run([zip_of(history(language))])
    assert code == 0, out
    last = ending(out)
    assert last.startswith("ACCÈS OUVERT\n"), out
    assert "Délai : 30 min" in last and "Format : ZIP" in last, out
    assert "Enregistrements : 117" in last, out
    found = lines(out)
    closed = f"YouTube | YouTube | {words['history']} | – | "
    assert found[f"{closed}adresse watch | « {words['watched']} » (vu, {language})"] == 100, out
    assert found[f"{closed}adresse shorts | « {words['watched']} » (vu, {language})"] == 5, out
    assert found[f"{closed}adresse watch | « {words['liked']} » (aimé, {language})"] == 1, out
    assert found[f"YouTube | YouTube | {words['activity']} | {words['ad']} | adresse watch | « {words['watched']} » (vu, {language})"] == 3, out
    assert only(found, "YouTube Music | YouTube |", words["watched"]) == 2
    assert only(found, "libellé inconnu") == 4
    assert only(found, words["searched"], f", {language})") == 1
    assert only(found, words["watched"], "sans adresse") == 1
    assert sum(found.values()) == 117, out
    for field in ("header 117", "title 117", "titleUrl 116", "subtitles 115", "time 117", "details 3", "products 117", "activityControls 117"):
        assert re.search(rf"\b{field}\b", last), (field, out)
    assert "Visionnages estimés : 110 (adresse watch ou shorts, sans details). Le plus ancien : 2016-11-20." in last, out
    assert initiated(record) == 1


def test_json_seul_est_lu_et_son_format_dit(trial):
    code, out, _ = trial.run([archives_youtube.activity_json(history("fr"))])
    assert code == 0, out
    assert "Format : JSON" in ending(out) and "Visionnages estimés : 110 " in ending(out), out


def test_export_en_deux_archives_additionne_les_comptes(trial):
    records = history("fr")
    code, out, _ = trial.run([zip_of(records[:40]), zip_of(records[40:])])
    assert code == 0, out
    assert "Enregistrements : 117" in out and "Visionnages estimés : 110 " in out, out


def test_export_vide_rend_zero_visionnage_sans_date(trial):
    code, out, _ = trial.run([zip_of([])])
    assert code == 0, out
    assert ending(out).startswith("ACCÈS OUVERT"), out
    assert not re.search(r"Le plus ancien : \d", out), out


def test_texte_prive_dans_un_champ_reste_cache(trial):
    """A title in a field believed closed, a channel in `header`, free text as a field name, a domain without scheme."""
    words = _WORDS["fr"]
    named = _record(words, "watched", 1, header="Chaîne Fantasio", products=["Zorglub épisode 1"])
    linked = _record(words, "watched", 2, activityControls=["exemple-prive.fr/page"], details=[{"name": "Vu : Zorglub épisode 2"}])
    odd = _record(words, "watched", 3, **{"Zorglub épisode 3": "x"})
    bare = {**_record(words, "watched", 4), "title": "Zorglub sans libellé"}
    subscribed = _record(words, "subscribed", 5, path="www.youtube.com/channel/UCprive")
    subscribed["title"] = f"{words['subscribed']} Chaîne Fantasio"
    elsewhere = _record(words, "watched", 6, path="exemple-prive.fr/", description="Zorglub", locationInfos=[{"url": "https://exemple-prive.fr/ici"}])
    other = archives_youtube.zipped({
        "MonDossierPrive/activite.json": archives_youtube.activity_json([named, linked, odd, bare, subscribed, elsewhere]),
        "MonDossierPrive/Zorglub.jpg": b"x",
        "MonDossierPrive/note.Fantasio": b"x",
        "MonDossierPrive/abonnements.json": '{"Zorglub": "Chaîne Fantasio"}'.encode(),
    })
    code, out, _ = trial.run([other])
    assert code == 0, out
    assert "Enregistrements : 6" in out, out


def test_libelle_a_espace_insecable_est_reconnu(trial):
    record = _record(_WORDS["fr"], "watched", 1)
    record["title"] = "Vous\u00a0avez\u00a0regardé\u00a0Zorglub"
    _, out, _ = trial.run([zip_of([record])])
    assert only(lines(out), "« Vous avez regardé » (vu, fr)") == 1


def test_archive_illisible_laisse_l_acces_ouvert_et_le_dit(trial):
    code, out, _ = trial.run([archives_youtube.html_archive("fr")])
    assert code == 0, out
    assert ending(out).startswith("ACCÈS OUVERT") and "HTML" in ending(out), out


def test_attente_de_cinq_heures_dit_ou_elle_en_est(trial):
    code, out, _ = trial.run([zip_of(history("fr"))], export_seconds=5 * 3600)
    assert code == 0, out
    assert "Délai : 5 h 00 min" in out, out
    # every 5 minutes for an hour, then every 15: 12 + 16 readings, one line each
    assert len(re.findall(r"^\d\d:\d\d .*en cours", out, re.M)) >= 26, out


# --- access refused -----------------------------------------------------------

_DENIED = "The application may not access this scope."


@pytest.mark.parametrize("setup, words", [
    ({"consent": "blocked"}, "admin_policy_enforced"),
    ({"token_error": (400, {"error": "invalid_scope", "error_description": _DENIED})}, _DENIED),
    ({"initiate_error": api_error(403, "PERMISSION_DENIED", _DENIED, reason="APP_NOT_ALLOWED")}, _DENIED),
], ids=["accord", "jeton", "demande"])
def test_refus_de_google_rend_acces_refuse_avec_ses_mots(trial, setup, words):
    code, out, _ = trial.run(**setup)
    assert code == 1, out
    assert ending(out).startswith("ACCÈS REFUSÉ"), out
    assert words in ending(out), out


def test_mots_de_google_ne_montrent_ni_jeton_ni_secret_ni_adresse(trial):
    message = (f"Denied for jeton-invente-1 {REFRESH_TOKEN} {CLIENT_SECRET} "
               "https://www.youtube.com/watch?v=inv-9 https://storage.googleapis.com/b/o?sig=signature-inventee fin")
    code, out, _ = trial.run(initiate_error=api_error(403, "PERMISSION_DENIED", message))
    assert code == 1, out
    assert "Denied for" in ending(out) and "fin" in ending(out), out


def test_adresse_d_archive_refusee_par_le_stockage_ne_sort_pas(trial):
    code, out, record = trial.run([zip_of(history("fr"))], redirect="https://ailleurs.example/Zorglub?sig=signature-inventee")
    assert code == 0, out
    assert not [url for _, url in record["requests"] if "ailleurs.example" in url], out
    # the host alone is named (AD-essai-5), never the address
    assert "ailleurs.example" in ending(out) and "ailleurs.example/" not in out, out


# --- without verdict: not a refusal --------------------------------------------


@pytest.mark.parametrize("setup, hint", [
    ({"consent": "declined"}, "access_denied"),
    ({"consent": "without_box"}, "historique"),
    ({"consent": "silent"}, "15 minutes"),
    ({"initiate_error": api_error(403, "PERMISSION_DENIED", "API disabled.", reason="SERVICE_DISABLED")}, "activer les deux API"),
    ({"token_error": (401, {"error": "invalid_client"})}, "README"),
], ids=["decline", "sans_case", "sans_reponse", "api_non_activee", "client_inconnu"])
def test_autre_fin_n_est_pas_un_refus(trial, setup, hint):
    code, out, _ = trial.run(**setup)
    assert code == 2, out
    assert ending(out).startswith("SANS VERDICT"), out
    assert "ACCÈS REFUSÉ" not in out and hint in ending(out), out


def test_fichier_client_absent_dit_sans_verdict_sans_ouvrir_google(trial):
    code, out, record = trial.run(args=["--client", str(trial.folder / "absent.json")])
    assert code == 2 and ending(out).startswith("SANS VERDICT"), out
    assert record["opened"] == [] and record["requests"] == []


def test_port_pris_arrete_avant_google(trial):
    with socket.socket() as busy:
        busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        busy.bind(("127.0.0.1", 8714))
        busy.listen()
        code, out, record = trial.run()
    assert code == 2 and "8714" in out, out
    assert record["opened"] == []


def test_export_deja_demande_donne_son_numero_et_l_heure(trial):
    error = api_error(429, "RESOURCE_EXHAUSTED", "Quota.", metadata={"previous_job_ids": "export-hier-8",
                                                                  "timestamp_after_24hrs": "2026-01-16T07:12:00Z"})
    code, out, _ = trial.run(initiate_error=error)
    assert code == 2, out
    assert "07:12" in ending(out) and "--export export-hier-8" in ending(out), out


# --- cut, then run again (exit criterion) --------------------------------------


def _cut_after_number(trial: Trial) -> tuple[str, str]:
    """Run until the export's number is printed, kill the process, return (number, printed command)."""
    argv, env, _ = trial.command([], ["--client", str(trial.client)], {"export_seconds": 10**9, "pause": 0.2})
    process = subprocess.Popen(argv, env=env, cwd=trial.work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = ""
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            line = process.stdout.readline()
            out += line
            match = re.search(r"(python scripts/essai_youtube\.py .*--export (\S+))", line)
            if match:
                return match[2], match[1]
            assert line, out
        raise AssertionError(out)
    finally:
        process.kill()
        process.wait()
        process.stdout.close()


def test_coupee_puis_relancee_suit_le_meme_export_avec_un_nouvel_accord(trial):
    number, printed = _cut_after_number(trial)
    assert number == "export-invente-1"
    args = shlex.split(printed)[2:]  # exactly what the operator copies, run from the root of the clone
    code, out, record = trial.run([zip_of(history("fr"))], args=args, cwd=ROOT, jobs=[number], elapsed=3 * 3600)
    assert code == 0, out
    assert ending(out).startswith("ACCÈS OUVERT"), out
    assert "au plus" in ending(out) and "Visionnages estimés : 110 " in ending(out), out
    assert initiated(record) == 0
    assert len(record["opened"]) == 1
    assert any(f"/archiveJobs/{number}/" in url for _, url in record["requests"])


def test_ctrl_c_pendant_l_attente_redonne_la_commande_de_reprise(trial):
    argv, env, journal = trial.command([], ["--client", str(trial.client)], {"export_seconds": 10**9, "pause": 0.2})
    process = subprocess.Popen(argv, env=env, cwd=trial.work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        out = ""
        while "en cours" not in out:
            line = process.stdout.readline()
            assert line, out
            out += line
        process.send_signal(signal.SIGINT)
        out += process.communicate(timeout=30)[0]
    finally:
        process.kill()
        process.wait()
    trial.clean(out, json.loads(journal.read_text()))
    assert process.returncode == 2, out
    assert ending(out).startswith("SANS VERDICT") and "--export export-invente-1" in ending(out), out
    assert "Traceback" not in out, out


def test_reprise_refusee_par_google_dit_quand_redemander(trial):
    args = ["--client", str(trial.client), "--export", "export-hier-8"]
    refusal = api_error(403, "PERMISSION_DENIED", "This job belongs to another grant.")
    code, out, record = trial.run(args=args, state_error=refusal)
    assert code == 2, out
    last = ending(out)
    assert "This job belongs to another grant." in last, out
    # the fake's clock starts on 2026-01-15 at 09:35 UTC: at the latest 24 hours later
    assert "09:35" in last and re.search(r"16/01|2026-01-16|16 janvier|demain", last), out
    assert initiated(record) == 0


# --- what the operator reads before (B-19, README) -----------------------------


def test_readme_donne_les_etapes_de_console_et_l_adresse_que_la_commande_demande(trial):
    section = (ROOT / "README.md").read_text().split("## YouTube: the history trial", 1)[1].split("\n## ", 1)[0]
    for text in ("YouTube Data API v3", "Data Portability API", "In production", "Web application",
                 "<ROSETTA_EXTERNAL_URL>/google/callback",
                 "http://localhost:8714/", "python scripts/essai_youtube.py --client", "--export"):
        assert text in section, text
    # AD-9 (2026-12-27): one return address for the hub, the old ones are declared nowhere.
    for doc in ("README.md", "docs/addons.md"):
        for gone in ("/youtube/callback", "/youtube/history/callback", "$ROSETTA_YOUTUBE_DATA/client_secret.json"):
            assert gone not in (ROOT / doc).read_text(), f"{doc} : {gone}"
    _, _, record = trial.run(consent="declined")
    asked = parse_qs(urlsplit(record["opened"][0]).query)
    assert asked["redirect_uri"] == ["http://localhost:8714/"]
    assert asked["scope"] == ["https://www.googleapis.com/auth/dataportability.myactivity.youtube"]
