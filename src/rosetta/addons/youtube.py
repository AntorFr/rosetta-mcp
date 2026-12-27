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

import asyncio
import html
import logging
import os
import re
import unicodedata
import weakref
from datetime import datetime, time, timedelta
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit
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
SEARCH_SIZE = 10
VISIBILITIES = ("private", "unlisted", "public")
# YouTube's daily allowances start again at midnight there.
QUOTA_TZ = "America/Los_Angeles"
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
_DAILY = {"quotaExceeded", "dailyLimitExceeded"}
_TOO_FAST = {"rateLimitExceeded", "userRateLimitExceeded"}
_NOT_YOURS = {"playlistForbidden", "playlistItemsNotAccessible"}


def _consent_needed(why: str) -> dict:
    return {"error": (
        f"{why} Ouvrir {_enrol_address()} dans un navigateur, choisir le compte Google "
        "dont on veut les playlists, puis accepter."
    )}


def _unanswered() -> dict:
    return {"error": "Google n'a pas répondu : réessayer plus tard."}


def _zone() -> ZoneInfo:
    """The house time zone."""
    try:
        return ZoneInfo(os.environ.get("TZ") or DEFAULT_TZ)
    except (KeyError, ValueError):
        return ZoneInfo(DEFAULT_TZ)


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


def _per_day(data: object) -> bool:
    """Whether the quota limit a 429 names is a daily one (`details[].metadata`)."""
    for item in dig(data, "error", "details", default=[]) or []:
        limit = str(dig(item, "metadata", "quota_limit", default=""))
        unit = str(dig(item, "metadata", "quota_unit", default=""))
        if "PerDay" in limit or "/d/" in unit:
            return True
    return False


def _quota_spent(searches: bool, reason: str) -> dict:
    """Which daily allowance is spent, and when it comes back (AD-playlists-6)."""
    now = datetime.fromtimestamp(export._now(), ZoneInfo(QUOTA_TZ))
    midnight = datetime.combine(now.date() + timedelta(days=1), time(), ZoneInfo(QUOTA_TZ))
    back = midnight.astimezone(_zone())
    spent, others = (
        ("des recherches YouTube", "Les autres outils marchent.") if searches
        else ("de YouTube pour les playlists", "Les recherches ont leur propre quota."))
    return {
        "error": (
            f"le quota du jour {spent} est épuisé ({reason}) : il revient à {back:%H:%M} (heure locale), "
            f"le {_french_date(back.timestamp())}. {others}"
        ),
        "retry_at": back.isoformat(),
    }


def _refusal(tool: str, status: int, data: object) -> dict:
    """What YouTube's refusal means for the holder."""
    reasons = _reasons(data)
    seen = set(reasons)
    logger.warning("youtube %s: HTTP %s %s", tool, status, ",".join(reasons) or "-")
    if seen & _DAILY or (status == 429 and _per_day(data)):
        return _quota_spent(tool == "video_search", reasons[0] if reasons else f"HTTP {status}")
    if seen & _TOO_FAST or status == 429:
        return {"error": "trop d'appels à YouTube à la fois : réessayer dans une minute."}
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
    if "playlistNotFound" in seen:
        return {"error": "YouTube ne connaît pas cette playlist : reprendre son identifiant avec playlist_list."}
    if seen & _NOT_YOURS:
        return {"error": "cette playlist appartient à quelqu'un d'autre : reprendre les vôtres avec playlist_list."}
    if "videoNotFound" in seen:
        return {"error": "YouTube ne connaît pas cette vidéo."}
    detail = f"HTTP {status}" + (f", {reasons[0]}" if reasons else "")
    return {"error": f"YouTube a refusé la demande ({detail})."}


def _caller() -> tuple[dict, str] | dict:
    """(OAuth client, holder) of this call, or an {'error': ...} dict."""
    client = _oauth_client()
    if isinstance(client, str):
        return {"error": f"addon youtube non provisionné : {client}"}
    sub = bridged_subject(_data_dir(), _user_file)
    if not sub:
        return {"error": "identité utilisateur absente du contexte d'appel (token machine ?)."}
    return client, sub


async def _youtube(tool: str, method: str, path: str, *, lost: str = "", expected: tuple[str, ...] = (),
                   **kwargs) -> tuple[dict | None, dict | None]:
    """(YouTube's answer, None) or (None, {'error': ...}), for the calling holder.

    Checked in order: client file, identity, grant, access token. A token YouTube no
    longer takes is forgotten and the call played once more with a renewed one. Nothing
    else is replayed, and nothing is erased from the store. `lost` is what a write says
    when its outcome is unknown; a refusal for one of the `expected` reasons is not an
    error: it comes back as {"refused": reason}.
    """
    caller = _caller()
    if isinstance(caller, dict):
        return None, caller
    client, sub = caller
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
            return None, {"error": lost} if lost else _unanswered()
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
            if response.status_code >= 500 or response.status_code in (200, 408):
                logger.warning("youtube %s: HTTP %s", tool, response.status_code)
                return None, {"error": lost} if lost else _unanswered()
            for reason in expected:
                if reason in reasons:
                    return {"refused": reason}, None
            return None, _refusal(tool, response.status_code, data)
        _token_cache.pop(sub, None)
    logger.warning("youtube %s: HTTP 401 after renewal", tool)
    return None, _consent_needed("YouTube n'accepte plus l'accord donné.")


# --------------------------------------------------------------------------
# What the tools accept (AD-playlists-4, AD-playlists-6)
# --------------------------------------------------------------------------

_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{2,100}")
_CLOSED_LISTS = {"wl", "hl", "a regarder plus tard", "watch later"}


def _address(value: str) -> tuple[str, str, dict[str, list[str]]] | None:
    """(host, path, query) of a YouTube address, with or without its scheme."""
    if "://" not in value:
        value = "https://" + value
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or host not in _YOUTUBE_HOSTS | {"youtu.be"}:
        return None
    return host, parts.path, parse_qs(parts.query)


def _video_id(video: str) -> str | None:
    """The identifier of a video given as such or by one of its usual addresses."""
    value = video.strip()
    if _VIDEO_ID.fullmatch(value):
        return value
    address = _address(value)
    if not address:
        return None
    host, path, query = address
    segments = path.strip("/").split("/")
    if host == "youtu.be":
        found = segments[0]
    elif segments == ["watch"]:
        found = query.get("v", [""])[0]
    elif len(segments) == 2 and segments[0] in ("shorts", "live", "embed"):
        found = segments[1]
    else:
        return None
    return found if _VIDEO_ID.fullmatch(found) else None


def _playlist_id(playlist: str) -> str | dict:
    """The identifier of a playlist given as such or by an address bearing `list=`."""
    value = playlist.strip()
    address = _address(value)
    if address:
        value = address[2].get("list", [""])[0]
    plain = unicodedata.normalize("NFKD", value)
    plain = " ".join("".join(c for c in plain if not unicodedata.combining(c)).casefold().split())
    if plain in _CLOSED_LISTS:
        return {"error": (
            "YouTube ferme « À regarder plus tard » (et l'historique) aux applications : cette liste ne "
            "se consulte et ne se modifie que dans YouTube. Choisir une autre playlist."
        )}
    if not _PLAYLIST_ID.fullmatch(value):
        return {"error": (
            "playlist attendue par son identifiant ou par une adresse portant list=, jamais par son "
            "titre : playlist_list donne les identifiants."
        )}
    return value


def _not_a_video() -> dict:
    return {"error": "vidéo attendue : un identifiant de 11 caractères, ou une adresse youtube.com ou youtu.be."}


def _url(video_id: str | None) -> str | None:
    return f"https://www.youtube.com/watch?v={video_id}" if video_id else None


def _entry_video(item: dict) -> str | None:
    return dig(item, "contentDetails", "videoId") or dig(item, "snippet", "resourceId", "videoId")


def _position(item: dict) -> int | None:
    position = dig(item, "snippet", "position")
    return position + 1 if isinstance(position, int) else None


# The writes of one holder pass one at a time (AD-playlists-5). A lock lives as long as
# somebody holds or awaits it.
_write_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()


def _write_lock(sub: str) -> asyncio.Lock:
    lock = _write_locks.get(sub)
    if lock is None:
        lock = _write_locks[sub] = asyncio.Lock()
    return lock


async def _entries(tool: str, playlist_id: str, video_id: str) -> tuple[list[dict] | None, dict | None]:
    """The entries of that video in that playlist."""
    data, error = await _youtube(tool, "GET", "/playlistItems", params={
        "part": "snippet,contentDetails", "playlistId": playlist_id, "videoId": video_id,
        "maxResults": PAGE_SIZE})
    if error:
        return None, error
    return data.get("items") or [], None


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


@mcp.tool()
async def playlist_items(playlist: str, page: str = "") -> dict:
    """Liste le contenu d'une playlist, dans son ordre : pour chaque entrée son identifiant
    (`entry`), sa position, l'adresse de la vidéo, son titre et sa chaîne. Une vidéo retirée
    ou privée reste listée, sans chaîne (`channel` nul).

    playlist : identifiant (voir `playlist_list`) ou adresse portant `list=`, jamais un titre.
    « À regarder plus tard » est fermée aux applications par YouTube.
    page : vide pour la première page (50 entrées au plus). Quand la réponse porte un
    `next_page` non nul, le repasser ici pour avoir la suite ; `total` dit leur nombre.
    """
    playlist_id = _playlist_id(playlist)
    if isinstance(playlist_id, dict):
        return playlist_id
    params = {"part": "snippet,contentDetails", "playlistId": playlist_id, "maxResults": PAGE_SIZE}
    if page:
        params["pageToken"] = page
    data, error = await _youtube("playlist_items", "GET", "/playlistItems", params=params)
    if error:
        return error
    items = [{
        "entry": item.get("id"),
        "position": _position(item),
        "url": _url(_entry_video(item)),
        "title": dig(item, "snippet", "title"),
        "channel": dig(item, "snippet", "videoOwnerChannelTitle"),
    } for item in data.get("items") or []]
    return {
        "items": items,
        "total": dig(data, "pageInfo", "totalResults", default=len(items)),
        "next_page": data.get("nextPageToken"),
    }


@mcp.tool()
async def playlist_create(title: str, description: str = "", visibility: str = "private") -> dict:
    """Crée une playlist dans le compte YouTube de la personne qui demande.

    visibility : `private` (par défaut), `unlisted` (non répertoriée) ou `public`.
    Chaque appel crée une nouvelle playlist : si la réponse dit que YouTube n'a pas répondu,
    regarder `playlist_list` avant de recommencer.
    """
    title = title.strip()
    if not title:
        return {"error": "titre de la playlist vide."}
    if visibility not in VISIBILITIES:
        return {"error": "visibilité inconnue : private, unlisted ou public."}
    caller = _caller()
    if isinstance(caller, dict):
        return caller
    async with _write_lock(caller[1]):
        data, error = await _youtube(
            "playlist_create", "POST", "/playlists", params={"part": "snippet,status"},
            json={"snippet": {"title": title, "description": description},
                  "status": {"privacyStatus": visibility}},
            lost=("YouTube n'a pas répondu : la playlist a peut-être été créée. Regarder playlist_list "
                  "avant de recommencer, un second appel pourrait en créer une deuxième."))
    if error:
        return error
    return {
        "id": data.get("id"),
        "title": dig(data, "snippet", "title", default=title),
        "visibility": dig(data, "status", "privacyStatus", default=visibility),
        "count": 0,
    }


@mcp.tool()
async def playlist_add(playlist: str, video: str) -> dict:
    """Ajoute une vidéo à la fin d'une playlist de la personne qui demande. Si elle y est
    déjà, rien n'est changé (`status` : `déjà présente`) : rappeler est sans risque.

    playlist : identifiant (voir `playlist_list`) ou adresse portant `list=`, jamais un titre.
    « À regarder plus tard » est fermée aux applications par YouTube.
    video : identifiant de 11 caractères ou adresse youtube.com / youtu.be (voir `video_search`).
    """
    playlist_id = _playlist_id(playlist)
    if isinstance(playlist_id, dict):
        return playlist_id
    video_id = _video_id(video)
    if not video_id:
        return _not_a_video()
    caller = _caller()
    if isinstance(caller, dict):
        return caller

    def answer(status: str, item: dict) -> dict:
        return {"status": status, "entry": item.get("id"), "url": _url(video_id),
                "title": dig(item, "snippet", "title")}

    async with _write_lock(caller[1]):
        found, error = await _entries("playlist_add", playlist_id, video_id)
        if error:
            return error
        if found:
            return answer("déjà présente", found[0])
        data, error = await _youtube(
            "playlist_add", "POST", "/playlistItems", params={"part": "snippet"},
            json={"snippet": {"playlistId": playlist_id,
                              "resourceId": {"kind": "youtube#video", "videoId": video_id}}},
            expected=("videoAlreadyInPlaylist",),
            lost=("YouTube n'a pas répondu : la vidéo a peut-être été ajoutée. Rappeler playlist_add, "
                  "c'est sans risque : il regarde d'abord si elle y est."))
        if error:
            return error
        if "refused" in data:
            found, error = await _entries("playlist_add", playlist_id, video_id)
            return error or answer("déjà présente", found[0] if found else {})
    return answer("ajoutée", data)


@mcp.tool()
async def playlist_remove(playlist: str, entry: str = "", video: str = "") -> dict:
    """Retire une vidéo d'une playlist de la personne qui demande (la vidéo reste sur YouTube).

    playlist : identifiant (voir `playlist_list`) ou adresse portant `list=`, jamais un titre.
    « À regarder plus tard » est fermée aux applications par YouTube.
    Donner `entry` (identifiant d'entrée, voir `playlist_items`) OU `video` (identifiant ou
    adresse), un seul des deux. Par `video`, si elle figure plusieurs fois, rien n'est retiré
    et la réponse donne ses entrées : en choisir une et la passer dans `entry`.
    """
    playlist_id = _playlist_id(playlist)
    if isinstance(playlist_id, dict):
        return playlist_id
    entry, video = entry.strip(), video.strip()
    if bool(entry) == bool(video):
        return {"error": "donner entry ou video, un et un seul des deux."}
    video_id = _video_id(video) if video else None
    if video and not video_id:
        return _not_a_video()
    # An entry identifier with a comma would name several entries at once.
    if entry and not re.fullmatch(r"[A-Za-z0-9_.=-]{1,200}", entry):
        return {"error": "identifiant d'entrée invalide : playlist_items les donne."}
    caller = _caller()
    if isinstance(caller, dict):
        return caller

    def answer(status: str, item: dict) -> dict:
        return {"status": status, "entry": item.get("id") or entry or None,
                "url": _url(_entry_video(item) or video_id), "title": dig(item, "snippet", "title")}

    async with _write_lock(caller[1]):
        if video_id:
            found, error = await _entries("playlist_remove", playlist_id, video_id)
            if error:
                return error
            if len(found) > 1:
                entries = [{"entry": item.get("id"), "position": _position(item)} for item in found]
                listed = ", ".join(f"{e['entry']} (position {e['position']})" for e in entries)
                return {"error": (
                    f"cette vidéo figure {len(entries)} fois dans la playlist, rien n'a été retiré. "
                    f"Entrées : {listed}. En choisir une et la passer dans entry."
                ), "entries": entries}
        else:
            data, error = await _youtube("playlist_remove", "GET", "/playlistItems", params={
                "part": "snippet,contentDetails", "id": entry}, expected=("playlistItemNotFound",))
            if error:
                return error
            found = data.get("items") or []
            if not found or dig(found[0], "snippet", "playlistId") != playlist_id:
                # The entry says nothing of the playlist given: YouTube is asked whether it knows it
                # and lets this holder read it, before anything is answered about it.
                _, error = await _youtube("playlist_remove", "GET", "/playlistItems", params={
                    "part": "snippet", "playlistId": playlist_id, "maxResults": 1})
                if error:
                    return error
                if found:
                    return {"error": "cette entrée n'est pas de cette playlist, rien n'a été retiré."}
        if not found:
            return answer("absente", {})
        data, error = await _youtube(
            "playlist_remove", "DELETE", "/playlistItems", params={"id": found[0].get("id")},
            expected=("playlistItemNotFound",),
            lost=("YouTube n'a pas répondu : la vidéo a peut-être été retirée. Rappeler playlist_remove, "
                  "c'est sans risque."))
    if error:
        return error
    return answer("absente" if "refused" in data else "retirée", found[0])


@mcp.tool()
async def video_search(words: str) -> dict:
    """Cherche des vidéos sur YouTube (pas dans l'historique) : 10 au plus, avec adresse,
    titre, chaîne et date de publication. Il n'y a pas de page suivante : préciser les mots.

    words : les mots cherchés. Les recherches ont leur propre quota quotidien (100 par jour,
    partagées par toute la maison).
    """
    words = words.strip()
    if not words:
        return {"error": "aucun mot à chercher."}
    data, error = await _youtube("video_search", "GET", "/search", params={
        "part": "snippet", "type": "video", "maxResults": SEARCH_SIZE, "q": words})
    if error:
        return error
    return {"videos": [{
        "url": _url(dig(item, "id", "videoId")),
        "title": html.unescape(dig(item, "snippet", "title", default="")),
        "channel": html.unescape(dig(item, "snippet", "channelTitle", default="")),
        "published": dig(item, "snippet", "publishedAt"),
    } for item in data.get("items") or []]}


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
    day = datetime.fromtimestamp(epoch, _zone())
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
