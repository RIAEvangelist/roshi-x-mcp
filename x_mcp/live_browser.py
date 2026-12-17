"""TWiN's Bridge MV3 live browser controller for X (`x.com`).

Uses TWiN's Bridge MV3 first (`ensure_twin_bridge_session(..., raise_if_installed=True)`) so
Roshi's X MCP attaches cleanly to the user's real signed-in Chrome/Edge/Firefox profile with:
  - Zero Chrome remote-debugging popups
  - Zero frozen tabs
  - Roshi's luminous gold/cyan "Under Agent Control" visual tab indicator
  - Strict respect for TWiN's Bridge pause state and Domain Blocklist
  - Strict cookie hygiene (NEVER logs, prints, or returns raw `auth_token` or `ct0` values)
  - Dry-run preview gate (`dry_run=True` default; requires `dry_run=False, confirm=True`)
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from . import SERVICE_ID, SERVICE_NAME, SUPPORTED_SURFACES, SURFACE_META
from .browser_profiles import list_all_browser_profiles_summary as _raw_browser_diagnostics
from .policy import load_policy
from .twin_bridge_client import (
    TwinBridgeClient,
    TwinBridgeInstalledButUnavailableError,
    ensure_twin_bridge_session,
    get_twin_bridge_status,
)
from .vault import XVault


def get_browser_diagnostics() -> dict[str, Any]:
    """Return safe Chrome/Edge profile + TWiN's Bridge diagnostics (zero secrets)."""
    diag = _raw_browser_diagnostics()
    tb = get_twin_bridge_status(mcp_id=SERVICE_ID)
    diag["twin_bridge"] = {
        "server_manager_online": bool(tb.get("server_manager_online")),
        "extension_installed": bool(tb.get("extension_installed")),
        "connected": bool(tb.get("connected")),
        "active_session_count": len(tb.get("sessions") or []),
    }
    return diag


def _extract_posts_js(limit: int = 25) -> str:
    return f"""() => {{
      const articles = Array.from(document.querySelectorAll('article[data-testid="tweet"]')).slice(0, {int(max(1, min(100, limit)))});
      return articles.map(art => {{
        const textEl = art.querySelector('[data-testid="tweetText"]');
        const body = textEl ? textEl.innerText.trim() : '';
        const timeEl = art.querySelector('time');
        const postedAt = timeEl ? (timeEl.getAttribute('datetime') || '') : '';
        const linkEl = timeEl ? timeEl.closest('a') : art.querySelector('a[href*="/status/"]');
        const href = linkEl ? linkEl.getAttribute('href') : '';
        const url = href ? (href.startsWith('http') ? href : ('https://x.com' + href)) : '';
        const m = url.match(/\\/status\\/(\\d+)/);
        const postId = m ? m[1] : '';
        const userEl = art.querySelector('[data-testid="User-Name"]');
        const userText = userEl ? userEl.innerText : '';
        const handleMatch = userText.match(/@([A-Za-z0-9_]+)/);
        const authorHandle = handleMatch ? handleMatch[1] : '';
        const authorName = userText.split('\\n')[0] || authorHandle;
        const metric = (tid) => {{
          const el = art.querySelector(`[data-testid="${{tid}}"]`);
          const raw = el ? (el.getAttribute('aria-label') || el.innerText || '') : '';
          const nm = raw.replace(/,/g, '').match(/(\\d+)/);
          return nm ? parseInt(nm[1], 10) : 0;
        }};
        return {{
          post_id: postId,
          author_handle: authorHandle,
          author_name: authorName,
          body,
          post_url: url,
          posted_at: postedAt,
          reply_count: metric('reply'),
          repost_count: metric('retweet'),
          like_count: metric('like'),
        }};
      }}).filter(x => x.body || x.post_id);
    }}"""


class XBrowserController:
    """Live X (`x.com`) controller powered by TWiN's Bridge MV3."""

    def __init__(self, vault: XVault, *, config_dir: Path | None = None) -> None:
        self.vault = vault
        self.config_dir = config_dir or vault.config_dir

    def _acquire_client(
        self,
        url: str = "https://x.com/home",
        *,
        browser_id: str | None = None,
        profile_directory: str | None = None,
        account_hint: str | None = None,
    ) -> tuple[TwinBridgeClient, dict[str, Any]]:
        session = ensure_twin_bridge_session(
            url,
            browser_id=browser_id,
            profile_directory=profile_directory,
            account_hint=account_hint,
            mcp_id=SERVICE_ID,
            raise_if_installed=True,
        )
        if session is None:
            raise RuntimeError(
                "TWiN's Bridge MV3 is not currently connected. Ensure Roshi Server Manager "
                "(https://roshi.servers.local/) is running and TWiN's Bridge extension is active in Chrome/Edge."
            )
        client = TwinBridgeClient(
            mcp_id=SERVICE_ID,
            session_id=session["session_id"],
            browser_id=session.get("browser", ""),
            profile_directory=session.get("profile_directory", ""),
        )
        return client, session

    def connect_session(
        self,
        *,
        surface: str = "home",
        browser_id: str | None = None,
        profile_directory: str | None = None,
        account_hint: str | None = None,
    ) -> dict[str, Any]:
        """Connect to the user's signed-in X session via TWiN's Bridge and verify cookies + handle."""
        surf = surface.strip().lower() if surface else "home"
        if surf not in SURFACE_META:
            surf = "home"
        target_url = SURFACE_META[surf]["web_url"]
        try:
            client, session = self._acquire_client(
                target_url,
                browser_id=browser_id,
                profile_directory=profile_directory,
                account_hint=account_hint,
            )
        except TwinBridgeInstalledButUnavailableError as exc:
            return {"status": "bridge_unavailable", "error": str(exc)}

        cookies = client.get_cookies(domains=["x.com", "twitter.com"]) or []
        cookie_names = {c.get("name") for c in cookies if c.get("name")}
        signed_in = ("auth_token" in cookie_names) and ("ct0" in cookie_names)
        twid_raw = next((str(c.get("value") or "") for c in cookies if c.get("name") == "twid"), "")
        user_id = twid_raw.replace("u%3D", "").replace("u=", "").strip()

        if not signed_in:
            return {
                "status": "needs_login",
                "signed_in": False,
                "browser": session.get("browser", "chrome"),
                "profile_directory": session.get("profile_directory", ""),
                "login_url": "https://x.com/i/flow/login",
                "message": (
                    f"X is not signed in inside {session.get('browser', 'chrome')} "
                    f"({session.get('profile_directory', 'Default')}). Open https://x.com/login in that browser "
                    "profile, finish signing in, and retry connect_x_browser."
                ),
            }

        handle = ""
        display_name = ""
        ctx, page, opened_new = client.open_context_and_page(
            target_url,
            match_prefixes=["https://x.com/"],
            activate=False,
            service_name=SERVICE_NAME,
            status_text="Verifying X session",
        )
        try:
            time.sleep(1.8)
            ident = page.evaluate(
                """() => {
                  const prof = document.querySelector('a[data-testid="AppTabBar_Profile_Link"]');
                  const href = prof ? (prof.getAttribute('href') || '') : '';
                  const handle = href.replace(/^\\//, '').split('/')[0] || '';
                  const acctBtn = document.querySelector('[data-testid="SideNav_AccountSwitcher_Button"]');
                  const txt = acctBtn ? acctBtn.innerText : '';
                  const lines = txt.split('\\n').map(s => s.trim()).filter(Boolean);
                  const h2 = lines.find(l => l.startsWith('@')) || '';
                  return {
                    handle: (handle || h2.replace(/^@/, '')).trim(),
                    display_name: (lines[0] && !lines[0].startsWith('@') ? lines[0] : '').trim(),
                    url: location.href,
                  };
                }"""
            ) or {}
            handle = str(ident.get("handle") or "").lstrip("@")
            display_name = str(ident.get("display_name") or handle or f"x-{user_id or 'account'}")
        finally:
            try:
                page.clear_indicator()
            except Exception:
                pass
            if opened_new:
                try:
                    page.close()
                except Exception:
                    pass

        acct_id = f"x:{handle}" if handle else f"x:{user_id or session.get('profile_directory', 'default')}"
        self.vault.upsert_account(
            account_id=acct_id,
            auth_mode="twin_bridge",
            display_name=display_name,
            handle=handle,
            user_id=user_id,
            profile_directory=str(session.get("profile_directory") or ""),
            browser=str(session.get("browser") or "chrome"),
            status="connected",
            meta={"surface": surf, "has_auth_cookies": True},
        )
        self.vault.log_audit("connect_x_browser", {"account_id": acct_id, "handle": handle, "profile": session.get("profile_directory")})
        return {
            "status": "connected",
            "signed_in": True,
            "account_id": acct_id,
            "handle": handle,
            "display_name": display_name,
            "user_id": user_id,
            "browser": session.get("browser", "chrome"),
            "profile_directory": session.get("profile_directory", ""),
        }

    def sync_surface(
        self,
        surface: str = "home",
        *,
        limit: int = 25,
        target_url: str = "",
        browser_id: str | None = None,
        profile_directory: str | None = None,
    ) -> dict[str, Any]:
        """Sync live X content from a surface into the local SHA-256 FTS5 vault."""
        surf = surface.strip().lower()
        if surf not in SUPPORTED_SURFACES:
            raise ValueError(f"Unsupported X surface {surface!r}. Choose one of: {', '.join(SUPPORTED_SURFACES)}")
        pol = load_policy(self.config_dir)
        pol.assert_surface_allowed(surf)

        url = target_url.strip() or SURFACE_META[surf]["web_url"]
        client, session = self._acquire_client(url, browser_id=browser_id, profile_directory=profile_directory)
        cookies = client.get_cookies(domains=["x.com", "twitter.com"]) or []
        names = {c.get("name") for c in cookies if c.get("name")}
        if not (("auth_token" in names) and ("ct0" in names)):
            return {
                "status": "needs_login",
                "surface": surf,
                "browser": session.get("browser", "chrome"),
                "profile_directory": session.get("profile_directory", ""),
                "message": "Sign into https://x.com/login in Chrome first, then retry sync.",
            }

        ctx, page, opened_new = client.open_context_and_page(
            url,
            match_prefixes=[url, "https://x.com/"],
            activate=False,
            service_name=SERVICE_NAME,
            status_text=f"Syncing X {surf}",
        )
        synced = 0
        try:
            time.sleep(2.2)
            acct_id = f"x:{session.get('profile_directory', 'default')}"
            if surf in ("home", "posts", "threads", "bookmarks"):
                rows = page.evaluate(_extract_posts_js(limit=limit)) or []
                for row in rows:
                    pid = str(row.get("post_id") or hashlib.sha256((row.get("body") or "").encode("utf-8")).hexdigest()[:16])
                    if surf == "bookmarks":
                        if self.vault.upsert_bookmark(
                            bookmark_id=f"bm:{pid}",
                            account_id=acct_id,
                            post_id=pid,
                            author_handle=str(row.get("author_handle") or ""),
                            body=str(row.get("body") or ""),
                            post_url=str(row.get("post_url") or ""),
                            kind="bookmark",
                        ):
                            synced += 1
                    else:
                        if self.vault.upsert_post(
                            post_id=pid,
                            account_id=acct_id,
                            surface=surf,
                            author_handle=str(row.get("author_handle") or ""),
                            author_name=str(row.get("author_name") or ""),
                            body=str(row.get("body") or ""),
                            post_url=str(row.get("post_url") or ""),
                            posted_at=str(row.get("posted_at") or ""),
                            like_count=int(row.get("like_count") or 0),
                            repost_count=int(row.get("repost_count") or 0),
                            reply_count=int(row.get("reply_count") or 0),
                            meta={"source": "twin_bridge"},
                        ):
                            synced += 1
            elif surf == "messages":
                rows = page.evaluate(
                    f"""() => Array.from(document.querySelectorAll('[data-testid="conversation"]')).slice(0, {int(limit)}).map((el, i) => ({{
                      conversation_id: 'dm-' + i + '-' + (el.innerText || '').slice(0, 24).replace(/[^a-zA-Z0-9]/g, ''),
                      title: (el.innerText || '').split('\\n')[0] || 'DM',
                      snippet: (el.innerText || '').slice(0, 240),
                    }}))"""
                ) or []
                for row in rows:
                    if self.vault.upsert_conversation(
                        conversation_id=str(row["conversation_id"]),
                        account_id=acct_id,
                        title=str(row.get("title") or "DM"),
                        snippet=str(row.get("snippet") or ""),
                        meta={"source": "twin_bridge"},
                    ):
                        synced += 1
            elif surf == "notifications":
                rows = page.evaluate(
                    f"""() => Array.from(document.querySelectorAll('article, [data-testid="notification"]')).slice(0, {int(limit)}).map((el, i) => ({{
                      body: (el.innerText || '').trim().slice(0, 400),
                      url: (el.querySelector('a[href*="/status/"]') || {{}}).href || '',
                    }})).filter(x => x.body)"""
                ) or []
                for row in rows:
                    nid = hashlib.sha256(row["body"].encode("utf-8")).hexdigest()[:16]
                    if self.vault.upsert_notification(
                        notification_id=f"ntf:{nid}",
                        account_id=acct_id,
                        body=row["body"],
                        target_url=row.get("url") or "",
                    ):
                        synced += 1
            elif surf == "lists":
                rows = page.evaluate(
                    f"""() => Array.from(document.querySelectorAll('a[href*="/i/lists/"]')).slice(0, {int(limit)}).map(a => ({{
                      href: a.href,
                      name: (a.innerText || '').split('\\n')[0] || 'List',
                    }}))"""
                ) or []
                for row in rows:
                    lid = row["href"].rstrip("/").split("/")[-1]
                    if self.vault.upsert_list(list_id=lid, account_id=acct_id, name=row["name"], list_url=row["href"]):
                        synced += 1
            elif surf == "analytics":
                snap = page.evaluate(
                    """() => ({ text: (document.body.innerText || '').slice(0, 1200) })"""
                ) or {}
                self.vault.record_insight(account_id=acct_id, period="live_snapshot", metrics={"raw_excerpt": snap.get("text", "")[:600]})
                synced = 1
            elif surf == "profile":
                prof = page.evaluate(
                    """() => ({
                      title: document.title,
                      bio: (document.querySelector('[data-testid="UserDescription"]') || {}).innerText || '',
                      url: location.href,
                    })"""
                ) or {}
                h = prof.get("url", "").rstrip("/").split("/")[-1]
                if h and h not in ("home", "explore", "notifications"):
                    self.vault.upsert_profile(handle=h, bio=prof.get("bio", ""), meta={"title": prof.get("title", "")})
                    synced = 1
        finally:
            try:
                page.clear_indicator()
            except Exception:
                pass
            if opened_new:
                try:
                    page.close()
                except Exception:
                    pass

        self.vault.log_audit("sync_x_surface", {"surface": surf, "synced": synced})
        return {"status": "synced", "surface": surf, "synced_count": synced, "url": url}

    def publish_post(
        self,
        *,
        body: str,
        media_paths: list[str] | None = None,
        alt_texts: list[str] | None = None,
        reply_to_url: str = "",
        quote_url: str = "",
        schedule_at: str = "",
        schedule_mode: str = "local_queue",
        browser_id: str | None = None,
        profile_directory: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Stage or publish a single X post (with optional media & scheduling) via TWiN's Bridge."""
        pol = load_policy(self.config_dir)
        pol.assert_mutation_allowed("publish_x_post", surface="posts", dry_run=dry_run, confirm=confirm)
        text = str(body or "").strip()
        if not text and not media_paths:
            raise ValueError("Provide post body text and/or media_paths.")

        resolved_media: list[str] = []
        for mp in media_paths or []:
            p = Path(mp).expanduser().resolve()
            if not p.is_file():
                raise FileNotFoundError(f"Media file not found: {p}")
            resolved_media.append(str(p))

        preview = {
            "status": "dry_run_preview",
            "mode": "browser",
            "char_count": len(text),
            "exceeds_280_standard_limit": len(text) > 280,
            "body": text,
            "media_paths": resolved_media,
            "alt_texts": list(alt_texts or []),
            "reply_to_url": reply_to_url,
            "quote_url": quote_url,
            "schedule_at": schedule_at,
            "schedule_mode": schedule_mode,
        }

        if dry_run:
            draft = self.vault.save_draft(
                surface="posts",
                kind="post",
                body=text,
                target_label=reply_to_url or quote_url or "x.com",
                scheduled_for=schedule_at,
                meta=preview,
            )
            preview["draft_id"] = draft["draft_id"]
            preview["message"] = "Dry-run preview staged. Pass dry_run=False, confirm=True after user approval to publish or schedule."
            return preview

        if schedule_at.strip() and schedule_mode.strip().lower() == "local_queue":
            sch = self.vault.save_scheduled_post(
                body=text,
                schedule_at=schedule_at.strip(),
                schedule_mode="local_queue",
                kind="post",
                media_paths=resolved_media,
                alt_texts=list(alt_texts or []),
                reply_to_url=reply_to_url,
                quote_url=quote_url,
                status="scheduled",
            )
            self.vault.log_audit("schedule_x_post_local_queue", sch)
            return {"status": "scheduled_local_queue", **sch}

        target_url = reply_to_url.strip() or "https://x.com/compose/post"
        client, session = self._acquire_client(target_url, browser_id=browser_id, profile_directory=profile_directory)
        ctx, page, opened_new = client.open_context_and_page(
            target_url,
            match_prefixes=["https://x.com/compose/post", "https://x.com/"],
            activate=False,
            service_name=SERVICE_NAME,
            status_text="Publishing X post",
        )
        try:
            time.sleep(2.0)
            composer = page.locator('[data-testid="tweetTextarea_0"]')
            composer.click()
            composer.fill(text)
            if resolved_media:
                file_input = page.locator('input[data-testid="fileInput"]')
                file_input.set_input_files(resolved_media)
                time.sleep(2.5)
            post_btn = page.locator('[data-testid="tweetButton"], [data-testid="tweetButtonInline"]')
            post_btn.click()
            time.sleep(2.0)
            pid = f"live-{int(time.time())}"
            self.vault.upsert_post(
                post_id=pid,
                surface="posts",
                body=text,
                posted_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                media=resolved_media,
                meta={"source": "twin_bridge_publish", "profile": session.get("profile_directory")},
            )
            self.vault.log_audit("publish_x_post", {"post_id": pid, "char_count": len(text), "media_count": len(resolved_media)})
            return {"status": "published", "post_id": pid, "char_count": len(text), "media_count": len(resolved_media)}
        finally:
            try:
                page.clear_indicator()
            except Exception:
                pass
            if opened_new:
                try:
                    page.close()
                except Exception:
                    pass

    def publish_thread(
        self,
        *,
        posts: list[str],
        media_per_post: list[list[str]] | None = None,
        schedule_at: str = "",
        schedule_mode: str = "local_queue",
        browser_id: str | None = None,
        profile_directory: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Stage or publish a multi-post X thread via TWiN's Bridge."""
        pol = load_policy(self.config_dir)
        pol.assert_mutation_allowed("publish_x_thread", surface="threads", dry_run=dry_run, confirm=confirm)
        cleaned = [str(p or "").strip() for p in posts if str(p or "").strip()]
        if not cleaned:
            raise ValueError("Thread must contain at least one non-empty post.")
        if len(cleaned) > 25:
            raise ValueError("Thread length capped at 25 posts for safety.")

        items_preview = [
            {"index": i + 1, "char_count": len(t), "exceeds_280": len(t) > 280, "text": t}
            for i, t in enumerate(cleaned)
        ]
        if dry_run:
            draft = self.vault.save_draft(
                surface="threads",
                kind="thread",
                body="\n\n---\n\n".join(cleaned),
                target_label=f"thread ({len(cleaned)} posts)",
                scheduled_for=schedule_at,
                meta={"posts": cleaned, "media_per_post": media_per_post or []},
            )
            return {
                "status": "dry_run_preview",
                "post_count": len(cleaned),
                "posts": items_preview,
                "schedule_at": schedule_at,
                "draft_id": draft["draft_id"],
                "message": "Thread dry-run preview staged. Pass dry_run=False, confirm=True after user approval to publish.",
            }

        if schedule_at.strip() and schedule_mode.strip().lower() == "local_queue":
            sch = self.vault.save_scheduled_post(
                body=cleaned[0],
                thread_items=cleaned[1:],
                schedule_at=schedule_at.strip(),
                schedule_mode="local_queue",
                kind="thread",
                media_paths=(media_per_post[0] if media_per_post else []),
                status="scheduled",
            )
            return {"status": "scheduled_local_queue", **sch}

        client, session = self._acquire_client("https://x.com/compose/post", browser_id=browser_id, profile_directory=profile_directory)
        ctx, page, opened_new = client.open_context_and_page(
            "https://x.com/compose/post",
            match_prefixes=["https://x.com/compose/post", "https://x.com/"],
            activate=False,
            service_name=SERVICE_NAME,
            status_text=f"Publishing {len(cleaned)}-post X thread",
        )
        try:
            time.sleep(2.0)
            for idx, text in enumerate(cleaned):
                if idx > 0:
                    page.locator('[data-testid="addButton"]').click()
                    time.sleep(0.5)
                box = page.locator(f'[data-testid="tweetTextarea_{idx}"]')
                box.click()
                box.fill(text)
                if media_per_post and idx < len(media_per_post) and media_per_post[idx]:
                    valid = [str(Path(p).expanduser().resolve()) for p in media_per_post[idx] if Path(p).expanduser().is_file()]
                    if valid:
                        page.locator('input[data-testid="fileInput"]').set_input_files(valid)
                        time.sleep(2.0)
            page.locator('[data-testid="tweetButton"]').click()
            time.sleep(2.5)
            tid = f"thread-{int(time.time())}"
            self.vault.upsert_post(
                post_id=tid,
                surface="threads",
                body=cleaned[0],
                thread_id=tid,
                posted_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                meta={"thread_posts": cleaned, "source": "twin_bridge_publish"},
            )
            self.vault.log_audit("publish_x_thread", {"thread_id": tid, "post_count": len(cleaned)})
            return {"status": "published", "thread_id": tid, "post_count": len(cleaned)}
        finally:
            try:
                page.clear_indicator()
            except Exception:
                pass
            if opened_new:
                try:
                    page.close()
                except Exception:
                    pass

    def upload_video_post(
        self,
        *,
        video_path: str,
        body: str = "",
        thread_replies: list[str] | None = None,
        schedule_at: str = "",
        schedule_mode: str = "local_queue",
        upload_timeout_sec: int = 240,
        browser_id: str | None = None,
        profile_directory: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Upload a native X video post (.mp4/.mov) via TWiN's Bridge with upload completion polling."""
        pol = load_policy(self.config_dir)
        pol.assert_mutation_allowed("upload_x_video_post", surface="posts", dry_run=dry_run, confirm=confirm)
        vpath = Path(video_path).expanduser().resolve()
        if not vpath.is_file():
            raise FileNotFoundError(f"Video file not found: {vpath}")
        size_mb = round(vpath.stat().st_size / (1024 * 1024), 2)
        text = str(body or "").strip()
        replies = [str(r or "").strip() for r in (thread_replies or []) if str(r or "").strip()]

        if dry_run:
            draft = self.vault.save_draft(
                surface="posts",
                kind="video",
                body=text,
                target_label=vpath.name,
                scheduled_for=schedule_at,
                meta={"video_path": str(vpath), "size_mb": size_mb, "thread_replies": replies},
            )
            return {
                "status": "dry_run_preview",
                "video_path": str(vpath),
                "size_mb": size_mb,
                "char_count": len(text),
                "exceeds_280_standard_limit": len(text) > 280,
                "thread_reply_count": len(replies),
                "schedule_at": schedule_at,
                "schedule_mode": schedule_mode,
                "draft_id": draft["draft_id"],
                "message": "Video post dry-run preview staged. Pass dry_run=False, confirm=True after user approval to upload & publish/schedule.",
            }

        if schedule_at.strip() and schedule_mode.strip().lower() == "local_queue":
            sch = self.vault.save_scheduled_post(
                body=text,
                thread_items=replies,
                media_paths=[str(vpath)],
                schedule_at=schedule_at.strip(),
                schedule_mode="local_queue",
                kind="video",
                status="scheduled",
            )
            self.vault.log_audit("schedule_x_video_local_queue", sch)
            return {"status": "scheduled_local_queue", "size_mb": size_mb, **sch}

        client, session = self._acquire_client("https://x.com/compose/post", browser_id=browser_id, profile_directory=profile_directory)
        ctx, page, opened_new = client.open_context_and_page(
            "https://x.com/compose/post",
            match_prefixes=["https://x.com/compose/post", "https://x.com/"],
            activate=False,
            service_name=SERVICE_NAME,
            status_text=f"Uploading X video ({size_mb} MB)",
        )
        try:
            time.sleep(2.0)
            if text:
                box = page.locator('[data-testid="tweetTextarea_0"]')
                box.click()
                box.fill(text)
            page.locator('input[data-testid="fileInput"]').set_input_files([str(vpath)])

            # Poll until X finishes processing the video and enables the Post button
            deadline = time.monotonic() + max(30, int(upload_timeout_sec))
            ready = False
            while time.monotonic() < deadline:
                state = page.evaluate(
                    """() => {
                      const btn = document.querySelector('[data-testid="tweetButton"]');
                      const disabled = !btn || btn.disabled || btn.getAttribute('aria-disabled') === 'true';
                      const txt = document.body.innerText || '';
                      const uploading = /Uploading\\s*\\(\\d+%\\)|Processing/i.test(txt);
                      return { disabled, uploading };
                    }"""
                ) or {}
                if not state.get("disabled") and not state.get("uploading"):
                    ready = True
                    break
                time.sleep(2.0)

            if not ready:
                return {"status": "upload_timeout", "video_path": str(vpath), "size_mb": size_mb}

            for idx, rtext in enumerate(replies, start=1):
                page.locator('[data-testid="addButton"]').click()
                time.sleep(0.5)
                rbox = page.locator(f'[data-testid="tweetTextarea_{idx}"]')
                rbox.click()
                rbox.fill(rtext)

            page.locator('[data-testid="tweetButton"]').click()
            time.sleep(2.5)
            pid = f"vid-{int(time.time())}"
            self.vault.upsert_post(
                post_id=pid,
                surface="posts",
                body=text,
                media=[str(vpath)],
                posted_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                meta={"size_mb": size_mb, "thread_replies": replies, "source": "twin_bridge_video"},
            )
            self.vault.log_audit("upload_x_video_post", {"post_id": pid, "video": vpath.name, "size_mb": size_mb})
            return {"status": "published", "post_id": pid, "video_path": str(vpath), "size_mb": size_mb}
        finally:
            try:
                page.clear_indicator()
            except Exception:
                pass
            if opened_new:
                try:
                    page.close()
                except Exception:
                    pass

    def send_dm(
        self,
        *,
        recipient_or_thread: str,
        body: str,
        browser_id: str | None = None,
        profile_directory: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Stage or send an X Direct Message via TWiN's Bridge."""
        pol = load_policy(self.config_dir)
        pol.assert_mutation_allowed("send_x_dm", surface="messages", dry_run=dry_run, confirm=confirm, handle=recipient_or_thread)
        text = str(body or "").strip()
        if not text:
            raise ValueError("DM body cannot be empty.")

        if dry_run:
            draft = self.vault.save_draft(
                surface="messages",
                kind="dm",
                body=text,
                target_label=recipient_or_thread,
            )
            return {
                "status": "dry_run_preview",
                "recipient_or_thread": recipient_or_thread,
                "body": text,
                "draft_id": draft["draft_id"],
                "message": "DM dry-run preview staged. Pass dry_run=False, confirm=True after user approval to send.",
            }

        target_url = recipient_or_thread if recipient_or_thread.startswith("http") else "https://x.com/messages"
        client, _ = self._acquire_client(target_url, browser_id=browser_id, profile_directory=profile_directory)
        ctx, page, opened_new = client.open_context_and_page(
            target_url,
            match_prefixes=["https://x.com/messages"],
            activate=False,
            service_name=SERVICE_NAME,
            status_text="Sending X Direct Message",
        )
        try:
            time.sleep(2.0)
            box = page.locator('[data-testid="dmComposerTextInput"]')
            box.click()
            box.fill(text)
            page.locator('[data-testid="dmComposerSendButton"]').click()
            time.sleep(1.2)
            self.vault.log_audit("send_x_dm", {"target": recipient_or_thread})
            return {"status": "sent", "recipient_or_thread": recipient_or_thread}
        finally:
            try:
                page.clear_indicator()
            except Exception:
                pass
            if opened_new:
                try:
                    page.close()
                except Exception:
                    pass

    def run_due_scheduled_posts(self, *, dry_run: bool = True) -> dict[str, Any]:
        """Inspect or publish due `local_queue` scheduled posts whose `schedule_at <= now`."""
        now = dt.datetime.now(dt.timezone.utc)
        scheduled = self.vault.list_scheduled_posts(status="scheduled", schedule_mode="local_queue", limit=200)
        due: list[dict[str, Any]] = []
        for item in scheduled:
            raw_at = str(item.get("schedule_at") or "").strip()
            try:
                when = dt.datetime.fromisoformat(raw_at.replace("Z", "+00:00"))
                if when.tzinfo is None:
                    when = when.replace(tzinfo=dt.timezone.utc)
            except Exception:
                continue
            if when <= now:
                due.append(item)

        if dry_run:
            return {"status": "dry_run_due_check", "due_count": len(due), "due": due}

        results: list[dict[str, Any]] = []
        for item in due:
            sid = item["schedule_id"]
            try:
                media = item.get("media_paths") or []
                is_video = any(str(p).lower().endswith((".mp4", ".mov", ".webm")) for p in media)
                if is_video:
                    res = self.upload_video_post(
                        video_path=media[0],
                        body=item["body"],
                        thread_replies=item.get("thread_items") or [],
                        dry_run=False,
                        confirm=True,
                    )
                elif item.get("thread_items"):
                    res = self.publish_thread(
                        posts=[item["body"], *(item.get("thread_items") or [])],
                        dry_run=False,
                        confirm=True,
                    )
                else:
                    res = self.publish_post(
                        body=item["body"],
                        media_paths=media,
                        alt_texts=item.get("alt_texts") or [],
                        reply_to_url=item.get("reply_to_url") or "",
                        quote_url=item.get("quote_url") or "",
                        dry_run=False,
                        confirm=True,
                    )
                ok = res.get("status") == "published"
                self.vault.update_scheduled_post_status(sid, "published" if ok else "failed", res)
                results.append({"schedule_id": sid, "result": res})
            except Exception as exc:
                self.vault.update_scheduled_post_status(sid, "failed", {"error": str(exc)})
                results.append({"schedule_id": sid, "error": str(exc)})

        return {"status": "executed", "processed": len(results), "results": results}
