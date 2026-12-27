"""The trial of the YouTube history, on the hub: does Google open the export to its holder?

`start` asks for the export right after the consent, `look` reads where it stands each time the
holder opens the page. Both return the trial as it is kept in the holder's record: the job's
number, its dates, and the verdict once there is one. Never a token, a title, a channel nor an
address: the archive is read in memory and only its summary (AD-essai-5) is kept.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import Callable
from datetime import datetime

from . import _youtube_export as export
from ._youtube_archive import summarize

OPEN, REFUSED, UNDECIDED = "ouvert", "refusé", "sans verdict"
DAY = 24 * 3600
LOOK_EVERY = 60  # seconds between two questions to Google, however often the page is reloaded
MAX_RETRIES = 3  # Google's own limit on one job

_JOB = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._~-]{0,199}")
_PRIVATE_ADDRESS = re.compile(r"\S*(?:youtube\.com|youtu\.be|storage\.googleapis\.com)/\S*", re.IGNORECASE)
# Refusals of this application or of this scope; any other failure says nothing about the access.
REFUSALS = {"invalid_scope", "unauthorized_client", "admin_policy_enforced", "org_internal"}
_OVERSIGHTS = {
    "SERVICE_DISABLED": "La « Data Portability API » n'est pas activée dans le projet Google : l'activer, puis recommencer.",
    "ACCESS_TOKEN_SCOPE_INSUFFICIENT": "L'accord ne porte pas sur l'historique : recommencer en cochant sa case.",
    "invalid_grant": "L'accord a été retiré ou a expiré : recommencer.",
}


def running(trial: object) -> bool:
    return isinstance(trial, dict) and bool(trial.get("job")) and not trial.get("verdict")


def ended(verdict: str, *lines: str, **kept) -> dict:
    return {**kept, "verdict": verdict, "lines": [line for line in lines if line], "ended_at": int(export._now())}


def _words(error: export.GoogleError, grant: export.Grant) -> str:
    """Google's words as received: no control characters, no token, no address, 500 characters at most."""
    said = " — ".join(part for part in (error.code, error.message) if part)
    for value in (*grant.issued, grant.client["client_secret"]):
        said = said.replace(value, "[masqué]") if value else said
    said = "".join(" " if unicodedata.category(c).startswith("C") or c in "\u2028\u2029" else c for c in said)
    return f"Mots de Google : {_PRIVATE_ADDRESS.sub('[adresse masquée]', said).strip()[:500]}"


def _failed(error: export.GoogleError, grant: export.Grant, *, asking: bool, **kept) -> dict:
    advice = next((_OVERSIGHTS[key] for key in [error.code, *sorted(error.reasons)] if key in _OVERSIGHTS), "")
    refused = error.code in REFUSALS or (asking and error.code == "PERMISSION_DENIED")
    if refused and not advice:
        return ended(REFUSED, _words(error, grant), **kept)
    return ended(UNDECIDED, _words(error, grant), advice, **kept)


def _previous_job(error: export.GoogleError) -> str | None:
    """The number of the export Google already holds, when it refuses a second one in 24 hours."""
    previous = error.detail("previous_job_ids")
    if isinstance(previous, str):
        previous = previous.strip("[] ").split(",")
    numbers = [str(n).strip(" \"'") for n in previous] if isinstance(previous, list) else []
    return next((n for n in reversed(numbers) if _JOB.fullmatch(n)), None)


async def start(grant: export.Grant) -> dict:
    """Ask for the export. An export asked less than 24 hours ago is followed instead."""
    now = int(export._now())
    try:
        job = await export.initiate(grant)
    except export.Unreachable:
        return ended(UNDECIDED, "Google n'a pas répondu à la demande d'export : recommencer plus tard.")
    except export.GoogleError as error:
        if error.status == 429 or error.code in ("RESOURCE_EXHAUSTED", "FAILED_PRECONDITION"):
            job = _previous_job(error)
            if job:
                return {"job": job, "requested_at": None, "retries": 0}
            return ended(UNDECIDED, _words(error, grant), "Un export a déjà été demandé depuis moins de 24 h : recommencer demain.")
        return _failed(error, grant, asking=True)
    if not _JOB.fullmatch(job):
        return ended(UNDECIDED, "Google a rendu un numéro d'export d'une forme inattendue.")
    return {"job": job, "requested_at": now, "retries": 0}


async def look(grant: export.Grant, trial: dict, keep: Callable[[dict], None]) -> dict:
    """The trial after one question to Google; unchanged but for `looked_at` while it runs.

    `keep` records the trial just before the archive is received: should its size kill the hub,
    the next look says so instead of killing it again.
    """
    now = export._now()
    trial = {**trial, "looked_at": int(now)}
    kept = {key: trial.get(key) for key in ("job", "requested_at", "retries")}
    try:
        answer = await export.archive_state(grant, trial["job"])
        state = answer.get("state")
        if state == "FAILED" and (trial.get("retries") or 0) < MAX_RETRIES:
            job = await export.retry(grant, trial["job"])
            if _JOB.fullmatch(job):
                return {**trial, "job": job, "retries": (trial.get("retries") or 0) + 1}
    except export.Unreachable:
        return trial
    except export.GoogleError as error:
        return trial if error.status == 429 else _failed(error, grant, asking=False, **kept)
    if state in ("FAILED", "CANCELLED"):
        return ended(UNDECIDED, "L'export a échoué ou a été annulé chez Google : recommencer après 24 h.", **kept)
    if state != "COMPLETE":
        return trial
    if trial.get("reading"):
        return ended(OPEN, "Export prêt.", "Archive non lue : sa lecture a déjà été interrompue une fois.", **kept)
    keep({**trial, "reading": True})
    try:
        lines = await _read(answer)
    except export.Unreachable:
        return trial  # the addresses are given again at the next look
    delay = _delay(answer.get("exportTime"), trial.get("requested_at"), now)
    return ended(OPEN, delay, *lines, **kept)


async def _read(answer: dict) -> list[str]:
    """What the archive holds. The export is complete: whatever becomes of it, the access is open."""
    urls = answer.get("urls")
    received = await export.download(urls if isinstance(urls, list) else [])
    if received.problem:
        return [f"Archive non reçue ({received.problem}{f', HTTP {received.status}' if received.status else ''})."]
    try:
        return (await asyncio.to_thread(lambda: summarize(received.archives).text())).splitlines()
    except Exception as error:  # its text may quote the archive: its kind only
        return [f"Archive reçue, non lue ({type(error).__name__})."]


def _delay(started: object, requested_at: object, now: float) -> str:
    try:
        begin = datetime.fromisoformat(str(started)).timestamp()
    except (ValueError, OverflowError, OSError):
        begin = requested_at if isinstance(requested_at, (int, float)) else None
    if begin is None:
        return "Export prêt, délai inconnu."
    hours, minutes = divmod(max(0, round((now - begin) / 60)), 60)
    return f"Export prêt, au plus {f'{hours} h {minutes:02d}' if hours else f'{minutes} min'} après la demande."
