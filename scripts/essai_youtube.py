#!/usr/bin/env python3
"""The trial: does Google open the export of one's YouTube history? (P-7, AD-essai-1 to AD-essai-6)

    python scripts/essai_youtube.py --client <downloaded client file> [--export <number>]

Exit code: 0 access open, 1 access refused by Google, 2 no verdict. This file holds the
conversation with the operator; what the hub will reuse is in `rosetta.addons`.
It keeps neither token nor archive, never revokes, and prints no record of the archive.
"""

from __future__ import annotations

import argparse
import asyncio
import hmac
import os
import re
import secrets
import shlex
import sys
import threading
import unicodedata
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from rosetta.addons import _youtube_export as export
from rosetta.addons._common import google_client
from rosetta.addons._youtube_archive import summarize

PORT = 8714
REDIRECT_URI = f"http://localhost:{PORT}/"
CONSENT_WAIT = 15 * 60
DAY = 24 * 3600
MAX_RETRIES = 3  # Google's own limit on one job
EXCHANGE_ATTEMPTS = 3
DOWNLOAD_ATTEMPTS = 13  # five minutes apart: an hour, well within the 6 hours the addresses live

OPEN, REFUSED, UNDECIDED = 0, 1, 2
_TITLES = {OPEN: "ACCÈS OUVERT", REFUSED: "ACCÈS REFUSÉ", UNDECIDED: "SANS VERDICT"}

_JOB = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._~-]{0,199}")
_PRIVATE_ADDRESS = re.compile(r"\S*(?:youtube\.com|youtu\.be|storage\.googleapis\.com)/\S*", re.IGNORECASE)
# Refusals of this application or of this scope; any other failure of a token or consent says nothing about the access.
_REFUSALS = {"invalid_scope", "unauthorized_client", "admin_policy_enforced", "org_internal"}
_CONSOLE = {
    "SERVICE_DISABLED": "Une API n'est pas activée dans la console : refaire l'étape « activer les deux API » du README, puis relancer.",
    "ACCESS_TOKEN_SCOPE_INSUFFICIENT": "Le jeton n'a pas le périmètre de l'historique : relancer et cocher la case de l'historique YouTube.",
    "invalid_client": "Google ne reconnaît pas ce client : refaire l'étape « client OAuth » du README (télécharger de nouveau le fichier), puis relancer.",
    "redirect_uri_mismatch": f"L'adresse de retour {REDIRECT_URI} n'est pas déclarée : refaire l'étape « client OAuth » du README, puis relancer.",
}
_AGAIN = "Relancer la commande."


class Verdict(Exception):
    """The ending: its code and the lines of the last block."""

    def __init__(self, code: int, *lines: str) -> None:
        super().__init__(code)
        self.code = code
        self.lines = [line for line in lines if line]


def say(line: str) -> None:
    print(line, flush=True)


def clock(instant: float) -> str:
    return datetime.fromtimestamp(instant).strftime("%H:%M")


def day_and_clock(instant: float) -> str:
    return datetime.fromtimestamp(instant).strftime("le %d/%m/%Y à %H:%M")


def span(seconds: float) -> str:
    hours, minutes = divmod(max(0, round(seconds / 60)), 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


class Trial:
    def __init__(self, client_path: str, job: str | None) -> None:
        self.client_path = client_path
        self.job = job
        self.resumed = job is not None
        self.step = "lecture du fichier client"
        self.hidden: list[str] = []  # secrets, blanked out of anything Google says

    # --- what Google says ----------------------------------------------------

    def clean(self, text: str) -> str:
        """Google's words as received: no control characters, no secret, 500 characters at most."""
        for value in self.hidden:
            if value:
                text = text.replace(value, "[masqué]")
        text = "".join(" " if unicodedata.category(c).startswith("C") or c in "\u2028\u2029" else c for c in text)
        return _PRIVATE_ADDRESS.sub("[adresse masquée]", text).strip()[:500]

    def words(self, error: export.GoogleError) -> str:
        said = " — ".join(part for part in (error.code, error.message) if part)
        return f"Mots de Google : {self.clean(said)}"

    def hold(self, grant: export.Grant) -> None:
        for value in (grant.access_token, grant.refresh_token):
            if value and value not in self.hidden:
                self.hidden.append(value)

    def resume_command(self) -> str:
        return f"python scripts/essai_youtube.py --client {shlex.quote(self.client_path)} --export {self.job}"

    def resume_line(self) -> str:
        return f"Pour reprendre : {self.resume_command()}" if self.job else ""

    def undecided_on(self, error: export.GoogleError) -> Verdict:
        """A refusal of Google that says nothing about the access."""
        advice = next((_CONSOLE[key] for key in [error.code, *sorted(error.reasons)] if key in _CONSOLE), "")
        return Verdict(UNDECIDED, self.words(error), advice or (self.resume_line() or _AGAIN))

    # --- consent -------------------------------------------------------------

    def client(self) -> dict:
        if not os.path.isfile(self.client_path):
            raise Verdict(UNDECIDED, f"Fichier client absent : {self.client_path}",
                          "Le télécharger depuis la console Google (README, « client OAuth ») et donner son chemin à --client.")
        try:
            client = google_client(self.client_path)
        except Exception:  # a JSON file of another shape
            client = ""
        if isinstance(client, str):
            raise Verdict(UNDECIDED, "Fichier client illisible ou sans client_id/client_secret.",
                          "Le télécharger de nouveau depuis la console Google (README, « client OAuth »).")
        self.hidden.append(client["client_secret"])
        return client

    async def consent(self, client: dict) -> export.Grant:
        self.step = "accord"
        state = secrets.token_urlsafe(32)
        verifier, challenge = export.pkce()
        self.hidden.append(verifier)
        answer: dict[str, str] = {}
        answered = threading.Event()
        try:
            server = _listen(state, answer, answered)
        except OSError:
            raise Verdict(UNDECIDED, f"Le port {PORT} du poste est déjà pris : Google n'a pas été ouvert.",
                          "Fermer le programme qui l'occupe, puis relancer.") from None
        try:
            url = export.consent_url(client["client_id"], REDIRECT_URI, state, challenge)
            say("Accord à donner dans le navigateur (30 jours). S'il ne s'ouvre pas, ouvrir cette adresse :")
            say(url)
            try:
                export._open_browser(url)
            except Exception:
                say("Le navigateur ne s'est pas ouvert.")
            deadline = export._now() + CONSENT_WAIT
            while not answered.is_set() and export._now() < deadline:
                await export._sleep(1)
        finally:
            server.shutdown()
            server.server_close()
        if not answered.is_set():
            raise Verdict(UNDECIDED, "Pas de réponse de Google en 15 minutes.",
                          "Si Google a affiché un refus sur sa propre page, ses mots sont le verdict à rapporter. Sinon, relancer la commande.")
        if "error" in answer:
            self.consent_refused(answer["error"], answer.get("error_description", ""))
        self.hidden.append(answer["code"])
        return await self.exchange(client, answer["code"], verifier)

    def consent_refused(self, code: str, description: str) -> None:
        said = f"Mots de Google : {self.clean(' — '.join(part for part in (code, description) if part))}"
        if code == "access_denied":
            raise Verdict(UNDECIDED, said,
                          "Google répond de même que l'accord soit décliné ou l'application bloquée : est-ce vous qui avez refusé ? "
                          "Relancer la commande et accepter ; si Google affiche un blocage sur sa page, ses mots sont le verdict à rapporter.")
        if code in _CONSOLE:
            raise Verdict(UNDECIDED, said, _CONSOLE[code])
        if code in ("server_error", "temporarily_unavailable"):
            raise Verdict(UNDECIDED, said, "Panne passagère chez Google : relancer la commande.")
        raise Verdict(REFUSED, said)

    async def exchange(self, client: dict, code: str, verifier: str) -> export.Grant:
        self.step = "échange du code"
        for attempt in range(1, EXCHANGE_ATTEMPTS + 1):
            try:
                grant = await export.exchange_code(client, code, verifier, REDIRECT_URI)
                break
            except export.Unreachable:
                if attempt == EXCHANGE_ATTEMPTS:
                    raise Verdict(UNDECIDED, "Google injoignable après l'accord (réseau ou panne).", _AGAIN) from None
                say(f"{clock(export._now())}  Google injoignable, nouvel essai.")
                await export._sleep(10)
            except export.GoogleError as error:
                if error.code in _REFUSALS:
                    raise Verdict(REFUSED, self.words(error)) from None
                raise self.undecided_on(error) from None
        self.hold(grant)
        if export.SCOPE not in grant.scopes:
            raise Verdict(UNDECIDED, "Accord incomplet : l'historique YouTube n'a pas été accordé.",
                          "Relancer la commande et cocher la case de l'historique YouTube.")
        return grant

    # --- the export ----------------------------------------------------------

    async def request(self, grant: export.Grant) -> None:
        self.step = "demande d'export"
        while True:
            try:
                job = await export.initiate(grant)
                break
            except export.Unreachable:
                say(f"{clock(export._now())}  réseau ou Google injoignable, nouvel essai dans 1 min")
                await wait(60)
            except export.GoogleError as error:
                self.request_refused(error)
        self.take(job)
        say(f"Export demandé à {clock(export._now())}, numéro {self.job}. Si la commande est coupée : {self.resume_command()}")

    def take(self, job: str) -> None:
        if not _JOB.fullmatch(job):
            raise Verdict(UNDECIDED, "Google a rendu un numéro d'export d'une forme inattendue.", _AGAIN)
        self.job = job

    def request_refused(self, error: export.GoogleError) -> None:
        if error.status == 429 or error.code in ("RESOURCE_EXHAUSTED", "FAILED_PRECONDITION"):
            previous = error.detail("previous_job_ids")
            if isinstance(previous, str):
                previous = previous.strip("[] ").split(",")
            numbers = [str(n).strip(" \"'") for n in previous] if isinstance(previous, list) else []
            numbers = [n for n in numbers if _JOB.fullmatch(n)]
            after = _instant(error.detail("timestamp_after_24hrs"))
            when = (f"Un nouvel export peut être demandé {day_and_clock(after)}." if after is not None
                    else f"Un nouvel export peut être demandé au plus tard {day_and_clock(export._now() + DAY)}.")
            if numbers:
                self.job = numbers[-1]
            raise Verdict(UNDECIDED, "Google a déjà un export demandé depuis moins de 24 h.", self.words(error),
                          f"Numéro de l'export précédent : {', '.join(numbers)}." if numbers else "", when, self.resume_line())
        oversight = error.code in _CONSOLE or error.reasons & _CONSOLE.keys()
        if not oversight and (error.status == 403 or error.code == "PERMISSION_DENIED"):
            raise Verdict(REFUSED, self.words(error))
        raise self.undecided_on(error)

    async def follow(self, grant: export.Grant) -> tuple[dict, float, int]:
        """Read the state until the export is complete: (state, instant of that reading, interval then)."""
        self.step = "suivi de l'export"
        started = export._now()
        since = "la reprise" if self.resumed else "la demande"
        retries = 0
        first = True
        while True:
            interval = 300 if export._now() - started < 3600 else 900
            if not (first and self.resumed):
                await wait(interval)
            first = False
            try:
                answer = await export.archive_state(grant, self.job)
                self.hold(grant)
                now = export._now()
                state = answer.get("state")
                if state == "COMPLETE":
                    say(f"{clock(now)}  prêt")
                    return answer, now, interval
                if state == "FAILED":
                    if retries == MAX_RETRIES:
                        raise Verdict(UNDECIDED, f"L'export a échoué, et encore après {MAX_RETRIES} relances.",
                                      f"Redemander un export au plus tard {day_and_clock(now + DAY)}.")
                    job = await export.retry(grant, self.job)
                    retries += 1
                    self.take(job)
                    say(f"{clock(now)}  export en échec, relancé ({retries}/{MAX_RETRIES}), numéro {self.job}. "
                        f"Si la commande est coupée : {self.resume_command()}")
                elif state == "IN_PROGRESS":
                    say(f"{clock(now)}  en cours depuis {span(now - started)} (depuis {since})")
                elif state == "CANCELLED":
                    raise Verdict(UNDECIDED, "L'export a été annulé chez Google.",
                                  f"Redemander un export au plus tard {day_and_clock(now + DAY)}.")
                else:
                    say(f"{clock(now)}  état non reconnu, nouvelle lecture plus tard")
            except export.Unreachable:
                say(f"{clock(export._now())}  réseau ou Google injoignable, l'attente continue")
            except export.GoogleError as error:
                if error.status == 429:
                    say(f"{clock(export._now())}  Google demande d'attendre, l'attente continue")
                    continue
                oversight = error.code in _CONSOLE or error.reasons & _CONSOLE.keys()
                if self.resumed and not oversight and error.code != "invalid_grant" and error.status in (400, 403, 404):
                    raise Verdict(UNDECIDED, "Google refuse la reprise de cet export.", self.words(error),
                                  f"Un nouvel export peut être demandé au plus tard {day_and_clock(export._now() + DAY)}, "
                                  "en relançant la commande sans --export.") from None
                raise self.undecided_on(error) from None

    # --- the archive ---------------------------------------------------------

    async def verdict(self, answer: dict, found: float, interval: int, requested: float | None) -> Verdict:
        self.step = "réception de l'archive"
        start = _instant(answer.get("exportTime"))
        start = requested if start is None else start
        if start is None:
            delay = "Délai : inconnu (Google ne donne pas l'heure de la demande)."
        elif self.resumed:
            delay = f"Délai : au plus {span(found - start)}."
        else:
            delay = f"Délai : {span(found - start)} (à {interval // 60} min près)."
        # The export is complete: whatever becomes of the archive, the access is open (AD-essai-4).
        try:
            urls = answer.get("urls")
            received = await self.receive(urls if isinstance(urls, list) else [])
            if received is None:
                return Verdict(OPEN, delay, "Archive non lue : réception impossible (réseau ou panne du stockage).", self.resume_line())
            if received.problem:
                return Verdict(OPEN, delay, _not_received(received, self.clean(received.host or "")[:100]))
            self.step = "lecture de l'archive"
            text = summarize(received.archives).text()
        except Exception as error:
            return Verdict(OPEN, delay, f"Archive non lue : échec inattendu ({type(error).__name__}) à l'étape « {self.step} ».")
        return Verdict(OPEN, f"{delay} {text}") if text.startswith("Format") else Verdict(OPEN, delay, text)

    async def receive(self, urls: list) -> export.Received | None:
        for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
            try:
                return await export.download(urls)
            except export.Unreachable:
                if attempt == DOWNLOAD_ATTEMPTS:
                    return None
                say(f"{clock(export._now())}  réception de l'archive interrompue, nouvel essai dans 5 min")
                await wait(300)

    async def run(self) -> Verdict:
        if self.job is not None and not _JOB.fullmatch(self.job):
            self.job = None
            raise Verdict(UNDECIDED, "Le numéro donné à --export n'a pas la forme d'un numéro d'export.",
                          "Recopier le numéro affiché par la commande.")
        grant = await self.consent(self.client())
        requested = None
        if not self.resumed:
            await self.request(grant)
            requested = export._now()
        answer, found, interval = await self.follow(grant)
        return await self.verdict(answer, found, interval, requested)


def _not_received(received: export.Received, host: str) -> str:
    size = f" (taille annoncée : {received.size / 1024 / 1024:.0f} Mio)" if received.size else ""
    why = {
        "none": "Google n'a donné aucune adresse.",
        "address": "l'adresse donnée n'est pas une adresse https du stockage de Google.",
        "host": f"elle vient d'un hôte inattendu ({host}), qui n'a pas été appelé.",
        "redirect": f"le stockage redirige{f' vers {host}' if host else ''}, redirection non suivie.",
        "refused": f"le stockage refuse l'adresse (HTTP {received.status}), peut-être expirée.",
        "too_large": f"elle dépasse 200 Mio reçus{size}.",
    }
    return f"Archive non lue : {why[received.problem]}"


def _instant(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


async def wait(seconds: float) -> None:
    """Wait by the wall clock, a minute at a time: a workstation that slept goes on as soon as it wakes."""
    until = export._now() + seconds
    while (left := until - export._now()) > 0:
        await export._sleep(min(60, left))


def _listen(state: str, answer: dict, answered: threading.Event) -> ThreadingHTTPServer:
    """Listen on the loopback for the one answer that bears `state`."""
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def do_GET(self) -> None:
            try:
                parts = urlsplit(self.path)
                query = {name: values[0] for name, values in parse_qs(parts.query).items()}
            except ValueError:
                parts, query = None, {}
            ours = (parts is not None and parts.path == "/"
                    and hmac.compare_digest(query.get("state", "").encode(), state.encode())
                    and bool(query.get("code") or query.get("error")))
            with lock:
                ours = ours and not answer
                if ours:
                    answer.update({k: v for k, v in query.items() if k in ("code", "error", "error_description") and v})
            body = ("Réponse reçue. Retournez au terminal." if ours else "Réponse refusée.").encode()
            self.send_response(200 if ours else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            if ours:
                self.wfile.flush()
                answered.set()

        def log_message(self, *args) -> None:  # the request line holds the code
            pass

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address) -> None:  # no trace on the terminal
            pass

    server = Server(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Essai : Google ouvre-t-il l'export de l'historique YouTube ?")
    parser.add_argument("--client", required=True, help="fichier client OAuth téléchargé de la console Google")
    parser.add_argument("--export", help="numéro d'un export déjà demandé, à suivre sans en demander un autre")
    args = parser.parse_args(argv)
    trial = Trial(args.client, args.export)
    try:
        verdict = asyncio.run(trial.run())
    except Verdict as ending:
        verdict = ending
    except KeyboardInterrupt:
        verdict = Verdict(UNDECIDED, "Commande interrompue.", trial.resume_line() or _AGAIN)
    except Exception as error:  # its text may hold a signed address or a code: its kind only
        verdict = Verdict(UNDECIDED, f"Échec inattendu ({type(error).__name__}) à l'étape « {trial.step} ».",
                          trial.resume_line() or _AGAIN)
    say("")
    say(_TITLES[verdict.code])
    for line in verdict.lines:
        say(line)
    return verdict.code


if __name__ == "__main__":
    sys.exit(main())
