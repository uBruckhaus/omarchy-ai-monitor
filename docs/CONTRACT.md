# AI Monitor: internal contract (milestones 1–5)

Plugin id `ubruckhaus.ai-monitor`. Python 3 stdlib only. No network. Data private to the user.

## Paths
- Data dir: `$XDG_DATA_HOME/ai-monitor` (default `~/.local/share/ai-monitor`), mode 0700, created with umask 077.
- Database: `<data dir>/ai-monitor.sqlite3` (+ `-wal`, `-shm`), mode 0600, WAL, `busy_timeout=5000`, `PRAGMA user_version = 1` (2 since milestone 5).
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
Store.update(work_id=None, *, title=None, topic=None, status=None, note=None, add_highlights=None, add_tags=None, input_tokens=None, output_tokens=None, cost_usd=None, owner_pid=None, owner_starttime=None) -> dict
Store.finish(work_id=None, *, summary, highlights=None, outcome="done", duration_minutes=None, input_tokens=None, output_tokens=None, cost_usd=None, owner_pid=None, owner_starttime=None) -> dict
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
Since 0.1.1 the read items (`work_list`, `work_report`, both resources, `work_digest`) exist only with the opt-in, see "Reading the history (0.1.1)" below.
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
- Work-id resolution: with `owner_pid`, only that process's open works (active + paused) count; when it has none, there is NO fallback to other agents' works. Without `owner_pid`: the single open work overall. Without `owner_pid` an explicit `work_id` may be any work; with it, see "Reading the history (0.1.1)". A finished one → StoreError "already finished".
- `topic` defaults to `General`. Extra caps: agent 80, model 120, client 120, language 35, query 200.
- Tokens and cost are the work's totals: `update`/`finish` overwrite them (latest report wins). Negative, non-numeric, NaN/inf → StoreError; numeric strings are accepted.
- Highlights from `update(add_highlights)` are merged without duplicates, keeping the newest 12; tags keep the first 12. `finish(highlights=...)` replaces the list when given.
- Notes cap: after 50, the oldest non-`start` notes are dropped (the newest and the start note stay). pause/resume/start notes have no text; the finish note's text is the outcome.
- `log`: `started_at` naive times are local time; a future start (> 60 s) is an error; `ended_at` = start + duration, but never later than now.
- `list`/`report` window: works still open, or whose `ended_at` (else `updated_at`) lies within `days`. `days` clamps to 1..365, `limit` to 1..100; non-numbers fall back to the defaults. `status` also accepts `completed` (= done) and `open` (active + paused). `topic`/`agent` filters are case-insensitive exact matches.
- `report`: day keys are local dates of `started_at`; topic/agent groups are ordered by active time. Extra keys: `group_by`, `filters`, `items_truncated`; items (≤100) carry `summary` and `highlights`.
- Auto-close: owned (EOF) counts active time up to now; orphans count it only up to their last activity (`updated_at`), because the time of death is unknown. A process is alive only if `/proc/<pid>/stat` exists, belongs to our uid, is not a zombie and (when stored) its starttime matches. Works without `owner_pid` (e.g. from `log`) are never auto-closed.
- `prune`: a missing config (or one without `retention_days`) means the default 365 days; `null` keeps forever; values cap at 36500. A config that exists but is a symlink, foreign-owned, group/other-writable, not a regular file, unreadable, > 64 KiB, invalid JSON, not an object, or has a non-int / < 1 / bool `retention_days` skips pruning (returns 0, `meta.last_prune` unchanged): we never delete on a guess. Only finished works are pruned, at most 10 batches of 500 per call; `meta.last_prune` is recorded.

## Milestone 3 — `scripts/connect.py` (agent connector; the panel map uses it)
Agents (ids): `claude` (Claude Code), `agy` (Antigravity), `gemini` (Gemini CLI), `opencode`, `copilot` (Copilot CLI), `lmstudio` (LM Studio) = auto connect; `codex`, `goose` = manual (copy guide) in v1. Config paths/keys: docs/plan-agy.md §2 (verify each against what the tool really reads; prefer the documented user-scope file).
```
detect(*, home=None) -> list[dict]   # one per known agent, fixed order:
   {id, label, mode: "auto"|"manual", installed: bool, connected: bool, rule: bool,
    config_path, rule_path, problem: str|None}   # problem = readable reason Connect is not possible (file too big, symlink, foreign owner, parse error …)
connect(agent_id, *, with_rule=True, home=None) -> dict   # the agent's detect() entry after the change; raises ConnectError(readable)
disconnect(agent_id, *, home=None) -> dict                # removes our MCP entry + our marked rule block only
undo(*, home=None) -> dict | None                         # reverses the LAST connect/disconnect (inverse operation, not a byte restore); None when nothing to undo
guide(agent_id, *, home=None) -> dict                     # {title, steps:[plain sentences], config_snippet, rule_text} for manual agents (and as "what Connect changes" for auto ones)
server_command() -> list[str]                             # absolute argv of the MCP server launcher (scripts/ai-monitor-mcp)
class ConnectError(Exception)
```
- MCP server entry name: `ai-monitor`. Rule block between `<!-- ai-monitor:start -->` and `<!-- ai-monitor:end -->`, plain short text telling the agent to use work_start / work_finish (no code, no secrets, no prompts in summaries).
- Undo journal: `<data dir>/connect-undo.json` (0600, last 20 actions).

## Decisions (connect.py, milestone 3)
- Verified user-scope files (2026-12-05): Claude Code `~/.claude.json` `mcpServers` (`{"type":"stdio","command","args":[],"env":{}}`), rule `~/.claude/CLAUDE.md`; Antigravity `~/.gemini/config/mcp_config.json` `mcpServers` (`{"command","args":[]}`); Gemini CLI `~/.gemini/settings.json` `mcpServers` (same shape); both read `~/.gemini/GEMINI.md`; OpenCode `$XDG_CONFIG_HOME/opencode/opencode.json` `mcp` (`{"type":"local","command":[argv],"enabled":true}`), rule `…/opencode/AGENTS.md`; Copilot CLI `~/.copilot/mcp-config.json` `mcpServers` (`{"type":"local","command","args":[],"tools":["*"]}`), rule `~/.copilot/copilot-instructions.md`; LM Studio `~/.lmstudio/mcp.json` `mcpServers` (`{"command","args":[]}`), no rule file; Codex `~/.codex/config.toml` `[mcp_servers.ai-monitor]` + `~/.codex/AGENTS.md` (manual); Goose `$XDG_CONFIG_HOME/goose/config.yaml` `extensions.ai-monitor` + `…/goose/.goosehints` (manual). `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `COPILOT_HOME` are not followed in v1.
- `installed` = a binary on PATH (`shutil.which`) or the agent's own folder: `~/.claude`, `~/.gemini/antigravity-cli`, `…/opencode`, `~/.copilot`, `~/.lmstudio`, `~/.codex`, `…/goose`. Gemini CLI counts only by its `gemini` binary, because `~/.gemini` is shared with Antigravity. Connect refuses an agent that is not installed.
- `home=None` → `~`, `$XDG_CONFIG_HOME` and the store's data dir; an explicit `home=` pins everything under it (`<home>/.config`, data dir `<home>/.local/share/ai-monitor`).
- Files of other apps: O_NOFOLLOW (a symlinked file is refused, a symlinked parent folder is allowed), regular file, our uid, not group/other-writable, parent folder ours and not group/other-writable (a missing parent: its nearest existing ancestor, up to the home / XDG config folder, is checked instead); bounded read (8 MiB for `~/.claude.json`, 1 MiB otherwise), UTF-8. Writes keep the file's mode (0600 when new; new folders 0700).
- The `.ai-monitor.bak` is written before the busy check (a backup that fails half-way is deleted again). Busy check: right before `os.replace` (or the unlink of a file we created) the file's inode, size and mtime_ns must still match the read; otherwise read-modify-write runs once more, then `ConnectError("<file> is busy, try again in a moment.")`.
- JSON files are edited as text spans (never re-serialized): our member is appended after the last member with that object's own separator, indentation and colon spacing; removal cuts exactly that span. A container that did not exist is created as the last top-level member. Result: connect + disconnect is byte-identical. Duplicate keys, comments, non-object roots/containers → `problem`, connect refuses. OpenCode with only `opencode.jsonc` → `problem` (manual).
- `<data dir>/connect-state.json` (0600) remembers what we created (the whole file, the servers container, the separator before the rule block) so disconnect can remove exactly that; a file we created is deleted again when nothing else is left in it. Without that state, disconnect leaves an empty container / file in place and removes the rule block plus one blank line.
- An existing `ai-monitor` entry is ours when its argv is `server_command()` ("current") or a single absolute path ending in `scripts/ai-monitor-mcp` ("older" checkout; connect rewrites it). OpenCode's entry with `"enabled": false` counts as "older": detect shows it not connected, connect rewrites it enabled. Anything else is foreign: `problem`, connect refuses, disconnect leaves it alone. Extra keys a user added to our current entry are kept.
- Rule block: appended at the end (blank line before it), replaced in place when an older text exists; a start mark without its end mark (or several) is a `problem`. Connect checks the rule file before the MCP entry is changed. Disconnect always removes our MCP entry: when the rule block cannot be removed safely (symlink, damaged marks, too big …), it stays and the result carries a readable `warning`; a shared rule file it does not touch is not checked at all. `GEMINI.md` is removed only when neither Antigravity nor Gemini CLI is still connected (or their state is unknown).
- Undo journal entries: `{action, agent, entry: bool, rule: bool, at}` — what that action actually changed; `undo()` reverses exactly those parts, does not add a journal entry, and returns the agent's detect entry plus `"undone": "connect"|"disconnect"`. Actions that changed nothing are not journaled. The data folder is prepared and validated (lstat: no symlink, a folder of ours, not group/other-writable) and the journal and state are loaded before any agent file is touched; a bad data folder or a symlinked/foreign journal stops connect, disconnect and undo before any change. `undo()` skips and drops journal entries of manual agents (they are never ours), and the change function itself refuses manual agents.
- `guide()` returns exactly `{title, steps, config_snippet, rule_text}` in plain English with absolute paths. Steps are not numbered in the text (the panel numbers them). Auto agents: one sentence; `config_snippet` = the JSON we add; `rule_text` = the block (empty for LM Studio). Manual: 5–6 steps, TOML/YAML snippet, rule block with its marks (so a pasted rule shows as `rule: true`).

## Milestone 4 — `scripts/reports.py` + `scripts/monitor.py` (panel helper)
`reports.py` (uses store API only):
```
today(store) -> dict            # {"live":[open works], "done":[today's finished works, newest first]}
history(store, *, days=30, topic=None, agent=None) -> list[{"day":"YYYY-MM-DD", "works":[...]}]
stats(store, *, period="7d"|"30d"|"all") -> dict  # totals, by_agent[{key, works, active_seconds, share}], by_topic[...], daily[{day, active_seconds, by_agent:{agent: seconds}}] (last 7/30 days), tokens/cost only when reported (else null); "all" = no cutoff (store.report(days=None)), daily = last 30 days
export(store, *, days=30, fmt="markdown", target_dir=None) -> str   # Markdown only (JSON removed in M6); path written (atomic, 0600); default dir ~/Documents/AI Monitor (created 0700)
```
`monitor.py`: long-running helper started by the QML panel. Protocol = JSON lines.
- stdout: a snapshot `{"v":1, "type":"snapshot", "today":…, "stats7":…, "agents": connect.detect(), "error":null|"text"}` at start, after every command and whenever the database changes (poll the db + wal mtime/size every 2 s; no busy loop); also `{"type":"result","id":…, "ok":bool, "message":"readable", ...}` per command (connect/disconnect/undo results may add `warning`).
- `agents` (since M6): `connect.detect()` (reads the agents' settings and rule files) runs only after `panel{open:true}`, `refresh`, `connect`, `disconnect`, `undo`, and every 60 s (injected clock) while the panel is open; otherwise snapshots carry the last list (`[]` before the first detect). The bar alone never makes it read them.
- stdin commands (one JSON object per line, ≤ 64 KiB, unknown → error result; `id` in every command is the request id, echoed in its result): `panel{open:bool}`, `refresh`, `history{days,topic,agent}`, `stats{period}`, `connect{agent}`, `disconnect{agent}`, `undo`, `guide{agent}`, `export{days}`, `quit`. The `work` command and the JSON export were removed in M6.
- Read-only commands (`history`, `stats`, `guide`, `settings` without a value, `panel{open:false}`) answer without a snapshot; the others are followed by one.
- Orphans (M6): `store.auto_close_orphans()` runs at start and then at most every 60 s while the last snapshot had open works.
- Exits on stdin EOF. Every text going to QML is plain (no markup), length-capped; snapshot ≤ 256 KiB.

## Milestone 5 — panel (QML) + additions
- Schema **v2** (additive, `PRAGMA user_version = 2`): `works.billing` TEXT (`subscription`|`per_use`|`local`|`free`|NULL) and `works.billing_plan` TEXT (≤ 40 chars, only for subscriptions). `start()`/`log()` copy the current config setting of the work's agent; a later change of the setting does not rewrite history. Agent name → connect.py id via `store.AGENT_ALIASES` / `agent_key()` (same table as `AGENTS` in Model.js); unknown agent → NULL.
- Config keys: `retention_days` (30|90|365|null) and `billing: {"<agent id>": {"type": "...", "plan": "..."}}`. Written only by monitor.py, atomically (mkstemp in the folder, 0600, fsync, `os.replace`, folder fsync); other keys are kept; a symlinked/foreign/group-or-other-writable folder or file, and (M6) an existing file `store._read_config()` cannot use (unreadable, damaged JSON, not an object), is refused with a readable error and never overwritten. `store._read_config()` also refuses a config folder that is a symlink, foreign or group/other-writable.
- `store.clear_all()` deletes every finished work (open ones stay) with `secure_delete` on, then `wal_checkpoint(TRUNCATE)`; returns the count.
- `report()` and `reports.stats()` gain `by_billing: [{key (type or "unset"), plan (subscription plan or null, M6), works, active_seconds, cost_usd|null}]` (one entry per type, subscriptions per plan); works carry `billing`, `billing_plan`.
- M6: `Store.report(days=None)` = no cutoff (`period.from` and `period.days` null); `list()` keeps its default for None. `store.md_escape(text)` is the one Markdown escaper (store and reports).
- New monitor.py commands: `settings` (read) / `settings{retention_days}` (write + prune at once, result `pruned`), `clear_all{confirm:true}` (result `deleted`), `billing{agent, type|null, plan|null}` (result `billing`). Snapshot `agents[]` entries carry `billing` ({type, plan}|null).
- Panel: BarWidget.qml owns the one monitor.py process (argv `["python3", <dir>/scripts/monitor.py]`, commands only on stdin) and forwards snapshots and results to Panel.qml; the clipboard is fed through `wl-copy` on stdin. connect.py guide texts stay English in v1 (the panel says so in the user's language).

## Topics switched off (Settings → Topics)
- Config key `muted_topics`: list of topic keys, written only by monitor.py (`write_config`, same rules as billing/retention). Key = `store.topic_key(topic)`: sanitized like a stored topic (spaces collapsed, cap 60, empty → `General`), then casefolded. At most `MAX_MUTED_TOPICS` = 100. A missing, unusable or non-list value mutes nothing; non-text entries are skipped.
- `class TopicMuted(StoreError)` (attribute `topic_muted = True`), message "This topic is not recorded: the user switched it off in AI Monitor."
  - `start()` / `log()` with a muted topic: nothing is written, TopicMuted.
  - `update()` whose resulting topic (the new one, else the work's own) is muted, and `finish()` of a work whose topic is muted (it may have been muted after the start): the work and its notes are deleted (`secure_delete`), the delete is committed, TopicMuted. Auto-close (owned and orphans) deletes such works too instead of closing them.
- `Store.muted_topics() -> list[str]`, `Store.topic_counts() -> [{topic, key, works}]` (finished works kept, grouped by key, spelling of the newest work, ordered by key, ≤ 200), `Store.delete_topic(topic, *, confirm=False) -> int` (needs `confirm=True`; deletes the finished works of that key with `secure_delete`, then `wal_checkpoint(TRUNCATE)`; open works stay). SQL function `aim_topic_key()` is registered on every connection.
- MCP server: a store error with `topic_muted` is a normal tool result (`isError` false, no `structuredContent`), text "Not recorded: the user switched this topic off. Carry on with the task; no need to log it." The muted topics are never listed to the agent.
- Topic keys (`store.topic_key`): stored-topic cleaning, spaces collapsed, casefolded, capped at 60; exact otherwise ("Q&A" and "QA" differ). Filters (History, `work_list`, `work_report`) match loosely with `store.topic_loose` (also without < > &, since the panel shows topics without them); deleting and switching off always use the exact key.
- monitor.py: `settings` results (read and write) carry `topics: [{id, topic, key, works, muted}]` (kept topics plus muted ones, ordered by key; `id` = hex of the exact UTF-8 key, `topic`/`key` cleaned for display) and `muted_topics: [key]`. Commands `topic_mute{topic_id | topic, mute: bool}` (result `key`, `mute` + the settings payload; at most 100) and `topic_delete{topic_id | topic, confirm: true}` (result `deleted`, `key` + the settings payload); the panel sends `topic_id`; both are followed by a snapshot when ok. An unsafe or unusable config is refused (no write).
- Panel: Settings → Topics lists the rows with a "Recorded" switch; a muted topic with kept works offers "Also delete its N tasks…" (asks twice). No free-text field: a topic that never appeared cannot be muted in v1.

## Reading the history (0.1.1; marketplace review: connections are write-only by default)
- Config key `agents_read_history`: JSON `true` = connected agents may read the history; missing, any other value, or a config `_read_config()` cannot use (symlink, foreign, group/other-writable file or folder, damaged JSON, not an object) = off. `store.agents_read_history(config=None) -> bool`. Written only by monitor.py (`write_config`, same rules as the other keys).
- MCP server (`MCPServer(..., history_allowed=callable)`, `main()` passes `store.agents_read_history`; None or a reader that raises or returns anything but `True` = off). The config is read again on every `tools/list`, `tools/call`, `resources/list`, `resources/read`, `prompts/list`, `prompts/get`, so a change counts at once; the capabilities keep `listChanged: false` (clients that cache the lists see new read tools at their next start).
  - Off: `tools/list` = `work_start`, `work_update`, `work_finish`, `work_log`; `resources/list` = `[]`; `prompts/list` = `finish_and_summarize`.
  - Off, called anyway: `work_list` / `work_report` → tool result `isError: true`, content exactly `READ_REFUSAL` = "Reading the history is switched off in AI Monitor (Settings → Assistants may read the history).", checked before the arguments and the store (no structuredContent, no data). `resources/read` of a known URI → JSON-RPC error -32002 with that text; `prompts/get work_digest` → -32602 with that text.
  - `initialize` instructions and `finish_and_summarize` are fixed texts (no work data; the prompt no longer points to `work_list`).
- Write tools touch only the caller's works, with the opt-in on or off (decision): `work_update` / `work_finish` pass `owner_pid` and `owner_starttime` of the server process; the store then resolves an explicit `work_id` only when the work's `owner_pid` matches (and `owner_starttime`, when the caller's is known). An unknown id and another connection's id give the same error, "That work was not started in this connection." (no id, title or status echoed); "no open work" no longer lists other connections' works; a muted topic can no longer delete another connection's work through `work_update`. Results carry only the caller's own work (`_work_dict`), without `billing` / `billing_plan` (the user's settings, `mcp_server._own_work`). Works an agent left open are closed by `auto_close_owned` / `auto_close_orphans` as before, so no agent needs another connection's id.
- monitor.py: `settings{agents_read_history: bool}` (a non-bool is refused, nothing written; may be combined with `retention_days`, both checked first; prune only when `retention_days` is given); `settings` results carry `settings.agents_read_history`; snapshots carry top-level `agents_read_history: bool`.
- Panel: Settings → History & data → "Assistants may read the history" switch (off by default); switching it on asks once more in place ("Really allow reading?"), off saves at once. Help → What is recorded has one line on it.
