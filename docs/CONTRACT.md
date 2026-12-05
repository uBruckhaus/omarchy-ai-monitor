# AI Monitor: internal contract (v1, milestones 1+2)

Plugin id `ubruckhaus.ai-monitor`. Python 3 stdlib only. No network. Data private to the user.

## Paths
- Data dir: `$XDG_DATA_HOME/ai-monitor` (default `~/.local/share/ai-monitor`), mode 0700, created with umask 077.
- Database: `<data dir>/ai-monitor.sqlite3` (+ `-wal`, `-shm`), mode 0600, WAL, `busy_timeout=5000`, `PRAGMA user_version = 1`.
- Config: `$XDG_CONFIG_HOME/ai-monitor/config.json` (0600; v1 keys: `retention_days` int|null, default 365).
- A later Maprisma (Flutter/Rust) app opens the same database; schema changes are additive only, documented in docs/SCHEMA.md.

## Schema v1
`works`: id TEXT PK (time-sortable, e.g. `w-20261205-170412-<6 hex>`), title, topic, description, summary, highlights_json, tags_json,
status (`active`|`paused`|`done`), outcome (`done`|`partial`|`cancelled`|`auto_closed`|NULL),
agent, model, client (MCP clientInfo.name/version), language,
started_at, updated_at, ended_at (UTC ISO-8601 `Z`), active_seconds INTEGER, paused_at,
input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL, owner_pid INTEGER, owner_starttime INTEGER.
`notes`: id INTEGER PK, work_id FK ON DELETE CASCADE, ts, kind (`start`|`note`|`pause`|`resume`|`finish`|`auto_closed`), text. At most 50 per work.
`meta`: key PK, value.

## store.py API (milestone 1) — the MCP server (milestone 2) uses ONLY this
```
class StoreError(Exception)            # user-readable message, safe to show to the agent
open_store(data_dir: str | None = None) -> Store   # None → XDG default; enforces dir/file modes, refuses symlinked/foreign-owned dir or db
Store.close()
Store.start(title, *, topic=None, description=None, agent=None, model=None, client=None, language=None, tags=None, owner_pid=None, owner_starttime=None) -> dict   # the work
Store.update(work_id=None, *, title=None, topic=None, status=None, note=None, add_highlights=None, add_tags=None, input_tokens=None, output_tokens=None, cost_usd=None, owner_pid=None) -> dict
Store.finish(work_id=None, *, summary, highlights=None, outcome="done", duration_minutes=None, input_tokens=None, output_tokens=None, cost_usd=None, owner_pid=None) -> dict
Store.log(title, summary, *, topic=None, highlights=None, outcome="done", agent=None, model=None, client=None, started_at=None, duration_minutes=5, tags=None, input_tokens=None, output_tokens=None, cost_usd=None) -> dict
Store.get(work_id) -> dict | None
Store.list(*, days=7, topic=None, agent=None, status="all", query=None, limit=20) -> list[dict]
Store.active() -> list[dict]           # active + paused, with live active_seconds
Store.report(*, days=7, group_by="day", topic=None, agent=None) -> dict   # {"period":{from,to,days}, "totals":{works, active_seconds, input_tokens, output_tokens, cost_usd}, "groups":[{"key","works","active_seconds",...}], "items":[...short works...]}
Store.report_markdown(report: dict, language="en") -> str   # plain readable Markdown, English only in v1 strings is fine
Store.auto_close_owned(owner_pid, owner_starttime) -> int   # closes active/paused works opened by that server process (outcome auto_closed, summary = title + highlights)
Store.auto_close_orphans() -> int      # closes works whose owner process (pid + /proc starttime) is gone
Store.prune() -> int                   # retention from config; bounded batch
```
- `work_id=None` resolves to the single active work of `owner_pid` (or the single active work overall); 0 or >1 → StoreError naming the choices (id + title).
- Every text is sanitized at the write boundary: control chars removed (keep \n in summary/description), length caps (title 160, topic 60, description 500, note 240, summary 2000, highlight 200, tag 40; ≤12 highlights, ≤12 tags), secrets redacted to `[REDACTED]` (sk-…, ghp_/github_pat_, AIza…, xox?-…, AKIA…, `Bearer …`, PEM private key blocks, `user:pass@host` URLs, long hex/base64 tokens ≥ 32 chars after `key|token|secret|password` words).
- Dicts returned are JSON-serialisable; highlights/tags as lists.

## MCP surface (milestone 2) — `scripts/mcp_server.py`
stdio JSON-RPC 2.0, newline-delimited; protocol versions 2025-06-18, 2025-03-26, 2024-11-05 (echo the client's if supported, else latest).
Server name `ai-monitor`; `initialize` returns short `instructions` telling the agent to call work_start at the beginning of a real task and work_finish with a plain-language summary (no code, no secrets, no prompts) at the end.
Tools: `work_start`, `work_update`, `work_finish`, `work_log`, `work_list`, `work_report` (fields as in docs/plan-agy.md §1, renamed session_* → work_*, `estimated_cost_usd` → `cost_usd`, `activity_report` → `work_report`).
Resources: `aimonitor://active`, `aimonitor://recent`. Prompts: `finish_and_summarize`, `work_digest`.
The agent name defaults to `clientInfo.name` when the tool call omits it.
Limits: one line ≤ 512 KiB (longer → JSON-RPC parse error, line discarded without buffering it whole), batch ≤ 32, results capped.
On stdin EOF: `auto_close_owned(os.getpid(), own starttime)`. On startup: `auto_close_orphans()` + `prune()`.
stdout carries only protocol; diagnostics to stderr.

## Decisions (store.py, milestone 1)
- `open_store(data_dir)`: `data_dir` is the final folder (no `ai-monitor` appended). Extra keyword-only test hooks: `clock` (returns epoch seconds), `proc_root` (default `/proc`). An existing data folder that is only group/other-readable is tightened to 0700; a group/other-writable one is refused.
- Extra public helpers: `read_starttime(pid, proc_root="/proc") -> int | None` (field 22, for the server's own starttime), `sanitize_text`, `sanitize_list`, `redact_secrets`, `default_data_dir()`, `config_path()`, `MIGRATIONS` (version → additive migration function).
- A database with `user_version` greater than 1 is opened as-is (additive-only promise); it is never downgraded.
- No SQL CHECK constraints on status/outcome/kind (they would block additive changes); the values are enforced in Python.
- Returned work dicts: the public columns plus `highlights`/`tags` lists and a live `active_seconds`; `owner_pid`/`owner_starttime` and the `*_json` columns are not returned. The id key is `id`. `get()` adds `notes` (`ts`, `kind`, `text`).
- `active_seconds` while a work is `active` is the total up to `updated_at`; live value = `active_seconds + (now - updated_at)`. Every write to an active work folds the elapsed time in; pause freezes it; resume restarts counting at the resume time. (The Maprisma app must use the same rule.)
- Work-id resolution: with `owner_pid`, only that process's open works (active + paused) count; when it has none, there is NO fallback to other agents' works (error lists the open works). Without `owner_pid`: the single open work overall. An explicit `work_id` may be any work; a finished one → StoreError "already finished".
- `topic` defaults to `General`. Extra caps: agent 80, model 120, client 120, language 35, query 200.
- Tokens and cost are the work's totals: `update`/`finish` overwrite them (latest report wins). Negative, non-numeric, NaN/inf → StoreError; numeric strings are accepted.
- Highlights from `update(add_highlights)` are merged without duplicates, keeping the newest 12; tags keep the first 12. `finish(highlights=...)` replaces the list when given.
- Notes cap: after 50, the oldest non-`start` notes are dropped (the newest and the start note stay). pause/resume/start notes have no text; the finish note's text is the outcome.
- `log`: `started_at` naive times are local time; a future start (> 60 s) is an error; `ended_at` = start + duration, but never later than now.
- `list`/`report` window: works still open, or whose `ended_at` (else `updated_at`) lies within `days`. `days` clamps to 1..365, `limit` to 1..100; non-numbers fall back to the defaults. `status` also accepts `completed` (= done) and `open` (active + paused). `topic`/`agent` filters are case-insensitive exact matches.
- `report`: day keys are local dates of `started_at`; topic/agent groups are ordered by active time. Extra keys: `group_by`, `filters`, `items_truncated`; items (≤100) carry `summary` and `highlights`.
- Auto-close: owned (EOF) counts active time up to now; orphans count it only up to their last activity (`updated_at`), because the time of death is unknown. A process is alive only if `/proc/<pid>/stat` exists, belongs to our uid, is not a zombie and (when stored) its starttime matches. Works without `owner_pid` (e.g. from `log`) are never auto-closed.
- `prune`: a config that is missing, unreadable, a symlink, foreign-owned, > 64 KiB, invalid JSON, or has a non-int / < 1 / bool `retention_days` means the default 365 days; `null` keeps forever; values cap at 36500. Only finished works are pruned, at most 10 batches of 500 per call; `meta.last_prune` is recorded.
