"""Offline X (Twitter) Data Archive importer (`twitter-*.zip`, extracted folders, or `data/*.js`).

X's official "Download an archive of your data" export stores JSON arrays prefixed with
JavaScript assignments such as:
    `window.YTD.tweets.part0 = [ ... ]`
    `window.YTD.direct_messages.part0 = [ ... ]`
    `window.YTD.like.part0 = [ ... ]`
    `window.YTD.follower.part0 = [ ... ]`
    `window.YTD.following.part0 = [ ... ]`
    `window.YTD.account.part0 = [ ... ]`
    `window.YTD.profile.part0 = [ ... ]`

This importer strips those prefixes safely, enforces the local privacy/ignore policy,
preserves non-destructive SHA-256 chain-of-custody, and indexes everything into SQLite FTS5.
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

from .vault import XVault

_YTD_PREFIX_RE = re.compile(r"^\s*window\.YTD\.[a-zA-Z0-9_]+\.part\d+\s*=\s*", re.DOTALL)


def parse_ytd_js_bytes(raw: bytes) -> Any:
    """Strip `window.YTD.*.partN = ` assignment wrapper and parse JSON."""
    text = raw.decode("utf-8", errors="replace").lstrip("\ufeff")
    stripped = _YTD_PREFIX_RE.sub("", text, count=1).strip()
    if stripped.endswith(";"):
        stripped = stripped[:-1].strip()
    if not stripped:
        return []
    return json.loads(stripped)


def _iter_archive_files(source: Path):
    if source.is_file() and source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source, "r") as zf:
            for name in zf.namelist():
                low = name.lower().replace("\\", "/")
                if low.endswith(".js") or low.endswith(".json"):
                    yield Path(low).name, zf.read(name)
        return
    if source.is_file():
        yield source.name.lower(), source.read_bytes()
        return
    if source.is_dir():
        for p in sorted(source.rglob("*")):
            if p.is_file() and p.suffix.lower() in (".js", ".json"):
                yield p.name.lower(), p.read_bytes()


def import_x_archive(vault: XVault, source_path: str, *, account_id: str = "") -> dict[str, Any]:
    """Import an official X Data Archive ZIP, directory, or individual `.js`/`.json` file."""
    src = Path(source_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"X archive path not found: {src}")

    acct_id = account_id.strip() or f"x-archive-{hashlib.sha256(str(src).encode('utf-8')).hexdigest()[:10]}"
    handle = ""
    display_name = ""
    user_id = ""

    counts: dict[str, int] = {
        "posts": 0,
        "messages": 0,
        "conversations": 0,
        "likes_or_bookmarks": 0,
        "profiles": 0,
        "files_processed": 0,
    }
    errors: list[str] = []

    files = list(_iter_archive_files(src))
    # First pass: account.js / profile.js to extract owner identity
    for fname, raw in files:
        if fname in ("account.js", "account.json"):
            try:
                rows = parse_ytd_js_bytes(raw)
                if isinstance(rows, list) and rows:
                    acct = rows[0].get("account") or rows[0]
                    handle = str(acct.get("username") or handle).lstrip("@")
                    display_name = str(acct.get("accountDisplayName") or display_name)
                    user_id = str(acct.get("accountId") or user_id)
            except Exception as exc:
                errors.append(f"{fname}: {exc}")
        elif fname in ("profile.js", "profile.json"):
            try:
                rows = parse_ytd_js_bytes(raw)
                if isinstance(rows, list) and rows:
                    prof = rows[0].get("profile") or rows[0]
                    desc = (prof.get("description") or {}) if isinstance(prof.get("description"), dict) else {}
                    vault.upsert_profile(
                        handle=handle or acct_id,
                        display_name=display_name or handle or acct_id,
                        bio=str(desc.get("bio") or ""),
                        location=str(desc.get("location") or ""),
                        website=str(desc.get("website") or ""),
                        user_id=user_id,
                        meta={"source": "x_archive"},
                    )
                    counts["profiles"] += 1
            except Exception as exc:
                errors.append(f"{fname}: {exc}")

    vault.upsert_account(
        account_id=acct_id,
        auth_mode="offline_archive",
        display_name=display_name or handle or acct_id,
        handle=handle,
        user_id=user_id,
        status="archived",
        meta={"source_path": str(src)},
    )

    # Second pass: tweets, DMs, likes, followers/following
    for fname, raw in files:
        if fname in ("tweets.js", "tweet.js", "tweets.json") or fname.startswith("tweets-part"):
            try:
                rows = parse_ytd_js_bytes(raw)
                if isinstance(rows, list):
                    for row in rows:
                        tw = row.get("tweet") if isinstance(row, dict) and "tweet" in row else row
                        if not isinstance(tw, dict):
                            continue
                        tid = str(tw.get("id_str") or tw.get("id") or "").strip()
                        body = str(tw.get("full_text") or tw.get("text") or "").strip()
                        if not tid or not body:
                            continue
                        created = str(tw.get("created_at") or "")
                        favs = int(tw.get("favorite_count") or 0)
                        rts = int(tw.get("retweet_count") or 0)
                        reply_to = str(tw.get("in_reply_to_status_id_str") or "")
                        url = f"https://x.com/{handle or 'i/web'}/status/{tid}"
                        if vault.upsert_post(
                            post_id=tid,
                            account_id=acct_id,
                            surface="posts",
                            author_handle=handle,
                            author_name=display_name or handle,
                            body=body,
                            post_url=url,
                            posted_at=created,
                            like_count=favs,
                            repost_count=rts,
                            reply_to_id=reply_to,
                            meta={"source": "x_archive"},
                        ):
                            counts["posts"] += 1
                counts["files_processed"] += 1
            except Exception as exc:
                errors.append(f"{fname}: {exc}")

        elif fname in ("direct-messages.js", "direct-message.js", "direct-messages-group.js") or fname.startswith("direct-messages-part"):
            try:
                rows = parse_ytd_js_bytes(raw)
                if isinstance(rows, list):
                    for row in rows:
                        conv = row.get("dmConversation") if isinstance(row, dict) else None
                        if not isinstance(conv, dict):
                            continue
                        cid = str(conv.get("conversationId") or "").strip()
                        if not cid:
                            continue
                        vault.upsert_conversation(
                            conversation_id=cid,
                            account_id=acct_id,
                            title=f"DM {cid}",
                            meta={"source": "x_archive"},
                        )
                        counts["conversations"] += 1
                        for mwrap in conv.get("messages") or []:
                            mc = mwrap.get("messageCreate") if isinstance(mwrap, dict) else None
                            if not isinstance(mc, dict):
                                continue
                            mid = str(mc.get("id") or "").strip()
                            text = str(mc.get("text") or "").strip()
                            if not mid:
                                continue
                            if vault.upsert_message(
                                message_id=mid,
                                conversation_id=cid,
                                account_id=acct_id,
                                sender_id=str(mc.get("senderId") or ""),
                                sender_handle=str(mc.get("senderId") or ""),
                                body=text,
                                sent_at=str(mc.get("createdAt") or ""),
                                meta={"recipientId": mc.get("recipientId"), "source": "x_archive"},
                            ):
                                counts["messages"] += 1
                counts["files_processed"] += 1
            except Exception as exc:
                errors.append(f"{fname}: {exc}")

        elif fname in ("like.js", "likes.js"):
            try:
                rows = parse_ytd_js_bytes(raw)
                if isinstance(rows, list):
                    for row in rows:
                        lk = row.get("like") if isinstance(row, dict) and "like" in row else row
                        if not isinstance(lk, dict):
                            continue
                        tid = str(lk.get("tweetId") or "").strip()
                        text = str(lk.get("fullText") or "").strip()
                        if not tid:
                            continue
                        if vault.upsert_bookmark(
                            bookmark_id=f"like:{tid}",
                            account_id=acct_id,
                            post_id=tid,
                            body=text,
                            post_url=str(lk.get("expandedUrl") or f"https://x.com/i/web/status/{tid}"),
                            kind="like",
                        ):
                            counts["likes_or_bookmarks"] += 1
                counts["files_processed"] += 1
            except Exception as exc:
                errors.append(f"{fname}: {exc}")

    vault.log_audit("import_x_archive", {"source_path": str(src), "account_id": acct_id, "counts": counts})
    return {
        "status": "imported",
        "account_id": acct_id,
        "handle": handle,
        "display_name": display_name,
        "source_path": str(src),
        "counts": counts,
        "errors": errors[:20],
    }
