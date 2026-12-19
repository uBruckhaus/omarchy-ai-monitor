"""AI Monitor reporting and export helpers (milestone 4).

Builds user-facing views (today, history, stats) and atomic Markdown exports
using ONLY the public ``store.py`` API (see docs/CONTRACT.md).

Python 3 standard library only.  No network, no subprocesses.
"""

from __future__ import annotations

import csv
import datetime as _dt
import io
import math
import os
import re
import stat
import sys
import tempfile
import time

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from store import (  # noqa: E402  (the one Markdown escaper + topic group helpers)
    EXPORT_LIMIT,
    UNCATEGORISED_ID,
    _local_day_start_ts,
    group_display,
    md_escape,
    topic_groups as load_topic_groups,
)

__all__ = [
    "ReportError",
    "today",
    "history",
    "stats",
    "export",
    "default_export_dir",
]

MAX_DAYS = 365
DEFAULT_HISTORY_DAYS = 30
DEFAULT_EXPORT_DAYS = 30
MAX_LIST_WORKS = 100
MAX_MARKDOWN_EXPORT_WORKS = 2000
MAX_EXPORT_WORKS = EXPORT_LIMIT
MAX_AGENT_QUERIES = 20
MAX_GROUP_QUERIES = 33

VALID_PERIODS = ("7d", "30d", "all")
VALID_FORMATS = ("markdown", "csv")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_CONTROL_INLINE = re.compile(
    "[\x00-\x1f\x7f-\x9f"
    "\u200b\u200e\u200f\u2028\u2029\u202a-\u202e\u2060\u2066-\u2069\ufeff\ufff9-\ufffb"
    "\ud800-\udfff]"
)
_CONTROL_MULTI = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    "\u200b\u200e\u200f\u2028\u2029\u202a-\u202e\u2060\u2066-\u2069\ufeff\ufff9-\ufffb"
    "\ud800-\udfff]"
)


class ReportError(ValueError):
    """A readable reporting or export problem."""


# --------------------------------------------------------------------------
# Time and formatting helpers
# --------------------------------------------------------------------------

def _euid() -> int:
    return os.geteuid()


def _parse_iso_ts(text) -> int | None:
    if not isinstance(text, str) or not 10 <= len(text) <= 40:
        return None
    try:
        parsed = _dt.datetime.fromisoformat(text.strip().replace("z", "Z"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    try:
        return int(parsed.timestamp())
    except (OverflowError, OSError, ValueError):
        return None


def _local_date(ts: int) -> _dt.date:
    return _dt.datetime.fromtimestamp(int(ts), tz=_dt.timezone.utc).astimezone().date()


def _local_day(iso_text) -> str | None:
    ts = _parse_iso_ts(iso_text)
    if ts is None:
        return None
    return _local_date(ts).isoformat()


def _store_now_ts(store, report: dict | None = None) -> int:
    """Obtain the store's current epoch seconds via the public report() API."""
    if report is None:
        report = store.report(days=1, group_by="day")
    period = report.get("period") if isinstance(report, dict) else None
    to_iso = period.get("to") if isinstance(period, dict) else None
    ts = _parse_iso_ts(to_iso)
    return ts if ts is not None else int(time.time())


def _validate_days(days, default: int) -> int:
    if days is None:
        return default
    if isinstance(days, bool) or not isinstance(days, (int, float, str)):
        raise ReportError("days must be a whole number between 1 and 365.")
    try:
        num = int(days) if isinstance(days, int) else int(float(str(days).strip()))
    except (ValueError, OverflowError):
        raise ReportError("days must be a whole number between 1 and 365.") from None
    return min(max(num, 1), MAX_DAYS)


def _validate_day(day) -> str | None:
    if day is None:
        return None
    if not isinstance(day, str):
        raise ReportError("day must be YYYY-MM-DD.")
    clean = day.strip()
    if not clean:
        return None
    if not _DAY_RE.match(clean):
        raise ReportError("day must be YYYY-MM-DD.")
    try:
        _dt.date.fromisoformat(clean)
    except ValueError:
        raise ReportError("day must be YYYY-MM-DD.") from None
    return clean


def _effective_end_ts(work: dict, now_ts: int) -> int:
    start_ts = _parse_iso_ts(work.get("started_at"))
    if start_ts is None:
        return now_ts
    status = work.get("status")
    if status == "active":
        return max(start_ts, now_ts)
    if status == "paused":
        ref = work.get("paused_at") or work.get("updated_at") or work.get("started_at")
    else:
        ref = work.get("ended_at") or work.get("updated_at") or work.get("started_at")
    end_ts = _parse_iso_ts(ref)
    if end_ts is None:
        return start_ts
    return max(start_ts, end_ts)


def group_history_works_by_day(works: list[dict], *, exact_day: str | None = None,
                               now_ts: int | None = None) -> list[dict]:
    """Group works by local day (YYYY-MM-DD), newest day first.

    When exact_day is provided, every matching work is bucketed under that day.
    Otherwise, each entry's ``works`` list holds works started on that day, and
    ``timeline_works`` additionally carries midnight-crossing continuations from
    earlier days whose span overlaps that local day (never duplicating cards).
    """
    clean_exact = _validate_day(exact_day)
    resolved_now = int(time.time()) if now_ts is None else int(now_ts)
    normalized = [_normalize_work(w) for w in works]

    def _sort_key(w: dict) -> tuple[str, str]:
        return (w.get("started_at") or "", w.get("id") or "")

    if clean_exact is not None:
        if not normalized:
            return []
        normalized.sort(key=_sort_key, reverse=True)
        return [{
            "day": clean_exact,
            "works": normalized,
            "timeline_works": list(normalized),
        }]

    buckets: dict[str, list[dict]] = {}
    timeline_by_day: dict[str, list[dict]] = {}
    timeline_seen: dict[str, set[str]] = {}

    def _add_timeline(day_key: str, work: dict) -> None:
        wid = str(work.get("id") or "")
        seen = timeline_seen.setdefault(day_key, set())
        if wid and wid in seen:
            return
        if wid:
            seen.add(wid)
        timeline_by_day.setdefault(day_key, []).append(work)

    for work in normalized:
        ref = work.get("started_at") or work.get("ended_at") or work.get("updated_at")
        start_day = _local_day(ref) or "unknown"
        buckets.setdefault(start_day, []).append(work)
        _add_timeline(start_day, work)

    existing_days = {d for d in buckets if d != "unknown"}
    for work in normalized:
        start_ts = _parse_iso_ts(work.get("started_at"))
        if start_ts is None:
            continue
        start_date = _local_date(start_ts)
        end_ts = _effective_end_ts(work, resolved_now)
        if end_ts <= start_ts:
            continue
        end_date = _local_date(end_ts)
        cursor = start_date + _dt.timedelta(days=1)
        guard = 0
        while cursor <= end_date and guard < 366:
            day_start_ts = _local_day_start_ts(cursor)
            if end_ts > day_start_ts:
                day_key = cursor.isoformat()
                if day_key in existing_days:
                    _add_timeline(day_key, work)
            cursor += _dt.timedelta(days=1)
            guard += 1

    ordered_days = sorted(
        buckets.keys(),
        key=lambda d: (d != "unknown", d),
        reverse=True,
    )
    result = []
    for day_key in ordered_days:
        day_works = buckets[day_key]
        day_works.sort(key=_sort_key, reverse=True)
        t_works = timeline_by_day.get(day_key, day_works)
        result.append({
            "day": day_key,
            "works": day_works,
            "timeline_works": t_works,
        })
    return result


def _int_seconds(value) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        num = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, num)


def _nullable_int(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _nullable_cost(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return round(num, 6)


def _format_duration(seconds: int) -> str:
    seconds = _int_seconds(seconds)
    if seconds == 0:
        return "0 min"
    if seconds < 60:
        return "under 1 min"
    minutes = seconds // 60
    hours, mins = divmod(minutes, 60)
    if hours:
        return f"{hours} h {mins:02d} min"
    return f"{mins} min"


def _md_inline(text, cap: int = 500) -> str:
    if text is None:
        return ""
    cleaned = _CONTROL_INLINE.sub(" ", str(text))
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > cap:
        cleaned = cleaned[: cap - 1].rstrip() + "…"
    return md_escape(cleaned)


def _md_block(text, cap: int = 2000) -> str:
    if text is None:
        return ""
    cleaned = str(text).replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    cleaned = _CONTROL_MULTI.sub("", cleaned)
    lines = [" ".join(line.split()) for line in cleaned.split("\n")]
    cleaned = "\n".join(lines).strip()
    if len(cleaned) > cap:
        cleaned = cleaned[: cap - 1].rstrip() + "…"
    return md_escape(cleaned)


def _normalize_work(work: dict) -> dict:
    item = dict(work)
    item["active_seconds"] = _int_seconds(item.get("active_seconds"))
    if not isinstance(item.get("highlights"), list):
        item["highlights"] = []
    if not isinstance(item.get("tags"), list):
        item["tags"] = []
    return item


# --------------------------------------------------------------------------
# Public reporting API
# --------------------------------------------------------------------------

def today(store) -> dict:
    """Return today's open works (live) and finished works (newest first)."""
    now_ts = _store_now_ts(store)
    today_day = _local_date(now_ts).isoformat()

    live = [_normalize_work(w) for w in store.active()]
    # Query 2 days so a 25-hour local DST day is never clipped.
    candidates = store.list(days=2, status="done", limit=MAX_LIST_WORKS)
    done = []
    for raw in candidates:
        work = _normalize_work(raw)
        ref = work.get("ended_at") or work.get("started_at") or work.get("updated_at")
        if _local_day(ref) == today_day:
            done.append(work)

    done.sort(
        key=lambda w: (
            w.get("ended_at") or w.get("started_at") or "",
            w.get("started_at") or "",
            w.get("id") or "",
        ),
        reverse=True,
    )
    return {
        "day": today_day,
        "live": live,
        "done": done,
    }


def history(store, *, days=DEFAULT_HISTORY_DAYS, day=None, topic=None, agent=None,
            group=None, query=None, before_started_at=None, before_id=None,
            limit=None) -> list[dict]:
    """Return works grouped by local day (YYYY-MM-DD), newest day first."""
    clean_days = _validate_days(days, DEFAULT_HISTORY_DAYS)
    clean_day = _validate_day(day)
    clean_limit = MAX_LIST_WORKS if limit is None else max(1, min(MAX_LIST_WORKS, int(limit)))
    works = store.list(
        days=clean_days,
        day=clean_day,
        topic=topic,
        agent=agent,
        group=group,
        query=query,
        status="all",
        limit=clean_limit,
        before_started_at=before_started_at,
        before_id=before_id,
    )
    return group_history_works_by_day(
        works, exact_day=clean_day, now_ts=_store_now_ts(store),
    )


def _group_meta_map() -> tuple[dict[str, dict], dict[str, int]]:
    groups_cfg = load_topic_groups()
    meta = {g["id"]: group_display(g, idx) for idx, g in enumerate(groups_cfg)}
    meta[UNCATEGORISED_ID] = group_display({"id": UNCATEGORISED_ID})
    order = {g["id"]: idx for idx, g in enumerate(groups_cfg)}
    order[UNCATEGORISED_ID] = len(groups_cfg)
    return meta, order


def _iso_week(day_text: str | None) -> str | None:
    if not isinstance(day_text, str) or len(day_text) != 10:
        return None
    try:
        iso = _dt.date.fromisoformat(day_text).isocalendar()
    except ValueError:
        return None
    return f"{iso.year}-W{iso.week:02d}"


def _build_shares(groups: list[dict], total_seconds: int, total_works: int) -> list[dict]:
    out = []
    for grp in groups:
        secs = _int_seconds(grp.get("active_seconds"))
        works = max(0, int(grp.get("works") or 0))
        if total_seconds > 0:
            raw_share = secs / total_seconds
        elif total_works > 0:
            raw_share = works / total_works
        else:
            raw_share = 0.0
        share = round(max(0.0, min(1.0, raw_share)), 4)
        row = {
            "key": str(grp.get("key") or "unknown"),
            "works": works,
            "active_seconds": secs,
            "share": share,
        }
        if "group" in grp:
            row["group"] = grp["group"]
        if "color" in grp:
            row["color"] = grp["color"]
        if "topic_key" in grp:
            row["topic_key"] = grp["topic_key"]
        out.append(row)
    return out


def _build_by_group(group_rows: list[dict], total_seconds: int, total_works: int) -> list[dict]:
    out = []
    for grp in group_rows:
        if not isinstance(grp, dict):
            continue
        secs = _int_seconds(grp.get("seconds") if grp.get("seconds") is not None
                            else grp.get("active_seconds"))
        works = max(0, int(grp.get("works") or 0))
        if total_seconds > 0:
            raw_share = secs / total_seconds
        elif total_works > 0:
            raw_share = works / total_works
        else:
            raw_share = 0.0
        share = round(max(0.0, min(1.0, raw_share)), 4)
        topics_out = []
        for t in (grp.get("topics") or [])[:10]:
            if not isinstance(t, dict):
                continue
            topics_out.append({
                "topic": str(t.get("topic") or "General"),
                "topic_key": str(t.get("topic_key") or t.get("key") or ""),
                "works": max(0, int(t.get("works") or 0)),
                "seconds": _int_seconds(t.get("seconds")),
                "cost_usd": _nullable_cost(t.get("cost_usd") if "cost_usd" in t else t.get("cost")),
            })
        out.append({
            "id": str(grp.get("id") or UNCATEGORISED_ID),
            "name": str(grp.get("name") or grp.get("key") or "Uncategorised"),
            "color": str(grp.get("color") or "#6e738d"),
            "icon": str(grp.get("icon") or "folder"),
            "works": works,
            "seconds": secs,
            "active_seconds": secs,
            "tokens": max(0, int(grp.get("tokens") or 0)),
            "cost_usd": _nullable_cost(grp.get("cost_usd")),
            "share": share,
            "topics": topics_out,
        })
    return out


def _build_daily(store, daily_days: int, now_ts: int, rep_day: dict,
                 agent_groups: list[dict], group_rows: list[dict],
                 group_filter: str | None) -> list[dict]:
    today_date = _local_date(now_ts)
    calendar_days = [
        (today_date - _dt.timedelta(days=offset)).isoformat()
        for offset in range(daily_days - 1, -1, -1)
    ]
    day_set = set(calendar_days)

    day_totals: dict[str, int] = {d: 0 for d in calendar_days}
    for grp in rep_day.get("groups") or []:
        key = grp.get("key")
        if key in day_set:
            day_totals[key] = _int_seconds(grp.get("active_seconds"))

    per_day_agent: dict[str, dict[str, int]] = {d: {} for d in calendar_days}
    per_day_group: dict[str, dict[str, int]] = {d: {} for d in calendar_days}
    if not rep_day.get("items_truncated"):
        for item in rep_day.get("items") or []:
            day = _local_day(item.get("started_at"))
            if day not in day_set:
                continue
            secs = _int_seconds(item.get("active_seconds"))
            agent_key = item.get("agent") or "unknown"
            bucket = per_day_agent[day]
            bucket[agent_key] = bucket.get(agent_key, 0) + secs
            gid = item.get("group") or UNCATEGORISED_ID
            gbucket = per_day_group[day]
            gbucket[gid] = gbucket.get(gid, 0) + secs
    else:
        # More than 100 works in the window: query per-agent daily rollups.
        seen_fold = set()
        queried = 0
        for grp in agent_groups:
            if queried >= MAX_AGENT_QUERIES:
                break
            agent_key = str(grp.get("key") or "")
            if not agent_key or agent_key == "unknown":
                continue
            folded = agent_key.casefold()
            if folded in seen_fold:
                continue
            seen_fold.add(folded)
            queried += 1
            sub = store.report(days=daily_days, group_by="day", agent=agent_key, group=group_filter)
            for day_grp in sub.get("groups") or []:
                day = day_grp.get("key")
                if day not in day_set:
                    continue
                secs = _int_seconds(day_grp.get("active_seconds"))
                if secs > 0:
                    per_day_agent[day][agent_key] = secs
        for day in calendar_days:
            accounted = sum(per_day_agent[day].values())
            remainder = day_totals[day] - accounted
            if remainder > 0:
                key = "unknown" if queried < MAX_AGENT_QUERIES else "other"
                per_day_agent[day][key] = per_day_agent[day].get(key, 0) + remainder

        if group_filter:
            for day in calendar_days:
                if day_totals[day] > 0:
                    per_day_group[day][group_filter] = day_totals[day]
        else:
            for grp in group_rows[:MAX_GROUP_QUERIES]:
                gid = str(grp.get("id") or "")
                if not gid:
                    continue
                sub = store.report(days=daily_days, group_by="day", group=gid)
                for day_grp in sub.get("groups") or []:
                    day = day_grp.get("key")
                    if day not in day_set:
                        continue
                    secs = _int_seconds(day_grp.get("active_seconds"))
                    if secs > 0:
                        per_day_group[day][gid] = secs

    daily = []
    for day in calendar_days:
        agents_map = {
            k: int(v)
            for k, v in sorted(per_day_agent[day].items(), key=lambda kv: (-kv[1], kv[0]))
            if v > 0
        }
        groups_map = {
            k: int(v)
            for k, v in sorted(per_day_group[day].items(), key=lambda kv: (-kv[1], kv[0]))
            if v > 0
        }
        daily.append({
            "day": day,
            "active_seconds": int(day_totals[day]),
            "by_agent": agents_map,
            "by_group": groups_map,
        })
    return daily


def _build_group_weekly(store, days, rep_group: dict, group_filter: str | None) -> list[dict]:
    per_week: dict[str, dict[str, int]] = {}
    if not rep_group.get("items_truncated"):
        for item in rep_group.get("items") or []:
            week = _iso_week(_local_day(item.get("started_at")))
            if not week:
                continue
            secs = _int_seconds(item.get("active_seconds"))
            gid = item.get("group") or UNCATEGORISED_ID
            wb = per_week.setdefault(week, {})
            wb[gid] = wb.get(gid, 0) + secs
    else:
        gids = [group_filter] if group_filter else [
            str(g.get("id") or "") for g in (rep_group.get("groups") or [])[:MAX_GROUP_QUERIES]
            if g.get("id")
        ]
        for gid in gids:
            sub = store.report(days=days, group_by="day", group=gid)
            for day_grp in sub.get("groups") or []:
                week = _iso_week(day_grp.get("key"))
                if not week:
                    continue
                secs = _int_seconds(day_grp.get("active_seconds"))
                if secs > 0:
                    wb = per_week.setdefault(week, {})
                    wb[gid] = wb.get(gid, 0) + secs

    out = []
    for week in sorted(per_week.keys()):
        gmap = {
            k: int(v)
            for k, v in sorted(per_week[week].items(), key=lambda kv: (-kv[1], kv[0]))
            if v > 0
        }
        total = sum(gmap.values())
        if total > 0 or gmap:
            out.append({
                "week": week,
                "active_seconds": int(total),
                "by_group": gmap,
            })
    return out


def _build_group_agent(store, days, rep_group: dict,
                       group_meta: dict[str, dict],
                       group_order: dict[str, int]) -> list[dict]:
    cells: dict[tuple[str, str], dict] = {}
    group_totals: dict[str, int] = {}
    if not rep_group.get("items_truncated"):
        for item in rep_group.get("items") or []:
            gid = item.get("group") or UNCATEGORISED_ID
            agent = item.get("agent") or "unknown"
            secs = _int_seconds(item.get("active_seconds"))
            cost = _nullable_cost(item.get("cost_usd"))
            cell = cells.setdefault((gid, agent), {"works": 0, "seconds": 0, "cost": None})
            cell["works"] += 1
            cell["seconds"] += secs
            if cost is not None:
                cell["cost"] = round((cell["cost"] or 0.0) + cost, 6)
            group_totals[gid] = group_totals.get(gid, 0) + secs
    else:
        for grp in (rep_group.get("groups") or [])[:MAX_GROUP_QUERIES]:
            gid = str(grp.get("id") or "")
            if not gid:
                continue
            group_totals[gid] = _int_seconds(grp.get("seconds") or grp.get("active_seconds"))
            sub = store.report(days=days, group_by="agent", group=gid)
            for agrp in sub.get("groups") or []:
                agent = str(agrp.get("key") or "unknown")
                cells[(gid, agent)] = {
                    "works": max(0, int(agrp.get("works") or 0)),
                    "seconds": _int_seconds(agrp.get("active_seconds")),
                    "cost": _nullable_cost(agrp.get("cost_usd")),
                }

    ordered = sorted(
        cells.items(),
        key=lambda kv: (
            -group_totals.get(kv[0][0], 0),
            group_order.get(kv[0][0], 999),
            -kv[1]["seconds"],
            kv[0][1],
        ),
    )
    out = []
    for (gid, agent), cell in ordered:
        meta = group_meta.get(gid, group_display({"id": gid}))
        out.append({
            "group": gid,
            "group_name": meta["name"],
            "color": meta["color"],
            "agent": agent,
            "works": cell["works"],
            "seconds": cell["seconds"],
            "cost_usd": cell["cost"],
        })
    return out


def _build_group_trend(store, days, rep_group: dict, group_filter: str | None,
                       group_meta: dict[str, dict]) -> list[dict]:
    if days is None:
        trend_days = 30
        rep_curr = store.report(days=trend_days, group_by="group", group=group_filter)
    else:
        trend_days = days
        rep_curr = rep_group
    rep_double = store.report(days=trend_days * 2, group_by="group", group=group_filter)
    curr_secs: dict[str, int] = {}
    double_secs: dict[str, int] = {}
    meta_seen: dict[str, dict] = {}

    for grp in rep_curr.get("groups") or []:
        gid = str(grp.get("id") or "")
        if not gid:
            continue
        curr_secs[gid] = _int_seconds(grp.get("seconds") if grp.get("seconds") is not None
                                      else grp.get("active_seconds"))
        meta_seen[gid] = {
            "name": str(grp.get("name") or grp.get("key") or gid),
            "color": str(grp.get("color") or "#6e738d"),
            "icon": str(grp.get("icon") or "folder"),
        }

    for grp in rep_double.get("groups") or []:
        gid = str(grp.get("id") or "")
        if not gid:
            continue
        double_secs[gid] = _int_seconds(grp.get("seconds") if grp.get("seconds") is not None
                                        else grp.get("active_seconds"))
        if gid not in meta_seen:
            meta_seen[gid] = {
                "name": str(grp.get("name") or grp.get("key") or gid),
                "color": str(grp.get("color") or "#6e738d"),
                "icon": str(grp.get("icon") or "folder"),
            }

    out = []
    for gid in set(curr_secs) | set(double_secs):
        curr = curr_secs.get(gid, 0)
        prev = max(0, double_secs.get(gid, 0) - curr)
        if curr == 0 and prev == 0:
            continue
        meta = meta_seen.get(gid) or group_meta.get(gid) or group_display({"id": gid})
        out.append({
            "id": gid,
            "name": meta["name"],
            "color": meta["color"],
            "icon": meta["icon"],
            "current_seconds": curr,
            "previous_seconds": prev,
            "delta_seconds": curr - prev,
        })
    out.sort(key=lambda r: (-max(r["current_seconds"], r["previous_seconds"]),
                            -abs(r["delta_seconds"]), r["id"]))
    return out


def stats(store, *, period: str = "7d", group: str | None = None) -> dict:
    """Aggregate totals, agent/topic/group shares, and series for 7d, 30d, or all.

    "all" has no cutoff (everything kept); the store's group and item caps
    still bound it.  The daily series covers the last 30 days then.
    """
    if period is None:
        period = "7d"
    if not isinstance(period, str) or period not in VALID_PERIODS:
        raise ReportError('period must be "7d", "30d", or "all".')

    clean_group = group if isinstance(group, str) and group else None
    if hasattr(store, "stats_data"):
        return store.stats_data(period=period, group=clean_group)

    if period == "7d":
        days, daily_days = 7, 7
    elif period == "30d":
        days, daily_days = 30, 30
    else:
        days, daily_days = None, 30

    rep_agent = store.report(days=days, group_by="agent", group=clean_group)
    rep_topic = store.report(days=days, group_by="topic", group=clean_group)
    rep_group = store.report(days=days, group_by="group", group=clean_group)
    rep_day = store.report(days=daily_days, group_by="day", group=clean_group)
    now_ts = _store_now_ts(store, rep_agent)

    raw_totals = rep_agent.get("totals") or {}
    total_works = max(0, int(raw_totals.get("works") or 0))
    total_seconds = _int_seconds(raw_totals.get("active_seconds"))

    totals = {
        "works": total_works,
        "active_seconds": total_seconds,
        "input_tokens": _nullable_int(raw_totals.get("input_tokens")),
        "output_tokens": _nullable_int(raw_totals.get("output_tokens")),
        "cost_usd": _nullable_cost(raw_totals.get("cost_usd")),
    }

    agent_groups = rep_agent.get("groups") or []
    topic_rows = rep_topic.get("groups") or []
    group_rows = rep_group.get("groups") or []

    by_agent = _build_shares(agent_groups, total_seconds, total_works)
    by_topic = _build_shares(topic_rows, total_seconds, total_works)
    by_group = _build_by_group(group_rows, total_seconds, total_works)

    if daily_days == days:
        daily_agents = agent_groups
        daily_groups = group_rows
    else:
        daily_agents = store.report(days=daily_days, group_by="agent", group=clean_group).get("groups") or []
        daily_groups = store.report(days=daily_days, group_by="group", group=clean_group).get("groups") or []
    daily = _build_daily(store, daily_days, now_ts, rep_day, daily_agents, daily_groups, clean_group)

    group_meta, group_order = _group_meta_map()
    group_weekly = _build_group_weekly(store, days, rep_group, clean_group)
    group_agent = _build_group_agent(store, days, rep_group, group_meta, group_order)
    group_trend = _build_group_trend(store, days, rep_group, clean_group, group_meta)

    # Per payment type (store schema v2): "subscription", "per_use", "local",
    # "free" or "unset" (no type set for the agent when the work started);
    # subscriptions per plan ("plan" None = no plan named).
    by_billing = []
    for entry in (rep_agent.get("by_billing") or [])[:20]:
        if not isinstance(entry, dict):
            continue
        key = str(entry.get("key") or "unset")[:20]
        plan = entry.get("plan") if key == "subscription" else None
        by_billing.append({
            "key": key,
            "plan": str(plan)[:80] if plan else None,
            "works": max(0, int(entry.get("works") or 0)),
            "active_seconds": _int_seconds(entry.get("active_seconds")),
            "cost_usd": _nullable_cost(entry.get("cost_usd")),
        })

    return {
        "period": period,
        "group": clean_group,
        "totals": totals,
        "by_agent": by_agent,
        "by_topic": by_topic,
        "by_group": by_group,
        "by_billing": by_billing,
        "daily": daily,
        "group_weekly": group_weekly,
        "group_agent": group_agent,
        "group_trend": group_trend,
    }


# --------------------------------------------------------------------------
# Export helpers and public export()
# --------------------------------------------------------------------------

def default_export_dir() -> str:
    """Default export directory: ~/Documents/AI Monitor."""
    return os.path.join(os.path.expanduser("~"), "Documents", "AI Monitor")


def _prepare_export_dir(path: str) -> str:
    """Create (0700) and verify the export folder, refusing symlinks and foreign owners."""
    raw = os.path.expanduser(str(path))
    if not raw or "\x00" in raw:
        raise ReportError("Export folder path is invalid.")
    abs_path = os.path.abspath(raw)

    # Check existing path before any mkdir so a symlink is refused immediately.
    try:
        lst = os.lstat(abs_path)
    except FileNotFoundError:
        lst = None
    except OSError as exc:
        raise ReportError(f"Cannot inspect export folder {abs_path}: {exc.strerror}.") from None

    if lst is not None:
        if stat.S_ISLNK(lst.st_mode):
            raise ReportError(f"Refusing export folder {abs_path}: it is a symbolic link.")
        if not stat.S_ISDIR(lst.st_mode):
            raise ReportError(f"Refusing export folder {abs_path}: it is not a folder.")
    else:
        parent = os.path.dirname(abs_path)
        old_umask = os.umask(0o077)
        try:
            try:
                if parent and parent != abs_path:
                    os.makedirs(parent, mode=0o700, exist_ok=True)
                os.mkdir(abs_path, 0o700)
            except FileExistsError:
                pass
            except OSError as exc:
                raise ReportError(
                    f"Cannot create export folder {abs_path}: {exc.strerror}."
                ) from None
        finally:
            os.umask(old_umask)

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(abs_path, flags)
    except OSError as exc:
        raise ReportError(f"Refusing export folder {abs_path}: {exc.strerror}.") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise ReportError(f"Refusing export folder {abs_path}: it is not a folder.")
        if st.st_uid != _euid():
            raise ReportError(f"Refusing export folder {abs_path}: it belongs to another user.")
        if st.st_mode & 0o022:
            raise ReportError(
                f"Refusing export folder {abs_path}: other users can write to it."
            )
        if stat.S_IMODE(st.st_mode) != 0o700:
            try:
                os.fchmod(fd, 0o700)
            except OSError as exc:
                raise ReportError(
                    f"Could not set the export folder {abs_path} to owner-only: {exc.strerror}"
                ) from None
    finally:
        os.close(fd)
    return abs_path


def _check_export_target_file(dest_path: str) -> None:
    try:
        st = os.lstat(dest_path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ReportError(f"Cannot inspect export file {dest_path}: {exc.strerror}.") from None
    if stat.S_ISLNK(st.st_mode):
        raise ReportError(f"Refusing export file {dest_path}: it is a symbolic link.")
    if not stat.S_ISREG(st.st_mode):
        raise ReportError(f"Refusing export file {dest_path}: it is not a regular file.")
    if st.st_uid != _euid():
        raise ReportError(f"Refusing export file {dest_path}: it belongs to another user.")


def _atomic_write_0600(directory: str, dest_path: str, content: str) -> None:
    payload = content.encode("utf-8")
    old_umask = os.umask(0o077)
    fd = None
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".ai-monitor-", suffix=".tmp", dir=directory)
    except OSError as exc:
        raise ReportError(f"Cannot create export file in {directory}: {exc.strerror}.") from None
    finally:
        os.umask(old_umask)

    try:
        os.fchmod(fd, 0o600)
        view = memoryview(payload)
        written = 0
        while written < len(view):
            chunk = os.write(fd, view[written:])
            if chunk <= 0:
                raise OSError("short write")
            written += chunk
        os.fsync(fd)
        os.close(fd)
        fd = None
        os.replace(tmp_path, dest_path)
        tmp_path = None
    except OSError as exc:
        raise ReportError(f"Could not write export file {dest_path}: {exc.strerror}.") from None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    try:
        dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def _render_markdown(period: dict, totals: dict, days_grouped: list[dict],
                     clean_days: int, by_group: list[dict] | None = None,
                     *, include_usage: bool = True, exact_day: str | None = None,
                     filters: list[str] | None = None,
                     export_limit: int = MAX_MARKDOWN_EXPORT_WORKS) -> str:
    start = _md_inline(str(period.get("from", ""))[:10], 20)
    end = _md_inline(str(period.get("to", ""))[:10], 20)
    total_works = max(0, int(totals.get("works") or 0))
    total_secs = _int_seconds(totals.get("active_seconds"))

    period_line = (
        f"Day: {_md_inline(exact_day, 20)}"
        if exact_day
        else f"Period: {start} to {end} ({clean_days} days)"
    )
    lines = [
        "# AI Monitor — Work Log",
        "",
        period_line,
        f"Works: {total_works} · Active time: {_format_duration(total_secs)}",
    ]
    if filters:
        lines.append("Filters: " + " · ".join(filters))

    if include_usage:
        usage_bits = []
        itok = totals.get("input_tokens")
        otok = totals.get("output_tokens")
        if itok is not None or otok is not None:
            tok_parts = []
            if itok is not None:
                tok_parts.append(f"{int(itok):,} in")
            if otok is not None:
                tok_parts.append(f"{int(otok):,} out")
            usage_bits.append("Tokens: " + ", ".join(tok_parts))
        cost = totals.get("cost_usd")
        if cost is not None:
            usage_bits.append(f"Cost: ${float(cost):,.2f}")
        if usage_bits:
            lines.append(" · ".join(usage_bits))

    if by_group:
        lines += [
            "",
            "## By group",
            "",
            "| Group | Works | Active time | Share |",
            "| --- | ---: | ---: | ---: |",
        ]
        for grp in by_group:
            gname = _md_inline(grp.get("name") or grp.get("key") or "Uncategorised", 60)
            gworks = max(0, int(grp.get("works") or 0))
            gsecs = _int_seconds(grp.get("seconds") if grp.get("seconds") is not None
                                 else grp.get("active_seconds"))
            gshare = int(round(max(0.0, min(1.0, float(grp.get("share") or 0.0))) * 100))
            lines.append(f"| {gname} | {gworks} | {_format_duration(gsecs)} | {gshare}% |")

    if not days_grouped:
        lines += ["", "No work entries recorded in this period."]
        return "\n".join(lines) + "\n"

    exported_count = 0
    for day_entry in days_grouped:
        day_label = _md_inline(day_entry.get("day") or "unknown", 32)
        lines += ["", f"## {day_label}"]
        for work in day_entry.get("works") or []:
            exported_count += 1
            title = _md_inline(work.get("title") or "Untitled work", 160)
            agent = _md_inline(work.get("agent") or "Unknown agent", 80)
            topic = _md_inline(work.get("topic") or "General", 60)
            duration = _format_duration(_int_seconds(work.get("active_seconds")))
            state = work.get("outcome") or work.get("status") or ""
            state_label = _md_inline(str(state).replace("_", " "), 40)

            meta_parts = [f"Agent: {agent}", f"Topic: {topic}", f"Time: {duration}"]
            if state_label:
                meta_parts.append(f"Status: {state_label}")

            lines += ["", f"### {title}", f"- {' · '.join(meta_parts)}"]

            summary = _md_block(work.get("summary"), 2000)
            if summary:
                lines += ["", summary]

            highlights = work.get("highlights") or []
            clean_highlights = [_md_inline(h, 200) for h in highlights if _md_inline(h, 200)]
            if clean_highlights:
                lines += ["", "Highlights:"]
                for bullet in clean_highlights:
                    lines.append(f"- {bullet}")

    if total_works > exported_count:
        lines += ["", f"Showing the latest {exported_count} of {total_works} works (limit {export_limit})."]

    return "\n".join(lines) + "\n"


CSV_COLUMNS = (
    "started_at",
    "ended_at",
    "title",
    "topic",
    "group",
    "agent",
    "model",
    "active_seconds",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "outcome",
    "cache_read_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
)


def _format_cost_decimal(value) -> str:
    """Format cost_usd as a plain decimal: no exponent, no trailing zeros, <= 6 decimals (§8.12)."""
    cost = _nullable_cost(value)
    if cost is None:
        return ""
    text = f"{cost:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _csv_cell(value) -> str:
    """Format one CSV cell with stored value as-is and formula injection guard (§9.3)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, int):
        text = str(value)
    elif isinstance(value, float):
        text = _format_cost_decimal(value)
    else:
        text = str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        text = "'" + text
    return text


def _render_csv(works: list[dict], group_meta: dict[str, dict],
                group_names: dict[str, str] | None = None) -> str:
    """RFC 4180 CSV export, UTF-8, one row per work item."""
    buf = io.StringIO()
    writer = csv.writer(buf, dialect="excel", lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for work in works:
        gid = work.get("group") or UNCATEGORISED_ID
        if group_names and gid in group_names and group_names[gid]:
            gname = group_names[gid]
        else:
            gname = (group_meta.get(gid) or group_display({"id": gid}))["name"]
        writer.writerow([
            _csv_cell(work.get("started_at")),
            _csv_cell(work.get("ended_at")),
            _csv_cell(work.get("title")),
            _csv_cell(work.get("topic") or "General"),
            _csv_cell(gname),
            _csv_cell(work.get("agent")),
            _csv_cell(work.get("model")),
            _csv_cell(_int_seconds(work.get("active_seconds"))),
            _csv_cell(_nullable_int(work.get("input_tokens"))),
            _csv_cell(_nullable_int(work.get("output_tokens"))),
            _csv_cell(_format_cost_decimal(work.get("cost_usd"))),
            _csv_cell(work.get("outcome")),
            _csv_cell(_nullable_int(work.get("cache_read_tokens"))),
            _csv_cell(_nullable_int(work.get("cache_write_tokens"))),
            _csv_cell(_nullable_int(work.get("reasoning_tokens"))),
        ])
    return buf.getvalue()


def export(store, *, days=DEFAULT_EXPORT_DAYS, day=None, fmt: str = "markdown",
           target_dir: str | None = None, topic: str | None = None,
           agent: str | None = None, group: str | None = None,
           query: str | None = None,
           group_names: dict[str, str] | None = None,
           include_usage: bool = True) -> str:
    """Export work history atomically as Markdown or CSV and return the file path."""
    if not isinstance(fmt, str) or fmt not in VALID_FORMATS:
        raise ReportError('fmt must be "markdown" or "csv".')
    clean_days = _validate_days(days, DEFAULT_EXPORT_DAYS)
    clean_day = _validate_day(day)
    clean_query = query.strip() if isinstance(query, str) and query.strip() else None

    directory = _prepare_export_dir(default_export_dir() if target_dir is None else target_dir)

    if fmt == "csv":
        if hasattr(store, "export_works"):
            try:
                works = store.export_works(
                    days=clean_days,
                    day=clean_day,
                    topic=topic,
                    agent=agent,
                    group=group,
                    query=clean_query,
                    limit=MAX_EXPORT_WORKS,
                )
            except TypeError:
                works = store.export_works(
                    days=clean_days,
                    topic=topic,
                    agent=agent,
                    group=group,
                    limit=MAX_EXPORT_WORKS,
                )
            now_ts = int(store._now()) if hasattr(store, "_now") else _store_now_ts(store)
        else:
            works = sorted(
                store.list(
                    days=clean_days,
                    day=clean_day,
                    topic=topic,
                    agent=agent,
                    group=group,
                    query=clean_query,
                    status="all",
                    limit=MAX_LIST_WORKS,
                ),
                key=lambda w: (w.get("started_at") or "", w.get("id") or ""),
            )
            now_ts = _store_now_ts(store)
        today_day = _local_date(now_ts).isoformat()
        file_day = clean_day or today_day
        group_meta, _order = _group_meta_map()
        filename = f"ai-monitor-{file_day}.csv"
        dest_path = os.path.join(directory, filename)
        _check_export_target_file(dest_path)
        content = _render_csv(works, group_meta, group_names=group_names)
        _atomic_write_0600(directory, dest_path, content)
        return dest_path

    rep = store.report(
        days=clean_days, day=clean_day, group_by="group",
        topic=topic, agent=agent, group=group,
    )
    now_ts = _store_now_ts(store, rep)
    today_day = _local_date(now_ts).isoformat()
    file_day = clean_day or today_day
    period = rep.get("period") if isinstance(rep.get("period"), dict) else {}

    collected: list[dict] = []
    seen_ids: set[str] = set()
    cursor_started_at = None
    cursor_id = None
    while len(collected) < MAX_MARKDOWN_EXPORT_WORKS:
        try:
            page = store.list(
                days=clean_days,
                day=clean_day,
                topic=topic,
                agent=agent,
                group=group,
                query=clean_query,
                status="all",
                limit=MAX_LIST_WORKS,
                before_started_at=cursor_started_at,
                before_id=cursor_id,
            )
        except TypeError:
            page = store.list(
                days=clean_days,
                topic=topic,
                agent=agent,
                group=group,
                query=clean_query,
                status="all",
                limit=MAX_LIST_WORKS,
            )
            collected.extend(page[:MAX_MARKDOWN_EXPORT_WORKS])
            break
        if not page:
            break
        for row in page:
            if len(collected) >= MAX_MARKDOWN_EXPORT_WORKS:
                break
            rid = str(row.get("id") or "")
            if rid:
                if rid in seen_ids:
                    continue
                seen_ids.add(rid)
            collected.append(row)
        if len(page) < MAX_LIST_WORKS:
            break
        last = page[-1]
        next_started = last.get("started_at")
        next_id = last.get("id")
        if not next_started or not next_id:
            break
        cursor_started_at = next_started
        cursor_id = next_id

    days_grouped = group_history_works_by_day(
        collected, exact_day=clean_day, now_ts=now_ts,
    )

    if clean_query:
        matched_works = collected
        total_secs = sum(_int_seconds(w.get("active_seconds")) for w in matched_works)
        in_toks = [_nullable_int(w.get("input_tokens")) for w in matched_works]
        out_toks = [_nullable_int(w.get("output_tokens")) for w in matched_works]
        costs = [_nullable_cost(w.get("cost_usd")) for w in matched_works]
        totals = {
            "works": len(matched_works),
            "active_seconds": total_secs,
            "input_tokens": sum(x for x in in_toks if x is not None) if any(x is not None for x in in_toks) else None,
            "output_tokens": sum(x for x in out_toks if x is not None) if any(x is not None for x in out_toks) else None,
            "cost_usd": round(sum(x for x in costs if x is not None), 6) if any(x is not None for x in costs) else None,
        }
        g_agg: dict[str, dict] = {}
        for w in matched_works:
            gid = w.get("group") or UNCATEGORISED_ID
            b = g_agg.setdefault(gid, {"key": gid, "works": 0, "active_seconds": 0})
            b["works"] += 1
            b["active_seconds"] += _int_seconds(w.get("active_seconds"))
        by_group = _build_by_group(list(g_agg.values()), totals["active_seconds"], totals["works"])
    else:
        raw_totals = rep.get("totals") or {}
        totals = {
            "works": max(0, int(raw_totals.get("works") or 0)),
            "active_seconds": _int_seconds(raw_totals.get("active_seconds")),
            "input_tokens": _nullable_int(raw_totals.get("input_tokens")),
            "output_tokens": _nullable_int(raw_totals.get("output_tokens")),
            "cost_usd": _nullable_cost(raw_totals.get("cost_usd")),
        }
        by_group = _build_by_group(rep.get("groups") or [], totals["active_seconds"], totals["works"])

    if group_names:
        for grp in by_group:
            gid = grp.get("id")
            if gid and group_names.get(gid):
                grp["name"] = group_names[gid]

    filter_bits = []
    if topic and str(topic).strip():
        filter_bits.append(f"Topic: {_md_inline(topic, 60)}")
    if agent and str(agent).strip():
        filter_bits.append(f"Agent: {_md_inline(agent, 80)}")
    if group and str(group).strip():
        group_meta, _order = _group_meta_map()
        g_label = (group_names or {}).get(str(group)) or (group_meta.get(str(group)) or group_display({"id": str(group)}))["name"]
        filter_bits.append(f"Group: {_md_inline(g_label, 60)}")
    if clean_query:
        filter_bits.append(f"Search: {_md_inline(clean_query, 80)}")

    filename = f"ai-monitor-{file_day}.md"
    dest_path = os.path.join(directory, filename)
    _check_export_target_file(dest_path)

    content = _render_markdown(
        period, totals, days_grouped, clean_days, by_group=by_group,
        include_usage=bool(include_usage), exact_day=clean_day,
        filters=filter_bits, export_limit=MAX_MARKDOWN_EXPORT_WORKS,
    )
    _atomic_write_0600(directory, dest_path, content)
    return dest_path
