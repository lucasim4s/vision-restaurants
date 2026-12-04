"""Armazenamento local em SQLite (WAL): execuções, eventos (só inclusão) e comandos manuais.

O processo de visão escreve; a API lê. Os dois conversam só pelo arquivo do banco.
Nenhuma imagem ou vídeo é gravado aqui — apenas eventos agregados por mesa.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    camera_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    started_at TEXT NOT NULL,
    media_start TEXT,
    status TEXT NOT NULL,
    config_json TEXT NOT NULL,
    tracks_path TEXT,
    video_path TEXT,
    media_seconds REAL DEFAULT 0,
    stats_json TEXT,
    snapshot_json TEXT,
    snapshot_at REAL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id),
    t REAL NOT NULL,
    kind TEXT NOT NULL,
    table_id TEXT,
    confidence REAL NOT NULL,
    details TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_run ON events(run_id, id);
CREATE TABLE IF NOT EXISTS commands (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id),
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL,
    consumed_at REAL,
    result TEXT
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---------------------------------------------------------------- execuções
    def create_run(self, camera_id: str, source_name: str, config: dict, *, video_path: str | None = None,
                   tracks_path: str | None = None, media_start: str | None = None) -> str:
        run_id = uuid.uuid4().hex[:12]
        with self.conn:
            self.conn.execute(
                "INSERT INTO runs(id, camera_id, source_name, started_at, media_start, status, config_json,"
                " tracks_path, video_path) VALUES (?,?,?,?,?,?,?,?,?)",
                (run_id, camera_id, source_name, utc_now(), media_start, "running", json.dumps(config),
                 tracks_path, video_path))
        return run_id

    def finish_run(self, run_id: str, status: str, media_seconds: float, stats: dict) -> None:
        with self.conn:
            self.conn.execute("UPDATE runs SET status=?, media_seconds=?, stats_json=? WHERE id=?",
                              (status, media_seconds, json.dumps(stats), run_id))

    def save_snapshot(self, run_id: str, snapshot: dict, media_seconds: float) -> None:
        with self.conn:
            self.conn.execute("UPDATE runs SET snapshot_json=?, snapshot_at=?, media_seconds=? WHERE id=?",
                              (json.dumps(snapshot), time.time(), media_seconds, run_id))

    def get_run(self, run_id: str | None = None) -> dict[str, Any] | None:
        if run_id:
            row = self.conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        else:
            row = self.conn.execute("SELECT * FROM runs ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
        return _run_dict(row) if row else None

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (limit,))
        return [_run_dict(r, light=True) for r in rows]

    # ---------------------------------------------------------------- eventos
    def append_events(self, run_id: str, events: Iterable[dict]) -> int:
        rows = [(run_id, float(e["t"]), e["kind"], e.get("table_id"), float(e.get("confidence", 1.0)),
                 json.dumps(e.get("details", {}), ensure_ascii=False)) for e in events]
        if rows:
            with self.conn:
                self.conn.executemany(
                    "INSERT INTO events(run_id, t, kind, table_id, confidence, details) VALUES (?,?,?,?,?,?)", rows)
        return len(rows)

    def events(self, run_id: str, after_id: int = 0, limit: int = 1000, kinds: list[str] | None = None) -> list[dict]:
        query = "SELECT * FROM events WHERE run_id=? AND id>?"
        params: list[Any] = [run_id, after_id]
        if kinds:
            query += f" AND kind IN ({','.join('?' * len(kinds))})"
            params += kinds
        query += " ORDER BY id LIMIT ?"
        params.append(limit)
        return [{**dict(r), "details": json.loads(r["details"])} for r in self.conn.execute(query, params)]

    # ---------------------------------------------------------------- comandos manuais (API -> pipeline)
    def add_command(self, run_id: str, kind: str, payload: dict) -> int:
        with self.conn:
            cur = self.conn.execute("INSERT INTO commands(run_id, kind, payload, created_at) VALUES (?,?,?,?)",
                                    (run_id, kind, json.dumps(payload), time.time()))
        return int(cur.lastrowid)

    def pending_commands(self, run_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM commands WHERE run_id=? AND consumed_at IS NULL ORDER BY id", (run_id,))
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def consume_command(self, command_id: int, result: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE commands SET consumed_at=?, result=? WHERE id=?", (time.time(), result, command_id))

    def get_command(self, command_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM commands WHERE id=?", (command_id,)).fetchone()
        return {**dict(row), "payload": json.loads(row["payload"])} if row else None


def _run_dict(row: sqlite3.Row, light: bool = False) -> dict[str, Any]:
    data = dict(row)
    for key in ("stats_json", "snapshot_json", "config_json"):
        raw = data.pop(key)
        if light and key != "stats_json":
            continue
        data[key.removesuffix("_json")] = json.loads(raw) if raw else None
    return data
