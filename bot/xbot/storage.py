from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Optional, Protocol, Sequence

import requests


class StorageError(RuntimeError):
    pass


class Storage(Protocol):
    def get_state(self, key: str) -> Optional[str]: ...
    def set_state(self, key: str, value: str) -> None: ...
    def existing_post_ids(self, ids: Sequence[str]) -> set[str]: ...
    def insert_posts(self, rows: Sequence[dict]) -> int: ...
    def pending_notifications(self, limit: int) -> list[dict]: ...
    def mark_notified(self, post_id: str) -> None: ...


def make_storage(settings) -> Storage:
    if settings.storage_backend == "supabase":
        return SupabaseStorage(settings.supabase_url, settings.supabase_secret_key)
    return SQLiteStorage(settings.sqlite_path)


_COLUMNS = (
    "post_id", "text", "author_id", "author_username", "author_name",
    "created_at", "lang", "url", "media", "links",
    "mention_id", "tagged_by_id", "tagged_by_username", "tagged_at", "raw",
)
_JSON_COLUMNS = {"media", "links", "raw"}


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteStorage:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._conn = sqlite3.connect(path)
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS posts (
              post_id TEXT PRIMARY KEY,
              text TEXT,
              author_id TEXT,
              author_username TEXT,
              author_name TEXT,
              created_at TEXT,
              lang TEXT,
              url TEXT NOT NULL,
              media TEXT NOT NULL DEFAULT '[]',
              links TEXT NOT NULL DEFAULT '[]',
              mention_id TEXT NOT NULL,
              tagged_by_id TEXT NOT NULL,
              tagged_by_username TEXT,
              tagged_at TEXT NOT NULL,
              saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
              notified_at TEXT,
              raw TEXT
            );
            CREATE TABLE IF NOT EXISTS bot_state (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL,
              updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        # In-place upgrade for DBs created before notified_at existed.
        cols = {
            r[1] for r in self._conn.execute("PRAGMA table_info(posts)")
        }
        if "notified_at" not in cols:
            self._conn.execute(
                "ALTER TABLE posts ADD COLUMN notified_at TEXT"
            )
        self._conn.commit()

    def get_state(self, key: str) -> Optional[str]:
        row = self._conn.execute(
            "SELECT value FROM bot_state WHERE key = ?", (key,)
        ).fetchone()
        return row[0] if row else None

    def set_state(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO bot_state (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at",
            (key, value, _utcnow()),
        )
        self._conn.commit()

    def existing_post_ids(self, ids: Sequence[str]) -> set[str]:
        found: set[str] = set()
        for start in range(0, len(ids), 100):
            chunk = ids[start : start + 100]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._conn.execute(
                f"SELECT post_id FROM posts WHERE post_id IN ({placeholders})",
                tuple(chunk),
            ).fetchall()
            found.update(r[0] for r in rows)
        return found

    def insert_posts(self, rows: Sequence[dict]) -> int:
        before = self._conn.total_changes
        for row in rows:
            values = [
                json.dumps(row[col]) if col in _JSON_COLUMNS else row.get(col)
                for col in _COLUMNS
            ]
            placeholders = ",".join("?" for _ in _COLUMNS)
            self._conn.execute(
                f"INSERT OR IGNORE INTO posts ({','.join(_COLUMNS)}) "
                f"VALUES ({placeholders})",
                values,
            )
        self._conn.commit()
        return self._conn.total_changes - before

    def pending_notifications(self, limit: int) -> list[dict]:
        cur = self._conn.execute(
            "SELECT * FROM posts WHERE notified_at IS NULL "
            "ORDER BY saved_at ASC, post_id ASC LIMIT ?",
            (limit,),
        )
        cols = [d[0] for d in cur.description]
        rows = []
        for r in cur.fetchall():
            d = dict(zip(cols, r))
            for col in _JSON_COLUMNS:
                if d.get(col) is not None:
                    d[col] = json.loads(d[col])
            rows.append(d)
        return rows

    def mark_notified(self, post_id: str) -> None:
        self._conn.execute(
            "UPDATE posts SET notified_at = ? WHERE post_id = ?",
            (_utcnow(), post_id),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


class SupabaseStorage:
    def __init__(self, url: str, key: str, session=None, timeout: int = 30):
        self._base = url.rstrip("/") + "/rest/v1"
        self._session = session or requests.Session()
        self._timeout = timeout
        # New secret keys (sb_secret_*) authenticate via apikey only;
        # legacy JWT keys also need Authorization.
        self._headers = {
            "apikey": key,
            "Content-Type": "application/json",
        }
        if key.startswith("eyJ"):
            self._headers["Authorization"] = f"Bearer {key}"

    def _request(self, method: str, path: str, **kwargs) -> "requests.Response":
        resp = self._session.request(
            method,
            self._base + path,
            headers={**self._headers, **kwargs.pop("headers", {})},
            timeout=self._timeout,
            **kwargs,
        )
        if resp.status_code >= 400:
            raise StorageError(f"Supabase error {resp.status_code}: {resp.text[:500]}")
        return resp

    def get_state(self, key: str) -> Optional[str]:
        resp = self._request(
            "GET", "/bot_state", params={"select": "value", "key": f"eq.{key}"}
        )
        rows = resp.json()
        return rows[0]["value"] if rows else None

    def set_state(self, key: str, value: str) -> None:
        self._request(
            "POST",
            "/bot_state",
            params={"on_conflict": "key"},
            headers={
                "Prefer": "resolution=merge-duplicates,return=minimal"
            },
            json=[{"key": key, "value": value, "updated_at": _utcnow()}],
        )

    def existing_post_ids(self, ids: Sequence[str]) -> set[str]:
        found: set[str] = set()
        for start in range(0, len(ids), 100):
            chunk = ids[start : start + 100]
            resp = self._request(
                "GET",
                "/posts",
                params={
                    "select": "post_id",
                    "post_id": "in.(" + ",".join(chunk) + ")",
                },
            )
            found.update(r["post_id"] for r in resp.json())
        return found

    def insert_posts(self, rows: Sequence[dict]) -> int:
        resp = self._request(
            "POST",
            "/posts",
            params={"on_conflict": "post_id", "select": "post_id"},
            headers={
                "Prefer": "resolution=ignore-duplicates,return=representation"
            },
            json=list(rows),
        )
        return len(resp.json())

    def pending_notifications(self, limit: int) -> list[dict]:
        resp = self._request(
            "GET",
            "/posts",
            params={
                "select": "*",
                "notified_at": "is.null",
                "order": "saved_at.asc,post_id.asc",
                "limit": limit,
            },
        )
        return resp.json()

    def mark_notified(self, post_id: str) -> None:
        self._request(
            "PATCH",
            "/posts",
            params={"post_id": f"eq.{post_id}"},
            headers={"Prefer": "return=minimal"},
            json={"notified_at": _utcnow()},
        )
