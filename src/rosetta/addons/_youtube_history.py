"""One holder's watch history: `history/<safe>.db` (`docs/donnees.md`, AD-historique-4 and 5).

One SQLite file per holder, born 0600. Every instant is an integer, microseconds since the
epoch, UTC. A `History` holds nothing but the path: each operation opens the file and closes
it, so the same object serves the event loop and a thread. Nothing here logs: titles,
channels and holders' names stay in the file (B-18).
"""

from __future__ import annotations

import os
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ._youtube_archive import View

SCHEMA_VERSION = 1
MAX_LIMIT = 100
_BUSY_SECONDS = 30.0

# Posed whole from the first version: no upgrade exists yet.
_SCHEMA = (
    """CREATE TABLE export (
        id INTEGER PRIMARY KEY,
        job_id TEXT NOT NULL UNIQUE,
        requested_at INTEGER NOT NULL,
        since INTEGER,
        until INTEGER,
        state TEXT NOT NULL CHECK (state IN ('running', 'done', 'failed')),
        retries INTEGER NOT NULL DEFAULT 0 CHECK (retries BETWEEN 0 AND 3),
        reading INTEGER NOT NULL DEFAULT 0 CHECK (reading IN (0, 1)),
        CHECK ((state = 'done') = (until IS NOT NULL))
    )""",
    "CREATE UNIQUE INDEX export_running ON export (state) WHERE state = 'running'",
    """CREATE TABLE view (
        id INTEGER PRIMARY KEY,
        watched_at INTEGER NOT NULL,
        video_id TEXT,
        title TEXT NOT NULL,
        channel TEXT,
        export_id INTEGER REFERENCES export (id) ON DELETE SET NULL
    )""",
    "CREATE UNIQUE INDEX view_once ON view (watched_at, coalesce(video_id, title))",
    "CREATE INDEX view_watched_at ON view (watched_at)",
    # Without content: the words only, folded by `_fold`; `rowid` is `view.id`.
    "CREATE VIRTUAL TABLE view_words USING fts5 (title, channel, content='')",
)

_EXPORT_COLUMNS = "id, job_id, requested_at, since, until, state, reading, retries"


class NewerHistory(Exception):
    """A file written by a newer version of Rosetta: refused, and left as it is. Its text is for the holder."""

    def __init__(self) -> None:
        super().__init__("La base d'historique a été écrite par une version plus récente de Rosetta : le hub est à mettre à jour.")


@dataclass(frozen=True)
class Export:
    id: int
    job_id: str
    requested_at: int
    since: int | None  # None: the whole past
    until: int | None  # set when done: the instant up to which the history is known
    state: str  # running, done, failed
    reading: bool
    retries: int


def history_path(user_file: str) -> str:
    """The history file that goes with a holder's record `users/<safe>.json`."""
    record = Path(user_file)
    return str(record.parent.parent / "history" / f"{record.stem}.db")


def words_of(text: str) -> list[str]:
    """The words asked, folded; what holds neither a letter nor a digit is no word."""
    return re.findall(r"[^\W_]+", _fold(text))


def _fold(text: str) -> str:
    """Case and accents undone, « œ » and « æ » too."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(c for c in decomposed if not "\u0300" <= c <= "\u036f")
    return unicodedata.normalize("NFC", plain).replace("œ", "oe").replace("æ", "ae")


def _connect(path: str, mode: str) -> sqlite3.Connection:
    return sqlite3.connect(f"{Path(path).absolute().as_uri()}?mode={mode}", uri=True, timeout=_BUSY_SECONDS, isolation_level=None)


def _version(path: str) -> int:
    """The schema version of an existing file, read without writing to it; refuses a newer one."""
    try:
        version = _read_version(path, "ro")
    except sqlite3.OperationalError:
        # A journal left by a process killed while writing can only be played back by a writer.
        version = _read_version(path, "rw")
    if version > SCHEMA_VERSION:
        raise NewerHistory
    return version


def _read_version(path: str, mode: str) -> int:
    connection = _connect(path, mode)
    try:
        return connection.execute("PRAGMA user_version").fetchone()[0]
    finally:
        connection.close()


@contextmanager
def _transaction(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """All or nothing, whatever stops the block."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise


def _create(path: str) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    # Born 0600: SQLite gives its `-wal` and `-shm` the mode of the file.
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    os.chmod(path, 0o600)
    if _version(path):
        return
    connection = _connect(path, "rw")
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        with _transaction(connection):
            if not connection.execute("PRAGMA user_version").fetchone()[0]:
                for statement in _SCHEMA:
                    connection.execute(statement)
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    finally:
        connection.close()


def open_history(user_file: str, *, create: bool = False) -> History | None:
    """The history of the holder whose record is `user_file`, or None if there is none.

    `create` is the collection's: a tool never makes the file. Raises `NewerHistory`.
    """
    path = history_path(user_file)
    if create:
        _create(path)
    elif not os.path.exists(path) or not _version(path):
        return None
    return History(path)


class History:
    def __init__(self, path: str) -> None:
        self.path = path

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        _version(self.path)
        connection = _connect(self.path, "rw")
        try:
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA foreign_keys=ON")
            yield connection
        finally:
            connection.close()

    # --- exports ---------------------------------------------------------

    def _export(self, clause: str, *values: object) -> Export | None:
        with self._open() as db:
            row = db.execute(f"SELECT {_EXPORT_COLUMNS} FROM export {clause} ORDER BY requested_at DESC, id DESC LIMIT 1", values).fetchone()
        if row is None:
            return None
        values_of = dict(zip(_EXPORT_COLUMNS.split(", "), row, strict=True))
        return Export(**{**values_of, "reading": bool(values_of["reading"])})

    def last_export(self) -> Export | None:
        """The last one asked, whatever its fate."""
        return self._export("")

    def last_done(self) -> Export | None:
        return self._export("WHERE state = 'done'")

    def running_export(self) -> Export | None:
        """The export under way, the one to follow."""
        return self._export("WHERE state = 'running'")

    def export_of_job(self, job_id: str) -> Export | None:
        return self._export("WHERE job_id = ?", job_id)

    def start_export(self, job_id: str, requested_at: int, since: int | None = None) -> int:
        """Note an export Google took, `running`. Raises `sqlite3.IntegrityError` if one is under way or the job is already known."""
        with self._open() as db, _transaction(db):
            return db.execute(
                "INSERT INTO export (job_id, requested_at, since, state) VALUES (?, ?, ?, 'running')", (job_id, requested_at, since)
            ).lastrowid

    def set_reading(self, export_id: int, reading: bool) -> None:
        with self._open() as db, _transaction(db):
            db.execute("UPDATE export SET reading = ? WHERE id = ? AND state = 'running'", (int(reading), export_id))

    def fail_export(self, export_id: int) -> None:
        """An export under way is failed; one already ended stays as it is."""
        with self._open() as db, _transaction(db):
            db.execute("UPDATE export SET state = 'failed', reading = 0 WHERE id = ? AND state = 'running'", (export_id,))

    def record_export(self, export_id: int, until: int, views: Iterable[View]) -> int:
        """In one transaction: the views not kept yet, and the export under way `done`. Returns how many are new.

        Raises `ValueError`, writing nothing, if that export is not under way.
        """
        # Those with an address first: one without is not added beside a view of the same instant.
        ordered = sorted(views, key=lambda view: view.video_id is None)
        added = 0
        with self._open() as db, _transaction(db):
            done = db.execute(
                "UPDATE export SET state = 'done', until = ?, reading = 0 WHERE id = ? AND state = 'running'", (until, export_id)
            )
            if done.rowcount != 1:
                raise ValueError("this export is not under way")
            for view in ordered:
                if view.video_id is None and db.execute("SELECT 1 FROM view WHERE watched_at = ? LIMIT 1", (view.watched_at,)).fetchone():
                    continue
                inserted = db.execute(
                    "INSERT INTO view (watched_at, video_id, title, channel, export_id) VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    (view.watched_at, view.video_id, view.title, view.channel, export_id),
                )
                if inserted.rowcount != 1:
                    continue
                db.execute(
                    "INSERT INTO view_words (rowid, title, channel) VALUES (?, ?, ?)",
                    (inserted.lastrowid, _fold(view.title), _fold(view.channel or "")),
                )
                added += 1
        return added

    # --- views -----------------------------------------------------------

    def search(self, words: str = "", start: int | None = None, end: int | None = None, limit: int = 20) -> tuple[list[View], bool]:
        """The views matching, newest first, and whether more match than `limit` (1 to 100).

        Every word of `words` must open a word of the title or of the channel; `start` and `end` are instants, both included.
        """
        limit = max(1, min(limit, MAX_LIMIT))
        clauses: list[str] = []
        values: list[object] = []
        if asked := words_of(words):
            clauses.append("id IN (SELECT rowid FROM view_words WHERE view_words MATCH ?)")
            values.append(" AND ".join(f'"{word}"*' for word in asked))
        if start is not None:
            clauses.append("watched_at >= ?")
            values.append(start)
        if end is not None:
            clauses.append("watched_at <= ?")
            values.append(end)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._open() as db:
            rows = db.execute(
                f"SELECT watched_at, video_id, title, channel FROM view {where} ORDER BY watched_at DESC, id DESC LIMIT ?",
                (*values, limit + 1),
            ).fetchall()
        return [View(*row) for row in rows[:limit]], len(rows) > limit

    def figures(self) -> tuple[int, int | None]:
        """How many views are kept, and the instant of the oldest."""
        with self._open() as db:
            return db.execute("SELECT count(*), min(watched_at) FROM view").fetchone()
