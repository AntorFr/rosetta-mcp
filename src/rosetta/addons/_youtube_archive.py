"""Bounded reading of a YouTube activity export: its summary, shown without its content
(AD-essai-5), and its views, for the collection (AD-historique-3).

The archive is untrusted input and holds a person's viewing history: it is read from
memory and nothing is written to disk here. The summary carries no title, channel,
address or file name of the archive; `read_views` returns titles, channels and video
identifiers, which go to their holder's store and nowhere else.
"""

from __future__ import annotations

import io
import json
import re
import sys
import unicodedata
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

# Over all the archives of one export; counted while reading, never from declared sizes.
MAX_RECEIVED_BYTES = 200 * 1024 * 1024
MAX_EXPANDED_BYTES = 512 * 1024 * 1024
MAX_MEMBERS = 100_000
_CHUNK = 64 * 1024

FIELDS = ("header", "title", "titleUrl", "subtitles", "description", "time", "products", "details",
          "activityControls", "locationInfos", "imageFile", "audioFiles", "attachedFiles")
SUBFIELDS = {"subtitles": ("name", "url"), "details": ("name",)}
CLOSED_FIELDS = ("header", "products", "activityControls", "details")
MAX_VALUE_LENGTH = 60
MAX_DISTINCT_VALUES = 30
UNEXPECTED = "valeur inattendue"
NOT_SHOWN = "valeur non montrée"
# Typographic forms NFKC leaves apart: a name must be found again whichever one it is written with.
_APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'"})
# Names of the services: always shown, and no text to look for in a value (AD-essai-5).
_SERVICES = frozenset({"youtube", "youtubemusic"})
# Folded length from which another record's title or channel is also looked for inside a value.
_LONG_TEXT = 10
_PLAIN_NAME = re.compile(r"[A-Za-z0-9_-]{1,40}")
# With or without a scheme: any dotted name ending like a domain (whatever its extension), an IP, a query string.
_ADDRESS = re.compile(
    r"://|www\.|@"
    r"|[\w-]\.(?:[^\W\d_]{2,}|xn--[a-z0-9-]+)"
    r"|(?:\d{1,3}\.){3}\d{1,3}"
    r"|\[[0-9a-f]*:[0-9a-f:.]*\]"
    r"|\?[\w-]+=",
    re.IGNORECASE,
)

# Extensions come from file names, which are never shown: only these are named.
_EXTENSIONS = frozenset({"json", "html", "htm", "csv", "txt", "xml", "pdf", "zip", "jpg", "jpeg", "png", "gif", "webp",
                         "mp3", "mp4", "m4a", "wav", "ogg", "webm"})

_KINDS = {"watched": "vu", "liked": "aimé", "disliked": "pas aimé", "searched": "recherché", "subscribed": "abonné",
          "listened": "écouté", "visited": "consulté", "commented": "commenté", "voted": "voté", "shared": "partagé",
          "played": "joué", "saved": "enregistré"}
_LABELS = {
    "fr": {
        "watched": ("Vous avez regardé", "Vous avez visionné"),
        "liked": ("Vous avez aimé",),
        "disliked": ("Vous n'avez pas aimé",),
        "searched": ("Vous avez recherché", "Vous avez cherché"),
        "subscribed": ("Vous vous êtes abonné à", "Vous vous êtes abonnée à", "Vous vous êtes abonné(e) à"),
        "listened": ("Vous avez écouté",),
        "visited": ("Vous avez consulté", "Vous avez visité"),
        "commented": ("Vous avez commenté",),
        "voted": ("Vous avez voté",),
        "shared": ("Vous avez partagé",),
        "played": ("Vous avez joué à",),
        "saved": ("Vous avez enregistré",),
    },
    "en": {
        "watched": ("Watched",),
        "liked": ("Liked",),
        "disliked": ("Disliked",),
        "searched": ("Searched for",),
        "subscribed": ("Subscribed to",),
        "listened": ("Listened to",),
        "visited": ("Visited",),
        "commented": ("Commented on",),
        "voted": ("Voted on",),
        "shared": ("Shared",),
        "played": ("Played",),
        "saved": ("Saved",),
    },
}
# Longest first, so that a label is never read as a shorter one that opens it.
_LABEL_LIST = sorted(((text, kind, lang) for lang, kinds in _LABELS.items() for kind, texts in kinds.items() for text in texts),
                     key=lambda entry: len(entry[0]), reverse=True)

_PROBLEMS = {
    "too_large": "Archive non lue en entier : elle dépasse la limite (200 Mio reçus, 512 Mio décompressés).",
    "html": "Archive au format HTML, et non JSON : son activité n'est pas lue.",
    "damaged": "Archive illisible : tronquée ou abîmée.",
    "unknown": "Archive d'un type inconnu : ni ZIP ni JSON.",
    "no_activity": "Aucun fichier d'activité reconnu dans l'archive.",
}


@dataclass(frozen=True)
class Combination:
    """The records sharing the same closed values, kind of address and label."""

    count: int
    header: str | None
    products: tuple[str, ...]
    activity_controls: tuple[str, ...]
    details: tuple[str, ...]
    address: str  # watch, shorts, playlist, channel, post, search, music, none, other
    label: str | None  # the text of the closed list, never the title's; None: unknown label
    kind: str | None
    language: str | None

    def text(self) -> str:
        address = {"none": "sans adresse", "search": "adresse recherche", "music": "adresse YouTube Music",
                   "channel": "adresse chaîne", "other": "adresse autre"}.get(self.address, f"adresse {self.address}")
        label = f"« {self.label} » ({_KINDS[self.kind]}, {self.language})" if self.label else "libellé inconnu"
        parts = [self.header or "–"] + [", ".join(v) or "–" for v in (self.products, self.activity_controls, self.details)]
        return " | ".join(parts + [address, label])


@dataclass
class Summary:
    """What may be shown of an export (AD-14)."""

    formats: list[str] = field(default_factory=list)  # ZIP, JSON, HTML, inconnu
    received_bytes: int = 0
    extensions: dict[str, int] = field(default_factory=dict)
    records: int = 0
    undated: int = 0
    fields: dict[str, int] = field(default_factory=dict)
    subfields: dict[str, dict[str, int]] = field(default_factory=dict)
    unknown_fields: dict[str, int] = field(default_factory=dict)
    unshown_field_names: int = 0
    many_values: dict[str, int] = field(default_factory=dict)  # closed field -> number of distinct values
    combinations: list[Combination] = field(default_factory=list)
    views: int = 0
    oldest: str | None = None  # date (UTC) of the oldest estimated view
    problems: list[str] = field(default_factory=list)  # keys of _PROBLEMS

    def text(self) -> str:
        """The summary in French, for the operator."""
        lines = [_PROBLEMS[p] for p in self.problems]
        extensions = ", ".join(f"{_number(n)} {ext}" for ext, n in sorted(self.extensions.items()))
        lines.append(f"Format : {', '.join(self.formats) or 'aucun'}, {_size(self.received_bytes)}{' ; ' + extensions if extensions else ''}.")
        if not self.records:
            return "\n".join(lines)
        lines.append(f"Enregistrements : {_number(self.records)}, dont {_number(self.undated)} sans date lisible.")
        named = []
        for name, count in self.fields.items():
            subs = ", ".join(self.subfields.get(name, {}))
            named.append(f"{name} {_number(count)}" + (f" ({subs})" if subs else ""))
        lines.append("Champs : " + (" ; ".join(named) or "aucun"))
        unknown = [f"{name} {_number(count)}" for name, count in self.unknown_fields.items()]
        if self.unshown_field_names:
            unknown.append(f"{_number(self.unshown_field_names)} nom(s) non montré(s)")
        lines.append("Champs inconnus : " + (" ; ".join(unknown) or "aucun"))
        lines += [f"{name} : {_number(n)} valeurs différentes, aucune montrée." for name, n in self.many_values.items()]
        lines += [f"{_number(c.count):>8}  {c.text()}" for c in self.combinations]
        oldest = f" Le plus ancien : {self.oldest}." if self.oldest else ""
        lines.append(f"Visionnages estimés : {_number(self.views)} (adresse watch ou shorts, sans details).{oldest}")
        return "\n".join(lines)


def _number(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _size(value: int) -> str:
    for unit, factor in (("Mio", 1024 * 1024), ("Kio", 1024)):
        if value >= factor:
            return f"{value / factor:.1f} {unit}".replace(".", ",")
    return f"{value} octets"


# --- reading ----------------------------------------------------------------


class _TooLarge(Exception):
    pass


class _Reading:
    def __init__(self) -> None:
        self.expanded = 0
        self.records: list[object] = []
        self.extensions: Counter[str] = Counter()
        self.formats: list[str] = []
        self.problems: list[str] = []
        self.activity_files = 0
        self.empty_lists = 0
        self.html_members = 0

    def note(self, problem: str) -> None:
        if problem not in self.problems:
            self.problems.append(problem)

    def saw(self, shape: str) -> None:
        if shape not in self.formats:
            self.formats.append(shape)

    def spend(self, size: int) -> None:
        self.expanded += size
        if self.expanded > MAX_EXPANDED_BYTES:
            raise _TooLarge

    def archive(self, data: bytes) -> None:
        head = data[:512].removeprefix(b"\xef\xbb\xbf").lstrip().lower()
        if data.startswith(b"PK"):
            self.saw("ZIP")
            self.zip(data)
        elif head.startswith((b"[", b"{")):
            self.saw("JSON")
            self.spend(len(data))
            self.json(data)
        elif head.startswith(b"<") and (b"<html" in head or b"<!doctype html" in head):
            self.saw("HTML")
            self.note("html")
        else:
            self.saw("inconnu")
            self.note("unknown")

    def zip(self, data: bytes) -> None:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = [m for m in archive.infolist() if not m.is_dir()]
            if len(members) > MAX_MEMBERS:
                raise _TooLarge
            for member in members:
                _, dot, suffix = member.filename.rsplit("/", 1)[-1].rpartition(".")
                extension = suffix.lower() if dot else ""
                self.extensions[extension if extension in _EXTENSIONS else "sans extension" if not dot else "autre"] += 1
                if extension in ("html", "htm"):
                    self.html_members += 1
                elif extension == "json":
                    self.json(self.member(archive, member))

    def member(self, archive: zipfile.ZipFile, member: zipfile.ZipInfo) -> bytes:
        # Only these two decompress in bounded steps.
        if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise zipfile.BadZipFile("unsupported compression")
        # zipfile stops at the declared size, which may lie: raise it, and count what comes out.
        member.file_size = sys.maxsize
        content = io.BytesIO()
        with archive.open(member) as stream:
            while chunk := stream.read(min(_CHUNK, MAX_EXPANDED_BYTES - self.expanded + 1)):
                self.spend(len(chunk))
                content.write(chunk)
        return content.getvalue()

    def json(self, data: bytes) -> None:
        document = json.loads(data.decode("utf-8-sig"))
        if isinstance(document, list) and any(isinstance(r, dict) and "time" in r for r in document):
            self.activity_files += 1
            self.records.extend(document)
        elif document == []:
            self.empty_lists += 1


def _read(archives: list[bytes]) -> _Reading:
    """The records of the archives of one export, within the limits; never raises on their content."""
    reading = _Reading()
    if sum(len(data) for data in archives) > MAX_RECEIVED_BYTES:
        reading.note("too_large")
        archives = []
    for data in archives:
        try:
            reading.archive(data)
        except _TooLarge:
            reading.note("too_large")
            break
        except Exception:  # untrusted input: whatever it breaks is said, without the exception's text
            reading.note("damaged")
    if not reading.activity_files and reading.html_members:
        reading.note("html")
    return reading


# --- one record --------------------------------------------------------------


def _fold(text: str) -> str:
    """Case, spaces and the shape of an apostrophe ignored."""
    return "".join(unicodedata.normalize("NFKC", text).translate(_APOSTROPHES).casefold().split())


def _label(title: object) -> tuple[tuple[str, str, str] | None, str]:
    """The label of the closed list that opens the title, and the rest of the title."""
    if not isinstance(title, str):
        return None, ""
    plain = " ".join(unicodedata.normalize("NFKC", title).translate(_APOSTROPHES).split())
    for entry in _LABEL_LIST:
        size = len(entry[0])
        if plain[:size].casefold() == entry[0].casefold() and not plain[size : size + 1].isalnum():
            return entry, plain[size:].strip()
    return None, plain


def _address(url: object) -> str:
    """The kind of an address, never the address."""
    if url is None or url == "":
        return "none"
    if not isinstance(url, str):
        return "other"
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
    except ValueError:
        return "other"
    if host == "music.youtube.com":
        return "music"
    if host == "youtu.be":
        return "watch"
    if host != "youtube.com":
        return "other"
    first = parts.path.strip("/").split("/")[0]
    if first.startswith("@"):
        return "channel"
    return {"watch": "watch", "shorts": "shorts", "playlist": "playlist", "channel": "channel", "c": "channel",
            "user": "channel", "post": "post", "results": "search"}.get(first, "other")


def _closed_values(record: dict, name: str) -> list[str | None]:
    """The raw values of a closed field; None stands for an unexpected type."""
    if name not in record:
        return []
    value = record[name]
    if name == "header":
        return [value if isinstance(value, str) else None]
    if not isinstance(value, list):
        return [None]
    if name == "details":
        value = [item.get("name") if isinstance(item, dict) else None for item in value]
    return [item if isinstance(item, str) else None for item in value]


def _own_texts(record: dict, rest: str) -> list[str]:
    subtitles = record.get("subtitles")
    names = [s.get("name") for s in subtitles if isinstance(s, dict)] if isinstance(subtitles, list) else []
    texts = [rest, record.get("description"), *names]
    return [folded for text in texts if isinstance(text, str) and (folded := _fold(text))]


def _names(records: Iterable[dict]) -> tuple[set[str], list[str]]:
    """The titles and channel names of every record, folded, and those long enough to be looked for inside a value."""
    names: set[str] = set()
    for record in records:
        # The description stays a matter for its own record: only the title and the channels name a video.
        names.update(_own_texts({"subtitles": record.get("subtitles")}, _label(record.get("title"))[1]))
    names -= _SERVICES
    return names, [name for name in names if len(name) >= _LONG_TEXT]


def _when(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        instant = datetime.fromisoformat(value)
        return instant.astimezone(UTC) if instant.tzinfo else instant.replace(tzinfo=UTC)
    except (ValueError, OverflowError):
        return None


def _shown(value: str) -> str:
    """A closed value as printed, or the mention that replaces it."""
    plain = " ".join(unicodedata.normalize("NFKC", value).split())
    if not plain or len(value) > MAX_VALUE_LENGTH or not plain.isprintable() or _ADDRESS.search(plain):
        return UNEXPECTED
    return plain


# --- the summary -------------------------------------------------------------


def _believed(records: list[dict]) -> dict[str, dict[str, bool]]:
    """Per closed field, each value and whether it may be shown.

    It may if it appears at least once apart from its record's own text, and neither is nor
    holds the title or a channel name of any record. The services' names always may.
    """
    names, long_names = _names(records)
    seen: dict[str, dict[str, bool]] = {name: {} for name in CLOSED_FIELDS}
    foreign: dict[str, bool] = {}  # value -> it is, or holds, the title or a channel name of some record
    for record in records:
        texts = _own_texts(record, _label(record.get("title"))[1])
        for name in CLOSED_FIELDS:
            for value in _closed_values(record, name):
                if value is None or seen[name].get(value):
                    continue
                # Past the limit the field shows no value: spare the search through every name.
                if len(seen[name]) > MAX_DISTINCT_VALUES:
                    seen[name][value] = False
                    continue
                folded = _fold(value)
                if value not in foreign:
                    foreign[value] = folded not in _SERVICES and (
                        folded in names or any(long_name in folded for long_name in long_names))
                seen[name][value] = folded in _SERVICES or not (
                    foreign[value]
                    or any(folded in text or (text in folded and text not in _SERVICES) for text in texts))
    return seen


def _field_names(records: list[dict], summary: Summary) -> None:
    known: Counter[str] = Counter()
    subfields: dict[str, Counter[str]] = {name: Counter() for name in SUBFIELDS}
    unknown: Counter[str] = Counter()
    unshown: set[str] = set()

    def other(prefix: str, name: str) -> None:
        if _PLAIN_NAME.fullmatch(name):
            unknown[prefix + name] += 1
        else:
            unshown.add(prefix + name)

    for record in records:
        for name in record:
            if name in FIELDS:
                known[name] += 1
            else:
                other("", name)
        for parent, expected in SUBFIELDS.items():
            items = record.get(parent)
            if not isinstance(items, list):
                continue
            for name in dict.fromkeys(key for item in items if isinstance(item, dict) for key in item):
                if name in expected:
                    subfields[parent][name] += 1
                else:
                    other(f"{parent}.", name)

    summary.fields = {name: known[name] for name in FIELDS if known[name]}
    summary.subfields = {p: {n: c[n] for n in SUBFIELDS[p] if c[n]} for p, c in subfields.items() if c}
    summary.unknown_fields = dict(sorted(unknown.items()))
    summary.unshown_field_names = len(unshown)


def _combinations(records: list[dict], summary: Summary) -> Iterator[tuple]:
    """One key per record; counts the estimated views and finds the oldest on the way."""
    believed = _believed(records)
    summary.many_values = {name: len(values) for name, values in believed.items() if len(values) > MAX_DISTINCT_VALUES}

    def show(name: str, value: str | None) -> str:
        if value is None:
            return UNEXPECTED
        if name in summary.many_values:
            return NOT_SHOWN
        return _shown(value) if believed[name][value] else UNEXPECTED

    oldest: datetime | None = None
    for record in records:
        closed = {name: tuple(sorted({show(name, v) for v in _closed_values(record, name)})) for name in CLOSED_FIELDS}
        label = _label(record.get("title"))[0]
        address = _address(record.get("titleUrl"))
        instant = _when(record.get("time"))
        if instant is None:
            summary.undated += 1
        if address in ("watch", "shorts") and not record.get("details"):
            summary.views += 1
            if instant and (oldest is None or instant < oldest):
                oldest = instant
        header = closed["header"][0] if closed["header"] else None
        yield (header, closed["products"], closed["activityControls"], closed["details"], address, *(label or (None, None, None)))
    summary.oldest = oldest.date().isoformat() if oldest else None


def summarize(archives: Iterable[bytes]) -> Summary:
    """Read the archives of one export, already received, and sum them up. Never raises on their content."""
    archives = list(archives)
    summary = Summary(received_bytes=sum(len(data) for data in archives))
    reading = _read(archives)
    if not reading.activity_files and not reading.problems:
        reading.note("no_activity")

    records = [r for r in reading.records if isinstance(r, dict)]
    summary.formats = reading.formats
    summary.extensions = dict(reading.extensions)
    summary.problems = reading.problems
    summary.records = len(reading.records)
    summary.undated = len(reading.records) - len(records)
    _field_names(records, summary)
    counts = Counter(_combinations(records, summary))
    summary.combinations = sorted((Combination(n, *key) for key, n in counts.items()), key=lambda c: (-c.count, c.text()))
    return summary


# --- the views (AD-historique-3) ---------------------------------------------

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


@dataclass(frozen=True)
class View:
    """One video watched at one instant."""

    watched_at: int  # microseconds since the epoch, UTC
    video_id: str | None  # None: Google gives no address (withdrawn video)
    title: str
    channel: str | None


@dataclass(frozen=True)
class Views:
    """The views of one export, and how many records were read to find them."""

    records: int
    views: list[View]

    @property
    def dropped(self) -> int:
        return self.records - len(self.views)


class UnreadableArchive(Exception):
    """An archive that is not read whole: nothing of it is to be recorded. `problem` is a key, never a content."""

    def __init__(self, problem: str) -> None:
        super().__init__(problem)
        self.problem = problem


def _video_id(url: object) -> str | None:
    """The identifier of the video an address leads to, or None if it is not the address of a video."""
    if not isinstance(url, str):
        return None
    kind = _address(url)
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return None
    path = parts.path.strip("/").split("/")
    second = path[1] if len(path) > 1 else ""
    if host.removeprefix("www.") == "youtu.be":
        found = path[0]
    elif kind == "watch":
        found = parse_qs(parts.query).get("v", [""])[0]
    elif kind == "shorts" or (kind == "other" and path[0] == "live" and host.removeprefix("www.").removeprefix("m.") == "youtube.com"):
        found = second
    else:
        return None
    return found if _VIDEO_ID.fullmatch(found) else None


def _stored(text: str) -> str:
    """The text as it can be written down: a lone surrogate, which JSON allows and UTF-8 does not, is replaced."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _view(record: object) -> View | None:
    """The view a record tells, or None: anything else than a video watched on YouTube."""
    if not isinstance(record, dict) or record.get("header") != "YouTube" or record.get("details"):
        return None
    title = record.get("title")
    label, plain_rest = _label(title)
    if label is None or label[1] != "watched":
        return None
    instant = _when(record.get("time"))
    if instant is None:
        return None
    url = record.get("titleUrl")
    video_id = None
    if url is not None and url != "":
        video_id = _video_id(url)
        if video_id is None:
            return None
    text = title.strip()
    if video_id is not None:
        # As Google writes it: the label's words are cut from the text itself, not from its folded form.
        words = len(label[0].split())
        parts = text.split(None, words)
        text = parts[words] if len(parts) > words else plain_rest or text
    subtitles = record.get("subtitles")
    first = subtitles[0] if isinstance(subtitles, list) and subtitles else None
    channel = first.get("name") if isinstance(first, dict) else None
    return View(
        watched_at=(instant - _EPOCH) // timedelta(microseconds=1),
        video_id=video_id,
        title=_stored(text),
        channel=_stored(channel) if isinstance(channel, str) and channel else None,
    )


def read_views(archives: Iterable[bytes]) -> Views:
    """The views of the archives of one export, already received. Raises `UnreadableArchive` if they are not read whole."""
    reading = _read(list(archives))
    if reading.problems:
        raise UnreadableArchive(reading.problems[0])
    # An empty list is an activity file in which nothing happened since the start asked.
    if not reading.activity_files and not reading.empty_lists:
        raise UnreadableArchive("no_activity")
    return Views(len(reading.records), [view for record in reading.records if (view := _view(record)) is not None])
