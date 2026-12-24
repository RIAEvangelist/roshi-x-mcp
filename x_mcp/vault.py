"""Local SHA-256 SQLite FTS5 Vault for Roshi's X MCP.

Stores accounts, profiles, posts/threads, DM conversations & messages, notifications,
bookmarks/likes, lists, creator analytics snapshots, staged drafts, watch rules,
scheduled posts, recurring content cadence series/slots, and an immutable audit log.

Non-destructive chain-of-custody:
  - Updates preserve `original_text` and append changes to `edit_history`.
  - Respects `XPolicy` ignore lists and redaction rules on every read/search/export.
  - Exports SHA-256 verified bundles (`SUMMARY.md`, `vault.json`, `posts.csv`, `MANIFEST_SHA256.json`).
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from .config import ensure_private_dir, get_default_config_dir, get_default_exports_dir, get_default_vault_dir
from .watch_delta import (
    compute_item_signature,
    compute_surface_signature,
    default_delta_snapshot_path,
    default_rule_meta_path,
    diff_delta_snapshots,
    load_delta_snapshots,
    load_rule_meta,
    make_auto_star_meta,
    maybe_register_emissary_cadence,
    maybe_star_conversation,
    save_delta_snapshots,
    save_rule_meta,
    should_unstar_for_rule,
)
from .policy import load_policy


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class XVault:
    """Thread-safe SQLite FTS5 vault for X data, scheduling, and content cadences."""

    def __init__(self, vault_dir: Path | None = None, *, config_dir: Path | None = None) -> None:
        self.vault_dir = ensure_private_dir(Path(vault_dir or get_default_vault_dir()))
        self.config_dir = Path(config_dir) if config_dir else get_default_config_dir()
        self.db_path = self.vault_dir / "x_vault.db"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=20.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    account_id TEXT PRIMARY KEY,
                    auth_mode TEXT NOT NULL,
                    display_name TEXT DEFAULT '',
                    handle TEXT DEFAULT '',
                    user_id TEXT DEFAULT '',
                    profile_directory TEXT DEFAULT '',
                    browser TEXT DEFAULT '',
                    status TEXT DEFAULT 'connected',
                    meta_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS profiles (
                    handle TEXT PRIMARY KEY,
                    display_name TEXT DEFAULT '',
                    user_id TEXT DEFAULT '',
                    bio TEXT DEFAULT '',
                    location TEXT DEFAULT '',
                    website TEXT DEFAULT '',
                    followers_count INTEGER DEFAULT 0,
                    following_count INTEGER DEFAULT 0,
                    posts_count INTEGER DEFAULT 0,
                    meta_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS posts (
                    post_id TEXT PRIMARY KEY,
                    account_id TEXT DEFAULT '',
                    surface TEXT DEFAULT 'posts',
                    author_handle TEXT DEFAULT '',
                    author_name TEXT DEFAULT '',
                    body TEXT NOT NULL,
                    original_text TEXT NOT NULL,
                    edit_history_json TEXT DEFAULT '[]',
                    post_url TEXT DEFAULT '',
                    posted_at TEXT DEFAULT '',
                    reply_to_id TEXT DEFAULT '',
                    thread_id TEXT DEFAULT '',
                    like_count INTEGER DEFAULT 0,
                    repost_count INTEGER DEFAULT 0,
                    reply_count INTEGER DEFAULT 0,
                    bookmark_count INTEGER DEFAULT 0,
                    view_count INTEGER DEFAULT 0,
                    media_json TEXT DEFAULT '[]',
                    sha256 TEXT NOT NULL,
                    meta_json TEXT DEFAULT '{}',
                    deleted_remotely_at TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    conversation_id TEXT PRIMARY KEY,
                    account_id TEXT DEFAULT '',
                    title TEXT DEFAULT '',
                    participants_json TEXT DEFAULT '[]',
                    last_message_at TEXT DEFAULT '',
                    snippet TEXT DEFAULT '',
                    meta_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    account_id TEXT DEFAULT '',
                    sender_id TEXT DEFAULT '',
                    sender_handle TEXT DEFAULT '',
                    body TEXT NOT NULL,
                    original_text TEXT NOT NULL,
                    edit_history_json TEXT DEFAULT '[]',
                    sent_at TEXT DEFAULT '',
                    sha256 TEXT NOT NULL,
                    meta_json TEXT DEFAULT '{}',
                    deleted_remotely_at TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS notifications (
                    notification_id TEXT PRIMARY KEY,
                    account_id TEXT DEFAULT '',
                    kind TEXT DEFAULT 'mention',
                    actor_handle TEXT DEFAULT '',
                    body TEXT NOT NULL,
                    target_url TEXT DEFAULT '',
                    unread INTEGER DEFAULT 1,
                    created_at TEXT DEFAULT '',
                    meta_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS bookmarks (
                    bookmark_id TEXT PRIMARY KEY,
                    account_id TEXT DEFAULT '',
                    post_id TEXT DEFAULT '',
                    author_handle TEXT DEFAULT '',
                    body TEXT NOT NULL,
                    post_url TEXT DEFAULT '',
                    kind TEXT DEFAULT 'bookmark',
                    meta_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS lists (
                    list_id TEXT PRIMARY KEY,
                    account_id TEXT DEFAULT '',
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    member_count INTEGER DEFAULT 0,
                    list_url TEXT DEFAULT '',
                    meta_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS insights (
                    insight_id TEXT PRIMARY KEY,
                    account_id TEXT DEFAULT '',
                    period TEXT DEFAULT '',
                    impressions INTEGER DEFAULT 0,
                    engagements INTEGER DEFAULT 0,
                    followers INTEGER DEFAULT 0,
                    profile_visits INTEGER DEFAULT 0,
                    metrics_json TEXT DEFAULT '{}',
                    captured_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS drafts (
                    draft_id TEXT PRIMARY KEY,
                    surface TEXT DEFAULT 'posts',
                    kind TEXT DEFAULT 'post',
                    body TEXT NOT NULL,
                    target_label TEXT DEFAULT '',
                    scheduled_for TEXT DEFAULT '',
                    meta_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scheduled_posts (
                    schedule_id TEXT PRIMARY KEY,
                    account_id TEXT DEFAULT '',
                    kind TEXT DEFAULT 'post',
                    body TEXT NOT NULL,
                    thread_items_json TEXT DEFAULT '[]',
                    media_paths_json TEXT DEFAULT '[]',
                    alt_texts_json TEXT DEFAULT '[]',
                    reply_to_url TEXT DEFAULT '',
                    quote_url TEXT DEFAULT '',
                    schedule_at TEXT NOT NULL,
                    schedule_mode TEXT DEFAULT 'local_queue',
                    cadence_id TEXT DEFAULT '',
                    episode_key TEXT DEFAULT '',
                    status TEXT DEFAULT 'scheduled',
                    result_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cadence_series (
                    cadence_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    slug TEXT UNIQUE NOT NULL,
                    description TEXT DEFAULT '',
                    account_id TEXT DEFAULT '',
                    timezone TEXT DEFAULT 'America/Chicago',
                    weekdays_json TEXT DEFAULT '["tue","thu"]',
                    post_time_local TEXT DEFAULT '09:30',
                    schedule_mode TEXT DEFAULT 'local_queue',
                    enabled INTEGER DEFAULT 1,
                    meta_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cadence_items (
                    item_id TEXT PRIMARY KEY,
                    cadence_id TEXT NOT NULL,
                    episode_index INTEGER NOT NULL,
                    episode_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    thread_items_json TEXT DEFAULT '[]',
                    media_paths_json TEXT DEFAULT '[]',
                    youtube_url TEXT DEFAULT '',
                    reference_url TEXT DEFAULT '',
                    scheduled_for TEXT DEFAULT '',
                    schedule_id TEXT DEFAULT '',
                    status TEXT DEFAULT 'staged',
                    published_url TEXT DEFAULT '',
                    meta_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS watch_rules (
                    rule_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    surface TEXT DEFAULT 'all',
                    keyword TEXT DEFAULT '',
                    handle_filter TEXT DEFAULT '',
                    enabled INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    audit_id TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    details_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS x_fts USING fts5(
                    item_id UNINDEXED,
                    item_type UNINDEXED,
                    surface UNINDEXED,
                    author,
                    body,
                    url UNINDEXED
                );
                """
            )

    def _index_fts(self, conn: sqlite3.Connection, item_id: str, item_type: str, surface: str, author: str, body: str, url: str = "") -> None:
        conn.execute("DELETE FROM x_fts WHERE item_id = ? AND item_type = ?", (item_id, item_type))
        conn.execute(
            "INSERT INTO x_fts (item_id, item_type, surface, author, body, url) VALUES (?, ?, ?, ?, ?, ?)",
            (item_id, item_type, surface, author, body, url),
        )

    def log_audit(self, action: str, details: dict[str, Any] | None = None) -> str:
        aid = f"aud-{uuid.uuid4().hex[:12]}"
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO audit_log (audit_id, action, details_json, created_at) VALUES (?, ?, ?, ?)",
                (aid, action, json.dumps(details or {}, default=str), _utc_now()),
            )
        return aid

    # ---- Accounts & Profiles ----
    def upsert_account(
        self,
        *,
        account_id: str,
        auth_mode: str,
        display_name: str = "",
        handle: str = "",
        user_id: str = "",
        profile_directory: str = "",
        browser: str = "",
        status: str = "connected",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO accounts (account_id, auth_mode, display_name, handle, user_id, profile_directory, browser, status, meta_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id) DO UPDATE SET
                    auth_mode=excluded.auth_mode,
                    display_name=CASE WHEN excluded.display_name != '' THEN excluded.display_name ELSE accounts.display_name END,
                    handle=CASE WHEN excluded.handle != '' THEN excluded.handle ELSE accounts.handle END,
                    user_id=CASE WHEN excluded.user_id != '' THEN excluded.user_id ELSE accounts.user_id END,
                    profile_directory=CASE WHEN excluded.profile_directory != '' THEN excluded.profile_directory ELSE accounts.profile_directory END,
                    browser=CASE WHEN excluded.browser != '' THEN excluded.browser ELSE accounts.browser END,
                    status=excluded.status,
                    meta_json=excluded.meta_json,
                    updated_at=excluded.updated_at
                """,
                (
                    account_id,
                    auth_mode,
                    display_name,
                    handle.lstrip("@"),
                    user_id,
                    profile_directory,
                    browser,
                    status,
                    json.dumps(meta or {}, default=str),
                    now,
                ),
            )
        return {"account_id": account_id, "auth_mode": auth_mode, "handle": handle.lstrip("@"), "display_name": display_name, "status": status}

    def list_accounts(self) -> list[dict[str, Any]]:
        pol = load_policy(self.config_dir)
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM accounts ORDER BY updated_at DESC").fetchall()
        out = []
        for r in rows:
            if pol.is_ignored(account_id=r["account_id"], handle=r["handle"]):
                continue
            item = dict(r)
            item["meta"] = json.loads(item.pop("meta_json") or "{}")
            out.append(item)
        return out

    def upsert_profile(
        self,
        *,
        handle: str,
        display_name: str = "",
        user_id: str = "",
        bio: str = "",
        location: str = "",
        website: str = "",
        followers_count: int = 0,
        following_count: int = 0,
        posts_count: int = 0,
        meta: dict[str, Any] | None = None,
    ) -> bool:
        pol = load_policy(self.config_dir)
        clean_h = handle.strip().lstrip("@")
        if not clean_h or pol.is_ignored(handle=clean_h, text=bio):
            return False
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO profiles (handle, display_name, user_id, bio, location, website, followers_count, following_count, posts_count, meta_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(handle) DO UPDATE SET
                    display_name=CASE WHEN excluded.display_name != '' THEN excluded.display_name ELSE profiles.display_name END,
                    user_id=CASE WHEN excluded.user_id != '' THEN excluded.user_id ELSE profiles.user_id END,
                    bio=excluded.bio,
                    location=excluded.location,
                    website=excluded.website,
                    followers_count=excluded.followers_count,
                    following_count=excluded.following_count,
                    posts_count=excluded.posts_count,
                    meta_json=excluded.meta_json,
                    updated_at=excluded.updated_at
                """,
                (
                    clean_h,
                    display_name,
                    user_id,
                    bio,
                    location,
                    website,
                    int(followers_count or 0),
                    int(following_count or 0),
                    int(posts_count or 0),
                    json.dumps(meta or {}, default=str),
                    now,
                ),
            )
            self._index_fts(conn, clean_h, "profile", "profile", f"@{clean_h} {display_name}", f"{bio} {location} {website}", f"https://x.com/{clean_h}")
        return True

    # ---- Posts & Threads ----
    def upsert_post(
        self,
        *,
        post_id: str,
        account_id: str = "",
        surface: str = "posts",
        author_handle: str = "",
        author_name: str = "",
        body: str = "",
        post_url: str = "",
        posted_at: str = "",
        reply_to_id: str = "",
        thread_id: str = "",
        like_count: int = 0,
        repost_count: int = 0,
        reply_count: int = 0,
        bookmark_count: int = 0,
        view_count: int = 0,
        media: list[Any] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> bool:
        pol = load_policy(self.config_dir)
        if pol.is_ignored(account_id=account_id, handle=author_handle, text=body):
            return False
        now = _utc_now()
        clean_body = str(body or "")
        digest = _sha256_text(f"{post_id}|{author_handle}|{clean_body}")
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT body, original_text, edit_history_json FROM posts WHERE post_id = ?", (post_id,)).fetchone()
            if existing:
                orig = existing["original_text"]
                hist = json.loads(existing["edit_history_json"] or "[]")
                if existing["body"] != clean_body:
                    hist.append({"at": now, "previous_body": existing["body"]})
                conn.execute(
                    """
                    UPDATE posts SET
                        body=?, edit_history_json=?, like_count=?, repost_count=?, reply_count=?,
                        bookmark_count=?, view_count=?, media_json=?, sha256=?, meta_json=?, updated_at=?
                    WHERE post_id=?
                    """,
                    (
                        clean_body,
                        json.dumps(hist),
                        int(like_count or 0),
                        int(repost_count or 0),
                        int(reply_count or 0),
                        int(bookmark_count or 0),
                        int(view_count or 0),
                        json.dumps(media or []),
                        digest,
                        json.dumps(meta or {}, default=str),
                        now,
                        post_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO posts (
                        post_id, account_id, surface, author_handle, author_name, body, original_text,
                        edit_history_json, post_url, posted_at, reply_to_id, thread_id,
                        like_count, repost_count, reply_count, bookmark_count, view_count,
                        media_json, sha256, meta_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        post_id,
                        account_id,
                        surface,
                        author_handle.lstrip("@"),
                        author_name,
                        clean_body,
                        clean_body,
                        post_url,
                        posted_at,
                        reply_to_id,
                        thread_id,
                        int(like_count or 0),
                        int(repost_count or 0),
                        int(reply_count or 0),
                        int(bookmark_count or 0),
                        int(view_count or 0),
                        json.dumps(media or []),
                        digest,
                        json.dumps(meta or {}, default=str),
                        now,
                    ),
                )
            self._index_fts(conn, post_id, "post", surface, f"@{author_handle.lstrip('@')} {author_name}", clean_body, post_url)
        return True

    def list_posts(self, *, surface: str | None = None, account_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        pol = load_policy(self.config_dir)
        clauses: list[str] = []
        params: list[Any] = []
        if surface:
            clauses.append("surface = ?")
            params.append(surface)
        if account_id:
            clauses.append("account_id = ?")
            params.append(account_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM posts {where} ORDER BY posted_at DESC, updated_at DESC LIMIT ?", params).fetchall()
        out = []
        for r in rows:
            if pol.is_ignored(account_id=r["account_id"], handle=r["author_handle"], text=r["body"]):
                continue
            item = dict(r)
            item["body"] = pol.redact_text(item["body"])
            item["original_text"] = pol.redact_text(item["original_text"])
            item["media"] = json.loads(item.pop("media_json") or "[]")
            item["edit_history"] = json.loads(item.pop("edit_history_json") or "[]")
            item["meta"] = json.loads(item.pop("meta_json") or "{}")
            out.append(item)
        return out

    # ---- Direct Messages ----
    def upsert_conversation(
        self,
        *,
        conversation_id: str,
        account_id: str = "",
        title: str = "",
        participants: list[str] | None = None,
        last_message_at: str = "",
        snippet: str = "",
        meta: dict[str, Any] | None = None,
    ) -> bool:
        pol = load_policy(self.config_dir)
        if pol.is_ignored(account_id=account_id, thread_id=conversation_id, text=f"{title} {snippet}"):
            return False
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations (conversation_id, account_id, title, participants_json, last_message_at, snippet, meta_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(conversation_id) DO UPDATE SET
                    title=CASE WHEN excluded.title != '' THEN excluded.title ELSE conversations.title END,
                    participants_json=excluded.participants_json,
                    last_message_at=CASE WHEN excluded.last_message_at != '' THEN excluded.last_message_at ELSE conversations.last_message_at END,
                    snippet=CASE WHEN excluded.snippet != '' THEN excluded.snippet ELSE conversations.snippet END,
                    meta_json=excluded.meta_json,
                    updated_at=excluded.updated_at
                """,
                (
                    conversation_id,
                    account_id,
                    title,
                    json.dumps(participants or []),
                    last_message_at,
                    snippet,
                    json.dumps(meta or {}, default=str),
                    now,
                ),
            )
        return True

    def upsert_message(
        self,
        *,
        message_id: str,
        conversation_id: str,
        account_id: str = "",
        sender_id: str = "",
        sender_handle: str = "",
        body: str = "",
        sent_at: str = "",
        meta: dict[str, Any] | None = None,
    ) -> bool:
        pol = load_policy(self.config_dir)
        if pol.is_ignored(account_id=account_id, handle=sender_handle, thread_id=conversation_id, text=body):
            return False
        now = _utc_now()
        digest = _sha256_text(f"{message_id}|{conversation_id}|{sender_handle}|{body}")
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT body, edit_history_json FROM messages WHERE message_id = ?", (message_id,)).fetchone()
            if existing:
                hist = json.loads(existing["edit_history_json"] or "[]")
                if existing["body"] != body:
                    hist.append({"at": now, "previous_body": existing["body"]})
                conn.execute(
                    "UPDATE messages SET body=?, edit_history_json=?, sha256=?, meta_json=?, updated_at=? WHERE message_id=?",
                    (body, json.dumps(hist), digest, json.dumps(meta or {}, default=str), now, message_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO messages (
                        message_id, conversation_id, account_id, sender_id, sender_handle,
                        body, original_text, edit_history_json, sent_at, sha256, meta_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?)
                    """,
                    (
                        message_id,
                        conversation_id,
                        account_id,
                        sender_id,
                        sender_handle.lstrip("@"),
                        body,
                        body,
                        sent_at,
                        digest,
                        json.dumps(meta or {}, default=str),
                        now,
                    ),
                )
            self._index_fts(conn, message_id, "message", "messages", sender_handle, body, f"https://x.com/messages/{conversation_id}")
        return True

    def list_conversations(self, *, account_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        pol = load_policy(self.config_dir)
        sql = "SELECT * FROM conversations"
        params: list[Any] = []
        if account_id:
            sql += " WHERE account_id = ?"
            params.append(account_id)
        sql += " ORDER BY last_message_at DESC, updated_at DESC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            if pol.is_ignored(account_id=r["account_id"], thread_id=r["conversation_id"], text=r["snippet"]):
                continue
            item = dict(r)
            item["snippet"] = pol.redact_text(item["snippet"])
            item["participants"] = json.loads(item.pop("participants_json") or "[]")
            item["meta"] = json.loads(item.pop("meta_json") or "{}")
            out.append(item)
        return out

    def get_messages(self, conversation_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        pol = load_policy(self.config_dir)
        pol.assert_allowed(surface="messages", thread_id=conversation_id)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY sent_at ASC, updated_at ASC LIMIT ?",
                (conversation_id, max(1, min(500, int(limit)))),
            ).fetchall()
        out = []
        for r in rows:
            if pol.is_ignored(account_id=r["account_id"], handle=r["sender_handle"], thread_id=conversation_id, text=r["body"]):
                continue
            item = dict(r)
            item["body"] = pol.redact_text(item["body"])
            item["original_text"] = pol.redact_text(item["original_text"])
            item["edit_history"] = json.loads(item.pop("edit_history_json") or "[]")
            item["meta"] = json.loads(item.pop("meta_json") or "{}")
            out.append(item)
        return out

    # ---- Notifications, Bookmarks, Lists, Insights ----
    def upsert_notification(
        self,
        *,
        notification_id: str,
        account_id: str = "",
        kind: str = "mention",
        actor_handle: str = "",
        body: str = "",
        target_url: str = "",
        unread: bool = True,
        created_at: str = "",
        meta: dict[str, Any] | None = None,
    ) -> bool:
        pol = load_policy(self.config_dir)
        if pol.is_ignored(account_id=account_id, handle=actor_handle, text=body):
            return False
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notifications (notification_id, account_id, kind, actor_handle, body, target_url, unread, created_at, meta_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(notification_id) DO UPDATE SET
                    body=excluded.body, unread=excluded.unread, target_url=excluded.target_url, updated_at=excluded.updated_at
                """,
                (notification_id, account_id, kind, actor_handle.lstrip("@"), body, target_url, 1 if unread else 0, created_at or now, json.dumps(meta or {}, default=str), now),
            )
            self._index_fts(conn, notification_id, "notification", "notifications", actor_handle, body, target_url)
        return True

    def list_notifications(self, *, unread_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        pol = load_policy(self.config_dir)
        sql = "SELECT * FROM notifications" + (" WHERE unread = 1" if unread_only else "") + " ORDER BY created_at DESC LIMIT ?"
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, (max(1, min(500, int(limit))),)).fetchall()
        out = []
        for r in rows:
            if pol.is_ignored(account_id=r["account_id"], handle=r["actor_handle"], text=r["body"]):
                continue
            item = dict(r)
            item["body"] = pol.redact_text(item["body"])
            item["unread"] = bool(item["unread"])
            item["meta"] = json.loads(item.pop("meta_json") or "{}")
            out.append(item)
        return out

    def upsert_bookmark(
        self,
        *,
        bookmark_id: str,
        account_id: str = "",
        post_id: str = "",
        author_handle: str = "",
        body: str = "",
        post_url: str = "",
        kind: str = "bookmark",
        meta: dict[str, Any] | None = None,
    ) -> bool:
        pol = load_policy(self.config_dir)
        if pol.is_ignored(account_id=account_id, handle=author_handle, text=body):
            return False
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bookmarks (bookmark_id, account_id, post_id, author_handle, body, post_url, kind, meta_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(bookmark_id) DO UPDATE SET body=excluded.body, post_url=excluded.post_url, updated_at=excluded.updated_at
                """,
                (bookmark_id, account_id, post_id, author_handle.lstrip("@"), body, post_url, kind, json.dumps(meta or {}, default=str), now),
            )
            self._index_fts(conn, bookmark_id, "bookmark", "bookmarks", author_handle, body, post_url)
        return True

    def list_bookmarks(self, *, kind: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        pol = load_policy(self.config_dir)
        sql = "SELECT * FROM bookmarks"
        params: list[Any] = []
        if kind:
            sql += " WHERE kind = ?"
            params.append(kind)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            if pol.is_ignored(account_id=r["account_id"], handle=r["author_handle"], text=r["body"]):
                continue
            item = dict(r)
            item["body"] = pol.redact_text(item["body"])
            item["meta"] = json.loads(item.pop("meta_json") or "{}")
            out.append(item)
        return out

    def upsert_list(
        self,
        *,
        list_id: str,
        account_id: str = "",
        name: str = "",
        description: str = "",
        member_count: int = 0,
        list_url: str = "",
        meta: dict[str, Any] | None = None,
    ) -> bool:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO lists (list_id, account_id, name, description, member_count, list_url, meta_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(list_id) DO UPDATE SET name=excluded.name, description=excluded.description, member_count=excluded.member_count, updated_at=excluded.updated_at
                """,
                (list_id, account_id, name, description, int(member_count or 0), list_url, json.dumps(meta or {}, default=str), now),
            )
            self._index_fts(conn, list_id, "list", "lists", name, description, list_url)
        return True

    def list_x_lists(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM lists ORDER BY updated_at DESC LIMIT ?", (max(1, min(200, int(limit))),)).fetchall()
        return [{**dict(r), "meta": json.loads(r["meta_json"] or "{}")} for r in rows]

    def record_insight(
        self,
        *,
        account_id: str = "",
        period: str = "snapshot",
        impressions: int = 0,
        engagements: int = 0,
        followers: int = 0,
        profile_visits: int = 0,
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        iid = f"ins-{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO insights (insight_id, account_id, period, impressions, engagements, followers, profile_visits, metrics_json, captured_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (iid, account_id, period, int(impressions or 0), int(engagements or 0), int(followers or 0), int(profile_visits or 0), json.dumps(metrics or {}, default=str), now),
            )
        return {"insight_id": iid, "captured_at": now, "impressions": impressions, "engagements": engagements, "followers": followers}

    def list_insights(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM insights ORDER BY captured_at DESC LIMIT ?", (max(1, min(200, int(limit))),)).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["metrics"] = json.loads(item.pop("metrics_json") or "{}")
            out.append(item)
        return out

    # ---- Drafts ----
    def save_draft(
        self,
        *,
        surface: str = "posts",
        kind: str = "post",
        body: str = "",
        target_label: str = "",
        scheduled_for: str = "",
        draft_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        did = draft_id or f"drf-{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO drafts (draft_id, surface, kind, body, target_label, scheduled_for, meta_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(draft_id) DO UPDATE SET
                    surface=excluded.surface, kind=excluded.kind, body=excluded.body,
                    target_label=excluded.target_label, scheduled_for=excluded.scheduled_for,
                    meta_json=excluded.meta_json, updated_at=excluded.updated_at
                """,
                (did, surface, kind, body, target_label, scheduled_for, json.dumps(meta or {}, default=str), now),
            )
        return {"draft_id": did, "surface": surface, "kind": kind, "body": body, "target_label": target_label, "scheduled_for": scheduled_for, "updated_at": now}

    def list_drafts(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM drafts ORDER BY updated_at DESC LIMIT ?", (max(1, min(500, int(limit))),)).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["meta"] = json.loads(item.pop("meta_json") or "{}")
            out.append(item)
        return out

    def delete_draft(self, draft_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM drafts WHERE draft_id = ?", (draft_id,))
            return cur.rowcount > 0

    # ---- Scheduled Posts ----
    def save_scheduled_post(
        self,
        *,
        body: str,
        schedule_at: str,
        schedule_mode: str = "local_queue",
        kind: str = "post",
        account_id: str = "",
        thread_items: list[str] | None = None,
        media_paths: list[str] | None = None,
        alt_texts: list[str] | None = None,
        reply_to_url: str = "",
        quote_url: str = "",
        cadence_id: str = "",
        episode_key: str = "",
        status: str = "scheduled",
        result: dict[str, Any] | None = None,
        schedule_id: str | None = None,
    ) -> dict[str, Any]:
        sid = schedule_id or f"sch-{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scheduled_posts (
                    schedule_id, account_id, kind, body, thread_items_json, media_paths_json, alt_texts_json,
                    reply_to_url, quote_url, schedule_at, schedule_mode, cadence_id, episode_key, status, result_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(schedule_id) DO UPDATE SET
                    body=excluded.body, thread_items_json=excluded.thread_items_json, media_paths_json=excluded.media_paths_json,
                    schedule_at=excluded.schedule_at, schedule_mode=excluded.schedule_mode, status=excluded.status,
                    result_json=excluded.result_json, updated_at=excluded.updated_at
                """,
                (
                    sid,
                    account_id,
                    kind,
                    body,
                    json.dumps(thread_items or []),
                    json.dumps(media_paths or []),
                    json.dumps(alt_texts or []),
                    reply_to_url,
                    quote_url,
                    schedule_at,
                    schedule_mode,
                    cadence_id,
                    episode_key,
                    status,
                    json.dumps(result or {}, default=str),
                    now,
                    now,
                ),
            )
        return {
            "schedule_id": sid,
            "kind": kind,
            "schedule_at": schedule_at,
            "schedule_mode": schedule_mode,
            "cadence_id": cadence_id,
            "episode_key": episode_key,
            "status": status,
        }

    def list_scheduled_posts(
        self,
        *,
        status: str | None = None,
        schedule_mode: str | None = None,
        cadence_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if schedule_mode:
            clauses.append("schedule_mode = ?")
            params.append(schedule_mode)
        if cadence_id:
            clauses.append("cadence_id = ?")
            params.append(cadence_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM scheduled_posts {where} ORDER BY schedule_at ASC LIMIT ?", params).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["thread_items"] = json.loads(item.pop("thread_items_json") or "[]")
            item["media_paths"] = json.loads(item.pop("media_paths_json") or "[]")
            item["alt_texts"] = json.loads(item.pop("alt_texts_json") or "[]")
            item["result"] = json.loads(item.pop("result_json") or "{}")
            out.append(item)
        return out

    def update_scheduled_post_status(self, schedule_id: str, status: str, result: dict[str, Any] | None = None) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE scheduled_posts SET status=?, result_json=?, updated_at=? WHERE schedule_id=?",
                (status, json.dumps(result or {}, default=str), _utc_now(), schedule_id),
            )
            return cur.rowcount > 0

    def cancel_scheduled_post(self, schedule_id: str) -> bool:
        return self.update_scheduled_post_status(schedule_id, "cancelled", {"cancelled_at": _utc_now()})

    # ---- Content Cadence Series & Items ----
    def upsert_cadence_series(
        self,
        *,
        slug: str,
        name: str,
        description: str = "",
        account_id: str = "",
        timezone: str = "America/Chicago",
        weekdays: list[str] | None = None,
        post_time_local: str = "09:30",
        schedule_mode: str = "local_queue",
        enabled: bool = True,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_slug = slug.strip().lower()
        now = _utc_now()
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT cadence_id FROM cadence_series WHERE slug = ?", (clean_slug,)).fetchone()
            cid = existing["cadence_id"] if existing else f"cad-{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO cadence_series (
                    cadence_id, name, slug, description, account_id, timezone,
                    weekdays_json, post_time_local, schedule_mode, enabled, meta_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    name=excluded.name, description=excluded.description, account_id=excluded.account_id,
                    timezone=excluded.timezone, weekdays_json=excluded.weekdays_json,
                    post_time_local=excluded.post_time_local, schedule_mode=excluded.schedule_mode,
                    enabled=excluded.enabled, meta_json=excluded.meta_json, updated_at=excluded.updated_at
                """,
                (
                    cid,
                    name,
                    clean_slug,
                    description,
                    account_id,
                    timezone,
                    json.dumps(weekdays or ["tue", "thu"]),
                    post_time_local,
                    schedule_mode,
                    1 if enabled else 0,
                    json.dumps(meta or {}, default=str),
                    now,
                    now,
                ),
            )
        return self.get_cadence_series(clean_slug) or {"cadence_id": cid, "slug": clean_slug, "name": name}

    def get_cadence_series(self, slug_or_id: str) -> dict[str, Any] | None:
        key = slug_or_id.strip()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM cadence_series WHERE slug = ? OR cadence_id = ?",
                (key.lower(), key),
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["weekdays"] = json.loads(item.pop("weekdays_json") or "[]")
        item["enabled"] = bool(item["enabled"])
        item["meta"] = json.loads(item.pop("meta_json") or "{}")
        return item

    def list_cadence_series(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM cadence_series ORDER BY created_at ASC").fetchall()
            out = []
            for r in rows:
                item = dict(r)
                item["weekdays"] = json.loads(item.pop("weekdays_json") or "[]")
                item["enabled"] = bool(item["enabled"])
                item["meta"] = json.loads(item.pop("meta_json") or "{}")
                counts = conn.execute(
                    "SELECT status, COUNT(*) AS cnt FROM cadence_items WHERE cadence_id = ? GROUP BY status",
                    (item["cadence_id"],),
                ).fetchall()
                item["item_counts"] = {c["status"]: c["cnt"] for c in counts}
                item["total_items"] = sum(item["item_counts"].values())
                out.append(item)
        return out

    def upsert_cadence_item(
        self,
        *,
        cadence_id: str,
        episode_index: int,
        episode_key: str,
        title: str,
        body: str,
        thread_items: list[str] | None = None,
        media_paths: list[str] | None = None,
        youtube_url: str = "",
        reference_url: str = "",
        scheduled_for: str = "",
        schedule_id: str = "",
        status: str = "staged",
        published_url: str = "",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT item_id FROM cadence_items WHERE cadence_id = ? AND episode_key = ?",
                (cadence_id, episode_key),
            ).fetchone()
            iid = existing["item_id"] if existing else f"cit-{uuid.uuid4().hex[:10]}"
            if existing:
                conn.execute(
                    """
                    UPDATE cadence_items SET
                        episode_index=?, title=?, body=?, thread_items_json=?, media_paths_json=?,
                        youtube_url=?, reference_url=?, scheduled_for=?, schedule_id=?, status=?,
                        published_url=?, meta_json=?, updated_at=?
                    WHERE item_id=?
                    """,
                    (
                        int(episode_index),
                        title,
                        body,
                        json.dumps(thread_items or []),
                        json.dumps(media_paths or []),
                        youtube_url,
                        reference_url,
                        scheduled_for,
                        schedule_id,
                        status,
                        published_url,
                        json.dumps(meta or {}, default=str),
                        now,
                        iid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO cadence_items (
                        item_id, cadence_id, episode_index, episode_key, title, body,
                        thread_items_json, media_paths_json, youtube_url, reference_url,
                        scheduled_for, schedule_id, status, published_url, meta_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        iid,
                        cadence_id,
                        int(episode_index),
                        episode_key,
                        title,
                        body,
                        json.dumps(thread_items or []),
                        json.dumps(media_paths or []),
                        youtube_url,
                        reference_url,
                        scheduled_for,
                        schedule_id,
                        status,
                        published_url,
                        json.dumps(meta or {}, default=str),
                        now,
                    ),
                )
        return {"item_id": iid, "cadence_id": cadence_id, "episode_key": episode_key, "title": title, "scheduled_for": scheduled_for, "status": status}

    def list_cadence_items(self, cadence_id: str, *, status: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM cadence_items WHERE cadence_id = ?"
        params: list[Any] = [cadence_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY episode_index ASC"
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["thread_items"] = json.loads(item.pop("thread_items_json") or "[]")
            item["media_paths"] = json.loads(item.pop("media_paths_json") or "[]")
            item["meta"] = json.loads(item.pop("meta_json") or "{}")
            out.append(item)
        return out

    # ---- Watch Rules ----
    def _rule_meta_path(self) -> Path:
        return default_rule_meta_path(self.config_dir)

    def add_watch_rule(
        self,
        *,
        name: str,
        surface: str = "all",
        keyword: str = "",
        handle_filter: str = "",
        account_id: str = "",
        cadence: bool | dict[str, Any] = False,
        auto_star: bool = False,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        rid = f"wr-{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        surf = surface.strip().lower() or "all"
        h_clean = handle_filter.lstrip("@")
        cadence_reg = maybe_register_emissary_cadence(
            cadence,
            channel="x",
            label="X",
            account=account_id or None,
            target=surf,
            target_flag="--surface",
            rule_name=name,
        )
        star_meta = make_auto_star_meta(conversation_id) if auto_star else None
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO watch_rules (rule_id, name, surface, keyword, handle_filter, enabled, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (rid, name, surf, keyword, h_clean, now),
            )
        extra_meta: dict[str, Any] = {}
        if cadence:
            extra_meta["cadence"] = cadence_reg
        if star_meta is not None:
            extra_meta["autoStar"] = star_meta
        if extra_meta:
            mpath = self._rule_meta_path()
            meta_map = load_rule_meta(mpath)
            meta_map[rid] = extra_meta
            save_rule_meta(mpath, meta_map)
        out: dict[str, Any] = {
            "rule_id": rid,
            "name": name,
            "surface": surf,
            "keyword": keyword,
            "handle_filter": h_clean,
            "enabled": True,
        }
        out.update(extra_meta)
        return out

    def list_watch_rules(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM watch_rules ORDER BY created_at DESC").fetchall()
        meta_map = load_rule_meta(self._rule_meta_path())
        out: list[dict[str, Any]] = []
        for r in rows:
            item = {**dict(r), "enabled": bool(r["enabled"])}
            rm = meta_map.get(r["rule_id"])
            if rm:
                if "cadence" in rm:
                    item["cadence"] = rm["cadence"]
                if "autoStar" in rm:
                    item["autoStar"] = rm["autoStar"]
            out.append(item)
        return out

    def toggle_watch_rule(self, rule_id: str, enabled: bool) -> bool:
        rules_before = self.list_watch_rules()
        target = next((r for r in rules_before if r["rule_id"] == rule_id), None)
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE watch_rules SET enabled = ? WHERE rule_id = ?", (1 if enabled else 0, rule_id))
            updated = cur.rowcount > 0
        if not updated or target is None:
            return updated
        mpath = self._rule_meta_path()
        meta_map = load_rule_meta(mpath)
        rm = dict(meta_map.get(rule_id) or {})
        ameta = dict(rm.get("autoStar") or {}) if isinstance(rm.get("autoStar"), dict) else {}
        if not enabled:
            unstar_cid = should_unstar_for_rule(rules_before, {**target, "enabled": False})
            if unstar_cid:
                maybe_star_conversation(unstar_cid, starred=False)
                ameta["status"] = "unstarred"
                ameta["autoStarred"] = False
                rm["autoStar"] = ameta
                meta_map[rule_id] = rm
                save_rule_meta(mpath, meta_map)
        elif (
            not bool(target.get("enabled", True))
            and ameta.get("enabled")
            and ameta.get("conversationId")
            and ameta.get("status") != "starred"
        ):
            s_res = maybe_star_conversation(str(ameta["conversationId"]), starred=True)
            if s_res.get("status") == "starred":
                ameta["status"] = "starred"
                ameta["wasAlreadyStarred"] = bool(s_res.get("was_already_starred", False))
                ameta["autoStarred"] = bool(s_res.get("changed", False))
                rm["autoStar"] = ameta
                meta_map[rule_id] = rm
                save_rule_meta(mpath, meta_map)
        return updated

    def delete_watch_rule(self, rule_id: str) -> bool:
        rules_before = self.list_watch_rules()
        removed = next((r for r in rules_before if r["rule_id"] == rule_id), None)
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM watch_rules WHERE rule_id = ?", (rule_id,))
            deleted = cur.rowcount > 0
        if deleted:
            mpath = self._rule_meta_path()
            if mpath.is_file():
                meta_map = load_rule_meta(mpath)
                if rule_id in meta_map:
                    meta_map.pop(rule_id, None)
                    save_rule_meta(mpath, meta_map)
            if removed is not None:
                remaining = [r for r in rules_before if r["rule_id"] != rule_id]
                unstar_cid = should_unstar_for_rule(remaining, removed)
                if unstar_cid:
                    maybe_star_conversation(unstar_cid, starred=False)
        return deleted

    def delta_probe_vault(
        self,
        *,
        account_id: str | None = None,
        surface: str | None = None,
        limit: int = 50,
        save_snapshot: bool = True,
        force: bool = False,
    ) -> dict[str, Any]:
        """Cheap read-only SHA-256 delta probe across vaulted X notifications, DMs, and posts."""
        import time

        t0 = time.monotonic()
        pol = load_policy(self.config_dir)
        surf = surface.strip().lower() if surface and surface.strip().lower() != "all" else None
        acct = account_id.strip() if account_id and account_id.strip() else None
        cap = max(1, min(int(limit), 200))
        scope = "_".join(x for x in (acct or "all", surf or "all") if x)
        snap_path = default_delta_snapshot_path(self.config_dir, scope)
        previous = {} if force else load_delta_snapshots(snap_path)

        current: dict[str, dict[str, Any]] = {}
        surface_groups: dict[str, list[dict[str, Any]]] = {"notifications": [], "messages": [], "posts": []}
        errors: list[dict[str, Any]] = []

        if surf in (None, "notifications", "mentions"):
            try:
                for n in self.list_notifications(limit=cap):
                    if acct and str(n.get("account_id") or "") != acct:
                        continue
                    key = f"notif:{n['notification_id']}"
                    sig = compute_item_signature(
                        n,
                        ("notification_id", "kind", "actor_handle", "body", "unread", "created_at"),
                    )
                    entry = {
                        "id": key,
                        "surface": "notifications",
                        "hash": sig,
                        "label": str(n.get("kind") or "notification"),
                        "sender": str(n.get("actor_handle") or ""),
                        "preview": pol.redact_text(str(n.get("body") or ""))[:220],
                        "timestamp": str(n.get("created_at") or n.get("updated_at") or ""),
                    }
                    current[key] = entry
                    surface_groups["notifications"].append(entry)
            except Exception as exc:
                errors.append({"surface": "notifications", "error": str(exc)})

        if surf in (None, "messages", "dms"):
            try:
                for c in self.list_conversations(account_id=acct, limit=cap):
                    key = f"conv:{c['conversation_id']}"
                    sig = compute_item_signature(
                        c,
                        ("conversation_id", "title", "last_message_at", "snippet"),
                    )
                    entry = {
                        "id": key,
                        "surface": "messages",
                        "hash": sig,
                        "label": pol.redact_text(str(c.get("title") or c.get("conversation_id") or "")),
                        "sender": str(c.get("title") or ""),
                        "preview": pol.redact_text(str(c.get("snippet") or ""))[:220],
                        "timestamp": str(c.get("last_message_at") or c.get("updated_at") or ""),
                    }
                    current[key] = entry
                    surface_groups["messages"].append(entry)
            except Exception as exc:
                errors.append({"surface": "messages", "error": str(exc)})

        if surf not in ("notifications", "mentions", "messages", "dms"):
            try:
                for p in self.list_posts(surface=surf, account_id=acct, limit=cap):
                    key = f"post:{p['post_id']}"
                    sig = compute_item_signature(
                        p,
                        ("post_id", "surface", "author_handle", "body", "posted_at", "reply_count", "like_count"),
                    )
                    entry = {
                        "id": key,
                        "surface": str(p.get("surface") or "posts"),
                        "hash": sig,
                        "label": str(p.get("author_handle") or p.get("post_id") or ""),
                        "sender": str(p.get("author_handle") or ""),
                        "preview": pol.redact_text(str(p.get("body") or ""))[:220],
                        "timestamp": str(p.get("posted_at") or p.get("updated_at") or ""),
                    }
                    current[key] = entry
                    surface_groups["posts"].append(entry)
            except Exception as exc:
                errors.append({"surface": "posts", "error": str(exc)})

        diff = diff_delta_snapshots(previous, current)
        surface_sigs = {
            name: compute_surface_signature(items, id_key="id")
            for name, items in surface_groups.items()
        }
        unseen_ids = list(diff["changed_items"][:50])
        unseen_incoming = [
            {
                "id": k,
                "surface": current[k]["surface"],
                "label": current[k]["label"],
                "sender": current[k]["sender"],
                "preview": current[k]["preview"],
                "timestamp": current[k]["timestamp"],
            }
            for k in unseen_ids
            if k in current
        ]
        if save_snapshot:
            save_delta_snapshots(snap_path, current)
        return {
            "status": "partial" if errors and current else ("error" if errors and not current else "ok"),
            "checked_at": _utc_now(),
            "elapsed_seconds": round(time.monotonic() - t0, 3),
            "checked_items": diff["checked_items"],
            "skipped_items": diff["skipped_items"],
            "changed_items": diff["changed_items"],
            "removed_items": diff["removed_items"],
            "surface_signatures": surface_sigs,
            "unseen_incoming": unseen_incoming,
            "unseen_ids": unseen_ids,
            "any_changed": diff["any_changed"],
            "new_activity": diff["new_activity"],
            "errors": errors,
        }

    # ---- Full-Text Search ----
    def search(self, query: str, *, surface: str | None = None, item_type: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        pol = load_policy(self.config_dir)
        q = str(query or "").strip()
        if not q:
            return []
        safe_q = '"' + q.replace('"', '""') + '"'
        clauses = ["x_fts MATCH ?"]
        params: list[Any] = [safe_q]
        if surface:
            clauses.append("surface = ?")
            params.append(surface)
        if item_type:
            clauses.append("item_type = ?")
            params.append(item_type)
        params.append(max(1, min(200, int(limit))))
        with self._lock, self._connect() as conn:
            try:
                rows = conn.execute(
                    f"SELECT item_id, item_type, surface, author, body, url, bm25(x_fts) AS rank FROM x_fts WHERE {' AND '.join(clauses)} ORDER BY rank LIMIT ?",
                    params,
                ).fetchall()
            except sqlite3.OperationalError:
                rows = conn.execute(
                    "SELECT item_id, item_type, surface, author, body, url, 0.0 AS rank FROM x_fts WHERE body LIKE ? LIMIT ?",
                    (f"%{q}%", params[-1]),
                ).fetchall()
        out = []
        for r in rows:
            if pol.is_ignored(handle=r["author"], text=r["body"]):
                continue
            out.append(
                {
                    "item_id": r["item_id"],
                    "item_type": r["item_type"],
                    "surface": r["surface"],
                    "author": r["author"],
                    "body": pol.redact_text(r["body"]),
                    "url": r["url"],
                    "rank": r["rank"],
                }
            )
        return out

    # ---- Stats & SHA-256 Archive Export ----
    def get_stats(self) -> dict[str, Any]:
        tables = (
            "accounts",
            "profiles",
            "posts",
            "conversations",
            "messages",
            "notifications",
            "bookmarks",
            "lists",
            "insights",
            "drafts",
            "scheduled_posts",
            "cadence_series",
            "cadence_items",
            "watch_rules",
            "audit_log",
        )
        counts: dict[str, int] = {}
        with self._lock, self._connect() as conn:
            for t in tables:
                counts[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
        return {"db_path": str(self.db_path), "counts": counts}

    def export_archive_bundle(self, *, surface: str | None = None, label: str = "x-archive") -> dict[str, Any]:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_label = "".join(c if c.isalnum() or c in ("-", "_") else "-" for c in (label or "x-archive")).strip("-") or "x-archive"
        bundle_dir = ensure_private_dir(get_default_exports_dir() / f"{safe_label}-{stamp}")

        posts = self.list_posts(surface=surface, limit=500)
        conversations = self.list_conversations(limit=200) if not surface or surface == "messages" else []
        bookmarks = self.list_bookmarks(limit=500) if not surface or surface == "bookmarks" else []
        notifications = self.list_notifications(limit=200) if not surface or surface == "notifications" else []
        cadences = self.list_cadence_series()
        scheduled = self.list_scheduled_posts(limit=500)

        payload = {
            "exported_at": _utc_now(),
            "surface_filter": surface or "all",
            "accounts": self.list_accounts(),
            "posts": posts,
            "conversations": conversations,
            "bookmarks": bookmarks,
            "notifications": notifications,
            "cadence_series": cadences,
            "scheduled_posts": scheduled,
        }
        json_path = bundle_dir / "vault.json"
        json_path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")

        csv_path = bundle_dir / "posts.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["post_id", "surface", "author_handle", "posted_at", "like_count", "repost_count", "post_url", "body", "sha256"])
            for p in posts:
                writer.writerow([p["post_id"], p["surface"], p["author_handle"], p["posted_at"], p["like_count"], p["repost_count"], p["post_url"], p["body"], p["sha256"]])

        summary_path = bundle_dir / "SUMMARY.md"
        summary_path.write_text(
            f"# Roshi's X MCP Archive Export\n\n"
            f"- **Exported At (UTC):** {payload['exported_at']}\n"
            f"- **Surface Filter:** `{surface or 'all'}`\n"
            f"- **Posts:** {len(posts)}\n"
            f"- **Conversations:** {len(conversations)}\n"
            f"- **Bookmarks:** {len(bookmarks)}\n"
            f"- **Cadence Series:** {len(cadences)}\n"
            f"- **Scheduled Posts:** {len(scheduled)}\n",
            encoding="utf-8",
        )

        manifest: dict[str, Any] = {
            "exported_at": payload["exported_at"],
            "files": {
                p.name: {"sha256": _sha256_file(p), "bytes": p.stat().st_size}
                for p in (json_path, csv_path, summary_path)
            },
        }
        manifest_path = bundle_dir / "MANIFEST_SHA256.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        self.log_audit("export_x_archive", {"bundle_dir": str(bundle_dir), "posts": len(posts)})
        return {
            "status": "exported",
            "bundle_dir": str(bundle_dir),
            "manifest_path": str(manifest_path),
            "files": manifest["files"],
        }
