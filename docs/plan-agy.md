# AI Monitor (`ubruckhaus.ai-monitor`) — Design Plan

Reference patterns checked: [mcp_server.dart](file:///mnt/Data/Projects/maprisma-dev-monitor/packages/maprisma_dev_monitor_core/lib/src/mcp_server.dart) (stdio JSON-RPC 2.0 MCP server) and [mcp_setup.dart](file:///mnt/Data/Projects/maprisma-dev-monitor/packages/maprisma_dev_monitor_core/lib/src/mcp_setup.dart) (safe atomic MCP + rule-block configurator), plus the Omarchy widget house layout and marketplace security checklist.

---

## 1. MCP Surface (Minimal, Non-Technical)

Stdio JSON-RPC 2.0 server (`python3` stdlib only, MCP `2025-03-26` + `2024-11-05`). Auto-captures `clientInfo.name` on `initialize` so `agent` is populated even if the LLM omits it, and ships concise logging rules in `initialize.instructions`.

### Tools (6 total)

| Tool | Purpose | Input fields (`*` = required) |
|---|---|---|
| `session_start` | Start tracking a task | `title`* (plain-language goal, ≤160 chars), `topic` (short category/project, default `"General"`), `description` (≤500 chars), `agent` (optional, fallback `clientInfo.name`), `model`, `language` (e.g. `"en"`, `"de"`), `tags` (`string[]`) → returns `session_id` |
| `session_update` | Add milestone, pause/resume, or report usage | `session_id` (required if >1 active; auto-resolved if 1), `title`, `topic`, `status` (`active`\|`paused`), `add_highlights` (`string[]`), `note` (≤240 chars), `add_tags` (`string[]`), `input_tokens` (`int`), `output_tokens` (`int`), `estimated_cost_usd` (`number`) |
| `session_finish` | Close session with a plain-language summary | `session_id` (optional if 1 active), `summary`* (1–3 readable sentences of what was accomplished, ≤2000 chars), `highlights` (`string[]`, 1–5 bullets), `outcome` (`done`\|`partial`\|`cancelled`, default `done`), `duration_minutes` (`int`, optional override), `input_tokens`, `output_tokens`, `estimated_cost_usd` |
| `session_log` | One-shot log for quick tasks or retroactive entries | `title`*, `summary`*, `topic`, `highlights` (`string[]`), `outcome`, `agent`, `model`, `started_at` (ISO-8601, optional), `duration_minutes` (`int`, default `5`), `tags`, `input_tokens`, `output_tokens`, `estimated_cost_usd` |
| `session_list` | Browse or search history | `days` (`int`, default `7`, max `365`), `topic`, `agent`, `status` (`active`\|`paused`\|`completed`\|`all`), `query`, `limit` (`int`, default `20`, max `100`) |
| `activity_report` | Readable summary + time/topic/agent stats | `days` (`int`, default `7`, max `365`), `group_by` (`day`\|`topic`\|`agent`), `topic`, `agent`, `format` (`markdown`\|`json`, default `markdown`) |

### Resources (2)
- `aimonitor://active` (`application/json`) — currently active/paused sessions with live elapsed duration.
- `aimonitor://recent` (`application/json`) — last 20 completed sessions (plain summaries only).

### Prompts (2)
- `finish_and_summarize` (`session_id?`) — instructs the agent to write a friendly, jargon-free 2-sentence summary + bullet highlights and call `session_finish`.
- `work_digest` (`days?`, default `7`) — calls `activity_report` and turns it into an easy-to-read weekly recap.

---

## 2. Connecting Agents & Capture Strategy

### Per-Agent Registration & Rules

| Agent | MCP config file | Format / key | User instruction file | v1 connect mode |
|---|---|---|---|---|
| **Claude Code** | `~/.claude.json` (or `claude mcp add --scope user`) | JSON `mcpServers["ai-monitor"]` | `~/.claude/CLAUDE.md` | Opt-in 1-click Connect/Disconnect |
| **Antigravity (`agy`)** | `~/.gemini/config/mcp_config.json` | JSON `mcpServers["ai-monitor"]` | `~/.gemini/GEMINI.md` | Opt-in 1-click Connect/Disconnect |
| **Gemini CLI** | `~/.gemini/settings.json` | JSON `mcpServers["ai-monitor"]` | `~/.gemini/GEMINI.md` (shared) | Opt-in 1-click Connect/Disconnect |
| **OpenCode** | `~/.config/opencode/opencode.json` | JSON `mcp["ai-monitor"]` (`type: "local"`, `command: [...]`) | `~/.config/opencode/AGENTS.md` | Opt-in 1-click Connect/Disconnect |
| **Copilot CLI** | `~/.copilot/mcp-config.json` | JSON `mcpServers["ai-monitor"]` (`type: "local"`) | `~/.copilot/copilot-instructions.md` | Opt-in 1-click Connect/Disconnect |
| **LM Studio** | `~/.lmstudio/mcp.json` | JSON `mcpServers["ai-monitor"]` | UI system prompt preset (uses `initialize.instructions`) | Opt-in 1-click Connect/Disconnect |
| **Codex CLI** | `~/.codex/config.toml` | TOML `[mcp_servers.ai-monitor]` | `~/.codex/AGENTS.md` | v1: detect + copyable TOML snippet (safe TOML writer in v2) |
| **Goose** | `~/.config/goose/config.yaml` | YAML `extensions.ai-monitor` (`type: stdio`) | `~/.config/goose/.goosehints` | v1: detect + copyable YAML snippet (avoids fragile stdlib YAML edits) |
| **Ollama-based clients** | Client-specific (Open WebUI, Continue, Zed, Jan, etc.; Ollama itself is only the model server) | Standard stdio command | Client system prompt + `initialize.instructions` | Copyable universal JSON + stdio command path |

### Is an Instruction Rule Needed?
**Yes — use both:**
1. **`initialize.instructions`** (zero-config baseline, works automatically for clients that honor it, including local LLM hosts).
2. **Opt-in marked rule block** (`<!-- ai-monitor:auto-log:start --> ... <!-- ai-monitor:auto-log:end -->`) in the agent's global rules file (`CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, `copilot-instructions.md`), because most agents won't proactively call `session_start`/`session_finish` without a rule in their user instructions. Written **only** after explicit user click, with a 1-click **Disconnect** that cleanly removes both the MCP entry and the marked block.

### Passive Capture vs. Active MCP Logging — Recommendation
- **v1: Active MCP logging only.**
  - Works uniformly across cloud and local MCP clients with zero client-specific transcript parsers.
  - Produces clean, user-friendly descriptions instead of noisy raw transcripts.
  - Avoids reading other apps' private chat logs (big privacy & marketplace-review advantage).
  - **Forgotten-close mitigation:** each stdio server process tracks the `session_id`s it opened; on stdin EOF (client exited cleanly or crashed), any still-active session owned by that connection is automatically closed (`outcome: "auto_closed"`, summary falling back to `title` + `highlights`).
- **v2 (opt-in): Passive hooks/enrichment** (e.g., Claude Code / Codex hooks) purely for accurate token/cost capture and crash-proof session stop.

---

## 3. Data Model, Storage, Privacy & Cross-App Sharing

### Storage Format: SQLite (WAL mode)
- Path: `$XDG_DATA_HOME/ai-monitor/ai-monitor.sqlite3` (default `~/.local/share/ai-monitor/ai-monitor.sqlite3`), directory `0700`, DB + `-wal`/`-shm` `0600` (set `os.umask(0o077)` before `sqlite3.connect`).
- **Why SQLite over daily JSON/JSONL:** Python stdlib (`sqlite3`), Rust (`rusqlite`), and Flutter/Dart (`sqlite3`/`drift`) all read/write it natively; WAL + `busy_timeout=5000` safely handles multiple concurrent agents + the bar widget reading simultaneously without custom lockfiles or file rewrites; instant `GROUP BY`/search/retention pruning.

### Minimal Schema (`PRAGMA user_version = 1`)
- **`sessions`**: `id` (TEXT PK, UUIDv7/ULID), `title`, `topic`, `description`, `summary`, `highlights_json` (≤12 items), `tags_json` (≤12 items), `status` (`active`\|`paused`\|`completed`), `outcome` (`done`\|`partial`\|`cancelled`\|`auto_closed`), `agent`, `model`, `language`, `started_at`, `updated_at`, `ended_at` (UTC ISO-8601), `active_seconds` (`INTEGER`), `paused_at`, `input_tokens` (`INTEGER`), `output_tokens` (`INTEGER`), `estimated_cost_usd` (`REAL`), `owner_pid` (`INTEGER`, internal only), `owner_starttime` (`INTEGER`, internal only).
- **`events`** (capped at 50/session): `id`, `session_id` FK (`ON DELETE CASCADE`), `ts`, `kind` (`start`\|`milestone`\|`pause`\|`resume`\|`finish`), `text`.
- **`meta`**: `key` PK, `value` (schema metadata, last retention prune timestamp).

### Retention & Privacy
- **Retention:** configurable in Settings (`30d`, `90d`, `365d` default, `forever`); lazy bounded prune on finish/startup + confirm-twice **Clear all history** button in Settings.
- **Never stored:** raw user prompts, chat transcripts, file contents, source diffs, credentials, API keys, clipboard contents, or environment variables.
- **Write-boundary sanitizer & redactor:** strips control characters and `<`/`>`/`&` (on display), caps every string/array length, and redacts common secret patterns (`sk-*`, `ghp_*`, `AIza*`, `Bearer *`, PEM private key blocks, `user:pass@host`) to `[REDACTED]` before SQLite `INSERT`/`UPDATE`.

### Sharing with a Later Flutter / Rust Maprisma App
- Shared XDG paths (`~/.local/share/ai-monitor/ai-monitor.sqlite3` and `~/.config/ai-monitor/config.json`) + versioned `SCHEMA.md` contract (`PRAGMA user_version`, additive-only migrations).
- Both the Omarchy plugin and the future Maprisma Flutter/Rust app can run side-by-side against the exact same WAL database with zero IPC or daemon coupling.

---

## 4. Analysis, Reports & Summary Generation

### Normal-User Panel & Report Features
House layout (`PanelHero` + gear → Settings; `PageTab`s in main view):
1. **Live / Today tab:** active sessions (accent glyph, elapsed timer, agent pill, topic) + today's completed items as readable cards (title + 1–2 line summary, expandable highlights).
2. **History tab:** chronological feed grouped by day (`Today`, `Yesterday`, date), filtered by **Topic** and **Agent** `CompactDropdown`s, with one-click **Copy Markdown digest** (piped via `wl-copy` stdin) and **Save Markdown/JSON** (into a user-owned private exports folder).
3. **Stats tab (`7d` / `30d` / `All`):**
   - Total sessions & active time (+ simple delta vs. previous period).
   - **By Topic** and **By Agent** horizontal `Meter` bars (matching LLM Monitor).
   - 7-day activity sparkbar (minutes/day).
   - **Tokens & Cost** row — shown *only* when sessions actually report token/cost values (hidden cleanly otherwise so normal users aren't shown zeros).
4. **Connect tab:** detected AI agents with status pill (`Connected` / `Available` / `Manual`), 1-click **Connect** / **Disconnect**, and **Copy snippet** for custom/local clients.

### Who Writes the Readable Summaries?
- **v1: The connected agent itself at `session_finish`.** It already has full task context, writes in the user's preferred language, adds zero latency/VRAM cost, and keeps the plugin **100% offline / zero network**. For weekly narrative digests, the user can run the `work_digest` MCP prompt in any connected agent.
- **v2 (strictly opt-in):** optional local Ollama / llama.cpp weekly digest generator (disabled by default, explicit consent toggle, trusted-UID process check, bounded localhost HTTP client).

---

## 5. Risks, Marketplace Reviewer Pitfalls & v1 Scope Cuts

### Key Marketplace Security Pitfalls & Mitigations
1. **Modifying other apps' configs (`~/.claude.json`, `~/.gemini/GEMINI.md`, etc.) — biggest review trigger:**
   - Strictly opt-in on explicit user click (never on scan/startup).
   - Validate target before write (reject symlinks pointing outside own UID or to group/other-writable files, `O_NOFOLLOW`, regular file check, bounded read).
   - Atomic `tempfile.mkstemp` in same dir → `fchmod` (preserve mode or `0o600`) → `fsync` → `os.replace`, plus a single `.bak` on first edit.
   - Marked comment blocks for `.md` files so Disconnect restores cleanly. Document every file path + `file -> function` + undo step in README and maintainer notes.
2. **Untrusted text in QML (`<img src=...>` IP leak):**
   - `textFormat: Text.PlainText` on **every** `Text` in QML + Python sanitization (strip `<`, `>`, `&`, control chars, cap lengths) for `PanelHero.meta`, tooltips, and notifications.
3. **Clipboard / argv leaks & Qt `TextField` clipboard DoS:**
   - Never pass summaries/snippets in argv (`wl-copy` only via `Process { command: ["wl-copy"]; stdinEnabled: true }`).
   - Avoid `TextField`/`TextInput` entirely in v1 (use `CompactDropdown` filters; if text search is added in v2, use hardened `KeyTextField.qml`).
4. **Unbounded stdin / file / DB reads:**
   - Chunked line reader in `mcp_server.py` with a hard 512 KiB line cap and batch cap (32); strict per-field caps; bounded `LIMIT` on all queries and QML snapshots.
5. **Orphan detection without process signalling:**
   - Never call `os.kill` on client PIDs. Check `/proc/<pid>/stat` (own UID + matching starttime) read-only to auto-close dead-server sessions.
6. **Clean static baseline:**
   - Zero `shell=True`/`sh -c`, zero network access in v1, zero privilege words (`sudo`/`pkexec`/`doas`/`run0`) anywhere in code, comments, tests, or README.

### Cut for v1
- Passive transcript scrapers & Claude/Codex lifecycle hooks (v2).
- Local-LLM HTTP summarization (keeps v1 strictly offline).
- Automated TOML/YAML config rewriting for Codex & Goose (use copyable snippets in v1).
- Free-text search box in QML popup (keep `query` in MCP `session_list`; use Topic/Agent dropdowns in QML).
- Built-in model pricing tables / cost guessing.
- Cloud sync, HTML/PDF reports, Git/GitHub commit tracking.

---

## 6. Step-by-Step Implementation Plan

### v1 Milestones (Small, Independently Testable)
1. **M1 — Core Store & Privacy (`scripts/store.py`, `tests/test_store.py`)**
   - SQLite WAL schema v1, `0700`/`0600` setup, `O_NOFOLLOW`/owner checks, secret redactor, string caps/sanitization, orphan auto-close, retention pruning.
   - Test: concurrent writes, redaction fixtures, symlink/permission rejection, pruning.
2. **M2 — Stdio MCP Server (`scripts/mcp_server.py`, `tests/test_mcp_server.py`)**
   - Pure-stdlib JSON-RPC 2.0 loop with 512 KiB line cap, `initialize` (`clientInfo` + `instructions`), 6 tools, 2 resources, 2 prompts, EOF auto-close for active sessions.
   - Test: full protocol handshake, multi-session disambiguation, EOF auto-close, oversized/malformed/hostile JSON-RPC frames.
3. **M3 — Safe Opt-In Agent Connector (`scripts/connect.py`, `tests/test_connect.py`)**
   - Read-only detector for all 8 clients; opt-in atomic Connect/Disconnect for JSON clients + marked rule-block upsert/removal; copyable snippet generator for Codex/Goose/custom clients.
   - Test: round-trip connect/disconnect, preserving unrelated keys/rules, `.bak` creation, symlink/foreign-file/oversized-file refusal.
4. **M4 — Reports & Panel Helper (`scripts/reports.py`, `scripts/monitor.py`, `tests/test_reports.py`)**
   - Aggregations (Today, History, 7d/30d/All stats, Markdown/JSON export) + long-running `monitor.py` helper pushing sanitized JSON snapshots on DB change and reading panel commands on stdin.
   - Test: empty/large datasets, hidden token/cost row when null, markup stripping, bounded output.
5. **M5 — QML Bar Widget, Panel & 8-Language i18n (`manifest.json`, `BarWidget.qml`, `Panel.qml`, `CompactDropdown.qml`, `I18n.js`)**
   - House layout: `PanelHero` + gear, 4 `PageTab`s (Live / History / Stats / Connect), Settings page (`← Back · ⌫`, Language, Retention, confirm-twice Clear history), stdin `wl-copy` helper, `Text.PlainText` everywhere.
   - Add `strings/ai_monitor.py` in `~/Projects/omarchy-plugin-i18n`, generate `I18n.js`, verify with `check_i18n.js`, test in dev shell across EN/DE/PL.
6. **M6 — Security Audit, Validation & Packaging**
   - Run full hostile-input suite, `omarchy plugin validate .`, `omarchy-plugin-publishing/scripts/preflight.sh .`, verify README (Capabilities, Privacy, Languages & Settings, Disconnect/undo), capture `preview.png`, and run final security review pass.

### v2 Milestones (Post-v1)
- **V2.1 — Codex TOML & Goose YAML auto-connect + opt-in hooks:** safe TOML/YAML writers and optional Claude Code / Codex hooks for automatic token/cost capture.
- **V2.2 — Opt-in local-LLM weekly digest:** call local Ollama / llama.cpp (trusted UID + bounded HTTP helper + explicit consent toggle) to generate prose digests.
- **V2.3 — QML search & GNOME port:** hardened `KeyTextField.qml` search, CSV export, and `gnome-ai-monitor` sharing `scripts/` and i18n.
- **V2.4 — Maprisma desktop app port (Flutter or Rust):** opens the exact same `~/.local/share/ai-monitor/ai-monitor.sqlite3` database (WAL + `SCHEMA.md`) with full-window charts, search, and report export.

PLAN DONE
