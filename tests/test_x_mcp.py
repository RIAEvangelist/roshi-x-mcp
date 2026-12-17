"""Unit & integration tests for Roshi's X MCP (100% offline & zero-PII synthetic fixtures)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from x_mcp.cadence import generate_cadence_slots, plan_and_enqueue_cadence, validate_x_item
from x_mcp.crypto import decrypt_json_payload, encrypt_json_payload
from x_mcp.importers import import_x_archive, parse_ytd_js_bytes
from x_mcp.policy import PolicyLockedError, PolicyViolationError, XPolicy, load_policy, save_policy
from x_mcp.vault import XVault


def test_crypto_roundtrip(tmp_path: Path) -> None:
    secret_payload = {"access_token": "AAAA_synthetic_test_token_1234567890", "handle": "example_user"}
    env = encrypt_json_payload(secret_payload, config_dir=tmp_path)
    assert "AAAA_synthetic_test_token" not in json.dumps(env)
    decoded = decrypt_json_payload(env, config_dir=tmp_path)
    assert decoded == secret_payload


def test_policy_lock_and_redaction(tmp_path: Path) -> None:
    pol = XPolicy(read_only_mode=True, locked=True, ignored_handles=["blocked_demo"])
    save_policy(pol, config_dir=tmp_path, from_cli=True)
    loaded = load_policy(config_dir=tmp_path)
    assert loaded.locked is True
    assert loaded.read_only_mode is True

    with pytest.raises(PolicyLockedError):
        save_policy(XPolicy(locked=False), config_dir=tmp_path, from_cli=False)

    with pytest.raises(PolicyViolationError):
        loaded.assert_mutation_allowed("publish_x_post", surface="posts", dry_run=False, confirm=True)

    redacted = loaded.redact_text("Cookie auth_token=0123456789abcdef0123456789 and verification code is 482910")
    assert "0123456789abcdef" not in redacted
    assert "482910" not in redacted


def test_dashboard_health_and_overview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.request
    from x_mcp.dashboard import serve_dashboard

    monkeypatch.setenv("ROSHI_X_HOME", str(tmp_path))
    vault = XVault(vault_dir=tmp_path / "vault", config_dir=tmp_path / "state")
    httpd, port = serve_dashboard(port=0, vault=vault, blocking=False)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=3) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        assert health["status"] == "ok"
        assert health["canonical_url"] == "https://roshi.x.local/"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_vault_fts_chain_of_custody_and_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROSHI_X_HOME", str(tmp_path))
    vault = XVault(vault_dir=tmp_path / "vault", config_dir=tmp_path / "state")
    assert vault.upsert_post(
        post_id="1001",
        surface="posts",
        author_handle="demo_creator",
        author_name="Demo Creator",
        body="First version of Cyber Zen local AI post",
        post_url="https://x.com/demo_creator/status/1001",
    )
    assert vault.upsert_post(
        post_id="1001",
        surface="posts",
        author_handle="demo_creator",
        author_name="Demo Creator",
        body="Edited version of Cyber Zen local AI post",
        post_url="https://x.com/demo_creator/status/1001",
    )
    posts = vault.list_posts()
    assert len(posts) == 1
    assert posts[0]["original_text"] == "First version of Cyber Zen local AI post"
    assert len(posts[0]["edit_history"]) == 1

    hits = vault.search("Cyber Zen")
    assert len(hits) == 1
    assert hits[0]["item_id"] == "1001"

    bundle = vault.export_archive_bundle(label="test-export")
    assert bundle["status"] == "exported"
    assert Path(bundle["manifest_path"]).is_file()


def test_offline_x_archive_importer(tmp_path: Path) -> None:
    zip_path = tmp_path / "twitter-demo.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("data/account.js", 'window.YTD.account.part0 = [{"account": {"username": "demo_user", "accountDisplayName": "Demo User", "accountId": "999"}}]')
        zf.writestr("data/tweets.js", 'window.YTD.tweets.part0 = [{"tweet": {"id_str": "555", "full_text": "Hello local X archive!", "created_at": "2026-01-01T00:00:00Z", "favorite_count": "7"}}]')
        zf.writestr("data/direct-messages.js", 'window.YTD.direct_messages.part0 = [{"dmConversation": {"conversationId": "c1", "messages": [{"messageCreate": {"id": "m1", "senderId": "999", "text": "Hi from DM archive"}}]}}]')
        zf.writestr("data/like.js", 'window.YTD.like.part0 = [{"like": {"tweetId": "888", "fullText": "Liked local AI thread"}}]')

    assert parse_ytd_js_bytes(b'window.YTD.tweets.part0 = [{"a": 1}];') == [{"a": 1}]
    vault = XVault(vault_dir=tmp_path / "vault", config_dir=tmp_path / "state")
    res = import_x_archive(vault, str(zip_path))
    assert res["handle"] == "demo_user"
    assert res["counts"]["posts"] == 1
    assert res["counts"]["messages"] == 1
    assert res["counts"]["likes_or_bookmarks"] == 1


def test_cadence_slot_generation_and_enqueue(tmp_path: Path) -> None:
    slots = generate_cadence_slots(
        count=4,
        weekdays=["tue", "thu"],
        post_time_local="09:30",
        timezone_name="America/Chicago",
        start_after_iso="2026-12-16T22:00:00-06:00",
    )
    assert len(slots) == 4
    assert slots[0].startswith("2026-12-17T09:30:00")
    assert slots[1].startswith("2026-12-22T09:30:00")

    vault = XVault(vault_dir=tmp_path / "vault", config_dir=tmp_path / "state")
    video = tmp_path / "demo_ep1.mp4"
    video.write_bytes(b"fake-mp4-bytes")

    series = vault.upsert_cadence_series(
        slug="demo-series",
        name="Demo Video Series",
        weekdays=["tue", "thu"],
        post_time_local="09:30",
        timezone="America/Chicago",
    )
    vault.upsert_cadence_item(
        cadence_id=series["cadence_id"],
        episode_index=1,
        episode_key="ep-01",
        title="Episode 1",
        body="Episode 1 teaser for local AI video series.",
        media_paths=[str(video)],
    )
    check = validate_x_item({"body": "Short hook", "media_paths": [str(video)]})
    assert check["valid"] is True

    preview = plan_and_enqueue_cadence(vault, slug="demo-series", start_after_iso="2026-12-16T22:00:00-06:00", dry_run=True, confirm=False)
    assert preview["status"] == "dry_run_preview"
    assert len(vault.list_scheduled_posts()) == 0

    committed = plan_and_enqueue_cadence(vault, slug="demo-series", start_after_iso="2026-12-16T22:00:00-06:00", dry_run=False, confirm=True)
    assert committed["status"] == "enqueued"
    assert len(vault.list_scheduled_posts()) == 1


def test_live_browser_silent_background_and_beforeunload_disarm(tmp_path: Path) -> None:
    """Ensure X browser automation never steals OS focus (activate=True) and disarms beforeunload before closing."""
    import ast
    from x_mcp import live_browser

    tree = ast.parse(Path(live_browser.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg in ("activate", "focus_window"):
            assert not (isinstance(node.value, ast.Constant) and node.value.value is True), (
                f"live_browser.py must never pass {node.arg}=True (steals OS focus during meetings)"
            )

    events: list[str] = []

    class DummyClient:
        def dispatch(self, action: str, params: dict, timeout: float = 10.0):
            events.append(f"dispatch:{action}:{params.get('method', '')}")
            if params.get("method") == "Runtime.evaluate":
                assert params.get("params", {}).get("includeCommandLineAPI") is True
                assert "beforeunload" in params.get("params", {}).get("expression", "")
            return {"ok": True}

    class DummyPage:
        tab_id = 42

        def evaluate(self, script, arg=None):
            events.append("evaluate")
            return True

        def clear_indicator(self):
            events.append("clear_indicator")

        def close(self):
            events.append("close")

    vault = XVault(vault_dir=tmp_path / "vault", config_dir=tmp_path / "state")
    ctrl = live_browser.XBrowserController(vault=vault)
    ctrl._safe_close_page(DummyClient(), DummyPage(), opened_new=True, had_focus_emulation=True)

    assert events.index("dispatch:cdp.command:Runtime.evaluate") < events.index("clear_indicator")
    assert events.index("clear_indicator") < events.index("close")
    assert "dispatch:cdp.command:Emulation.setFocusEmulationEnabled" in events
