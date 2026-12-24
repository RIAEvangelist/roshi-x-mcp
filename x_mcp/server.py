"""Roshi's X MCP — FastMCP Server (stdio & Streamable HTTP).

100% local-first X (Twitter) MCP powered by TWiN's Bridge MV3, covering Home Timeline,
Posts & Threads, Native Video Uploads, Direct Messages, Notifications & Mentions, Bookmarks,
Lists, Profile & Analytics, Recurring Series Cadence Engine, DPAPI-encrypted Official X API v2,
Offline X Data Archive ZIP/JS importer, SHA-256 SQLite FTS5 vault, and Studio Dashboard.
"""

from __future__ import annotations

import json
import sys
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # pragma: no cover - mcp 1.x fallback
    from mcp.server.fastmcp import FastMCP

from . import CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID, SERVICE_NAME, SUPPORTED_SURFACES, __version__
from .cadence import plan_and_enqueue_cadence, validate_x_item
from .config import get_service_root
from .desktop_app import open_dashboard_window
from .hosting import disable_intranet, enable_intranet, get_hosting_status, rotate_token
from .importers import import_x_archive
from .live_browser import XBrowserController, get_browser_diagnostics
from .policy import load_policy, save_policy
from .process_identity import apply_current_process_identity
from .roshi_ecosystem import (
    ensure_service_started_via_server_manager,
    get_ecosystem_status,
    register_with_server_manager,
)
from .vault import XVault
from .x_api import XApiV2Client, store_api_credentials

mcp = FastMCP(
    name=SERVICE_ID,
    instructions=(
        "Roshi's X MCP — 100% local X (Twitter) integration powered by TWiN's Bridge MV3. "
        "Covers Home Timeline, Posts & Threads, Native Video Uploads, Direct Messages, "
        "Notifications, Bookmarks, Lists, Profile & Analytics, Recurring Content Cadences, "
        "optional Official X API v2, and Offline X Archive ZIP/JS import. "
        "ALWAYS preview outbound posts, threads, video uploads, DMs, or cadence enqueues with "
        "dry_run=True first and confirm exact copy, media, target, and schedule with the user "
        "before passing dry_run=False, confirm=True. Never leak OAuth tokens, passwords, or "
        "`auth_token`/`ct0` session cookies, and never automate spam or fake engagement."
    ),
)

_VAULT = XVault()
_BROWSER = XBrowserController(vault=_VAULT)
_API = XApiV2Client(vault=_VAULT)


def _json(data: Any) -> str:
    return json.dumps(data, indent=2, default=str)


@mcp.tool()
def x_doctor() -> str:
    """Inspect Roshi's X MCP health, TWiN's Bridge readiness, vault counts, privacy policy, and Roshi ecosystem status."""
    return _json(
        {
            "service_id": SERVICE_ID,
            "service_name": SERVICE_NAME,
            "version": __version__,
            "canonical_url": f"{CANONICAL_URL}/",
            "supported_surfaces": list(SUPPORTED_SURFACES),
            "storage_root": str(get_service_root()),
            "vault": _VAULT.get_stats(),
            "hosting": get_hosting_status(),
            "browser": get_browser_diagnostics(),
            "ecosystem": get_ecosystem_status(),
            "policy": load_policy().to_dict(),
        }
    )


@mcp.tool()
def list_accounts() -> str:
    """List connected X accounts (TWiN's Bridge browser sessions, Official X API v2, and offline archives)."""
    return _json({"accounts": _VAULT.list_accounts()})


@mcp.tool()
def connect_x_browser(
    surface: str = "home",
    browser_id: str | None = None,
    profile_directory: str | None = None,
    account_hint: str | None = None,
) -> str:
    """Connect to your signed-in X (`x.com`) session via TWiN's Bridge MV3 (zero CDP prompts, zero browser freeze)."""
    return _json(
        _BROWSER.connect_session(
            surface=surface,
            browser_id=browser_id,
            profile_directory=profile_directory,
            account_hint=account_hint,
        )
    )


@mcp.tool()
def sync_x_surface(
    surface: str = "home",
    limit: int = 25,
    target_url: str = "",
    browser_id: str | None = None,
    profile_directory: str | None = None,
) -> str:
    """Sync live X data via TWiN's Bridge into the local SHA-256 FTS5 vault (surface: home|posts|threads|messages|notifications|bookmarks|lists|profile|analytics)."""
    return _json(
        _BROWSER.sync_surface(
            surface=surface,
            limit=limit,
            target_url=target_url,
            browser_id=browser_id,
            profile_directory=profile_directory,
        )
    )


@mcp.tool()
def store_x_api_credentials(
    account_id: str,
    access_token: str = "",
    bearer_token: str = "",
    refresh_token: str = "",
    client_id: str = "",
    user_id: str = "",
    display_name: str = "",
    handle: str = "",
) -> str:
    """Encrypt (DPAPI/PBKDF2) and store official X API v2 OAuth2/Bearer credentials locally."""
    return _json(
        store_api_credentials(
            account_id=account_id,
            access_token=access_token,
            bearer_token=bearer_token,
            refresh_token=refresh_token,
            client_id=client_id,
            user_id=user_id,
            display_name=display_name,
            handle=handle,
            vault=_VAULT,
        )
    )


@mcp.tool()
def verify_x_api_account(account_id: str) -> str:
    """Verify stored official X API v2 credentials against `/2/users/me`."""
    return _json(_API.verify_account(account_id))


@mcp.tool()
def search_x_vault(
    query: str,
    surface: str | None = None,
    item_type: str | None = None,
    limit: int = 30,
) -> str:
    """Full-text FTS5 search across locally vaulted X posts, threads, DMs, bookmarks, notifications, lists, and profiles."""
    return _json(
        {
            "query": query,
            "results": _VAULT.search(query, surface=surface, item_type=item_type, limit=limit),
        }
    )


@mcp.tool()
def list_posts(surface: str | None = None, account_id: str | None = None, limit: int = 50) -> str:
    """List vaulted X posts and timeline captures."""
    return _json({"posts": _VAULT.list_posts(surface=surface, account_id=account_id, limit=limit)})


@mcp.tool()
def list_conversations(account_id: str | None = None, limit: int = 50) -> str:
    """List vaulted X Direct Message conversations."""
    return _json({"conversations": _VAULT.list_conversations(account_id=account_id, limit=limit)})


@mcp.tool()
def get_conversation_messages(conversation_id: str, limit: int = 100) -> str:
    """Read messages inside a vaulted X Direct Message thread."""
    return _json({"conversation_id": conversation_id, "messages": _VAULT.get_messages(conversation_id, limit=limit)})


@mcp.tool()
def list_notifications(unread_only: bool = False, limit: int = 50) -> str:
    """List vaulted X notifications and mentions."""
    return _json({"notifications": _VAULT.list_notifications(unread_only=unread_only, limit=limit)})


@mcp.tool()
def list_bookmarks(kind: str | None = None, limit: int = 50) -> str:
    """List vaulted X bookmarks and likes."""
    return _json({"bookmarks": _VAULT.list_bookmarks(kind=kind, limit=limit)})


@mcp.tool()
def list_x_lists(limit: int = 50) -> str:
    """List vaulted X Lists."""
    return _json({"lists": _VAULT.list_x_lists(limit=limit)})


@mcp.tool()
def get_analytics_summary(limit: int = 50) -> str:
    """Read captured X Creator analytics snapshots."""
    return _json({"insights": _VAULT.list_insights(limit=limit)})


@mcp.tool()
def publish_x_post(
    body: str,
    mode: str = "browser",
    account_id: str = "",
    media_paths: list[str] | None = None,
    alt_texts: list[str] | None = None,
    reply_to_url: str = "",
    quote_url: str = "",
    schedule_at: str = "",
    schedule_mode: str = "local_queue",
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Publish or schedule an X post via TWiN's Bridge ('browser') or Official X API v2 ('x_api_v2').
    ALWAYS defaults to dry_run=True preview; requires dry_run=False and confirm=True."""
    if mode.strip().lower() == "x_api_v2":
        if not account_id:
            raise ValueError("account_id is required for mode='x_api_v2'.")
        return _json(
            _API.publish_post(
                account_id=account_id,
                body=body,
                reply_to_post_id=reply_to_url,
                quote_post_id=quote_url,
                dry_run=dry_run,
                confirm=confirm,
            )
        )
    return _json(
        _BROWSER.publish_post(
            body=body,
            media_paths=media_paths,
            alt_texts=alt_texts,
            reply_to_url=reply_to_url,
            quote_url=quote_url,
            schedule_at=schedule_at,
            schedule_mode=schedule_mode,
            dry_run=dry_run,
            confirm=confirm,
        )
    )


@mcp.tool()
def publish_x_thread(
    posts: list[str],
    media_per_post: list[list[str]] | None = None,
    schedule_at: str = "",
    schedule_mode: str = "local_queue",
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Publish or schedule a multi-post X thread via TWiN's Bridge. ALWAYS defaults to dry_run=True preview; requires dry_run=False, confirm=True."""
    return _json(
        _BROWSER.publish_thread(
            posts=posts,
            media_per_post=media_per_post,
            schedule_at=schedule_at,
            schedule_mode=schedule_mode,
            dry_run=dry_run,
            confirm=confirm,
        )
    )


@mcp.tool()
def upload_x_video_post(
    video_path: str,
    body: str = "",
    thread_replies: list[str] | None = None,
    schedule_at: str = "",
    schedule_mode: str = "local_queue",
    upload_timeout_sec: int = 240,
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Upload a native X video post (.mp4/.mov) via TWiN's Bridge with upload completion polling, optional follow-up thread replies, and scheduling.
    ALWAYS defaults to dry_run=True preview; requires dry_run=False and confirm=True."""
    return _json(
        _BROWSER.upload_video_post(
            video_path=video_path,
            body=body,
            thread_replies=thread_replies,
            schedule_at=schedule_at,
            schedule_mode=schedule_mode,
            upload_timeout_sec=upload_timeout_sec,
            dry_run=dry_run,
            confirm=confirm,
        )
    )


@mcp.tool()
def send_x_dm(
    recipient_or_thread: str,
    body: str,
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Send an X Direct Message via TWiN's Bridge. ALWAYS defaults to dry_run=True preview; requires dry_run=False and confirm=True."""
    return _json(
        _BROWSER.send_dm(
            recipient_or_thread=recipient_or_thread,
            body=body,
            dry_run=dry_run,
            confirm=confirm,
        )
    )


@mcp.tool()
def manage_scheduled_posts(
    action: str = "list",
    schedule_id: str = "",
    status: str | None = None,
    schedule_mode: str | None = None,
    cadence_id: str | None = None,
    dry_run: bool = True,
) -> str:
    """Manage scheduled X posts (action='list' | 'due' | 'run_due' | 'cancel')."""
    act = action.strip().lower()
    if act == "due":
        return _json(_BROWSER.run_due_scheduled_posts(dry_run=True))
    if act == "run_due":
        return _json(_BROWSER.run_due_scheduled_posts(dry_run=dry_run))
    if act == "cancel":
        if not schedule_id:
            raise ValueError("schedule_id is required for action='cancel'.")
        return _json({"cancelled": _VAULT.cancel_scheduled_post(schedule_id), "schedule_id": schedule_id})
    return _json(
        {
            "scheduled_posts": _VAULT.list_scheduled_posts(
                status=status,
                schedule_mode=schedule_mode,
                cadence_id=cadence_id,
            )
        }
    )


@mcp.tool()
def manage_cadence(
    action: str = "list",
    slug: str = "",
    name: str = "",
    description: str = "",
    account_id: str = "",
    timezone: str = "America/Chicago",
    weekdays: list[str] | None = None,
    post_time_local: str = "09:30",
    schedule_mode: str = "local_queue",
    episode_index: int = 1,
    episode_key: str = "",
    title: str = "",
    body: str = "",
    thread_items: list[str] | None = None,
    media_paths: list[str] | None = None,
    youtube_url: str = "",
    reference_url: str = "",
    start_after_iso: str = "",
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Manage recurring X video/thread publishing cadences (action='list' | 'create_series' | 'add_item' | 'list_items' | 'plan' | 'enqueue').
    'plan' previews exact dates/times safely; 'enqueue' locks slots into scheduled_posts (requires dry_run=False, confirm=True)."""
    act = action.strip().lower()
    if act == "create_series":
        if not slug or not name:
            raise ValueError("slug and name are required for action='create_series'.")
        return _json(
            {
                "series": _VAULT.upsert_cadence_series(
                    slug=slug,
                    name=name,
                    description=description,
                    account_id=account_id,
                    timezone=timezone,
                    weekdays=weekdays or ["tue", "thu"],
                    post_time_local=post_time_local,
                    schedule_mode=schedule_mode,
                )
            }
        )
    if act == "add_item":
        series = _VAULT.get_cadence_series(slug)
        if not series:
            raise ValueError(f"Cadence series {slug!r} not found.")
        key = episode_key.strip() or f"ep-{int(episode_index):02d}"
        item = _VAULT.upsert_cadence_item(
            cadence_id=series["cadence_id"],
            episode_index=episode_index,
            episode_key=key,
            title=title or key,
            body=body,
            thread_items=thread_items or [],
            media_paths=media_paths or [],
            youtube_url=youtube_url,
            reference_url=reference_url,
            status="staged",
        )
        check = validate_x_item({"body": body, "thread_items": thread_items or [], "media_paths": media_paths or []})
        return _json({"item": item, "validation": check})
    if act == "list_items":
        series = _VAULT.get_cadence_series(slug)
        if not series:
            raise ValueError(f"Cadence series {slug!r} not found.")
        return _json({"series": series, "items": _VAULT.list_cadence_items(series["cadence_id"])})
    if act == "plan":
        return _json(
            plan_and_enqueue_cadence(
                _VAULT,
                slug=slug,
                start_after_iso=start_after_iso,
                schedule_mode=schedule_mode,
                dry_run=True,
                confirm=False,
            )
        )
    if act == "enqueue":
        return _json(
            plan_and_enqueue_cadence(
                _VAULT,
                slug=slug,
                start_after_iso=start_after_iso,
                schedule_mode=schedule_mode,
                dry_run=dry_run,
                confirm=confirm,
            )
        )
    return _json({"cadence_series": _VAULT.list_cadence_series()})


@mcp.tool()
def manage_drafts(
    action: str = "list",
    draft_id: str | None = None,
    surface: str = "posts",
    kind: str = "post",
    body: str = "",
    target_label: str = "",
    scheduled_for: str = "",
) -> str:
    """Manage local staged X drafts (action='list' | 'save' | 'delete')."""
    act = action.strip().lower()
    if act == "save":
        return _json(
            {
                "draft": _VAULT.save_draft(
                    surface=surface,
                    kind=kind,
                    body=body,
                    target_label=target_label,
                    scheduled_for=scheduled_for,
                    draft_id=draft_id,
                )
            }
        )
    if act == "delete":
        if not draft_id:
            raise ValueError("draft_id is required for action='delete'.")
        return _json({"deleted": _VAULT.delete_draft(draft_id), "draft_id": draft_id})
    return _json({"drafts": _VAULT.list_drafts()})


@mcp.tool()
def import_x_data_archive(source_path: str, account_id: str = "") -> str:
    """Import an offline X 'Download an archive of your data' ZIP, folder, or `data/*.js` file into the local SHA-256 FTS5 vault."""
    return _json(import_x_archive(_VAULT, source_path, account_id=account_id))


@mcp.tool()
def export_x_archive(surface: str | None = None, label: str = "x-archive") -> str:
    """Export a SHA-256 verified archive bundle (SUMMARY.md, JSON, CSV + MANIFEST_SHA256.json) to `<TWiN/Roshi-MCP>/x/exports/`."""
    return _json(_VAULT.export_archive_bundle(surface=surface, label=label))


@mcp.tool()
def manage_watch_rules(
    action: str = "list",
    rule_id: str | None = None,
    name: str = "",
    surface: str = "all",
    keyword: str = "",
    handle_filter: str = "",
    enabled: bool = True,
    account_id: str = "",
    cadence: bool | dict[str, Any] = False,
    auto_star: bool = False,
    conversation_id: str = "",
    limit: int = 50,
    force: bool = False,
) -> str:
    """Manage local watch rules for X posts, mentions, or DMs (action='list' | 'add' | 'toggle' | 'delete' | 'delta_probe')."""
    act = action.strip().lower()
    if act == "add":
        return _json(
            {
                "rule": _VAULT.add_watch_rule(
                    name=name or f"Watch {keyword or handle_filter}",
                    surface=surface,
                    keyword=keyword,
                    handle_filter=handle_filter,
                    account_id=account_id,
                    cadence=cadence,
                    auto_star=auto_star,
                    conversation_id=conversation_id or None,
                )
            }
        )
    if act == "toggle" and rule_id:
        return _json({"updated": _VAULT.toggle_watch_rule(rule_id, enabled), "rule_id": rule_id})
    if act == "delete" and rule_id:
        return _json({"deleted": _VAULT.delete_watch_rule(rule_id), "rule_id": rule_id})
    if act == "delta_probe":
        return _json(
            _VAULT.delta_probe_vault(
                account_id=account_id or None,
                surface=surface if surface and surface != "all" else None,
                limit=limit,
                force=force,
            )
        )
    return _json({"rules": _VAULT.list_watch_rules()})


@mcp.tool()
def manage_privacy_policy(
    action: str = "get",
    read_only_mode: bool | None = None,
    allowed_surfaces: list[str] | None = None,
    add_ignored_handle: str = "",
    add_ignored_keyword: str = "",
) -> str:
    """Inspect or tighten the local X privacy & safety policy (cannot weaken a CLI-locked policy)."""
    pol = load_policy()
    if action.strip().lower() == "update":
        if read_only_mode is not None:
            pol.read_only_mode = bool(read_only_mode)
        if allowed_surfaces is not None:
            pol.allowed_surfaces = [str(s) for s in allowed_surfaces]
        if add_ignored_handle and add_ignored_handle not in pol.ignored_handles:
            pol.ignored_handles.append(add_ignored_handle.lstrip("@"))
        if add_ignored_keyword and add_ignored_keyword not in pol.ignored_keywords:
            pol.ignored_keywords.append(add_ignored_keyword)
        pol = save_policy(pol, from_cli=False)
    return _json(pol.to_dict())


@mcp.tool()
def manage_hosting(action: str = "status", require_auth: bool = True, port: int = DEFAULT_DASHBOARD_PORT) -> str:
    """Manage Local-Only vs opt-in Intranet (LAN) hosting for Roshi's X Studio (action='status'|'enable_intranet'|'disable_intranet'|'rotate_token'|'start')."""
    act = action.strip().lower()
    if act == "enable_intranet":
        return _json(enable_intranet(require_auth=require_auth, port=port))
    if act == "disable_intranet":
        return _json(disable_intranet(port=port))
    if act == "rotate_token":
        return _json(rotate_token(port=port))
    if act == "start":
        return _json(ensure_service_started_via_server_manager(port=port))
    return _json(get_hosting_status(port=port))


@mcp.tool()
def open_dashboard(url_path: str = "/", port: int = DEFAULT_DASHBOARD_PORT) -> str:
    """Start Roshi's X Studio daemon (via Server Manager when online) and open `https://roshi.x.local/` in a chromeless desktop app window."""
    return _json(open_dashboard_window(port=port, url_path=url_path))


def main() -> None:
    apply_current_process_identity(SERVICE_ID, SERVICE_NAME)
    register_with_server_manager(port=DEFAULT_DASHBOARD_PORT, expected_exposure="local_only")
    if "--http" in sys.argv:
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
