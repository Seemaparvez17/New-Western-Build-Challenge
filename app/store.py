"""Postgres storage: untouched rows, imports, and an append-only list of decisions.

Clean houses are not stored. They are rebuilt by the engine, so there is no second copy
that can drift from the evidence.
"""

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row

from .engine import houses, rules

LOCAL_TIME = ZoneInfo("America/Chicago")

SCHEMA = """
CREATE TABLE IF NOT EXISTS imports (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    filename     text NOT NULL,
    fingerprint  text NOT NULL,
    row_count    int NOT NULL,
    status       text NOT NULL CHECK (status IN ('staged', 'live', 'undone', 'discarded')),
    ignored_columns jsonb NOT NULL DEFAULT '[]',
    created_by   text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS raw_rows (
    import_id    bigint NOT NULL REFERENCES imports (id),
    row_number   int NOT NULL,
    data         json NOT NULL,          -- json, not jsonb: it keeps the original column order
    PRIMARY KEY (import_id, row_number)
);
CREATE TABLE IF NOT EXISTS decisions (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    data         jsonb NOT NULL,
    actor        text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    undone_by    text,
    undone_at    timestamptz
);
CREATE TABLE IF NOT EXISTS activity (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor        text NOT NULL,
    what         text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);
"""

_ready = False
_cache: dict = {}


@contextmanager
def connect():
    """One short connection per request. Prepared statements are off for Neon's pooler."""
    global _ready
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, prepare_threshold=None) as db:
        if not _ready:
            db.execute("SELECT pg_advisory_xact_lock(7401)")
            db.execute(SCHEMA)
            db.commit()
            _ready = True
        yield db


def log(db, actor: str, what: str):
    """Every write is logged, so the log's newest id doubles as the data version."""
    db.execute("INSERT INTO activity (actor, what) VALUES (%s, %s)", (actor, what))


# --- imports -------------------------------------------------------------------------------

def file_fingerprint(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def find_duplicate(db, fingerprint: str):
    return db.execute("SELECT * FROM imports WHERE fingerprint = %s AND status IN ('live', 'staged') LIMIT 1",
                      (fingerprint,)).fetchone()


def stage_import(db, filename, fingerprint, rows, ignored, actor) -> int:
    new = db.execute(
        "INSERT INTO imports (filename, fingerprint, row_count, status, ignored_columns, created_by) "
        "VALUES (%s, %s, %s, 'staged', %s, %s) RETURNING id",
        (filename, fingerprint, len(rows), json.dumps(ignored), actor)).fetchone()["id"]
    with db.cursor() as cursor, cursor.copy("COPY raw_rows (import_id, row_number, data) FROM STDIN") as copy:
        for number, data in rows:
            copy.write_row((new, number, json.dumps(data)))
    log(db, actor, f"Uploaded {filename} ({len(rows)} rows) for preview")
    return new


MOVES = {"live": ("staged", "Added"), "discarded": ("staged", "Discarded"), "undone": ("live", "Undid")}


def move_import(db, import_id: int, to: str, actor: str) -> bool:
    """Change an import's state. Returns False if it was not in the state this move starts from."""
    start, verb = MOVES[to]
    moved = db.execute("UPDATE imports SET status = %s WHERE id = %s AND status = %s RETURNING filename",
                       (to, import_id, start)).fetchone()
    if moved:
        log(db, actor, f"{verb} import {moved['filename']}")
    return bool(moved)


def list_imports(db):
    return db.execute("SELECT * FROM imports ORDER BY id DESC").fetchall()


def get_import(db, import_id: int):
    return db.execute("SELECT * FROM imports WHERE id = %s", (import_id,)).fetchone()


# --- decisions -------------------------------------------------------------------------------

def add_decision(db, data: dict, actor: str, summary: str) -> int:
    new = db.execute("INSERT INTO decisions (data, actor) VALUES (%s, %s) RETURNING id",
                     (json.dumps(data), actor)).fetchone()["id"]
    log(db, actor, summary)
    return new


def undo_decision(db, decision_id: int, actor: str) -> bool:
    done = db.execute("UPDATE decisions SET undone_by = %s, undone_at = now() "
                      "WHERE id = %s AND undone_at IS NULL RETURNING id", (actor, decision_id)).fetchone()
    if done:
        log(db, actor, f"Undid review decision {decision_id}")
    return bool(done)


def list_decisions(db):
    return db.execute("SELECT * FROM decisions ORDER BY id DESC").fetchall()


def start_over(db, actor: str):
    """Give a visitor an empty desk without deleting anyone's history."""
    db.execute("UPDATE imports SET status = CASE status WHEN 'staged' THEN 'discarded' ELSE 'undone' END "
               "WHERE status IN ('staged', 'live')")
    db.execute("UPDATE decisions SET undone_by = %s, undone_at = now() WHERE undone_at IS NULL", (actor,))
    log(db, actor, "Started over: every import and decision was undone, nothing was deleted")


# --- reading the clean picture ------------------------------------------------------------------

def load(db, include_staged: int | None = None) -> houses.Result:
    """Rebuild houses from live imports, plus one staged import when previewing it."""
    version = db.execute("SELECT coalesce(max(id), 0) AS v FROM activity").fetchone()["v"]
    if _cache.get("version") != version:
        _cache.clear()
        _cache["version"] = version
    if include_staged in _cache:
        return _cache[include_staged]

    imports = db.execute("SELECT id, created_at FROM imports WHERE status = 'live' OR id = %s ORDER BY id",
                         (include_staged,)).fetchall()
    dates = {i["id"]: i["created_at"] for i in imports}
    by_import = {i: [] for i in dates}
    for row in db.execute("SELECT * FROM raw_rows WHERE import_id = ANY(%s) ORDER BY import_id, row_number",
                          (list(dates),)):
        by_import[row["import_id"]].append((row["row_number"], row["data"]))
    rows = []
    for import_id, raw in by_import.items():
        rows += rules.clean_rows(import_id, raw, local_day(dates[import_id]))
    decisions = [d["data"] | {"id": d["id"], "actor": d["actor"], "at": d["created_at"]} for d in
                 db.execute("SELECT * FROM decisions WHERE undone_at IS NULL ORDER BY id")]
    _cache[include_staged] = houses.build(rows, decisions, dates)
    return _cache[include_staged]


def local_day(moment: datetime):
    return moment.astimezone(LOCAL_TIME).date()
