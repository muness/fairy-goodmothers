"""Durable per-photo checkpoint store for incremental album intake.

SQLite, stdlib only, Python 3.9+. Never writes to stdout/stderr.

Rows are keyed by (album_id, photo_id): stable Google Photos IDs, never a
signed or share link. A photo is "pending" until a decision is saved;
failures only bump attempts. Claims (leases) stop concurrent runs from
fetching the same photo twice, and an expired lease is reclaimable.

Contract: private/work/state-interface.md (not committed).
"""

import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager

DECISIONS = ("item", "no_inventory", "needs_review")
_FORBIDDEN = set("/:?=#&")
_MAX_ERROR = 2000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS albums (
    album_id TEXT PRIMARY KEY,
    first_seen REAL NOT NULL,
    last_listing_at REAL,
    last_complete_listing_at REAL
);
CREATE TABLE IF NOT EXISTS photos (
    album_id TEXT NOT NULL,
    photo_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    photo_url TEXT,
    label TEXT,
    taken_at TEXT,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    decision TEXT,
    observation TEXT,
    item_key TEXT,
    decided_at REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    lease_token TEXT,
    lease_owner TEXT,
    lease_expires REAL,
    cache_path TEXT,
    cache_sha256 TEXT,
    PRIMARY KEY (album_id, photo_id)
);
CREATE INDEX IF NOT EXISTS photos_item ON photos (album_id, item_key);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id TEXT NOT NULL,
    photo_id TEXT NOT NULL,
    decision TEXT,
    observation TEXT,
    source TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    album_id TEXT NOT NULL,
    item_key TEXT NOT NULL,
    fields TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (album_id, item_key)
);
"""


class LeaseLost(Exception):
    """The caller's claim on a photo was taken over or never existed."""


def _check_id(name, value):
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError("%s must be a non-empty string" % name)
    if any(c in _FORBIDDEN or c.isspace() for c in value):
        raise ValueError("%s must be a stable ID, not a link" % name)
    return value


class State:
    def __init__(self, db_path, clock=time.time):
        self._clock = clock
        self._lock = threading.RLock()
        parent = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(parent, exist_ok=True)
        self._db = sqlite3.connect(
            db_path, timeout=30, isolation_level=None, check_same_thread=False
        )
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA busy_timeout=30000")
        with self._tx() as db:
            for stmt in _SCHEMA.split(";"):
                if stmt.strip():
                    db.execute(stmt)

    # -- plumbing -----------------------------------------------------------

    @contextmanager
    def _tx(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _read(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _row(self, db, album_id, photo_id):
        row = db.execute(
            "SELECT * FROM photos WHERE album_id=? AND photo_id=?",
            (album_id, photo_id),
        ).fetchone()
        if row is None:
            raise KeyError("unknown photo %s in album %s" % (photo_id, album_id))
        return row

    def _live_lease(self, row, now):
        return row["lease_token"] is not None and (row["lease_expires"] or 0) > now

    def _status(self, row, now):
        if row["decision"] == "needs_review":
            return "review"
        if row["decision"] is not None:
            return "processed"
        return "processing" if self._live_lease(row, now) else "pending"

    def _photo(self, row, now):
        return {
            "album_id": row["album_id"],
            "photo_id": row["photo_id"],
            "position": row["position"],
            "photo_url": row["photo_url"],
            "label": row["label"],
            "taken_at": row["taken_at"],
            "status": self._status(row, now),
            "attempts": row["attempts"],
            "last_error": row["last_error"],
            "decision": row["decision"],
            "observation": json.loads(row["observation"]) if row["observation"] else None,
            "item_key": row["item_key"],
            "cache_path": row["cache_path"],
            "first_seen": row["first_seen"],
            "last_seen": row["last_seen"],
        }

    def _check_token(self, row, token, now):
        if token is not None:
            if row["lease_token"] != token:
                raise LeaseLost("claim on %s was taken over" % row["photo_id"])
        elif self._live_lease(row, now):
            raise LeaseLost("%s is claimed by %s" % (row["photo_id"], row["lease_owner"]))

    # -- listing ------------------------------------------------------------

    def record_listing(self, album_id, photos, complete):
        _check_id("album_id", album_id)
        photos = list(photos)
        ids = [_check_id("photo_id", p["photo_id"]) for p in photos]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate photo_id in listing")
        now = self._clock()
        new = 0
        with self._tx() as db:
            db.execute(
                "INSERT INTO albums (album_id, first_seen) VALUES (?, ?) "
                "ON CONFLICT(album_id) DO NOTHING",
                (album_id, now),
            )
            for pos, p in enumerate(photos):
                cur = db.execute(
                    "UPDATE photos SET position=?, photo_url=?, label=?, taken_at=?, "
                    "last_seen=? WHERE album_id=? AND photo_id=?",
                    (pos, p.get("photo_url"), p.get("label"), p.get("taken_at"),
                     now, album_id, p["photo_id"]),
                )
                if cur.rowcount == 0:
                    db.execute(
                        "INSERT INTO photos (album_id, photo_id, position, photo_url, "
                        "label, taken_at, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?)",
                        (album_id, p["photo_id"], pos, p.get("photo_url"),
                         p.get("label"), p.get("taken_at"), now, now),
                    )
                    new += 1
            db.execute(
                "UPDATE albums SET last_listing_at=?, last_complete_listing_at="
                "CASE WHEN ? THEN ? ELSE last_complete_listing_at END WHERE album_id=?",
                (now, bool(complete), now, album_id),
            )
            total = db.execute(
                "SELECT COUNT(*) FROM photos WHERE album_id=?", (album_id,)
            ).fetchone()[0]
        return {"new": new, "known": len(photos) - new, "listed": len(photos),
                "total_known": total}

    # -- queries ------------------------------------------------------------

    def photos(self, album_id):
        now = self._clock()
        rows = self._read(
            "SELECT * FROM photos WHERE album_id=? ORDER BY position, rowid", (album_id,)
        )
        return [self._photo(r, now) for r in rows]

    def pending(self, album_id):
        return [p for p in self.photos(album_id) if p["status"] == "pending"]

    def history(self, album_id, photo_id):
        rows = self._read(
            "SELECT decision, observation, source, at FROM history "
            "WHERE album_id=? AND photo_id=? ORDER BY id",
            (album_id, photo_id),
        )
        return [{"decision": r["decision"],
                 "observation": json.loads(r["observation"]) if r["observation"] else None,
                 "source": r["source"], "at": r["at"]} for r in rows]

    def albums(self):
        out = []
        for a in self._read("SELECT * FROM albums ORDER BY first_seen, album_id"):
            counts = {"pending": 0, "processing": 0, "processed": 0, "review": 0}
            for p in self.photos(a["album_id"]):
                counts[p["status"]] += 1
            out.append({
                "album_id": a["album_id"],
                "first_seen": a["first_seen"],
                "last_listing_at": a["last_listing_at"],
                "last_complete_listing_at": a["last_complete_listing_at"],
                "total": sum(counts.values()),
                **counts,
            })
        return out

    # -- claims -------------------------------------------------------------

    def claim(self, album_id, photo_id, owner, lease_seconds=600):
        now = self._clock()
        token = uuid.uuid4().hex
        with self._tx() as db:
            row = self._row(db, album_id, photo_id)
            if row["decision"] is not None or self._live_lease(row, now):
                return None
            db.execute(
                "UPDATE photos SET lease_token=?, lease_owner=?, lease_expires=? "
                "WHERE album_id=? AND photo_id=?",
                (token, str(owner), now + lease_seconds, album_id, photo_id),
            )
        return token

    def claim_next(self, album_id, owner, lease_seconds=600):
        with self._lock:
            for p in self.pending(album_id):
                token = self.claim(album_id, p["photo_id"], owner, lease_seconds)
                if token:
                    return p, token
        return None

    def heartbeat(self, album_id, photo_id, token, lease_seconds=600):
        now = self._clock()
        with self._tx() as db:
            row = self._row(db, album_id, photo_id)
            if row["lease_token"] != token:
                raise LeaseLost("claim on %s was taken over" % photo_id)
            db.execute(
                "UPDATE photos SET lease_expires=? WHERE album_id=? AND photo_id=?",
                (now + lease_seconds, album_id, photo_id),
            )

    def release(self, album_id, photo_id, token):
        """Give a claim back without recording a failure. False if not ours."""
        with self._tx() as db:
            cur = db.execute(
                "UPDATE photos SET lease_token=NULL, lease_owner=NULL, lease_expires=NULL "
                "WHERE album_id=? AND photo_id=? AND lease_token=?",
                (album_id, photo_id, token),
            )
            return cur.rowcount == 1

    # -- cache --------------------------------------------------------------

    def record_cache(self, album_id, photo_id, path, sha256=None):
        with self._tx() as db:
            self._row(db, album_id, photo_id)
            db.execute(
                "UPDATE photos SET cache_path=?, cache_sha256=? "
                "WHERE album_id=? AND photo_id=?",
                (str(path), sha256, album_id, photo_id),
            )

    def cached(self, album_id, photo_id):
        rows = self._read(
            "SELECT cache_path FROM photos WHERE album_id=? AND photo_id=?",
            (album_id, photo_id),
        )
        path = rows[0]["cache_path"] if rows else None
        return path if path and os.path.exists(path) else None

    # -- outcomes -----------------------------------------------------------

    def record_failure(self, album_id, photo_id, error_text, token=None):
        now = self._clock()
        with self._tx() as db:
            row = self._row(db, album_id, photo_id)
            self._check_token(row, token, now)
            db.execute(
                "UPDATE photos SET attempts=attempts+1, last_error=?, lease_token=NULL, "
                "lease_owner=NULL, lease_expires=NULL WHERE album_id=? AND photo_id=?",
                (str(error_text)[:_MAX_ERROR], album_id, photo_id),
            )

    def save_decision(self, album_id, photo_id, decision, observation,
                      token=None, source="agent"):
        if decision not in DECISIONS:
            raise ValueError("decision must be one of %s" % (DECISIONS,))
        if not isinstance(observation, dict):
            raise ValueError("observation must be a dict")
        item_key = observation.get("item_key")
        if item_key is not None and not isinstance(item_key, str):
            raise ValueError("observation item_key must be a string")
        blob = json.dumps(observation, sort_keys=True)
        now = self._clock()
        with self._tx() as db:
            row = self._row(db, album_id, photo_id)
            self._check_token(row, token, now)
            db.execute(
                "UPDATE photos SET decision=?, observation=?, item_key=?, decided_at=?, "
                "lease_token=NULL, lease_owner=NULL, lease_expires=NULL "
                "WHERE album_id=? AND photo_id=?",
                (decision, blob, item_key, now, album_id, photo_id),
            )
            db.execute(
                "INSERT INTO history (album_id, photo_id, decision, observation, source, at) "
                "VALUES (?,?,?,?,?,?)",
                (album_id, photo_id, decision, blob, str(source), now),
            )

    def reopen(self, album_id, photo_id, keep_cache=False):
        now = self._clock()
        with self._tx() as db:
            row = self._row(db, album_id, photo_id)
            self._check_token(row, None, now)
            db.execute(
                "UPDATE photos SET decision=NULL, observation=NULL, item_key=NULL, "
                "decided_at=NULL, lease_token=NULL, lease_owner=NULL, lease_expires=NULL"
                + ("" if keep_cache else ", cache_path=NULL, cache_sha256=NULL")
                + " WHERE album_id=? AND photo_id=?",
                (album_id, photo_id),
            )
            db.execute(
                "INSERT INTO history (album_id, photo_id, decision, observation, source, at) "
                "VALUES (?,?,NULL,NULL,'reopen',?)",
                (album_id, photo_id, now),
            )

    # -- items --------------------------------------------------------------

    def save_item(self, album_id, item_key, fields):
        _check_id("album_id", album_id)
        if not isinstance(item_key, str) or not item_key:
            raise ValueError("item_key must be a non-empty string")
        if not isinstance(fields, dict):
            raise ValueError("fields must be a dict")
        with self._tx() as db:
            db.execute(
                "INSERT INTO items (album_id, item_key, fields, updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(album_id, item_key) DO UPDATE SET fields=excluded.fields, "
                "updated_at=excluded.updated_at",
                (album_id, item_key, json.dumps(fields, sort_keys=True), self._clock()),
            )

    def items(self, album_id):
        saved = {r["item_key"]: json.loads(r["fields"]) for r in self._read(
            "SELECT item_key, fields FROM items WHERE album_id=?", (album_id,))}
        out = {}
        for p in self.photos(album_id):
            key = p["item_key"]
            if key is None:
                continue
            entry = out.setdefault(key, {"item_key": key, "fields": saved.get(key),
                                         "photos": []})
            entry["photos"].append({"photo_id": p["photo_id"],
                                    "role": (p["observation"] or {}).get("role"),
                                    "position": p["position"]})
        for key, fields in saved.items():
            out.setdefault(key, {"item_key": key, "fields": fields, "photos": []})
        return sorted(out.values(), key=lambda i: (
            i["photos"][0]["position"] if i["photos"] else float("inf"), i["item_key"]))

    def close(self):
        with self._lock:
            self._db.close()
