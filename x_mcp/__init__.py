"""Roshi's X MCP — 100% Local-First X (Twitter) Integration powered by TWiN's Bridge MV3.

Covers Home Timeline, Posts & Threads, Native Video Uploads, Direct Messages, Mentions &
Notifications, Bookmarks, Lists, Profile & Analytics, Scheduled Posts & Series Cadence Engine,
DPAPI-encrypted Official X API v2 support, and Offline X Archive ZIP/JS ingestion into a
local SHA-256 SQLite FTS5 vault.
"""

from __future__ import annotations

__version__ = "0.1.0"
SERVICE_ID = "roshi-x-mcp"
SERVICE_NAME = "Roshi's X MCP"
CANONICAL_HOSTNAME = "roshi.x.local"
CANONICAL_URL = f"https://{CANONICAL_HOSTNAME}"
DEFAULT_DASHBOARD_PORT = 8811
DEFAULT_MCP_HTTP_PORT = 8911

SUPPORTED_SURFACES: tuple[str, ...] = (
    "home",
    "posts",
    "threads",
    "messages",
    "notifications",
    "bookmarks",
    "lists",
    "profile",
    "analytics",
)

SURFACE_META: dict[str, dict[str, str]] = {
    "home": {
        "label": "Home Timeline",
        "web_url": "https://x.com/home",
        "domain": "x.com",
        "accent": "#38bdf8",
    },
    "posts": {
        "label": "Posts & Replies",
        "web_url": "https://x.com/home",
        "domain": "x.com",
        "accent": "#d4a853",
    },
    "threads": {
        "label": "Threads",
        "web_url": "https://x.com/compose/post",
        "domain": "x.com",
        "accent": "#38bdf8",
    },
    "messages": {
        "label": "Direct Messages",
        "web_url": "https://x.com/messages",
        "domain": "x.com",
        "accent": "#38bdf8",
    },
    "notifications": {
        "label": "Notifications & Mentions",
        "web_url": "https://x.com/notifications",
        "domain": "x.com",
        "accent": "#f59e0b",
    },
    "bookmarks": {
        "label": "Bookmarks",
        "web_url": "https://x.com/i/bookmarks",
        "domain": "x.com",
        "accent": "#d4a853",
    },
    "lists": {
        "label": "Lists",
        "web_url": "https://x.com/i/lists",
        "domain": "x.com",
        "accent": "#34d399",
    },
    "profile": {
        "label": "Profile",
        "web_url": "https://x.com/home",
        "domain": "x.com",
        "accent": "#38bdf8",
    },
    "analytics": {
        "label": "Creator Analytics",
        "web_url": "https://x.com/i/account_analytics",
        "domain": "x.com",
        "accent": "#d4a853",
    },
}
