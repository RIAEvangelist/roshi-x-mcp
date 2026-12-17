"""Roshi's X Studio — Local-First HTTP Dashboard & REST API (`https://roshi.x.local/`).

Implements the unified Roshi Studio UX standard:
  - Deep midnight-navy (#08101c), metallic gold (#d4a853), sky-cyan (#38bdf8)
  - Resizable & collapsible side rails, Theater Mode (T), and Immersive Fullscreen (F)
  - Animated Zen Mokugyo & Mallet loader (`/assets/mokugyo.png`, `/assets/mokugyo-mallet.png`)
  - Dedicated Cadence Planner & Schedule Queue panel (Roshi's MCPs, KEMPO Showdown, custom series)
  - Strict Local-Only default (`127.0.0.1`) + opt-in Intranet (LAN) offline QR sharing (`lan_share.py`)
  - Origin-guarded PWA manifest, `/sw.js`, and Install Local Desktop App modal
"""

from __future__ import annotations

import json
import mimetypes
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import CANONICAL_HOSTNAME, CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID, SERVICE_NAME, SUPPORTED_SURFACES, __version__
from .cadence import plan_and_enqueue_cadence
from .desktop_app import (
    SERVICE_WORKER_JS,
    build_web_manifest,
    get_app_install_status,
    mark_app_install_state,
    open_dashboard_window,
)
from .hosting import (
    authorize_request,
    disable_intranet,
    enable_intranet,
    get_hosting_status,
    is_loopback_request,
    load_hosting_config,
    rotate_token,
)
from .lan_share import bind_http_server_with_fallback, wrap_handler_with_lan_share
from .live_browser import XBrowserController, get_browser_diagnostics
from .policy import load_policy
from .roshi_ecosystem import get_ecosystem_status, register_with_server_manager
from .vault import XVault

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"


STUDIO_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Roshi's X Studio — Local-First X MCP</title>
<link rel="manifest" href="/manifest.webmanifest" />
<link rel="icon" href="/assets/logo.png" type="image/png" />
<meta name="theme-color" content="#08101c" />
<style>
  :root {
    --bg: #08101c;
    --panel: #0e192c;
    --panel-alt: #13223b;
    --border: rgba(212, 168, 83, 0.24);
    --gold: #d4a853;
    --cyan: #38bdf8;
    --green: #34d399;
    --amber: #f59e0b;
    --red: #f87171;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --left-w: 260px;
    --right-w: 310px;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: var(--bg); color: var(--text); font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; height: 100%; overflow: hidden; }
  .topbar {
    height: 58px; display: flex; align-items: center; justify-content: space-between;
    padding: 0 18px; background: rgba(14, 25, 44, 0.96); border-bottom: 1px solid var(--border);
  }
  .brand { display: flex; align-items: center; gap: 12px; font-weight: 700; letter-spacing: 0.02em; }
  .brand img { width: 34px; height: 34px; object-fit: contain; }
  .brand .title { font-size: 16px; color: #f8fafc; }
  .brand .sub { font-size: 11px; color: var(--gold); text-transform: uppercase; letter-spacing: 0.08em; }
  .top-actions { display: flex; align-items: center; gap: 8px; }
  .pill {
    display: inline-flex; align-items: center; gap: 6px; padding: 5px 11px; border-radius: 999px;
    font-size: 12px; font-weight: 600; border: 1px solid var(--border); background: var(--panel-alt);
    color: var(--text); cursor: pointer; transition: all 0.15s ease;
  }
  .pill:hover { border-color: var(--gold); color: #fff; }
  .pill.gold { border-color: rgba(212,168,83,0.55); color: var(--gold); }
  .pill.cyan { border-color: rgba(56,189,248,0.55); color: var(--cyan); }
  .pill.green { border-color: rgba(52,211,153,0.55); color: var(--green); }

  .shell {
    display: grid;
    grid-template-columns: var(--left-w) 4px 1fr 4px var(--right-w);
    height: calc(100vh - 58px);
  }
  body.hide-left .shell { grid-template-columns: 0px 0px 1fr 4px var(--right-w); }
  body.hide-right .shell { grid-template-columns: var(--left-w) 4px 1fr 0px 0px; }
  body.theater .shell, body.hide-left.hide-right .shell { grid-template-columns: 0px 0px 1fr 0px 0px; }
  .rail { background: var(--panel); overflow-y: auto; padding: 14px; border-right: 1px solid var(--border); }
  .rail.right { border-right: none; border-left: 1px solid var(--border); }
  .resizer { background: transparent; cursor: col-resize; transition: background 0.15s; }
  .resizer:hover { background: rgba(212,168,83,0.4); }
  .main { overflow-y: auto; padding: 18px 22px; background: radial-gradient(circle at top right, rgba(56,189,248,0.07), transparent 45%), var(--bg); }

  .nav-btn {
    width: 100%; text-align: left; padding: 10px 12px; margin-bottom: 6px; border-radius: 10px;
    border: 1px solid transparent; background: transparent; color: var(--text); cursor: pointer;
    font-size: 13px; display: flex; justify-content: space-between; align-items: center;
  }
  .nav-btn:hover { background: rgba(56,189,248,0.09); border-color: rgba(56,189,248,0.25); }
  .nav-btn.active { background: rgba(212,168,83,0.14); border-color: var(--gold); color: #fff; font-weight: 600; }

  .hero-banner {
    width: 100%; border-radius: 14px; border: 1px solid var(--border); overflow: hidden; margin-bottom: 18px;
    background: #060c16;
  }
  .hero-banner img { width: 100%; height: auto; display: block; object-fit: contain; }

  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    padding: 15px 16px; margin-bottom: 14px;
  }
  .card h3 { margin: 0 0 10px 0; font-size: 14px; color: var(--gold); letter-spacing: 0.03em; text-transform: uppercase; }
  .grid-4 { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 14px; }
  .stat { background: var(--panel-alt); border: 1px solid var(--border); border-radius: 10px; padding: 12px; }
  .stat .num { font-size: 24px; font-weight: 700; color: var(--cyan); }
  .stat .lbl { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.06em; margin-top: 2px; }

  input, textarea, select {
    width: 100%; background: #070e19; color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 9px 11px; font-size: 13px; font-family: inherit;
  }
  textarea { min-height: 92px; resize: vertical; }
  .btn {
    padding: 8px 14px; border-radius: 8px; border: 1px solid var(--gold); background: rgba(212,168,83,0.16);
    color: #fff; font-weight: 600; font-size: 12px; cursor: pointer;
  }
  .btn:hover { background: rgba(212,168,83,0.3); }
  .btn.cyan { border-color: var(--cyan); background: rgba(56,189,248,0.16); }
  .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
  .item { padding: 10px 12px; border-radius: 10px; background: var(--panel-alt); border: 1px solid rgba(148,163,184,0.15); margin-bottom: 8px; }
  .item .meta { font-size: 11px; color: var(--muted); margin-bottom: 4px; display: flex; justify-content: space-between; gap: 8px; }
  .badge { padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 600; background: rgba(56,189,248,0.15); color: var(--cyan); }
  .badge.gold { background: rgba(212,168,83,0.18); color: var(--gold); }
  .badge.green { background: rgba(52,211,153,0.18); color: var(--green); }

  /* Zen Mokugyo & Mallet Loader */
  .mokugyo-loader { display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 26px; gap: 10px; }
  .mokugyo-stage { position: relative; width: 92px; height: 74px; }
  .mokugyo-drum { position: absolute; bottom: 0; left: 8px; width: 64px; height: 64px; object-fit: contain; animation: mokuPulse 1.3s ease-in-out infinite; }
  .mokugyo-mallet { position: absolute; top: -4px; right: 2px; width: 52px; height: 52px; object-fit: contain; transform-origin: 85% 85%; animation: malletTap 1.3s ease-in-out infinite; }
  .mokugyo-ripple { position: absolute; left: 16px; top: 8px; width: 48px; height: 48px; border-radius: 50%; border: 2px solid var(--gold); opacity: 0; animation: rippleOut 1.3s ease-out infinite; }
  @keyframes malletTap { 0%, 100% { transform: rotate(12deg); } 45% { transform: rotate(-18deg); } 55% { transform: rotate(4deg); } }
  @keyframes mokuPulse { 0%, 100% { transform: scale(1); } 48% { transform: scale(1.04, 0.96); } }
  @keyframes rippleOut { 0%, 40% { transform: scale(0.7); opacity: 0; } 50% { opacity: 0.7; } 100% { transform: scale(1.85); opacity: 0; } }

  .modal-backdrop { position: fixed; inset: 0; background: rgba(4, 8, 16, 0.78); display: none; align-items: center; justify-content: center; z-index: 1000; }
  .modal-backdrop.open { display: flex; }
  .modal { background: var(--panel); border: 1px solid var(--gold); border-radius: 14px; max-width: 440px; width: 92%; padding: 20px; }
</style>
</head>
<body>
<div class="topbar">
  <div class="brand">
    <img src="/assets/logo.png" alt="Roshi's X MCP" />
    <div>
      <div class="title">Roshi's X Studio</div>
      <div class="sub">100% Local-First · TWiN's Bridge MV3 · Cadence Engine</div>
    </div>
  </div>
  <div class="top-actions">
    <span id="hostBadge" class="pill green">LOCAL ONLY</span>
    <button class="pill" onclick="toggleLeft()">Left Rail</button>
    <button class="pill" onclick="toggleRight()">Right Rail</button>
    <button class="pill" onclick="toggleTheater()" title="Shortcut: T">Theater (T)</button>
    <button class="pill" onclick="toggleFullscreen()" title="Shortcut: F">Fullscreen (F)</button>
    <button id="installPill" class="pill gold" style="display:none" onclick="openInstallModal()">Install App</button>
  </div>
</div>

<div class="shell">
  <aside class="rail left">
    <button class="nav-btn active" data-tab="overview" onclick="switchTab('overview', this)">Overview &amp; Status</button>
    <button class="nav-btn" data-tab="cadence" onclick="switchTab('cadence', this)">Cadence &amp; Queue <span id="navCadCount" class="badge gold">0</span></button>
    <button class="nav-btn" data-tab="vault" onclick="switchTab('vault', this)">Vault &amp; Search <span id="navPostCount" class="badge">0</span></button>
    <button class="nav-btn" data-tab="composer" onclick="switchTab('composer', this)">Dry-Run Composer</button>
    <button class="nav-btn" data-tab="hosting" onclick="switchTab('hosting', this)">Intranet &amp; Connect</button>
    <div class="card" style="margin-top:16px">
      <h3>Ecosystem</h3>
      <div id="ecoList" style="font-size:12px;color:var(--muted);line-height:1.8">Loading…</div>
    </div>
  </aside>
  <div class="resizer" id="resLeft"></div>

  <main class="main">
    <div id="loader" class="mokugyo-loader">
      <div class="mokugyo-stage">
        <div class="mokugyo-ripple"></div>
        <img class="mokugyo-drum" src="/assets/mokugyo.png" alt="Mokugyo" />
        <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="Mallet" />
      </div>
      <div style="font-size:12px;color:var(--gold);letter-spacing:0.06em">TUNING ROSHI'S X STUDIO…</div>
    </div>

    <div id="tab-overview" class="tab-panel" style="display:none">
      <div class="hero-banner"><img src="/assets/roshi-x-mcp-header.png" alt="Roshi's X MCP Sanctuary Banner" onerror="this.parentElement.style.display='none'" /></div>
      <div class="grid-4" id="statsGrid"></div>
      <div class="card">
        <h3>Connected X Accounts &amp; TWiN's Bridge</h3>
        <div id="accountsBox" style="font-size:13px;color:var(--muted)">Loading…</div>
      </div>
    </div>

    <div id="tab-cadence" class="tab-panel" style="display:none">
      <div class="card">
        <h3>Recurring Series Cadences (Roshi's MCPs &amp; KEMPO Showdown)</h3>
        <div id="cadenceList" style="font-size:13px;color:var(--muted)">No cadences yet.</div>
      </div>
      <div class="card">
        <h3>Scheduled Publish Queue</h3>
        <div id="scheduleList" style="font-size:13px;color:var(--muted)">No scheduled posts yet.</div>
      </div>
    </div>

    <div id="tab-vault" class="tab-panel" style="display:none">
      <div class="card">
        <h3>FTS5 Vault Search</h3>
        <div class="row" style="margin-bottom:10px">
          <input id="searchInput" placeholder="Search posts, threads, DMs, bookmarks, notifications…" onkeydown="if(event.key==='Enter') runSearch()" />
          <button class="btn cyan" onclick="runSearch()">Search</button>
        </div>
        <div id="searchResults"></div>
      </div>
    </div>

    <div id="tab-composer" class="tab-panel" style="display:none">
      <div class="card">
        <h3>Dry-Run Draft Composer (Never Publishes Silently)</h3>
        <textarea id="draftBody" placeholder="Draft an X post or hook (280 chars standard)…"></textarea>
        <div class="row" style="margin-top:10px;justify-content:space-between">
          <span id="charCounter" style="font-size:12px;color:var(--muted)">0 / 280 chars</span>
          <button class="btn" onclick="saveDraft()">Save Local Draft</button>
        </div>
      </div>
      <div class="card">
        <h3>Staged Drafts</h3>
        <div id="draftsList"></div>
      </div>
    </div>

    <div id="tab-hosting" class="tab-panel" style="display:none">
      <div class="card">
        <h3>Local-Only vs. Intranet (LAN) Access</h3>
        <div id="hostingBox" style="font-size:13px;color:var(--muted)"></div>
        <div class="row" style="margin-top:12px">
          <button class="btn cyan" onclick="toggleIntranet(true)">Enable Intranet (LAN)</button>
          <button class="btn" onclick="toggleIntranet(false)">Switch to Local-Only</button>
        </div>
        <div id="qrBox" style="margin-top:14px"></div>
      </div>
      <div class="card">
        <h3>Connect AI Hosts (Hermes, Antigravity, Claude, Codex, OpenClaw, VS Code)</h3>
        <pre style="background:#050b14;padding:12px;border-radius:8px;overflow:auto;font-size:12px;color:#cbd5e1">{
  "mcpServers": {
    "roshi-x-mcp": {
      "command": "python",
      "args": ["/path/to/roshi-x-mcp/bootstrap_mcp.py"]
    }
  }
}</pre>
      </div>
    </div>
  </main>

  <div class="resizer" id="resRight"></div>
  <aside class="rail right">
    <div class="card">
      <h3>Safety &amp; Policy</h3>
      <div id="policyBox" style="font-size:12px;color:var(--muted);line-height:1.7">Loading…</div>
    </div>
    <div class="card">
      <h3>TWiN's Bridge MV3</h3>
      <div id="bridgeBox" style="font-size:12px;color:var(--muted);line-height:1.7">Checking…</div>
    </div>
  </aside>
</div>

<div class="modal-backdrop" id="installModal">
  <div class="modal">
    <h3 style="margin-top:0;color:var(--gold)">Install Roshi's X Studio as a Local Desktop App</h3>
    <p style="font-size:13px;color:var(--muted);line-height:1.5">Launch Roshi's X Studio directly from your Start Menu / Desktop in a clean chromeless window at <strong>https://roshi.x.local/</strong>.</p>
    <div class="row" style="justify-content:flex-end;margin-top:14px">
      <button class="pill" onclick="dismissInstall()">Not now</button>
      <button class="btn" onclick="triggerInstall()">Install App</button>
    </div>
  </div>
</div>

<script>
let deferredPrompt = null;
const isCanonicalOrigin = window.location.protocol === 'https:' && window.location.hostname.toLowerCase() === 'roshi.x.local';
if ('serviceWorker' in navigator && isCanonicalOrigin) { navigator.serviceWorker.register('/sw.js').catch(() => {}); }
window.addEventListener('beforeinstallprompt', (e) => {
  if (!isCanonicalOrigin) return;
  e.preventDefault();
  deferredPrompt = e;
  document.getElementById('installPill').style.display = 'inline-flex';
});

function switchTab(id, btn) {
  document.querySelectorAll('.tab-panel').forEach(p => p.style.display = 'none');
  document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
  document.getElementById('tab-' + id).style.display = 'block';
  if (btn) btn.classList.add('active');
}
function toggleLeft() { document.body.classList.toggle('hide-left'); }
function toggleRight() { document.body.classList.toggle('hide-right'); }
function toggleTheater() { document.body.classList.toggle('theater'); }
function toggleFullscreen() { if (!document.fullscreenElement) document.documentElement.requestFullscreen().catch(()=>{}); else document.exitFullscreen().catch(()=>{}); }
document.addEventListener('keydown', (e) => {
  if (['INPUT','TEXTAREA','SELECT'].includes(document.activeElement.tagName)) return;
  if (e.key === 't' || e.key === 'T') toggleTheater();
  if (e.key === 'f' || e.key === 'F') toggleFullscreen();
});
document.getElementById('draftBody').addEventListener('input', (e) => {
  const n = e.target.value.length;
  const el = document.getElementById('charCounter');
  el.textContent = n + ' / 280 chars' + (n > 280 ? ' (X Premium or split into thread)' : '');
  el.style.color = n > 280 ? 'var(--amber)' : 'var(--muted)';
});

async function api(path, opts) {
  const r = await fetch(path, opts);
  return await r.json();
}
function esc(s) { return String(s || '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }

async function loadOverview() {
  const data = await api('/api/v1/overview');
  document.getElementById('loader').style.display = 'none';
  if (!document.querySelector('.tab-panel[style*="block"]')) document.getElementById('tab-overview').style.display = 'block';

  const c = (data.vault && data.vault.counts) || {};
  document.getElementById('navCadCount').textContent = (c.cadence_series || 0) + ' / ' + (c.scheduled_posts || 0);
  document.getElementById('navPostCount').textContent = c.posts || 0;
  document.getElementById('statsGrid').innerHTML = [
    ['Posts Vaulted', c.posts || 0],
    ['Cadence Series', c.cadence_series || 0],
    ['Staged / Queued', (c.cadence_items || 0) + ' / ' + (c.scheduled_posts || 0)],
    ['Bookmarks & DMs', (c.bookmarks || 0) + ' / ' + (c.messages || 0)],
  ].map(([l, v]) => `<div class="stat"><div class="num">${esc(v)}</div><div class="lbl">${esc(l)}</div></div>`).join('');

  const accts = data.accounts || [];
  document.getElementById('accountsBox').innerHTML = accts.length
    ? accts.map(a => `<div class="item"><div class="meta"><strong>@${esc(a.handle || a.account_id)}</strong><span class="badge green">${esc(a.status)}</span></div><div>${esc(a.display_name)} · ${esc(a.auth_mode)}</div></div>`).join('')
    : 'No X account connected yet. Open https://x.com/login in Chrome, sign in, then call <code>connect_x_browser</code>.';

  const eco = data.ecosystem || {};
  document.getElementById('ecoList').innerHTML = [
    ['Server Manager', eco.server_manager_online],
    ['Environment MCP', eco.environment_online],
    ['Model Manager', eco.model_manager_online],
    ['Agent Board', eco.agent_board_online],
    ['Speech Daemon', eco.speech_daemon_online],
  ].map(([k, v]) => `<div>${v ? '🟢' : '⚪'} ${esc(k)}</div>`).join('');

  const tb = (data.browser && data.browser.twin_bridge) || {};
  document.getElementById('bridgeBox').innerHTML =
    `<div>Status: <strong>${tb.connected ? 'Connected' : 'Offline'}</strong></div>` +
    `<div>Active Chrome Sessions: <strong>${tb.active_session_count || 0}</strong></div>` +
    `<div>Extension Installed: <strong>${tb.extension_installed ? 'Yes' : 'No'}</strong></div>`;

  const pol = data.policy || {};
  document.getElementById('policyBox').innerHTML =
    `<div>Policy Lock: <strong>${pol.locked ? 'LOCKED (CLI)' : 'Unlocked'}</strong></div>` +
    `<div>Read-Only Mode: <strong>${pol.read_only_mode ? 'ON' : 'OFF'}</strong></div>` +
    `<div>Dry-Run Gate: <strong>${pol.require_dry_run_confirmation ? 'Required' : 'Off'}</strong></div>`;

  const h = data.hosting || {};
  const hb = document.getElementById('hostBadge');
  hb.textContent = h.mode === 'intranet' ? 'INTRANET (LAN)' : 'LOCAL ONLY';
  hb.className = 'pill ' + (h.mode === 'intranet' ? 'cyan' : 'green');
  document.getElementById('hostingBox').innerHTML =
    `<div>Canonical URL: <a href="${esc(h.canonical_url)}" style="color:var(--cyan)">${esc(h.canonical_url)}</a></div>` +
    `<div>Mode: <strong>${esc(h.mode)}</strong> · Auth: <strong>${h.require_auth ? 'Bearer Required' : 'Open'}</strong> ${h.token_preview ? '(' + esc(h.token_preview) + ')' : ''}</div>`;

  const cads = data.cadences || [];
  document.getElementById('cadenceList').innerHTML = cads.length
    ? cads.map(s => `<div class="item"><div class="meta"><strong>${esc(s.name)}</strong><span class="badge gold">${esc((s.weekdays || []).join(', ').toUpperCase())} @ ${esc(s.post_time_local)} ${esc(s.timezone)}</span></div><div style="font-size:12px;color:var(--muted)">${esc(s.description)} · Total Episodes: <strong>${s.total_items || 0}</strong></div></div>`).join('')
    : 'No cadence series configured yet.';

  const sch = data.scheduled_posts || [];
  document.getElementById('scheduleList').innerHTML = sch.length
    ? sch.map(p => `<div class="item"><div class="meta"><span>${esc(p.schedule_at)} · ${esc(p.kind)}</span><span class="badge">${esc(p.status)}</span></div><div>${esc((p.body || '').slice(0, 180))}</div></div>`).join('')
    : 'No scheduled posts in queue.';

  const drf = data.drafts || [];
  document.getElementById('draftsList').innerHTML = drf.length
    ? drf.map(d => `<div class="item"><div class="meta"><span>${esc(d.kind)} · ${esc(d.target_label)}</span><span>${esc(d.updated_at)}</span></div><div>${esc((d.body || '').slice(0, 220))}</div></div>`).join('')
    : '<div style="color:var(--muted);font-size:12px">No local drafts saved yet.</div>';

  if (isCanonicalOrigin && data.app_install && !data.app_install.installed && !data.app_install.dismissed) {
    document.getElementById('installPill').style.display = 'inline-flex';
  }
}

async function runSearch() {
  const q = document.getElementById('searchInput').value.trim();
  if (!q) return;
  const res = await api('/api/v1/search?q=' + encodeURIComponent(q));
  const rows = res.results || [];
  document.getElementById('searchResults').innerHTML = rows.length
    ? rows.map(r => `<div class="item"><div class="meta"><span>${esc(r.item_type)} · ${esc(r.author)}</span><span class="badge">${esc(r.surface)}</span></div><div>${esc(r.body)}</div></div>`).join('')
    : '<div style="color:var(--muted);font-size:13px">No matching vault entries.</div>';
}

async function saveDraft() {
  const body = document.getElementById('draftBody').value.trim();
  if (!body) return;
  await api('/api/v1/drafts', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ body }) });
  document.getElementById('draftBody').value = '';
  loadOverview();
}

async function toggleIntranet(enable) {
  await api('/api/v1/hosting', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ action: enable ? 'enable_intranet' : 'disable_intranet' }) });
  loadOverview();
}

function openInstallModal() { document.getElementById('installModal').classList.add('open'); }
async function dismissInstall() {
  document.getElementById('installModal').classList.remove('open');
  await api('/api/v1/app/dismiss-install', { method: 'POST', headers: {'Content-Type':'application/json'}, body: '{}' });
}
async function triggerInstall() {
  document.getElementById('installModal').classList.remove('open');
  if (deferredPrompt) { deferredPrompt.prompt(); await deferredPrompt.userChoice; deferredPrompt = null; }
  await api('/api/v1/app/install', { method: 'POST', headers: {'Content-Type':'application/json'}, body: '{}' });
}

loadOverview();
</script>
</body>
</html>
"""


def _make_handler(vault: XVault, port: int) -> type[BaseHTTPRequestHandler]:
    browser = XBrowserController(vault=vault)

    class XStudioHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            return

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            try:
                data = json.loads(self.rfile.read(min(length, 2_000_000)).decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

        def _require_auth(self) -> bool:
            ok, reason = authorize_request(self.client_address[0] if self.client_address else None, self.headers)
            if not ok:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": reason})
                return False
            return True

        def _require_loopback(self) -> bool:
            if not is_loopback_request(self.client_address[0] if self.client_address else None, self.headers):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Host-only operation: loopback access required."})
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path or "/"
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/api/v1/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "service_id": SERVICE_ID,
                        "service_name": SERVICE_NAME,
                        "version": __version__,
                        "canonical_url": f"{CANONICAL_URL}/",
                    },
                )
                return

            if path == "/manifest.webmanifest":
                self._send_bytes(HTTPStatus.OK, json.dumps(build_web_manifest()).encode("utf-8"), "application/manifest+json")
                return

            if path == "/sw.js":
                self._send_bytes(HTTPStatus.OK, SERVICE_WORKER_JS.encode("utf-8"), "application/javascript; charset=utf-8")
                return

            if path.startswith("/assets/"):
                fname = Path(path[len("/assets/") :]).name
                asset = (ASSETS_DIR / fname).resolve()
                if asset.is_file() and asset.parent == ASSETS_DIR.resolve():
                    mime, _ = mimetypes.guess_type(str(asset))
                    self._send_bytes(HTTPStatus.OK, asset.read_bytes(), mime or "application/octet-stream")
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Asset not found"})
                return

            if not self._require_auth():
                return

            if path in ("/", "/index.html"):
                self._send_bytes(HTTPStatus.OK, STUDIO_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return

            if path == "/api/v1/overview":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "service_id": SERVICE_ID,
                        "service_name": SERVICE_NAME,
                        "version": __version__,
                        "canonical_url": f"{CANONICAL_URL}/",
                        "supported_surfaces": list(SUPPORTED_SURFACES),
                        "vault": vault.get_stats(),
                        "accounts": vault.list_accounts(),
                        "cadences": vault.list_cadence_series(),
                        "scheduled_posts": vault.list_scheduled_posts(limit=100),
                        "drafts": vault.list_drafts(limit=50),
                        "hosting": get_hosting_status(port=port),
                        "browser": get_browser_diagnostics(),
                        "ecosystem": get_ecosystem_status(),
                        "policy": load_policy().to_dict(),
                        "app_install": get_app_install_status(),
                    },
                )
                return

            if path == "/api/v1/search":
                q = (qs.get("q") or [""])[0]
                self._send_json(HTTPStatus.OK, {"query": q, "results": vault.search(q, limit=50)})
                return

            if path == "/api/v1/cadences":
                self._send_json(HTTPStatus.OK, {"cadences": vault.list_cadence_series()})
                return

            if path == "/api/v1/schedule":
                self._send_json(HTTPStatus.OK, {"scheduled_posts": vault.list_scheduled_posts(limit=200)})
                return

            if path == "/api/v1/hosting":
                self._send_json(HTTPStatus.OK, get_hosting_status(port=port))
                return

            if path == "/api/v1/app/status":
                self._send_json(HTTPStatus.OK, get_app_install_status())
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown path: {path}"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path or "/"
            if not self._require_auth():
                return
            if not self._require_loopback():
                return
            body = self._read_json()

            if path == "/api/v1/hosting":
                act = str(body.get("action") or "status").strip().lower()
                if act == "enable_intranet":
                    self._send_json(HTTPStatus.OK, enable_intranet(require_auth=bool(body.get("require_auth", True)), port=port))
                elif act == "disable_intranet":
                    self._send_json(HTTPStatus.OK, disable_intranet(port=port))
                elif act == "rotate_token":
                    self._send_json(HTTPStatus.OK, rotate_token(port=port))
                else:
                    self._send_json(HTTPStatus.OK, get_hosting_status(port=port))
                return

            if path == "/api/v1/drafts":
                draft = vault.save_draft(
                    surface=str(body.get("surface") or "posts"),
                    kind=str(body.get("kind") or "post"),
                    body=str(body.get("body") or ""),
                    target_label=str(body.get("target_label") or "x.com"),
                    scheduled_for=str(body.get("scheduled_for") or ""),
                )
                self._send_json(HTTPStatus.OK, {"draft": draft})
                return

            if path == "/api/v1/cadences/plan":
                slug = str(body.get("slug") or "")
                res = plan_and_enqueue_cadence(vault, slug=slug, dry_run=True, confirm=False)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/v1/connect":
                res = browser.connect_session(
                    surface=str(body.get("surface") or "home"),
                    browser_id=body.get("browser_id"),
                    profile_directory=body.get("profile_directory"),
                )
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/v1/app/install":
                self._send_json(HTTPStatus.OK, mark_app_install_state(installed=True, dismissed=False))
                return

            if path == "/api/v1/app/dismiss-install":
                self._send_json(HTTPStatus.OK, mark_app_install_state(dismissed=True))
                return

            if path == "/api/v1/app/open":
                self._send_json(HTTPStatus.OK, open_dashboard_window(port=port))
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown POST path: {path}"})

    def _get_lan_state() -> dict[str, Any]:
        st = get_hosting_status(port=port)
        cfg = load_hosting_config()
        return {
            "mode": st.get("mode", "local_only"),
            "port": port,
            "require_auth": bool(st.get("require_auth", True)),
            "bearer_token": str(cfg.get("bearer_token") or ""),
            "lan_ips": st.get("lan_ips") or [],
        }

    return wrap_handler_with_lan_share(
        XStudioHandler,
        service_name=SERVICE_NAME,
        local_hostname=CANONICAL_HOSTNAME,
        get_state_fn=_get_lan_state,
    )


def serve_dashboard(
    *,
    port: int = DEFAULT_DASHBOARD_PORT,
    vault: XVault | None = None,
    blocking: bool = True,
) -> tuple[ThreadingHTTPServer, int]:
    """Start Roshi's X Studio HTTP server with automatic open-port fallback & Server Manager registration."""
    v = vault or XVault()
    cfg = get_hosting_status(port=port)
    bind_host = "0.0.0.0" if cfg.get("mode") == "intranet" else "127.0.0.1"
    handler_cls = _make_handler(v, port)
    httpd, actual_port, _fell_back = bind_http_server_with_fallback(
        ThreadingHTTPServer,
        bind_host,
        int(port),
        handler_cls,
    )
    if port != 0:
        register_with_server_manager(port=actual_port, expected_exposure=str(cfg.get("mode") or "local_only"))
    if blocking:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()
    else:
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
    return httpd, actual_port
