---
name: roshi-x-mcp
description: >-
  100% local X (Twitter) MCP powered by TWiN's Bridge MV3 covering Home Timeline, Posts & Threads,
  Native Video Uploads, Direct Messages, Notifications & Mentions, Bookmarks, Lists, Creator Analytics,
  and a Recurring Series Cadence Engine — with DPAPI-encrypted Official X API v2 support, Offline X
  Data Archive (ZIP/data/*.js) importer, SHA-256 SQLite FTS5 vault, watch rules, and dry-run-safe
  Studio dashboard (`https://roshi.x.local/`). Use when connecting X via TWiN's Bridge, syncing or
  searching X posts/DMs/bookmarks, importing X data archives, setting up recurring video/post
  cadences, or staging dry-run-safe X posts, threads, video uploads, or DMs.
---

# Roshi's X MCP

Roshi's X MCP connects **Antigravity, Hermes, OpenClaw, goose, Cline, Claude Code, Codex, VS Code / Copilot, and local CLI scripts** to X (`x.com`) via **TWiN's Bridge MV3** while keeping 100% of your data, tokens, cadence schedules, and SHA-256 archives strictly on hardware you control.

## Supported X Surfaces
- **Home Timeline & Posts** (`home`, `posts`) — Live timeline & post sync, FTS5 search, dry-run-gated posting, replies & quotes
- **Threads** (`threads`) — Multi-post X thread drafting, character-count checks, and dry-run-gated browser thread publishing
- **Native Video Posts** (`upload_x_video_post`) — Large `.mp4`/`.mov` native X video uploader via TWiN's Bridge with upload completion polling and optional follow-up thread replies
- **Direct Messages** (`messages`) — Live DM conversation sync, non-destructive chain-of-custody, dry-run-gated DMs
- **Notifications, Bookmarks & Lists** (`notifications`, `bookmarks`, `lists`) — Mentions, saved bookmarks, likes, and curated lists
- **Profile & Creator Analytics** (`profile`, `analytics`) — Profile snapshots and local analytics history
- **Recurring Series Cadence Engine** (`manage_cadence`) — Define weekly series (e.g., Roshi's MCPs, KEMPO-100 Showdown), stage episodes with video paths & thread copy, preview exact timezone-aware slots, and enqueue safely

## Core Workflows
1. **Diagnostics**: Call `x_doctor()` to inspect TWiN's Bridge readiness, vault counts, privacy policy, and Roshi ecosystem status.
2. **Connect via TWiN's Bridge**: Call `connect_x_browser()` to attach to your signed-in Chrome/Edge X session (zero CDP prompts).
3. **Sync Surfaces**: Call `sync_x_surface(surface="home"|"posts"|"messages"|"notifications"|"bookmarks"|"lists"|"profile"|"analytics")`.
4. **Offline Archive Import**: Call `import_x_data_archive(source_path="...")` to ingest official X `twitter-*.zip` exports or `data/*.js` files (`tweets.js`, `direct-messages.js`, `like.js`, `account.js`, `profile.js`).
5. **Search & Export**: Call `search_x_vault(query="...")` for FTS5 search, or `export_x_archive()` for a SHA-256 verified JSON/CSV/Markdown bundle.
6. **Dry-Run-Gated Publishing, Video & Cadences**:
   - Always call `publish_x_post`, `publish_x_thread`, `upload_x_video_post`, `send_x_dm`, or `manage_cadence(action="enqueue")` with `dry_run=True` first, confirm exact copy/media/schedule with the user, and only then pass `dry_run=False, confirm=True`.
   - Use `manage_scheduled_posts(action="due"|"run_due"|"list"|"cancel")` to inspect or execute due queued posts.
7. **Studio Dashboard**: Call `open_dashboard()` to open `https://roshi.x.local/` in a chromeless desktop app window (with resizable/collapsible rails, Theater `T` & Fullscreen `F` modes, Zen Mokugyo loader, and opt-in Intranet QR sharing via `manage_hosting`).
