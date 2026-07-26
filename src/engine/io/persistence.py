"""SQLite persistence: the save file IS the event log."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from engine.core.events import Event, event_from_json, event_to_json


class ScenarioMismatch(ValueError):
    """A save was opened against a scenario it wasn't written against."""


class SaveFile:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False: the web server builds a session (and this
        # connection) inside FastAPI's threadpool — a sync `def` endpoint — but
        # every later append runs on the event loop thread. Access is always
        # serialized (one save file per session, one writer), just not always
        # from the thread that opened it.
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, body TEXT NOT NULL)"
        )
        # Sidecar facts *about* the log (which scenario it replays against).
        # Never game state — the events table stays the only canon.
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self._conn.commit()

    def meta(self, key: str) -> str | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def set_meta(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self._conn.commit()

    def bind_scenario(self, name: str) -> None:
        """Record which scenario this log replays against, or reject a mismatch.

        A log only means anything replayed onto the genesis it was written
        against, so resuming a save under a different scenario builds a
        corrupt world rather than failing loudly. Saves written before this
        table existed carry no name and get stamped on first open.
        """
        recorded = self.meta("scenario")
        if recorded is None:
            self.set_meta("scenario", name)
        elif recorded != name:
            raise ScenarioMismatch(
                f"save {self.path.name} was written for scenario {recorded!r}, "
                f"not {name!r}"
            )

    def append(self, event: Event) -> None:
        self._conn.execute(
            "INSERT INTO events (seq, body) VALUES (?, ?)",
            (event.seq, event_to_json(event)),
        )
        self._conn.commit()

    def load_events(self) -> list[Event]:
        rows = self._conn.execute("SELECT body FROM events ORDER BY seq").fetchall()
        return [event_from_json(body) for (body,) in rows]

    def count(self) -> int:
        (n,) = self._conn.execute("SELECT COUNT(*) FROM events").fetchone()
        return int(n)

    def close(self) -> None:
        self._conn.close()
