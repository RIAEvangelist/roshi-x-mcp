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

    def _resolve_browser_target(
        self,
        *,
        account_id: str = "",
        browser_id: str | None = None,
        profile_directory: str | None = None,
    ) -> tuple[str | None, str | None]:
        """Resolve browser_id and profile_directory from an explicit target or connected vault account."""
        bid = browser_id
        pdir = profile_directory
        if bid and pdir:
            return bid, pdir
        try:
            accounts = self.vault.list_accounts()
        except Exception:
            accounts = []
        acct_key = (account_id or "").strip().lower()
        chosen: dict[str, Any] | None = None
        if acct_key:
            for a in accounts:
                if str(a.get("account_id") or "").strip().lower() == acct_key and a.get("profile_directory"):
                    chosen = a
                    break
        if chosen is None and not pdir:
            for a in accounts:
                if (
                    str(a.get("auth_mode") or "").lower() == "twin_bridge"
                    and str(a.get("status") or "").lower() == "connected"
                    and a.get("profile_directory")
                ):
                    chosen = a
                    break
        if chosen:
            if not pdir:
                pdir = str(chosen.get("profile_directory") or "") or None
            if not bid:
                bid = str(chosen.get("browser") or "") or None
        return bid, pdir

    def _scoped_selector(self, page: Any, selector: str) -> str:
        """Prefer the active X compose modal `[role=\"dialog\"]` when mounted."""
        scoped = f'[role="dialog"] {selector}'
        try:
            if page.locator(scoped).count() > 0:
                return scoped
        except Exception:
            pass
        return selector

    def _post_button_selector(self, page: Any) -> str:
        """Return the active Post / Post all button selector (never matching disabled background inline button)."""
        for candidate in (
            '[role="dialog"] [data-testid="tweetButton"]',
            '[data-testid="tweetButton"]',
            '[data-testid="tweetButtonInline"]',
        ):
            try:
                if page.locator(candidate).count() > 0:
                    return candidate
            except Exception:
                pass
        return '[data-testid="tweetButton"]'

    def _wait_for_publish_confirmation(self, page: Any, *, had_dialog: bool, timeout_sec: float = 45.0) -> dict[str, Any]:
        """Poll until X confirms post submission (toast, route change, or modal close) and capture post URL if shown."""
        deadline = time.monotonic() + max(10.0, float(timeout_sec))
        last_st: dict[str, Any] = {}
        while time.monotonic() < deadline:
            st = page.evaluate(
                """(hadDialog) => {
                  const toast = document.querySelector('[data-testid="toast"]');
                  const toastText = toast ? (toast.innerText || '') : '';
                  const viewLink = toast ? toast.querySelector('a[href*="/status/"]')?.getAttribute('href') : '';
                  const hasDialogTa = !!document.querySelector('[role="dialog"] [data-testid="tweetTextarea_0"]');
                  const dialogText = (document.querySelector('[role="dialog"]')?.innerText || '').slice(0, 500);
                  const alerts = Array.from(document.querySelectorAll('[role="alert"]')).map(a => a.innerText).filter(Boolean);
                  const url = location.href;
                  const sentByToast = /your (post|posts|reply|thread) (was|were) sent/i.test(toastText);
                  const sentByNav = !url.includes('/compose/post') && (!hadDialog || !hasDialogTa);
                  const sentByClose = hadDialog && !hasDialogTa;
                  return {
                    confirmed: sentByToast || sentByNav || sentByClose,
                    sentByToast,
                    toastText,
                    dialogText,
                    alerts,
                    netLog: (window.__xPublishNet || []).slice(-10),
                    viewLink: viewLink || '',
                    url,
                  };
                }""",
                had_dialog,
            ) or {}
            last_st = st
            if st.get("confirmed"):
                if not st.get("viewLink"):
                    time.sleep(2.0)
                    extra = page.evaluate(
                        """() => {
                          const a = document.querySelector('[data-testid="toast"] a[href*="/status/"]');
                          return a ? (a.getAttribute('href') || '') : '';
                        }"""
                    )
                    if extra:
                        st["viewLink"] = extra
                href = str(st.get("viewLink") or "")
                if href and not href.startswith("http"):
                    href = f"https://x.com{href}"
                return {"confirmed": True, "post_url": href}
            time.sleep(1.5)
        return {
            "confirmed": False,
            "post_url": "",
            "toast_text": last_st.get("toastText", ""),
            "dialog_text": last_st.get("dialogText", ""),
            "alerts": last_st.get("alerts", []),
            "net_log": last_st.get("netLog", []),
            "url": last_st.get("url", ""),
        }

    def _disarm_beforeunload(self, client: TwinBridgeClient, page: Any) -> None:
        """Strip all window/document beforeunload listeners so closing a tab NEVER triggers Chrome's 'Leave site?' popup."""
        js = """(() => {
          try {
            window.onbeforeunload = null;
            Object.defineProperty(window, 'onbeforeunload', {
              configurable: true,
              get() { return null; },
              set(_) {},
            });
          } catch (_) {}
          try {
            if (!window.__roshiBeforeUnloadPatched) {
              window.__roshiBeforeUnloadPatched = true;
              const origAdd = EventTarget.prototype.addEventListener;
              EventTarget.prototype.addEventListener = function(type, listener, options) {
                if (String(type || '').toLowerCase() === 'beforeunload') return;
                return origAdd.call(this, type, listener, options);
              };
            }
          } catch (_) {}
          try {
            if (typeof getEventListeners === 'function') {
              for (const target of [window, document]) {
                const map = getEventListeners(target) || {};
                for (const l of (map.beforeunload || [])) {
                  try { target.removeEventListener('beforeunload', l.listener, l.useCapture); } catch (_) {}
                }
              }
            }
          } catch (_) {}
          return true;
        })()"""
        try:
            client.dispatch(
                "cdp.command",
                {
                    "tabId": page.tab_id,
                    "method": "Runtime.evaluate",
                    "params": {
                        "expression": js,
                        "includeCommandLineAPI": True,
                        "returnByValue": True,
                    },
                },
                timeout=8.0,
            )
        except Exception:
            try:
                page.evaluate("() => { window.onbeforeunload = null; return true; }")
            except Exception:
                pass

    def _enable_silent_background_mode(self, client: TwinBridgeClient, page: Any) -> bool:
        """Keep a background tab active for Draft.js/video without activating the tab or focusing Chrome."""
        emulated = False
        try:
            client.dispatch(
                "cdp.command",
                {
                    "tabId": page.tab_id,
                    "method": "Emulation.setFocusEmulationEnabled",
                    "params": {"enabled": True},
                },
                timeout=8.0,
            )
            emulated = True
        except Exception:
            pass
        try:
            client.dispatch(
                "cdp.command",
                {
                    "tabId": page.tab_id,
                    "method": "Page.setWebLifecycleState",
                    "params": {"state": "active"},
                },
                timeout=5.0,
            )
        except Exception:
            pass
        try:
            page.evaluate(
                """() => {
                  try {
                    Object.defineProperty(document, 'hidden', { configurable: true, get: () => false });
                    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
                  } catch (_) {}
                  return true;
                }"""
            )
        except Exception:
            pass
        self._disarm_beforeunload(client, page)
        return emulated

    def _safe_close_page(
        self,
        client: TwinBridgeClient,
        page: Any,
        *,
        opened_new: bool,
        had_focus_emulation: bool = False,
    ) -> None:
        """Disarm beforeunload, release focus emulation & indicator, and silently close newly opened tabs."""
        if opened_new:
            self._disarm_beforeunload(client, page)
        if had_focus_emulation:
            try:
                client.dispatch(
                    "cdp.command",
                    {
                        "tabId": page.tab_id,
                        "method": "Emulation.setFocusEmulationEnabled",
                        "params": {"enabled": False},
                    },
                    timeout=5.0,
                )
            except Exception:
                pass
        try:
            page.clear_indicator()
        except Exception:
            pass
        if opened_new:
            try:
                page.close()
            except Exception:
                pass

    def _wait_for_post_button_enabled(self, page: Any, *, timeout_sec: float = 8.0) -> tuple[str, dict[str, Any]]:
        """Wait briefly for X's Post / Post all button to become enabled and return (selector, state)."""
        deadline = time.monotonic() + max(1.0, float(timeout_sec))
        btn_sel = self._post_button_selector(page)
        last: dict[str, Any] = {}
        while time.monotonic() < deadline:
            btn_sel = self._post_button_selector(page)
            last = page.evaluate(
                """(btnSel) => {
                  const btn = document.querySelector(btnSel);
                  return {
                    btnSel,
                    btnText: btn ? btn.innerText : '',
                    disabled: !btn || btn.disabled || btn.getAttribute('aria-disabled') === 'true',
                    dialogText: (document.querySelector('[role="dialog"]')?.innerText || '').slice(0, 500),
                  };
                }""",
                btn_sel,
            ) or {}
            if not last.get("disabled"):
                return btn_sel, last
            time.sleep(0.4)
        return btn_sel, last

    def _insert_composer_text(self, client: TwinBridgeClient, page: Any, selector: str, text: str) -> None:
        """Focus an X Draft.js composer box in a background tab and reliably insert text (preserving newlines)."""
        if not text:
            return
        box = page.locator(selector)
        box.wait_for(state="visible", timeout=8_000)

        def _focus_editor() -> bool:
            return bool(
                page.evaluate(
                    """(sel) => {
                      const root = document.querySelector(sel);
                      if (!root) return false;
                      const editable = root.matches('[contenteditable="true"]')
                        ? root
                        : (root.querySelector('[contenteditable="true"]') || root);
                      try { editable.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (_) {}
                      try { editable.focus(); } catch (_) {}
                      try { editable.click(); } catch (_) {}
                      try {
                        const range = document.createRange();
                        range.selectNodeContents(editable);
                        range.collapse(false);
                        const s = window.getSelection();
                        if (s) { s.removeAllRanges(); s.addRange(range); }
                      } catch (_) {}
                      return true;
                    }""",
                    selector,
                )
            )

        def _read_text() -> str:
            return str(
                page.evaluate(
                    """(sel) => {
                      const root = document.querySelector(sel);
                      return root ? (root.innerText || '').trim() : '';
                    }""",
                    selector,
                )
                or ""
            )

        _focus_editor()
        time.sleep(0.25)
        try:
            client.dispatch(
                "cdp.command",
                {"tabId": page.tab_id, "method": "Input.insertText", "params": {"text": text}},
            )
        except Exception:
            pass
        time.sleep(0.35)

        if _read_text():
            return

        # Fallback 1: synthetic ClipboardEvent paste (Draft.js handles paste natively even in hidden tabs)
        _focus_editor()
        time.sleep(0.15)
        page.evaluate(
            """({ sel, text }) => {
              const root = document.querySelector(sel);
              if (!root) return false;
              const editable = root.matches('[contenteditable="true"]')
                ? root
                : (root.querySelector('[contenteditable="true"]') || root);
              editable.focus();
              try {
                const dt = new DataTransfer();
                dt.setData('text/plain', text);
                const evt = new ClipboardEvent('paste', {
                  bubbles: true,
                  cancelable: true,
                  clipboardData: dt,
                });
                editable.dispatchEvent(evt);
                return true;
              } catch (_) {
                return false;
              }
            }""",
            {"sel": selector, "text": text},
        )
        time.sleep(0.35)
        if _read_text():
            return

        # Fallback 2: click via locator + execCommand insertText
        try:
            box.click()
        except Exception:
            pass
        time.sleep(0.2)
        page.evaluate(
            """({ sel, text }) => {
              const root = document.querySelector(sel);
              if (!root) return false;
              const editable = root.matches('[contenteditable="true"]')
                ? root
                : (root.querySelector('[contenteditable="true"]') || root);
              editable.focus();
              try { return document.execCommand('insertText', false, text); } catch (_) { return false; }
            }""",
            {"sel": selector, "text": text},
        )
        time.sleep(0.35)
        if not _read_text():
            raise RuntimeError(f"Failed to insert text into X composer box {selector!r} (box remained empty).")

    def _acquire_client(
        self,
        url: str = "https://x.com/home",
        *,
        account_id: str = "",
        browser_id: str | None = None,
        profile_directory: str | None = None,
        account_hint: str | None = None,
        wake_if_closed: bool = True,
    ) -> tuple[TwinBridgeClient, dict[str, Any]]:
        resolved_bid, resolved_pdir = self._resolve_browser_target(
            account_id=account_id,
            browser_id=browser_id,
            profile_directory=profile_directory,
        )
        session = ensure_twin_bridge_session(
            url,
            browser_id=resolved_bid,
            profile_directory=resolved_pdir,
            account_hint=account_hint,
            mcp_id=SERVICE_ID,
            wake_if_closed=wake_if_closed,
            raise_if_installed=True,
        )
        if session is None:
            raise RuntimeError(
                "TWiN's Bridge MV3 is not currently connected for the target browser profile "
                f"({resolved_bid or 'chrome'} / {resolved_pdir or 'Default'}). "
                "Open that browser profile (with TWiN's Bridge active) and retry."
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
        account_id: str = "",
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
        client, session = self._acquire_client(
            target_url,
            account_id=account_id,
            browser_id=browser_id,
            profile_directory=profile_directory,
            wake_if_closed=False,
        )
        prefixes = ["https://x.com/compose/post"] if not reply_to_url.strip() else [target_url, "https://x.com/"]
        ctx, page, opened_new = client.open_context_and_page(
            target_url,
            match_prefixes=prefixes,
            activate=False,
            focus_window=False,
            service_name=SERVICE_NAME,
            status_text="Publishing X post",
        )
        had_focus = False
        try:
            page.locator('[data-testid="tweetTextarea_0"]').wait_for(state="visible", timeout=10_000)
            had_focus = self._enable_silent_background_mode(client, page)
            time.sleep(0.5)
            self._insert_composer_text(client, page, self._scoped_selector(page, '[data-testid="tweetTextarea_0"]'), text)
            if resolved_media:
                file_input = page.locator(self._scoped_selector(page, 'input[data-testid="fileInput"]'))
                file_input.set_input_files(resolved_media)
                time.sleep(2.5)
            btn_sel, pre_click = self._wait_for_post_button_enabled(page, timeout_sec=8.0)
            if pre_click.get("disabled"):
                return {
                    "status": "post_button_disabled",
                    "char_count": len(text),
                    "media_count": len(resolved_media),
                    "pre_click": pre_click,
                }
            had_dialog = btn_sel.startswith('[role="dialog"]')
            page.locator(btn_sel).click()
            conf = self._wait_for_publish_confirmation(page, had_dialog=had_dialog)
            if not conf.get("confirmed"):
                return {"status": "publish_unconfirmed", "char_count": len(text), "media_count": len(resolved_media), "pre_click": pre_click}
            pid = f"live-{int(time.time())}"
            self.vault.upsert_post(
                post_id=pid,
                surface="posts",
                body=text,
                post_url=conf.get("post_url", ""),
                posted_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                media=resolved_media,
                meta={"source": "twin_bridge_publish", "profile": session.get("profile_directory")},
            )
            self.vault.log_audit("publish_x_post", {"post_id": pid, "post_url": conf.get("post_url", ""), "char_count": len(text), "media_count": len(resolved_media)})
            return {"status": "published", "post_id": pid, "post_url": conf.get("post_url", ""), "char_count": len(text), "media_count": len(resolved_media)}
        finally:
            self._safe_close_page(client, page, opened_new=opened_new, had_focus_emulation=had_focus)

    def publish_thread(
        self,
        *,
        posts: list[str],
        media_per_post: list[list[str]] | None = None,
        schedule_at: str = "",
        schedule_mode: str = "local_queue",
        account_id: str = "",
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

        client, session = self._acquire_client(
            "https://x.com/compose/post",
            account_id=account_id,
            browser_id=browser_id,
            profile_directory=profile_directory,
            wake_if_closed=False,
        )
        ctx, page, opened_new = client.open_context_and_page(
            "https://x.com/compose/post",
            match_prefixes=["https://x.com/compose/post"],
            activate=False,
            focus_window=False,
            service_name=SERVICE_NAME,
            status_text=f"Publishing {len(cleaned)}-post X thread",
        )
        had_focus = False
        try:
            page.locator('[data-testid="tweetTextarea_0"]').wait_for(state="visible", timeout=10_000)
            had_focus = self._enable_silent_background_mode(client, page)
            time.sleep(0.5)
            for idx, text in enumerate(cleaned):
                if idx > 0:
                    page.locator(self._scoped_selector(page, '[data-testid="addButton"]')).click()
                    time.sleep(0.5)
                self._insert_composer_text(client, page, self._scoped_selector(page, f'[data-testid="tweetTextarea_{idx}"]'), text)
                if media_per_post and idx < len(media_per_post) and media_per_post[idx]:
                    valid = [str(Path(p).expanduser().resolve()) for p in media_per_post[idx] if Path(p).expanduser().is_file()]
                    if valid:
                        page.locator(self._scoped_selector(page, 'input[data-testid="fileInput"]')).set_input_files(valid)
                        time.sleep(2.0)
            btn_sel, pre_click = self._wait_for_post_button_enabled(page, timeout_sec=8.0)
            if pre_click.get("disabled"):
                return {"status": "post_button_disabled", "post_count": len(cleaned), "pre_click": pre_click}
            had_dialog = btn_sel.startswith('[role="dialog"]')
            page.locator(btn_sel).click()
            conf = self._wait_for_publish_confirmation(page, had_dialog=had_dialog)
            if not conf.get("confirmed"):
                return {"status": "publish_unconfirmed", "post_count": len(cleaned), "pre_click": pre_click}
            tid = f"thread-{int(time.time())}"
            self.vault.upsert_post(
                post_id=tid,
                surface="threads",
                body=cleaned[0],
                post_url=conf.get("post_url", ""),
                thread_id=tid,
                posted_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                meta={"thread_posts": cleaned, "source": "twin_bridge_publish"},
            )
            self.vault.log_audit("publish_x_thread", {"thread_id": tid, "post_url": conf.get("post_url", ""), "post_count": len(cleaned)})
            return {"status": "published", "thread_id": tid, "post_url": conf.get("post_url", ""), "post_count": len(cleaned)}
        finally:
            self._safe_close_page(client, page, opened_new=opened_new, had_focus_emulation=had_focus)

    def upload_video_post(
        self,
        *,
        video_path: str,
        body: str = "",
        thread_replies: list[str] | None = None,
        schedule_at: str = "",
        schedule_mode: str = "local_queue",
        upload_timeout_sec: int = 240,
        account_id: str = "",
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

        client, session = self._acquire_client(
            "https://x.com/compose/post",
            account_id=account_id,
            browser_id=browser_id,
            profile_directory=profile_directory,
            wake_if_closed=False,
        )
        ctx, page, opened_new = client.open_context_and_page(
            "https://x.com/compose/post",
            match_prefixes=["https://x.com/compose/post"],
            activate=False,
            focus_window=False,
            service_name=SERVICE_NAME,
            status_text=f"Uploading X video ({size_mb} MB)",
        )
        had_focus = False
        try:
            page.locator('[data-testid="tweetTextarea_0"]').wait_for(state="visible", timeout=10_000)
            had_focus = self._enable_silent_background_mode(client, page)
            time.sleep(0.5)
            page.evaluate(
                """() => {
                  window.__xPublishNet = [];
                  const origFetch = window.fetch;
                  window.fetch = async (...args) => {
                    const u = typeof args[0] === 'string' ? args[0] : (args[0]?.url || '');
                    const resp = await origFetch(...args);
                    if (u.includes('CreateTweet') || u.includes('upload.x.com') || u.includes('media')) {
                      let body = '';
                      try { body = (await resp.clone().text()).slice(0, 250); } catch (_) {}
                      window.__xPublishNet.push({ kind: 'fetch', status: resp.status, url: u.slice(0, 120), body });
                    }
                    return resp;
                  };
                  const origOpen = XMLHttpRequest.prototype.open;
                  XMLHttpRequest.prototype.open = function(m, u) {
                    this.__xu = String(u || '');
                    return origOpen.apply(this, arguments);
                  };
                  const origSend = XMLHttpRequest.prototype.send;
                  XMLHttpRequest.prototype.send = function(b) {
                    if (this.__xu && (this.__xu.includes('CreateTweet') || this.__xu.includes('upload.x.com') || this.__xu.includes('media'))) {
                      this.addEventListener('loadend', () => {
                        window.__xPublishNet.push({ kind: 'xhr', status: this.status, url: this.__xu.slice(0, 120), body: String(this.responseText || '').slice(0, 250) });
                      });
                    }
                    return origSend.apply(this, arguments);
                  };
                }"""
            )
            page.locator(self._scoped_selector(page, 'input[data-testid="fileInput"]')).set_input_files([str(vpath)])
            time.sleep(1.5)
            if text:
                self._insert_composer_text(client, page, self._scoped_selector(page, '[data-testid="tweetTextarea_0"]'), text)

            # Poll until X attaches & finishes uploading/processing the video and enables the Post button.
            # Keep everything 100% silent in the background tab (no activate=True / focus stealing);
            # gently nudge background <video> metadata decoding via preload/load + offscreen frame tick if needed.
            start_ts = time.monotonic()
            deadline = start_ts + max(30, int(upload_timeout_sec))
            ready = False
            attached = False
            compositor_nudged = False
            while time.monotonic() < deadline:
                btn_sel = self._post_button_selector(page)
                state = page.evaluate(
                    """(btnSel) => {
                      const btn = document.querySelector(btnSel);
                      const disabled = !btn || btn.disabled || btn.getAttribute('aria-disabled') === 'true';
                      const scope = btn ? (btn.closest('[role="dialog"]') || btn.closest('main') || document.body) : document.body;
                      const txt = scope.innerText || '';
                      const uploading = /Uploading\\s*\\(\\d+%\\)|Processing/i.test(txt);
                      const hasAttachment = !!(scope.querySelector('[data-testid="attachments"]') || document.querySelector('[role="dialog"] [data-testid="attachments"]'));
                      let stalledVideo = false;
                      for (const v of document.querySelectorAll('video')) {
                        if (v.readyState === 0) {
                          stalledVideo = true;
                          try { v.preload = 'auto'; v.muted = true; v.load(); } catch (_) {}
                        }
                      }
                      const netCount = (window.__xPublishNet || []).length;
                      return { disabled, uploading, hasAttachment, stalledVideo, netCount };
                    }""",
                    btn_sel,
                ) or {}
                if state.get("hasAttachment") or state.get("uploading") or int(state.get("netCount") or 0) > 0:
                    attached = True
                elapsed = time.monotonic() - start_ts
                if not attached and state.get("stalledVideo") and elapsed > 4.0 and not compositor_nudged:
                    compositor_nudged = True
                    try:
                        # Offscreen screenshot ticks Blink's compositor for hidden tabs without focusing Chrome
                        client.dispatch(
                            "cdp.command",
                            {
                                "tabId": page.tab_id,
                                "method": "Page.captureScreenshot",
                                "params": {"format": "jpeg", "quality": 10},
                            },
                            timeout=6.0,
                        )
                    except Exception:
                        pass
                if not attached and elapsed > 30.0:
                    break
                if attached and not state.get("disabled") and not state.get("uploading"):
                    ready = True
                    break
                time.sleep(2.0)

            if not ready:
                return {"status": "upload_timeout" if attached else "video_attach_failed", "video_path": str(vpath), "size_mb": size_mb}

            for idx, rtext in enumerate(replies, start=1):
                page.locator(self._scoped_selector(page, '[data-testid="addButton"]')).click()
                time.sleep(0.5)
                self._insert_composer_text(client, page, self._scoped_selector(page, f'[data-testid="tweetTextarea_{idx}"]'), rtext)

            btn_sel, pre_click = self._wait_for_post_button_enabled(page, timeout_sec=8.0)
            if pre_click.get("disabled"):
                return {
                    "status": "post_button_disabled",
                    "video_path": str(vpath),
                    "size_mb": size_mb,
                    "pre_click": pre_click,
                }
            had_dialog = btn_sel.startswith('[role="dialog"]')
            page.locator(btn_sel).click()
            conf = self._wait_for_publish_confirmation(page, had_dialog=had_dialog, timeout_sec=60.0)
            if not conf.get("confirmed"):
                return {
                    "status": "publish_unconfirmed",
                    "video_path": str(vpath),
                    "size_mb": size_mb,
                    "pre_click": pre_click,
                    **{k: v for k, v in conf.items() if k != "confirmed"},
                }
            pid = f"vid-{int(time.time())}"
            self.vault.upsert_post(
                post_id=pid,
                surface="posts",
                body=text,
                post_url=conf.get("post_url", ""),
                media=[str(vpath)],
                posted_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                meta={"size_mb": size_mb, "thread_replies": replies, "source": "twin_bridge_video"},
            )
            self.vault.log_audit("upload_x_video_post", {"post_id": pid, "post_url": conf.get("post_url", ""), "video": vpath.name, "size_mb": size_mb})
            return {"status": "published", "post_id": pid, "post_url": conf.get("post_url", ""), "video_path": str(vpath), "size_mb": size_mb}
        finally:
            self._safe_close_page(client, page, opened_new=opened_new, had_focus_emulation=had_focus)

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
        client, _ = self._acquire_client(target_url, browser_id=browser_id, profile_directory=profile_directory, wake_if_closed=False)
        ctx, page, opened_new = client.open_context_and_page(
            target_url,
            match_prefixes=["https://x.com/messages"],
            activate=False,
            focus_window=False,
            service_name=SERVICE_NAME,
            status_text="Sending X Direct Message",
        )
        had_focus = False
        try:
            had_focus = self._enable_silent_background_mode(client, page)
            time.sleep(2.0)
            box = page.locator('[data-testid="dmComposerTextInput"]')
            box.click()
            box.fill(text)
            page.locator('[data-testid="dmComposerSendButton"]').click()
            time.sleep(1.2)
            self.vault.log_audit("send_x_dm", {"target": recipient_or_thread})
            return {"status": "sent", "recipient_or_thread": recipient_or_thread}
        finally:
            self._safe_close_page(client, page, opened_new=opened_new, had_focus_emulation=had_focus)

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
                acct_id = str(item.get("account_id") or "")
                bid, pdir = self._resolve_browser_target(account_id=acct_id)
                media = item.get("media_paths") or []
                is_video = any(str(p).lower().endswith((".mp4", ".mov", ".webm")) for p in media)
                if is_video:
                    res = self.upload_video_post(
                        video_path=media[0],
                        body=item["body"],
                        thread_replies=item.get("thread_items") or [],
                        upload_timeout_sec=600,
                        account_id=acct_id,
                        browser_id=bid,
                        profile_directory=pdir,
                        dry_run=False,
                        confirm=True,
                    )
                elif item.get("thread_items"):
                    res = self.publish_thread(
                        posts=[item["body"], *(item.get("thread_items") or [])],
                        account_id=acct_id,
                        browser_id=bid,
                        profile_directory=pdir,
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
                        account_id=acct_id,
                        browser_id=bid,
                        profile_directory=pdir,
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
