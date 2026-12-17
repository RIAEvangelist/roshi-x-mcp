"""Recurring Content Cadence Engine for Roshi's X MCP.

Built for multi-episode video & thread rollouts (e.g., Roshi's MCPs series, KEMPO-100 Showdown
episodes, product launches, or custom weekly themes):
  - Generates timezone-aware recurring publish slots (e.g., Tue/Thu 09:30 America/Chicago)
    without ever colliding across overlapping cadences when `avoid_dates` is supplied.
  - Stages every episode safely in `cadence_items` with video paths, optional reply/thread
    follow-ups, YouTube/GitHub links, and character-length verification.
  - Enqueues staged episodes into `scheduled_posts` (`local_queue` or X `native` scheduler)
    strictly behind a `dry_run=True` preview gate (`dry_run=False, confirm=True` to commit).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .policy import load_policy
from .vault import XVault

_WEEKDAY_MAP: dict[str, int] = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tues": 1,
    "tuesday": 1,
    "wed": 2,
    "wednesday": 2,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}


def parse_weekdays(weekdays: list[str] | str) -> list[int]:
    if isinstance(weekdays, str):
        raw = [p.strip() for p in weekdays.replace(";", ",").split(",") if p.strip()]
    else:
        raw = [str(p).strip() for p in weekdays if str(p).strip()]
    nums: list[int] = []
    for tok in raw:
        key = tok.lower()
        if key not in _WEEKDAY_MAP:
            raise ValueError(f"Unsupported weekday {tok!r}. Use mon, tue, wed, thu, fri, sat, sun.")
        idx = _WEEKDAY_MAP[key]
        if idx not in nums:
            nums.append(idx)
    if not nums:
        raise ValueError("At least one weekday is required.")
    return sorted(nums)


def generate_cadence_slots(
    *,
    count: int,
    weekdays: list[str] | str,
    post_time_local: str = "09:30",
    timezone_name: str = "America/Chicago",
    start_after_iso: str = "",
    avoid_iso_dates: set[str] | None = None,
) -> list[str]:
    """Return `count` ISO-8601 timezone-aware timestamps matching `weekdays` & `post_time_local`."""
    if count <= 0:
        return []
    tz = ZoneInfo(timezone_name)
    allowed_days = set(parse_weekdays(weekdays))
    hh, mm = (int(x) for x in post_time_local.strip().split(":", 1))
    if start_after_iso.strip():
        base = dt.datetime.fromisoformat(start_after_iso.strip().replace("Z", "+00:00"))
        if base.tzinfo is None:
            base = base.replace(tzinfo=tz)
        else:
            base = base.astimezone(tz)
    else:
        base = dt.datetime.now(tz)

    avoid = avoid_iso_dates or set()
    slots: list[str] = []
    cursor_date = base.date()
    guard = 0
    while len(slots) < count and guard < 1500:
        guard += 1
        if cursor_date.weekday() in allowed_days:
            cand = dt.datetime(cursor_date.year, cursor_date.month, cursor_date.day, hh, mm, tzinfo=tz)
            if cand > base and cursor_date.isoformat() not in avoid:
                slots.append(cand.isoformat())
        cursor_date += dt.timedelta(days=1)
    return slots


def validate_x_item(item: dict[str, Any]) -> dict[str, Any]:
    """Check character counts and media file existence for an X cadence item."""
    body = str(item.get("body") or "").strip()
    thread_items = [str(t or "").strip() for t in (item.get("thread_items") or []) if str(t or "").strip()]
    media_paths = [str(p or "").strip() for p in (item.get("media_paths") or []) if str(p or "").strip()]
    missing_media = [p for p in media_paths if not Path(p).expanduser().exists()]
    warnings: list[str] = []
    if len(body) > 280:
        warnings.append(f"Primary post is {len(body)} chars (>280 standard X limit; requires X Premium or shortening).")
    for idx, t in enumerate(thread_items, start=2):
        if len(t) > 280:
            warnings.append(f"Thread reply #{idx} is {len(t)} chars (>280 standard X limit).")
    if missing_media:
        warnings.append(f"Missing media files: {missing_media}")
    return {
        "valid": not missing_media,
        "char_count": len(body),
        "thread_count": 1 + len(thread_items),
        "media_count": len(media_paths),
        "missing_media": missing_media,
        "warnings": warnings,
    }


def plan_and_enqueue_cadence(
    vault: XVault,
    *,
    slug: str,
    start_after_iso: str = "",
    schedule_mode: str | None = None,
    avoid_other_cadences: bool = True,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Assign recurring slots to all `staged` items in a cadence series and optionally enqueue them."""
    series = vault.get_cadence_series(slug)
    if not series:
        raise ValueError(f"Cadence series {slug!r} not found.")

    pol = load_policy(vault.config_dir)
    pol.assert_mutation_allowed(
        "enqueue_cadence",
        surface="posts",
        dry_run=dry_run,
        confirm=confirm,
        account_id=series.get("account_id") or "",
    )

    items = vault.list_cadence_items(series["cadence_id"])
    staged = [it for it in items if it.get("status") in ("staged", "draft")]
    if not staged:
        return {
            "status": "no_staged_items",
            "cadence": series,
            "total_items": len(items),
            "planned": [],
        }

    # Avoid dates already occupied by scheduled items in this cadence (and optionally other cadences)
    occupied_dates = {
        str(it.get("scheduled_for") or "")[:10]
        for it in items
        if it.get("status") in ("scheduled", "published") and it.get("scheduled_for")
    }
    if avoid_other_cadences:
        for sp in vault.list_scheduled_posts(status="scheduled", limit=500):
            if sp.get("schedule_at"):
                occupied_dates.add(str(sp["schedule_at"])[:10])
    slots = generate_cadence_slots(
        count=len(staged),
        weekdays=series.get("weekdays") or ["tue", "thu"],
        post_time_local=series.get("post_time_local") or "09:30",
        timezone_name=series.get("timezone") or "America/Chicago",
        start_after_iso=start_after_iso,
        avoid_iso_dates=occupied_dates,
    )
    mode = (schedule_mode or series.get("schedule_mode") or "local_queue").strip().lower()

    planned: list[dict[str, Any]] = []
    for it, slot in zip(staged, slots):
        check = validate_x_item(it)
        entry = {
            "episode_index": it["episode_index"],
            "episode_key": it["episode_key"],
            "title": it["title"],
            "scheduled_for": slot,
            "schedule_mode": mode,
            "char_count": check["char_count"],
            "thread_count": check["thread_count"],
            "media_paths": it.get("media_paths") or [],
            "validation": check,
        }
        if not dry_run:
            kind = "video" if any(str(p).lower().endswith((".mp4", ".mov", ".webm")) for p in (it.get("media_paths") or [])) else ("thread" if it.get("thread_items") else "post")
            sch = vault.save_scheduled_post(
                body=it["body"],
                schedule_at=slot,
                schedule_mode=mode,
                kind=kind,
                account_id=series.get("account_id") or "",
                thread_items=it.get("thread_items") or [],
                media_paths=it.get("media_paths") or [],
                cadence_id=series["cadence_id"],
                episode_key=it["episode_key"],
                status="scheduled",
            )
            vault.upsert_cadence_item(
                cadence_id=series["cadence_id"],
                episode_index=it["episode_index"],
                episode_key=it["episode_key"],
                title=it["title"],
                body=it["body"],
                thread_items=it.get("thread_items") or [],
                media_paths=it.get("media_paths") or [],
                youtube_url=it.get("youtube_url") or "",
                reference_url=it.get("reference_url") or "",
                scheduled_for=slot,
                schedule_id=sch["schedule_id"],
                status="scheduled",
                meta=it.get("meta") or {},
            )
            entry["schedule_id"] = sch["schedule_id"]
            entry["status"] = "scheduled"
        else:
            entry["status"] = "dry_run_planned"
        planned.append(entry)

    if not dry_run:
        vault.log_audit("enqueue_cadence", {"slug": series["slug"], "count": len(planned), "mode": mode})

    return {
        "status": "dry_run_preview" if dry_run else "enqueued",
        "cadence": series,
        "count": len(planned),
        "planned": planned,
        "message": (
            "Cadence schedule preview ready. Confirm with dry_run=False, confirm=True to lock these slots into the schedule queue."
            if dry_run
            else f"Enqueued {len(planned)} episodes into {mode} schedule queue."
        ),
    }
