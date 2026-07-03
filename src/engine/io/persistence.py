"""SQLite persistence: the save file IS the event log."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from engine.core.events import Event, event_from_json, event_to_json


class SaveFile:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, body TEXT NOT NULL)"
        )
        self._conn.commit()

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
