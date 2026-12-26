"""`youtube` addon - the caller's own YouTube playlists, user-data class (AD-8).

The holder grants access once in a browser (`/youtube/enroll` -> Google's consent ->
`/youtube/callback`, behind the ingress SSO); the refresh token stays server-side, one
file per holder under ROSETTA_YOUTUBE_DATA. The OAuth client is the addon's own
`client_secret.json` there (AD-9): without it every tool answers "non provisionné".
Nothing read from the YouTube Data API is stored, and the logs carry the tool, the HTTP
status and Google's reason: never a title, a token nor a holder's file name (B-18).

The result page of a grant is E-1 (`docs/ecrans.md`): a table of states (AD-playlists-3).

Tool descriptions are in French - runtime UX for the household agents.
"""

from __future__ import annotations

import html
import logging
import os
import re
from datetime import datetime
from typing import NamedTuple
from zoneinfo import ZoneInfo

import httpx
from starlette.responses import HTMLResponse, RedirectResponse

from . import _youtube_export as export
from ._common import (
    bridged_subject,
    dig,
    enrol_page,
    google_client,
    http_client,
    new_server,
    read_user,
    remote_user,
    retour_d_un_autre,
    state_codec,
    user_file,
    write_user,
)

# At INFO, httpx logs the addresses it calls.
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("rosetta.youtube")

identity = "user"

mcp = new_server("youtube")

API = "https://www.googleapis.com/youtube/v3"
SCOPE_PLAYLISTS = "https://www.googleapis.com/auth/youtube"
PAGE_SIZE = 50
DEFAULT_TZ = "Europe/Paris"

# Test hook. Without its own, the one of `_youtube_export`: one fake Google replaces both.
_transport = None


def _client() -> httpx.AsyncClient:
    return http_client(_transport or export._transport)


# --------------------------------------------------------------------------
# Store (server-side only)
# --------------------------------------------------------------------------

def _data_dir() -> str:
    return os.environ.get("ROSETTA_YOUTUBE_DATA", "/data/youtube")


def _user_file(sub: str) -> str:
    return user_file(_data_dir(), sub)


def _record(sub: str) -> dict:
    record = read_user(_user_file(sub), {})
    return record if isinstance(record, dict) else {}


def _oauth_client() -> dict | str:
    """client_id/client_secret of the addon's own client file, or why not."""
    return google_client(os.path.join(_data_dir(), "client_secret.json"))


def _enrol_address(suffix: str = "/youtube/enroll") -> str:
    return os.environ.get("ROSETTA_EXTERNAL_URL", "").rstrip("/") + suffix


# --------------------------------------------------------------------------
# The one path every tool takes to YouTube (AD-playlists-2)
# --------------------------------------------------------------------------

# Access-token cache: sub -> (refresh token it comes from, access token, epoch end of use)
_token_cache: dict[str, tuple[str, str, float]] = {}

# YouTube's reasons that a new consent does not cure.
_NO_CHANNEL = {"youtubeSignupRequired", "channelNotFound"}
_API_OFF = {"accessNotConfigured", "SERVICE_DISABLED"}
_ACCOUNT_CLOSED = {
    "accountClosed", "accountSuspended", "channelClosed", "channelSuspended",
    "authenticatedUserAccountClosed", "authenticatedUserAccountSuspended",
}
_STALE_TOKEN = {"authError", "expired"}


def _consent_needed(why: str) -> dict:
    return {"error": (
        f"{why} Ouvrir {_enrol_address()} dans un navigateur, choisir le compte Google "
        "dont on veut les playlists, puis accepter."
    )}


def _unanswered() -> dict:
    return {"error": "Google n'a pas répondu : réessayer plus tard."}


async def _access_token(client: dict, sub: str, refresh_token: str) -> str | dict:
    """A live access token for this grant, or an {'error': ...} dict."""
    cached = _token_cache.get(sub)
    if cached and cached[0] == refresh_token and export._now() < cached[2]:
        return cached[1]
    grant = export.Grant(client, "", refresh_token, 0.0, frozenset())
    try:
        token = await grant.token()
    except export.Unreachable:
        return _unanswered()
    except export.GoogleError as error:
        if error.code == "invalid_grant":
            return _consent_needed("L'accord YouTube a été retiré ou a expiré.")
        logger.warning("youtube token renewal refused: HTTP %s", error.status)
        return {"error": f"renouvellement de l'accès YouTube refusé par Google (HTTP {error.status})."}
    if not token:
        return _unanswered()
    _token_cache[sub] = (refresh_token, token, grant.expires_at - 60)
    return token


def _reasons(data: object) -> list[str]:
    """Google's reasons of an API error: `errors[].reason` and `details[].reason`."""
    found = []
    for key in ("errors", "details"):
        for item in dig(data, "error", key, default=[]) or []:
            reason = item.get("reason") if isinstance(item, dict) else None
            if isinstance(reason, str) and re.fullmatch(r"[A-Za-z0-9_]{1,60}", reason):
                found.append(reason)
    return found


def _refusal(tool: str, status: int, reasons: list[str]) -> dict:
    """What YouTube's refusal means for the holder."""
    seen = set(reasons)
    logger.warning("youtube %s: HTTP %s %s", tool, status, ",".join(reasons) or "-")
    if seen & _NO_CHANNEL:
        return {"error": (
            "ce compte Google n'a pas encore de chaîne YouTube : en ouvrir une sur youtube.com. "
            "Redonner l'accord n'y changerait rien."
        )}
    if seen & _API_OFF:
        return {"error": (
            "addon youtube non provisionné : l'API YouTube Data v3 n'est pas activée dans le projet "
            "Google. C'est à l'administrateur de le faire (README)."
        )}
    if seen & _ACCOUNT_CLOSED:
        return {"error": "ce compte YouTube est fermé ou suspendu : voir sur youtube.com."}
    if "insufficientPermissions" in seen:
        return _consent_needed("L'accord donné ne couvre pas les playlists.")
    detail = f"HTTP {status}" + (f", {reasons[0]}" if reasons else "")
    return {"error": f"YouTube a refusé la demande ({detail})."}


async def _youtube(tool: str, method: str, path: str, **kwargs) -> tuple[dict | None, dict | None]:
    """(YouTube's answer, None) or (None, {'error': ...}), for the calling holder.

    Checked in order: client file, identity, grant, access token. A token YouTube no
    longer takes is forgotten and the call played once more with a renewed one. Nothing
    else is replayed, and nothing is erased from the store.
    """
    client = _oauth_client()
    if isinstance(client, str):
        return None, {"error": f"addon youtube non provisionné : {client}"}
    sub = bridged_subject(_data_dir(), _user_file)
    if not sub:
        return None, {"error": "identité utilisateur absente du contexte d'appel (token machine ?)."}
    for _attempt in range(2):
        refresh_token = dig(_record(sub), "grants", "playlists", "refresh_token")
        if not refresh_token:
            return None, _consent_needed("Aucun accord pour vos playlists YouTube.")
        token = await _access_token(client, sub, refresh_token)
        if isinstance(token, dict):
            return None, token
        try:
            async with _client() as http:
                response = await http.request(
                    method, f"{API}{path}", headers={"Authorization": f"Bearer {token}"}, **kwargs)
        except httpx.HTTPError:
            logger.warning("youtube %s: no answer", tool)
            return None, _unanswered()
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code == 204:
            return {}, None
        if response.status_code == 200 and isinstance(data, dict):
            return data, None
        reasons = _reasons(data)
        if response.status_code != 401 or not _STALE_TOKEN & set(reasons):
            if response.status_code >= 500 or response.status_code == 200:
                logger.warning("youtube %s: HTTP %s", tool, response.status_code)
                return None, _unanswered()
            return None, _refusal(tool, response.status_code, reasons)
        _token_cache.pop(sub, None)
    logger.warning("youtube %s: HTTP 401 after renewal", tool)
    return None, _consent_needed("YouTube n'accepte plus l'accord donné.")


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------

@mcp.tool()
async def playlist_list(page: str = "") -> dict:
    """Liste les playlists YouTube de la personne qui demande : identifiant, titre,
    visibilité (`private`, `unlisted`, `public`), nombre de vidéos.

    « À regarder plus tard » n'y figure pas : YouTube ferme cette liste aux applications,
    elle ne se consulte et ne se modifie que dans YouTube.

    page : vide pour la première page (50 playlists au plus). Quand la réponse porte un
    `next_page` non nul, le repasser ici pour avoir la suite ; `total` dit leur nombre.
    """
    params = {"part": "snippet,contentDetails,status", "mine": "true", "maxResults": PAGE_SIZE}
    if page:
        params["pageToken"] = page
    data, error = await _youtube("playlist_list", "GET", "/playlists", params=params)
    if error:
        return error
    playlists = [{
        "id": item.get("id"),
        "title": dig(item, "snippet", "title"),
        "visibility": dig(item, "status", "privacyStatus"),
        "count": dig(item, "contentDetails", "itemCount", default=0),
    } for item in data.get("items") or []]
    return {
        "playlists": playlists,
        "total": dig(data, "pageInfo", "totalResults", default=len(playlists)),
        "next_page": data.get("nextPageToken"),
    }


# --------------------------------------------------------------------------
# E-1 - the result page of a grant (AD-playlists-3)
# --------------------------------------------------------------------------

class _State(NamedTuple):
    glyph: str
    title: str
    text: str  # `{date}` and `{code}` are the only variable parts
    status: int
    retry: bool = False  # carries the « Recommencer » link


E1_STATES = {
    "playlists": _State(
        "🎞️", "Playlists ouvertes",
        "Vos playlists YouTube sont désormais accessibles à vos agents. Cette page peut être fermée.", 200),
    "historique": _State(
        "🗓️", "Historique ouvert",
        "Rosetta demandera votre historique chaque jour, jusqu'au <b>{date}</b>. "
        "Le premier relevé peut prendre plusieurs heures. Cette page peut être fermée.", 200),
    "duree": _State(
        "⏳", "Durée à revoir",
        "Google n'a ouvert l'accès que pour une fois. Choisir « 180 jours » la prochaine fois.", 400, True),
    "refus": _State(
        "✋", "Accord non donné",
        "Rien n'a été changé. Pour ouvrir l'accès, accepter sur la page de Google, "
        "en cochant la case si elle s'affiche.", 400, True),
    "expire": _State(
        "⏳", "Lien expiré", "Ce lien n'est valable que dix minutes et une seule fois.", 400, True),
    "erreur": _State(
        "🛑", "Google n'a pas répondu comme prévu",
        'Rien n\'a été changé. Réessayer plus tard. Code : <span style="overflow-wrap:anywhere">{code}</span>.', 502),
    "autre": _State(
        "🚪", "Accès refusé", "Ce retour n'appartient pas à la personne connectée.", 403),
    "absente": _State(
        "🧩", "Configuration absente",
        "Le client Google de cet addon n'est pas installé : c'est à l'administrateur de le faire.", 500),
    "sans-sso": _State(
        "🚪", "Accès refusé", "Cette page passe par le SSO de la maison — pas par la porte de service.", 403),
}

# The starting address of each half: where « Recommencer » leads.
_START = {"playlists": "/youtube/enroll", "history": "/youtube/history/enroll"}

_MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
           "septembre", "octobre", "novembre", "décembre")


def _french_date(epoch: float) -> str:
    """« 24 juin 2027 », « 1er juillet 2027 », in the house time zone."""
    try:
        zone = ZoneInfo(os.environ.get("TZ") or DEFAULT_TZ)
    except (KeyError, ValueError):
        zone = ZoneInfo(DEFAULT_TZ)
    day = datetime.fromtimestamp(epoch, zone)
    return f"{'1er' if day.day == 1 else day.day} {_MONTHS[day.month - 1]} {day.year}"


def result_page(name: str, *, half: str = "playlists", until: float | None = None, code: str = "") -> HTMLResponse:
    """E-1 in the state `name`. `half` is the one of the return address Google called,
    `until` the end of a history grant, `code` what the `erreur` state shows: it must
    have passed `_shown_code` or be one of the addon's own."""
    state = E1_STATES[name]
    text = state.text.format(date=_french_date(until) if until is not None else "", code=html.escape(code))
    if state.retry:
        text += f' <br><a href="{html.escape(_enrol_address(_START[half]))}" style="color:inherit">Recommencer</a>'
    return enrol_page("YouTube", state.glyph, state.title, text, state.status)


def _shown_code(code: object, otherwise: str) -> str:
    """Google's code as it may be shown: 40 lower-case letters, digits or `_` at most."""
    return code if isinstance(code, str) and re.fullmatch(r"[a-z0-9_]{1,40}", code) else otherwise


# --------------------------------------------------------------------------
# Enrolment (browser flow, guarded by the ingress forwardAuth)
# --------------------------------------------------------------------------

_sign_state, _verify_state, _consume_state = state_codec(_data_dir, "playlists")


async def enroll(request):
    sub = remote_user(request)
    if not sub:
        return result_page("sans-sso")
    client = _oauth_client()
    if isinstance(client, str):
        return result_page("absente")
    return RedirectResponse(export.consent_url(
        client["client_id"], _enrol_address("/youtube/callback"), _sign_state(sub), scope=SCOPE_PLAYLISTS,
    ), status_code=302)


async def callback(request):
    # The order of the checks is AD-playlists-1's; only a complete grant is written.
    if not remote_user(request):
        return result_page("sans-sso")
    state = request.query_params.get("state", "")
    sub = _verify_state(state)
    if not sub:
        return result_page("expire")
    if retour_d_un_autre(request, sub):
        return result_page("autre")
    if not _consume_state(state):
        return result_page("expire")
    client = _oauth_client()
    if isinstance(client, str):
        return result_page("absente")
    refused = request.query_params.get("error")
    if refused == "access_denied":
        return result_page("refus")
    code = request.query_params.get("code")
    if refused or not code:
        return result_page("erreur", code=_shown_code(refused, "inconnu"))
    try:
        grant = await export.exchange_code(
            client, code, None, _enrol_address("/youtube/callback"), scope=SCOPE_PLAYLISTS)
    except export.Unreachable as error:
        logger.warning("youtube enrolment: HTTP %s", error.status)
        return result_page("erreur", code="injoignable" if error.status is None else f"HTTP {error.status}")
    except export.GoogleError as error:
        logger.warning("youtube enrolment: HTTP %s", error.status)
        return result_page("erreur", code=_shown_code(error.code, f"HTTP {error.status}"))
    if SCOPE_PLAYLISTS not in grant.scopes:
        return result_page("refus")
    if not grant.refresh_token:
        return result_page("erreur", code="sans_jeton")
    # Read again now and write without a wait in between: the other half's grant is kept.
    record = _record(sub)
    grants = record.get("grants")
    record = {**record, "sub": sub, "grants": {**(grants if isinstance(grants, dict) else {}), "playlists": {
        "refresh_token": grant.refresh_token,
        "scopes": sorted(grant.scopes),
        "enrolled_at": int(export._now()),
    }}}
    write_user(_user_file(sub), record)
    _token_cache.pop(sub, None)
    return result_page("playlists")


extra_routes = [("/enroll", enroll, ["GET"]), ("/callback", callback, ["GET"])]
open_paths = ["/enroll", "/callback"]
