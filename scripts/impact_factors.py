"""Versioned datacenter energy & water scenario factor table (impact_factors.json).

Zero network access. Reads and writes strictly inside `$XDG_CONFIG_HOME/ai-monitor/`
using O_NOFOLLOW descriptor-safe reads, fstat ownership/mode/size checks, atomic 0600
writes, and flock serialization. Accepts pasted JSON only (no arbitrary path import).
"""

from __future__ import annotations

import copy
import errno
import fcntl
import json
import math
import os
import re
import stat
import tempfile
import urllib.parse
from pathlib import Path

from store import config_path, sanitize_text

SCHEMA_VERSION = 1
MAX_BYTES = 64 * 1024
FACTORS_FILE = "impact_factors.json"
PREV_FILE = "impact_factors.prev.json"
LOCK_FILE = "impact_factors.lock"
ENERGY_UNIT = "Wh/1k_tokens"
WATER_UNIT = "mL/1k_tokens"

_MAX_ENERGY_WH = 10_000.0
_MAX_WATER_ML = 100_000.0
_MAX_SOURCES = 12
_MAX_URL_CHARS = 300
_ISO_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


class ImpactFactorError(Exception):
    """Readable validation or safe-file error for impact factor tables."""


STATIC_RESEARCH_PROMPT = """Search recent peer-reviewed papers, lifecycle assessments, and official provider disclosures (2025-2026) on datacenter electricity consumption (Wh per 1,000 tokens) and water consumption (separating direct on-site cooling evaporation from indirect upstream power-plant water, in mL per 1,000 tokens) for text and coding LLM inference.

Return ONLY a valid JSON object matching this exact schema (no markdown commentary outside the JSON):
{
  "schema_version": 1,
  "version": "YYYY.MM-reviewed",
  "updated_at": "YYYY-MM-DD",
  "energy_unit": "Wh/1k_tokens",
  "water_unit": "mL/1k_tokens",
  "energy_wh_per_1k_tokens": { "low": 0.3, "mid": 1.0, "high": 2.5 },
  "direct_water_ml_per_1k_tokens": { "low": 0.05, "mid": 0.6, "high": 3.5 },
  "indirect_water_ml_per_1k_tokens": { "low": 0.5, "mid": 2.8, "high": 9.0 },
  "cache_read_weight": 0.1,
  "workload_basis": "Short plain-language description of the workload baseline and caveats.",
  "sources": [
    {
      "name": "Primary source title",
      "url": "https://example.org/primary-source",
      "published_date": "YYYY-MM-DD",
      "scope_note": "Model size, cooling/grid assumptions, direct vs indirect water, or median vs mean note."
    }
  ]
}

Rules:
- Enforce 0 <= low <= mid <= high for every range.
- Use exact units "Wh/1k_tokens" and "mL/1k_tokens".
- Do not convert per-prompt medians directly into per-token factors without explaining the token-count assumption in scope_note.
- Include 1 to 12 primary https:// sources only.
- Keep cache_read_weight between 0.0 and 1.0.
"""


def default_factor_table() -> dict:
    """Built-in reviewed default factor table matching Maprisma AI Journal."""
    return {
        "schema_version": SCHEMA_VERSION,
        "version": "2026.12-default",
        "updated_at": "2026-12-19",
        "energy_unit": ENERGY_UNIT,
        "water_unit": WATER_UNIT,
        "energy_wh_per_1k_tokens": {"low": 0.3, "mid": 1.0, "high": 2.5},
        "direct_water_ml_per_1k_tokens": {"low": 0.05, "mid": 0.6, "high": 3.5},
        "indirect_water_ml_per_1k_tokens": {"low": 0.5, "mid": 2.8, "high": 9.0},
        "cache_read_weight": 0.1,
        "workload_basis": (
            "Scenario range per 1,000 weighted active tokens (input + output + "
            "cache_write + cache_read × cache_read_weight) for text/coding LLM "
            "inference. Not metered telemetry; uncovered tasks are excluded."
        ),
        "sources": [
            {
                "name": "EcoLogits Methodology",
                "url": "https://ecologits.ai/latest/methodology/",
                "published_date": "2025-06",
                "scope_note": "Open-source LLM inference energy and water estimation methodology by model size and region.",
            },
            {
                "name": "Google — Measuring the environmental impact of AI inference (Gemini)",
                "url": "https://arxiv.org/abs/2508.15734",
                "published_date": "2025-08",
                "scope_note": "Median Gemini text prompt energy and direct cooling water footprint with full datacenter overhead.",
            },
            {
                "name": "Mistral AI — Environmental footprint & LCA methodology",
                "url": "https://mistral.ai/news/our-contribution-to-a-global-environmental-standard-for-ai",
                "published_date": "2025-07",
                "scope_note": "Lifecycle assessment separating datacenter inference water and upstream electricity generation.",
            },
            {
                "name": "IEA — Electricity 2025",
                "url": "https://www.iea.org/reports/electricity-2025",
                "published_date": "2025-02",
                "scope_note": "Global grid electricity and thermoelectric/hydro indirect water-intensity context for datacenters.",
            },
        ],
    }


def _round6(v: float) -> float:
    return round(float(v), 6)


def _round4(v: float) -> float:
    return round(float(v), 4)


def _fmt_exact(v: float) -> str:
    r = _round6(v)
    if r == 0:
        return "0"
    return f"{r:.6f}".rstrip("0").rstrip(".")


def _fmt_range_exact(r: dict) -> str:
    return f"{_fmt_exact(r['low'])} / {_fmt_exact(r['mid'])} / {_fmt_exact(r['high'])}"


def _require_text(raw, field: str, max_len: int, *, multiline: bool = False) -> str:
    if not isinstance(raw, str):
        raise ImpactFactorError(f"{field} must be a string.")
    clean = sanitize_text(raw, max_len, multiline=multiline).strip()
    if not clean:
        raise ImpactFactorError(f"{field} must not be empty.")
    return clean


def _require_https_url(raw, field: str) -> str:
    if not isinstance(raw, str):
        raise ImpactFactorError(f"{field} must be an https:// URL.")
    trimmed = raw.strip()
    if not trimmed or len(trimmed) > _MAX_URL_CHARS or _CTRL_RE.search(trimmed):
        raise ImpactFactorError(f"{field} must be a valid https:// URL (<= {_MAX_URL_CHARS} chars).")
    try:
        parsed = urllib.parse.urlparse(trimmed)
        host = parsed.hostname
    except ValueError:
        raise ImpactFactorError(f"{field} must use https:// with a valid host.") from None
    if parsed.scheme != "https" or not parsed.netloc or not host:
        raise ImpactFactorError(f"{field} must use https:// with a valid host.")
    return trimmed


def _require_range(raw, field: str, max_val: float) -> dict:
    if not isinstance(raw, dict):
        raise ImpactFactorError(f"{field} must be an object with low, mid, and high.")
    vals = {}
    for key in ("low", "mid", "high"):
        v = raw.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ImpactFactorError(f"{field}.{key} must be a finite number.")
        if isinstance(v, int):
            if v < 0 or v > max_val:
                raise ImpactFactorError(f"{field}.{key} must be between 0 and {max_val}.")
            f = float(v)
        else:
            try:
                if not math.isfinite(v):
                    raise ImpactFactorError(f"{field}.{key} must be a finite number.")
                f = float(v)
            except (OverflowError, ValueError, TypeError):
                raise ImpactFactorError(f"{field}.{key} must be a finite number.") from None
            if f < 0 or f > max_val:
                raise ImpactFactorError(f"{field}.{key} must be between 0 and {max_val}.")
        vals[key] = _round6(f)
    if not (vals["low"] <= vals["mid"] <= vals["high"]):
        raise ImpactFactorError(f"{field} must satisfy low <= mid <= high.")
    return vals


def parse_factor_json(raw_json: str) -> dict:
    """Strictly parse and validate an impact factor JSON document."""
    if not isinstance(raw_json, str):
        raise ImpactFactorError("Factor table JSON must be text.")
    if len(raw_json.encode("utf-8", errors="replace")) > MAX_BYTES:
        raise ImpactFactorError("Impact factor JSON exceeds the 64 KiB size limit.")
    try:
        decoded = json.loads(raw_json)
    except (ValueError, RecursionError) as exc:
        raise ImpactFactorError(f"Invalid JSON: {exc}") from None
    if not isinstance(decoded, dict):
        raise ImpactFactorError("Factor table must be a JSON object.")
    schema = decoded.get("schema_version")
    if isinstance(schema, bool) or schema != SCHEMA_VERSION:
        raise ImpactFactorError(f"Unsupported schema_version: expected {SCHEMA_VERSION}.")

    version = _require_text(decoded.get("version"), "version", 64)
    updated_at = _require_text(decoded.get("updated_at"), "updated_at", 32)
    if not _ISO_DATE_PREFIX_RE.match(updated_at):
        raise ImpactFactorError("updated_at must start with YYYY-MM-DD.")
    if decoded.get("energy_unit") != ENERGY_UNIT:
        raise ImpactFactorError(f'energy_unit must be "{ENERGY_UNIT}".')
    if decoded.get("water_unit") != WATER_UNIT:
        raise ImpactFactorError(f'water_unit must be "{WATER_UNIT}".')

    energy = _require_range(decoded.get("energy_wh_per_1k_tokens"), "energy_wh_per_1k_tokens", _MAX_ENERGY_WH)
    direct = _require_range(decoded.get("direct_water_ml_per_1k_tokens"), "direct_water_ml_per_1k_tokens", _MAX_WATER_ML)
    indirect = _require_range(decoded.get("indirect_water_ml_per_1k_tokens"), "indirect_water_ml_per_1k_tokens", _MAX_WATER_ML)

    raw_weight = decoded.get("cache_read_weight")
    if isinstance(raw_weight, bool) or not isinstance(raw_weight, (int, float)):
        raise ImpactFactorError("cache_read_weight must be a finite number (0 to 1).")
    if isinstance(raw_weight, int):
        if raw_weight < 0 or raw_weight > 1:
            raise ImpactFactorError("cache_read_weight must be between 0.0 and 1.0.")
        weight = _round4(float(raw_weight))
    else:
        try:
            if not math.isfinite(raw_weight):
                raise ImpactFactorError("cache_read_weight must be a finite number (0 to 1).")
            weight = _round4(float(raw_weight))
        except (OverflowError, ValueError, TypeError):
            raise ImpactFactorError("cache_read_weight must be a finite number (0 to 1).") from None
    if weight < 0.0 or weight > 1.0:
        raise ImpactFactorError("cache_read_weight must be between 0.0 and 1.0.")

    basis = _require_text(decoded.get("workload_basis"), "workload_basis", 400, multiline=True)
    raw_sources = decoded.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ImpactFactorError("sources must be a non-empty list.")
    if len(raw_sources) > _MAX_SOURCES:
        raise ImpactFactorError(f"sources must contain at most {_MAX_SOURCES} entries.")
    sources = []
    for i, item in enumerate(raw_sources):
        if not isinstance(item, dict):
            raise ImpactFactorError(f"sources[{i}] must be an object.")
        sources.append({
            "name": _require_text(item.get("name"), f"sources[{i}].name", 120),
            "url": _require_https_url(item.get("url"), f"sources[{i}].url"),
            "published_date": _require_text(item.get("published_date"), f"sources[{i}].published_date", 32),
            "scope_note": _require_text(item.get("scope_note"), f"sources[{i}].scope_note", 240, multiline=True),
        })

    return {
        "schema_version": SCHEMA_VERSION,
        "version": version,
        "updated_at": updated_at,
        "energy_unit": ENERGY_UNIT,
        "water_unit": WATER_UNIT,
        "energy_wh_per_1k_tokens": energy,
        "direct_water_ml_per_1k_tokens": direct,
        "indirect_water_ml_per_1k_tokens": indirect,
        "cache_read_weight": weight,
        "workload_basis": basis,
        "sources": sources,
    }


def _same_range(a: dict, b: dict) -> bool:
    return (
        _round6(a["low"]) == _round6(b["low"])
        and _round6(a["mid"]) == _round6(b["mid"])
        and _round6(a["high"]) == _round6(b["high"])
    )


def diff_factor_tables(current: dict, candidate: dict) -> list[str]:
    """Compare exact persisted values of two validated factor tables."""
    lines: list[str] = []
    if current["version"] != candidate["version"]:
        lines.append(f"version: {current['version']} -> {candidate['version']}")
    if current["updated_at"] != candidate["updated_at"]:
        lines.append(f"updated_at: {current['updated_at']} -> {candidate['updated_at']}")
    if not _same_range(current["energy_wh_per_1k_tokens"], candidate["energy_wh_per_1k_tokens"]):
        lines.append(
            f"energy (Wh/1k): {_fmt_range_exact(current['energy_wh_per_1k_tokens'])} -> "
            f"{_fmt_range_exact(candidate['energy_wh_per_1k_tokens'])}"
        )
    if not _same_range(current["direct_water_ml_per_1k_tokens"], candidate["direct_water_ml_per_1k_tokens"]):
        lines.append(
            f"direct water (mL/1k): {_fmt_range_exact(current['direct_water_ml_per_1k_tokens'])} -> "
            f"{_fmt_range_exact(candidate['direct_water_ml_per_1k_tokens'])}"
        )
    if not _same_range(current["indirect_water_ml_per_1k_tokens"], candidate["indirect_water_ml_per_1k_tokens"]):
        lines.append(
            f"indirect water (mL/1k): {_fmt_range_exact(current['indirect_water_ml_per_1k_tokens'])} -> "
            f"{_fmt_range_exact(candidate['indirect_water_ml_per_1k_tokens'])}"
        )
    if _round4(current["cache_read_weight"]) != _round4(candidate["cache_read_weight"]):
        lines.append(
            f"cache_read_weight: {_fmt_exact(_round4(current['cache_read_weight']))} -> "
            f"{_fmt_exact(_round4(candidate['cache_read_weight']))}"
        )
    if current["workload_basis"] != candidate["workload_basis"]:
        lines.append("workload_basis: updated")

    cur_urls = {s["url"]: s for s in current["sources"]}
    next_urls = {s["url"]: s for s in candidate["sources"]}
    for s in candidate["sources"]:
        prev = cur_urls.get(s["url"])
        if prev is None:
            lines.append(f"+ source: {s['name']} ({s['url']})")
        elif (
            prev["name"] != s["name"]
            or prev["published_date"] != s["published_date"]
            or prev["scope_note"] != s["scope_note"]
        ):
            lines.append(f"~ source: {s['name']} ({s['url']})")
    for s in current["sources"]:
        if s["url"] not in next_urls:
            lines.append(f"- source: {s['name']} ({s['url']})")
    return lines


def estimate_impact(totals: dict, factors: dict) -> dict:
    """Estimate energy and direct/indirect water scenario ranges from stats totals."""
    def non_neg(key: str) -> int:
        v = totals.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            return 0
        return int(v)

    total_works = non_neg("works")
    covered = non_neg("works_with_tokens")
    in_tok = non_neg("input_tokens")
    out_tok = non_neg("output_tokens")
    cr_tok = non_neg("cache_read_tokens")
    cw_tok = non_neg("cache_write_tokens")
    r_tok = non_neg("reasoning_tokens")
    active_tokens = in_tok + out_tok + cw_tok + round(cr_tok * float(factors["cache_read_weight"]))
    k = active_tokens / 1000.0

    def scale(r: dict) -> dict:
        return {
            "low": _round6(r["low"] * k),
            "mid": _round6(r["mid"] * k),
            "high": _round6(r["high"] * k),
        }

    return {
        "covered_works": covered,
        "total_works": total_works,
        "active_tokens": active_tokens,
        "cache_read_tokens": cr_tok,
        "reasoning_tokens": r_tok,
        "energy_wh": scale(factors["energy_wh_per_1k_tokens"]),
        "direct_water_ml": scale(factors["direct_water_ml_per_1k_tokens"]),
        "indirect_water_ml": scale(factors["indirect_water_ml_per_1k_tokens"]),
        "factor_version": factors["version"],
        "factor_updated_at": factors["updated_at"],
        "cache_overlap_uncertain": (cr_tok > 0 or cw_tok > 0),
        "has_estimate": covered > 0 and active_tokens > 0,
    }


def _config_dir(override: str | None = None) -> str:
    return override if override is not None else str(Path(config_path()).parent)


def _ensure_safe_dir(folder: str, uid: int) -> None:
    try:
        st = os.lstat(folder)
    except FileNotFoundError:
        Path(folder).mkdir(parents=True, exist_ok=True)
        os.chmod(folder, 0o700)
        st = os.lstat(folder)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or (st.st_mode & 0o022):
        raise ImpactFactorError(f"Settings folder {folder} is unsafe.")


def _read_safe_table_file(path: str, uid: int) -> dict | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ImpactFactorError(f"Refusing {path}: {exc.strerror or exc}.") from None
    try:
        st = os.fstat(fd)
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != uid
            or (st.st_mode & 0o022)
            or st.st_size > MAX_BYTES
        ):
            raise ImpactFactorError(
                f"Refusing {path}: must be a regular file owned by you, <= 64 KiB, and not writable by others."
            )
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, MAX_BYTES + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_BYTES:
                raise ImpactFactorError(f"Refusing {path}: exceeds 64 KiB limit.")
            chunks.append(chunk)
        raw = b"".join(chunks)
    finally:
        os.close(fd)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ImpactFactorError(f"Invalid UTF-8 in factor table: {exc}") from None
    return parse_factor_json(text)


def _atomic_write_private(path: str, text: str) -> None:
    folder = str(Path(path).parent)
    fd, tmp_path = tempfile.mkstemp(prefix=".impact-", dir=folder)
    try:
        os.fchmod(fd, 0o600)
        data = text.encode("utf-8")
        view = memoryview(data)
        sent = 0
        while sent < len(data):
            sent += os.write(fd, view[sent:])
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(tmp_path, path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _with_lock(folder: str, uid: int, fn):
    _ensure_safe_dir(folder, uid)
    lock_path = os.path.join(folder, LOCK_FILE)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise ImpactFactorError(f"Could not lock factor table: {exc.strerror or exc}.") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != uid or (st.st_mode & 0o022):
            raise ImpactFactorError(f"Refusing unsafe lock file: {lock_path}.")
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fn()
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def read_factors(*, config_dir: str | None = None) -> dict:
    """Read active impact factor table, falling back safely to built-in defaults."""
    uid = os.getuid()
    folder = _config_dir(config_dir)
    try:
        st = os.lstat(folder)
    except FileNotFoundError:
        return {
            "table": default_factor_table(),
            "is_custom": False,
            "can_rollback": False,
            "problem": None,
        }
    except OSError:
        return {
            "table": default_factor_table(),
            "is_custom": False,
            "can_rollback": False,
            "problem": f"Settings folder {folder} cannot be verified; using built-in factors.",
        }
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or (st.st_mode & 0o022):
        return {
            "table": default_factor_table(),
            "is_custom": False,
            "can_rollback": False,
            "problem": f"Settings folder {folder} is unsafe; using built-in factors.",
        }

    prev_path = os.path.join(folder, PREV_FILE)
    active_path = os.path.join(folder, FACTORS_FILE)
    try:
        can_rollback = _read_safe_table_file(prev_path, uid) is not None
    except ImpactFactorError:
        can_rollback = False

    try:
        table = _read_safe_table_file(active_path, uid)
    except ImpactFactorError as exc:
        return {
            "table": default_factor_table(),
            "is_custom": False,
            "can_rollback": can_rollback,
            "problem": f"{exc} Using built-in factors.",
        }
    if table is None:
        return {
            "table": default_factor_table(),
            "is_custom": False,
            "can_rollback": can_rollback,
            "problem": None,
        }
    return {
        "table": table,
        "is_custom": True,
        "can_rollback": can_rollback,
        "problem": None,
    }


def apply_factors(
    candidate: dict,
    *,
    config_dir: str | None = None,
    _before_prev_write=None,
    _before_active_write=None,
) -> dict:
    """Validate and atomically persist [candidate], preserving both active and backup on failure."""
    validated = parse_factor_json(json.dumps(candidate))
    uid = os.getuid()
    folder = _config_dir(config_dir)

    def _run():
        current = read_factors(config_dir=folder)["table"]
        if not diff_factor_tables(current, validated):
            return copy.deepcopy(current)
        active_path = os.path.join(folder, FACTORS_FILE)
        prev_path = os.path.join(folder, PREV_FILE)
        old_prev_bytes = None
        try:
            old_prev_table = _read_safe_table_file(prev_path, uid)
            if old_prev_table is not None:
                old_prev_bytes = json.dumps(old_prev_table, indent=2) + "\n"
        except ImpactFactorError:
            old_prev_bytes = None
        prev_written = False
        try:
            if _before_prev_write is not None:
                _before_prev_write()
            _atomic_write_private(prev_path, json.dumps(current, indent=2) + "\n")
            prev_written = True
            if _before_active_write is not None:
                _before_active_write()
            _atomic_write_private(active_path, json.dumps(validated, indent=2) + "\n")
        except OSError as exc:
            if prev_written:
                try:
                    if old_prev_bytes is not None:
                        _atomic_write_private(prev_path, old_prev_bytes)
                    else:
                        os.unlink(prev_path)
                except OSError:
                    pass
            raise ImpactFactorError(f"Could not save factor table: {exc.strerror or exc}.") from None
        return validated

    return _with_lock(folder, uid, _run)


def rollback_factors(*, config_dir: str | None = None) -> dict:
    """Restore impact_factors.prev.json into impact_factors.json and remove the backup."""
    uid = os.getuid()
    folder = _config_dir(config_dir)

    def _run():
        prev_path = os.path.join(folder, PREV_FILE)
        active_path = os.path.join(folder, FACTORS_FILE)
        prev = _read_safe_table_file(prev_path, uid)
        if prev is None:
            raise ImpactFactorError("No previous factor table is available to restore.")
        try:
            _atomic_write_private(active_path, json.dumps(prev, indent=2) + "\n")
            os.unlink(prev_path)
        except OSError as exc:
            if exc.errno != errno.ENOENT:
                raise ImpactFactorError(f"Could not roll back factor table: {exc.strerror or exc}.") from None
        return prev

    return _with_lock(folder, uid, _run)


def reset_factors(*, config_dir: str | None = None) -> dict:
    """Remove custom impact_factors.json (backing it up if custom) to restore defaults."""
    uid = os.getuid()
    folder = _config_dir(config_dir)

    def _run():
        snap = read_factors(config_dir=folder)
        active_path = os.path.join(folder, FACTORS_FILE)
        prev_path = os.path.join(folder, PREV_FILE)
        try:
            if snap["is_custom"]:
                _atomic_write_private(prev_path, json.dumps(snap["table"], indent=2) + "\n")
            if os.path.exists(active_path):
                os.unlink(active_path)
        except OSError as exc:
            raise ImpactFactorError(f"Could not reset factor table: {exc.strerror or exc}.") from None
        return default_factor_table()

    return _with_lock(folder, uid, _run)
