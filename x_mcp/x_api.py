"""Optional Official X API v2 client with DPAPI/PBKDF2 encrypted token storage.

Supports OAuth 2.0 User Context access tokens (and optional App-Only Bearer tokens for read-only
lookups). Never logs or echoes raw tokens, client secrets, or refresh tokens.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

import httpx

from .config import X_API_BASE_URL, ensure_private_dir, get_default_config_dir, mask_secret
from .crypto import read_encrypted_json, write_encrypted_json
from .policy import load_policy
from .vault import XVault


def _tokens_dir(config_dir: Path | None = None) -> Path:
    return ensure_private_dir(Path(config_dir or get_default_config_dir()) / "tokens")


def _safe_slug(account_id: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(account_id or "").strip())
    if not clean:
        raise ValueError("account_id is required")
    return clean[:120]


def _token_file(account_id: str, config_dir: Path | None = None) -> Path:
    return _tokens_dir(config_dir) / f"{_safe_slug(account_id)}.enc.json"


def store_api_credentials(
    *,
    account_id: str,
    access_token: str,
    bearer_token: str = "",
    refresh_token: str = "",
    client_id: str = "",
    user_id: str = "",
    display_name: str = "",
    handle: str = "",
    vault: XVault | None = None,
    config_dir: Path | None = None,
) -> dict[str, Any]:
    """Encrypt and persist X API v2 credentials locally (never echoed in output)."""
    clean_access = str(access_token or "").strip()
    clean_bearer = str(bearer_token or "").strip()
    if not clean_access and not clean_bearer:
        raise ValueError("Provide access_token (OAuth2 user token) or bearer_token (app-only).")
    payload = {
        "account_id": account_id.strip(),
        "access_token": clean_access,
        "bearer_token": clean_bearer,
        "refresh_token": str(refresh_token or "").strip(),
        "client_id": str(client_id or "").strip(),
        "user_id": str(user_id or "").strip(),
        "display_name": str(display_name or "").strip(),
        "handle": str(handle or "").strip().lstrip("@"),
        "stored_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    path = _token_file(account_id, config_dir=config_dir)
    write_encrypted_json(path, payload, config_dir=config_dir)
    if vault is not None:
        vault.upsert_account(
            account_id=account_id.strip(),
            auth_mode="x_api_v2",
            display_name=display_name.strip() or account_id.strip(),
            handle=handle.strip().lstrip("@"),
            user_id=user_id.strip(),
            status="configured",
            meta={"token_preview": mask_secret(clean_access or clean_bearer)},
        )
    return {
        "status": "stored",
        "account_id": account_id.strip(),
        "auth_mode": "x_api_v2",
        "token_preview": mask_secret(clean_access or clean_bearer),
        "encrypted_path": str(path),
    }


def load_api_credentials(account_id: str, config_dir: Path | None = None) -> dict[str, Any]:
    path = _token_file(account_id, config_dir=config_dir)
    if not path.is_file():
        raise FileNotFoundError(f"No encrypted X API credentials found for account_id={account_id!r}.")
    return read_encrypted_json(path, config_dir=config_dir)


class XApiV2Client:
    """Official X API v2 HTTP client (opt-in complement to TWiN's Bridge MV3)."""

    def __init__(self, vault: XVault, *, config_dir: Path | None = None) -> None:
        self.vault = vault
        self.config_dir = config_dir

    def _headers(self, creds: dict[str, Any], *, prefer_user_token: bool = True) -> dict[str, str]:
        tok = (creds.get("access_token") if prefer_user_token else None) or creds.get("bearer_token") or creds.get("access_token") or ""
        if not tok:
            raise ValueError("Stored X API credentials contain no usable token.")
        return {
            "Authorization": f"Bearer {tok}",
            "Content-Type": "application/json",
            "User-Agent": "roshi-x-mcp/0.1.0",
        }

    def verify_account(self, account_id: str) -> dict[str, Any]:
        creds = load_api_credentials(account_id, config_dir=self.config_dir)
        url = f"{X_API_BASE_URL}/2/users/me?user.fields=id,name,username,description,public_metrics,profile_image_url,verified"
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.get(url, headers=self._headers(creds, prefer_user_token=True))
                data = resp.json() if resp.content else {}
            if resp.status_code >= 400:
                return {"ok": False, "status_code": resp.status_code, "error": data}
            user = data.get("data") or {}
            handle = str(user.get("username") or creds.get("handle") or "").lstrip("@")
            name = str(user.get("name") or creds.get("display_name") or handle or account_id)
            uid = str(user.get("id") or creds.get("user_id") or "")
            self.vault.upsert_account(
                account_id=account_id,
                auth_mode="x_api_v2",
                display_name=name,
                handle=handle,
                user_id=uid,
                status="connected",
                meta={"public_metrics": user.get("public_metrics") or {}},
            )
            return {
                "ok": True,
                "account_id": account_id,
                "user_id": uid,
                "handle": handle,
                "display_name": name,
                "public_metrics": user.get("public_metrics") or {},
            }
        except Exception as exc:
            return {"ok": False, "account_id": account_id, "error": str(exc)}

    def publish_post(
        self,
        *,
        account_id: str,
        body: str,
        reply_to_post_id: str = "",
        quote_post_id: str = "",
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        pol = load_policy(self.config_dir)
        pol.assert_mutation_allowed("publish_x_post_api", surface="posts", dry_run=dry_run, confirm=confirm, account_id=account_id)
        text = str(body or "").strip()
        if not text:
            raise ValueError("Post body cannot be empty.")

        payload: dict[str, Any] = {"text": text}
        if reply_to_post_id.strip():
            payload["reply"] = {"in_reply_to_tweet_id": reply_to_post_id.strip()}
        if quote_post_id.strip():
            payload["quote_tweet_id"] = quote_post_id.strip()

        if dry_run:
            draft = self.vault.save_draft(
                surface="posts",
                kind="post",
                body=text,
                target_label=f"x_api_v2:{account_id}",
                meta={"payload": payload, "mode": "x_api_v2"},
            )
            return {
                "status": "dry_run_preview",
                "mode": "x_api_v2",
                "account_id": account_id,
                "char_count": len(text),
                "payload": payload,
                "draft_id": draft["draft_id"],
                "message": "Dry-run preview staged. Pass dry_run=False, confirm=True after user approval to publish.",
            }

        creds = load_api_credentials(account_id, config_dir=self.config_dir)
        url = f"{X_API_BASE_URL}/2/tweets"
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(url, headers=self._headers(creds, prefer_user_token=True), json=payload)
            data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            return {"ok": False, "status_code": resp.status_code, "error": data}
        tweet = data.get("data") or {}
        tid = str(tweet.get("id") or "")
        self.vault.upsert_post(
            post_id=tid or f"api-{dt.datetime.now(dt.timezone.utc).timestamp()}",
            account_id=account_id,
            surface="posts",
            author_handle=creds.get("handle") or "",
            author_name=creds.get("display_name") or "",
            body=text,
            post_url=f"https://x.com/i/web/status/{tid}" if tid else "",
            posted_at=dt.datetime.now(dt.timezone.utc).isoformat(),
            meta={"source": "x_api_v2"},
        )
        self.vault.log_audit("publish_x_post_api", {"account_id": account_id, "post_id": tid})
        return {
            "ok": True,
            "status": "published",
            "mode": "x_api_v2",
            "post_id": tid,
            "post_url": f"https://x.com/i/web/status/{tid}" if tid else "",
        }
