<!-- mcp-name: io.github.RIAEvangelist/roshi-x-mcp -->

<p align="center">
  <a href="https://riaevangelist.github.io/roshi-x-mcp/">
    <img src="assets/roshi-x-mcp-header.png" alt="Roshi's X MCP — Powered by TWiN's Bridge MV3" width="100%" />
  </a>
</p>

<h1 align="center">Roshi's X MCP</h1>

<p align="center">
  <strong>100% Local-First X (Twitter) MCP Powered by TWiN's Bridge MV3</strong><br/>
  Home Timeline · Posts &amp; Threads · Native Video Uploader · Recurring Cadence Engine · Direct Messages · Bookmarks · Lists · Analytics · Official X API v2 · Offline Archive Importer · SHA-256 FTS5 Vault
</p>

<p align="center">
  <a href="https://riaevangelist.github.io/roshi-x-mcp/"><strong>Documentation Site</strong></a> ·
  <a href="https://riaevangelist.github.io/roshi-x-mcp/surfaces.html">Surfaces &amp; Cadence</a> ·
  <a href="https://riaevangelist.github.io/roshi-x-mcp/tools.html">MCP Tools &amp; CLI</a> ·
  <a href="https://riaevangelist.github.io/roshi-x-mcp/security.html">Privacy &amp; Safety</a> ·
  <a href="https://roshi.thewizardnexus.com/"><strong>Roshi Storefront</strong></a> &middot;
  <a href="https://thewizardnexus.com/"><strong>The Wizard Nexus</strong></a> &middot;
  <a href="https://github.com/RIAEvangelist/roshi-x-mcp"><strong>GitHub Repository</strong></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.1.2-d4a853?style=flat-square" alt="Version 0.1.2" />
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-38bdf8?style=flat-square" alt="Python >=3.10" />
  <img src="https://img.shields.io/badge/MCP-2.x-d4a853?style=flat-square" alt="MCP 2.x" />
  <img src="https://img.shields.io/badge/AI%20Hosts-Hermes%20%7C%20Antigravity%20%7C%20Claude%20%7C%20Codex%20%7C%20OpenClaw%20%7C%20VS%20Code-0e192c?style=flat-square" alt="Multi-AI Hosts" />
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-34d399?style=flat-square" alt="Windows | macOS | Linux" />
  <img src="https://img.shields.io/badge/license-MIT-94a3b8?style=flat-square" alt="MIT License" />
</p>

<p align="center">
  <strong>Available On:</strong>
  <a href="https://github.com/RIAEvangelist/roshi-x-mcp">GitHub</a> ·
  <a href="https://pypi.org/project/roshi-x-mcp/">PyPI</a> ·
  <a href="https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.RIAEvangelist/roshi-x-mcp">Official MCP Registry</a> ·
  <a href="https://glama.ai/mcp/servers/@RIAEvangelist/roshi-x-mcp">Glama Directory</a>
</p>


<p align="center">
  <a href="https://glama.ai/mcp/servers/@RIAEvangelist/roshi-x-mcp">
    <img width="380" height="200" src="https://glama.ai/mcp/servers/@RIAEvangelist/roshi-x-mcp/badge" alt="Roshi's X MCP on Glama" />
  </a>
</p>

> **100% Local-First Notice:** `roshi-x-mcp` is designed to be **installed and run locally on your own machine, device, or private server** — never a cloud SaaS. All encrypted API tokens, SQLite FTS5 vaults, cadence schedules, watch rules, and SHA-256 archive bundles stay strictly on hardware you control (`%LOCALAPPDATA%\TWiN\Roshi-MCP\x\` on Windows, `~/Library/Application Support/TWiN/Roshi-MCP/x/` on macOS, `~/.local/share/TWiN/Roshi-MCP/x/` on Linux). Optional Intranet (LAN) Studio access is strictly opt-in with Bearer authentication and offline QR pairing.

---

## X Surface & Capability Coverage

| Surface / Capability | Live Browser via TWiN's Bridge MV3 | Official X API v2 (Opt-In) | Offline Archive Importer | Dry-Run-Safe Outbound |
|---|---|---|---|---|
| **Home Timeline & Posts** | Live timeline & post sync, replies, quotes, media uploads | `/2/tweets`, `/2/users/me` | `tweets.js` / `tweets-part*.js` | Dry-run staged posts & schedules |
| **Threads** | Multi-post composer with per-post character checks | — | Thread archive search | Dry-run staged threads |
| **Native Video Uploads** | Large `.mp4`/`.mov` uploader with completion polling & thread replies | — | — | Dry-run staged video posts |
| **Recurring Cadence Engine** | Multi-episode series scheduler (`America/Chicago` / any IANA TZ), collision-free slots | — | Exportable in archive | Dry-run `plan` before `enqueue` |
| **Direct Messages** | Live DM conversation sync & dry-run-gated sends | — | `direct-messages.js` | Dry-run gated DMs |
| **Notifications, Bookmarks & Lists** | Mentions, bookmarks, lists & profile snapshots | — | `like.js`, `account.js`, `profile.js` | Local watch rules & FTS5 search |

---

## Quick Start

### 1. Install Locally
```bash
git clone https://github.com/RIAEvangelist/roshi-x-mcp.git
cd roshi-x-mcp
pip install -e .
```

### 2. Connect to Any AI Host (Hermes, Antigravity, Claude Code, Codex, OpenClaw, VS Code)
```json
{
  "mcpServers": {
    "roshi-x-mcp": {
      "command": "python",
      "args": ["/path/to/roshi-x-mcp/bootstrap_mcp.py"]
    }
  }
}
```

### 3. Standalone CLI & Studio Dashboard
```bash
roshi-x-cli doctor
roshi-x-cli connect
roshi-x-cli sync home
roshi-x-cli cadence list
roshi-x-cli cadence plan --slug roshi-mcps
roshi-x-cli import ~/Downloads/twitter-archive.zip
roshi-x-cli search "local ai"
roshi-x-cli hosting open-dashboard
roshi-x-cli policy lock
```

## Accessibility & Internationalization (WAI-ARIA 1.2 + 10 Locales)

The documentation site and local status/intranet UI ([`site/i18n.js`](site/i18n.js), [`x_mcp/dashboard.py`](x_mcp/dashboard.py), [`x_mcp/hosting.py`](x_mcp/hosting.py), [`x_mcp/lan_share.py`](x_mcp/lan_share.py)) provide accessible, localized interfaces:
- **WAI-ARIA 1.2 & Keyboard Ergonomics:** Semantic landmarks, skip-to-content navigation, accessible labels/status announcements, responsive mobile layouts, and keyboard focus management.
- **10 Languages with RTL Support (`Intl.Locale`):** Browser auto-detection and switcher support for `en`, `es`, `fr`, `de`, `ja`, `ko`, `zh`, `ar` (RTL `dir="rtl"`), `pt`, `hi`.

## The Wizard Nexus & Roshi Ecosystem

**Roshi's X MCP** (`v0.1.2`) is built by **RIAEvangelist (Roshi)** as part of **The Wizard Nexus (TWiN)** local-first X timeline, archive, and human-gated cadence ecosystem:
- **The Wizard Nexus:** [https://thewizardnexus.com/](https://thewizardnexus.com/) | **Technology & Architecture:** [https://thewizardnexus.com/technology.html](https://thewizardnexus.com/technology.html)
- **Roshi MCP Environment & Storefront:** [https://roshi.thewizardnexus.com/](https://roshi.thewizardnexus.com/)
- **Companion TWiN Platforms:** **Redress** ([https://redress.thewizardnexus.com/](https://redress.thewizardnexus.com/)) | **Sentinel** ([https://sentinel.thewizardnexus.com/](https://sentinel.thewizardnexus.com/)) | **PreCrisis** ([https://precrisis.ai/](https://precrisis.ai/))
- **Documentation Site:** [https://riaevangelist.github.io/roshi-x-mcp/](https://riaevangelist.github.io/roshi-x-mcp/)

## License

MIT License. See [LICENSE](LICENSE). Commercial storefront and ecosystem information: [https://roshi.thewizardnexus.com/](https://roshi.thewizardnexus.com/).
