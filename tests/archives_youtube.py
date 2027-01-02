"""Invented YouTube activity archives, in French and in English (AD-essai-6). No real data."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta

_TEXTS = {
    "fr": {
        "watched": "Vous avez regardé",
        "liked": "Vous avez aimé",
        "searched": "Vous avez recherché",
        "subscribed": "Vous vous êtes abonné à",
        "unknown": "Vous avez survolé",
        "removed": "Vous avez regardé une vidéo qui a été supprimée",
        "history": "Historique des vidéos regardées",
        "activity": "Activité sur le Web et les applications",
        "ad": "Provenant des annonces Google",
        "file": "Historique YouTube/MonActivité.json",
    },
    "en": {
        "watched": "Watched",
        "liked": "Liked",
        "searched": "Searched for",
        "subscribed": "Subscribed to",
        "unknown": "Skimmed through",
        "removed": "Watched a video that has been removed",
        "history": "YouTube watch history",
        "activity": "Web & App Activity",
        "ad": "From Google Ads",
        "file": "YouTube history/MyActivity.json",
    },
}

OLDEST = datetime(2014, 3, 2, 8, 0, tzinfo=UTC)
CHANNEL = "Atelier Inventé"


def _instant(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def record(language: str, label: str, name: str, *, number: int = 0, header: str = "YouTube", host: str = "www.youtube.com") -> dict:
    """One invented activity record; `label` is a key of the language's texts."""
    texts = _TEXTS[language]
    return {
        "header": header,
        "title": f"{texts[label]} {name}",
        "titleUrl": f"https://{host}/watch?v=inv{number:08d}",
        "subtitles": [{"name": CHANNEL, "url": "https://www.youtube.com/channel/UCinvente"}],
        "time": _instant(OLDEST + timedelta(days=number)),
        "products": ["YouTube"],
        "activityControls": [texts["history"]],
    }


def records(language: str) -> list[dict]:
    """A hundred views, one like, one ad, one Music listening, one unknown label, one withdrawn video.

    By AD-14's rule, 102 estimated views (the views, the like and the unknown label; not the ad,
    the Music listening or the withdrawn video), the oldest on `OLDEST`.
    """
    texts = _TEXTS[language]
    views = [record(language, "watched", f"Coque numéro {n}", number=n) for n in range(100)]
    like = record(language, "liked", "Coque numéro 7", number=100)
    ad = record(language, "watched", "Réclame inventée", number=101)
    ad["details"] = [{"name": texts["ad"]}]
    ad["activityControls"] = [texts["activity"]]
    music = record(language, "watched", "Chanson inventée", number=102, header="YouTube Music", host="music.youtube.com")
    unknown = record(language, "unknown", "Voile inventée", number=103)
    removed = record(language, "removed", "", number=104)
    removed["title"] = texts["removed"]
    del removed["titleUrl"], removed["subtitles"]
    return [*views, like, ad, music, unknown, removed]


def search(language: str, words: str = "voile inventée", *, number: int = 105) -> dict:
    """One invented search on YouTube: the watch history's control, a results address."""
    item = record(language, "searched", words, number=number)
    item["titleUrl"] = "https://www.youtube.com/results?search_query=inventee"
    del item["subtitles"]
    return item


def subscription(language: str, *, number: int = 106) -> dict:
    """One invented subscription to a channel."""
    item = record(language, "subscribed", CHANNEL, number=number)
    item["titleUrl"] = "https://www.youtube.com/channel/UCinvente"
    del item["subtitles"]
    return item


def address_only(language: str, *, number: int = 107) -> dict:
    """One withdrawn video in its other shape: the "watched" label followed by the address alone (AD-historique-3)."""
    item = record(language, "watched", "", number=number)
    item["title"] = f"{_TEXTS[language]['watched']} {item['titleUrl']}"
    del item["subtitles"]
    return item


def zipped(members: dict[str, bytes]) -> bytes:
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return content.getvalue()


def activity_json(items: list) -> bytes:
    return json.dumps(items, ensure_ascii=False).encode()


def archive(language: str, items: list | None = None) -> bytes:
    """A ZIP holding the activity file of `items` (by default `records(language)`)."""
    return zipped({_TEXTS[language]["file"]: activity_json(records(language) if items is None else items)})


def html_archive(language: str = "fr") -> bytes:
    name = _TEXTS[language]["file"].removesuffix("json") + "html"
    return zipped({name: b"<!DOCTYPE html><html><body>activite inventee</body></html>"})
