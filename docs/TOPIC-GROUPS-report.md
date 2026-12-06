# Task 07 — Topic groups and group reports (Implementation Report)

Branch: `task-07-topic-groups` (uncommitted working tree as requested).

## 1. Files Changed

### Python backend
- `scripts/store.py`
  - Added `GROUP_BY = ("day", "topic", "agent", "group")`, `UNCATEGORISED_ID`, `GROUP_ICONS`, `GROUP_PALETTE`, `DEFAULT_TOPIC_GROUPS` (matching §5), limits (`MAX_TOPIC_GROUPS = 32`, `MAX_GROUP_TOPICS = 500`, `MAX_GROUP_RULES = 20`, `GROUP_NAME_CAP = 40`, `GROUP_RULE_TEXT_CAP = 80`).
  - Implemented `clean_topic_groups()`, `default_topic_groups()`, `topic_groups()`, `group_display()`, `group_of()`, `_GroupMatcher`, `clean_group_name()`, `validate_group_regex()`, and `new_group_id()` (`g-<8 hex>`). Folding for `contains`/`is` matches `topic_key` folding without cap/redaction; assignment order is pinned > rules > `uncategorised`.
  - Added `group` filter to `Store.list()` and `Store.report()`, computed `"group"` on read methods (`get`, `active`, `list`, `report` items) without modifying the SQLite schema (`user_version` remains 3).
  - Updated `Store.report()`:
    - `group_by="topic"` groups by `topic_key` with the most recent spelling (`started_at`, `rowid`) and attaches `topic_key`, `group`, and `color`.
    - `group_by="group"` returns group rows with `id`, `key`, `name`, `color`, `icon`, `works`, `seconds`, `active_seconds`, `tokens` (in+out), `input_tokens`, `output_tokens`, `cost_usd`, `share`, and top 10 `topics` (`topic`, `key`, `works`, `seconds`, `cost`).
  - Updated `Store.report_markdown()` to render `## By group` when `group_by == "group"`.
- `scripts/reports.py`
  - Added optional `group` filter to `history()`, `stats()`, and `export()` (and `topic`/`agent` filters to `export()`).
  - Extended `stats()` with `by_group`, `daily[i].by_group`, `group_weekly` (ISO weeks `YYYY-Www`), `group_agent` (group × agent seconds and cost), `group_trend` (this period vs previous period of the same length for `7d`/`30d`; `[]` for `all`), and group colour on `by_topic`.
  - Added `## By group` table to Markdown export.
  - Added `fmt="csv"` to `export()` (`VALID_FORMATS = ("markdown", "csv")`): RFC 4180 quoting (`\r\n`, `csv.writer` excel dialect), UTF-8, columns `started_at, ended_at, title, topic, group, agent, model, active_seconds, input_tokens, output_tokens, cost_usd, outcome`, formula injection guard prefixing `'` on values starting with `=`, `+`, `-`, `@`, atomic 0600 write.
- `scripts/mcp_server.py`
  - Bumped `SERVER_VERSION` to `"0.2.0"`.
  - Added `group` filter to `work_list` and `work_report`, and `"group"` to `work_report`'s `group_by` enum (still gated behind `agents_read_history`). No new parameters on write tools; added `"group"` to `_PRIVATE_WORK_KEYS`.
- `scripts/monitor.py`
  - Added `read_topic_groups`, `write_topic_groups` (writes `topic_groups` via `write_config`, keeping all other keys; `None` removes `topic_groups`), `pin_topic_to_group`, and granular CRUD helpers (`add_topic_group`, `update_topic_group`, `move_topic_group`, `delete_topic_group`, `add_topic_group_rule`, `update_topic_group_rule`, `delete_topic_group_rule`) with strict regex validation before saving.
  - Extended `Monitor._fingerprint()` to watch `config.json` alongside the SQLite DB/WAL so edits from Maprisma AI Monitor refresh the panel automatically.
  - Included `topic_groups` and `topic_groups_custom` in snapshots and settings payloads, and `topic_group_map` in `_topics_payload()` (preserving the existing `topics` row schema).
  - Extended `history`, `stats`, and `export` commands with `group` (and `fmt="csv"` / `topic` / `agent` on `export`), plus `uncategorised_topics` on `history` and `topic_groups`.
  - Updated `_sanitize_stats`, `enforce_snapshot_cap`, and `enforce_result_cap` for the new group stats series.

### QML & JS UI
- `Model.js`
  - Added `GROUP_ICONS`, `GROUP_ICON_GLYPHS` (all 16 shared icon names mapped to Nerd Font MDI glyphs), `GROUP_PALETTE`, `UNCATEGORISED_COLOR`, `groupIconGlyph()`, `validateRegex()`, `weeklyBars()`, `dailyBars()` `"group"` mode, and `topic_groups` inclusion in `signature()`.
- `BarWidget.qml`
  - Persisted `statsChartBy` (`"agent"` | `"group"`, default `"agent"`) in the widget's shell settings.
- `MonitorView.qml`
  - Added `tx()` helper routing all new English UI strings through `I18n.tr()` (with placeholder formatting fallback until translated in `I18n.js`).
  - Added `PlainTextField` cooperating with `PanelKeyCatcher` so typing inside Settings inputs does not trigger `1`-`4`/`?`/Backspace shortcuts and `Esc` exits focus/editors before leaving Settings.
  - **Settings**: added **Topic groups** section next to **Topics** (colour dot, symbol, name, pinned/rule counts, add, rename, colour swatches, symbol picker, move up/down, delete with confirm, pinned topics with remove, rules with add/edit/remove and live regex validation, Reset to default with confirm), and added a group picker + group colour dot to each **Topics** row.
  - **History**: added group filter dropdown, group-coloured clickable topic chips on `WorkCard` opening inline **"Put into group…"** ("Always assign this topic to:" pin picker), **"N topics uncategorised — Sort now"** banner and inline sort list (count, time, group picker per topic), and **Export CSV** button alongside Save (both using active filters).
  - **Stats**: added group filter dropdown, **By agent / By group** toggle (remembered) on the daily stacked chart, expandable **By group** card (bar + share + top topics), **Groups by week** stacked bar chart, **This period vs last** delta list, **Group × agent** table, and group colour on **By topic** bars.

### Metadata, Strings & Documentation
- `manifest.json`: bumped version `0.1.3` → `0.2.0`.
- `README.md`: documented Topic groups, History group filter/Sort now/CSV export, and new Stats cards.
- `docs/TOPIC-GROUPS-strings.txt`: 65 new English UI strings, one per line.
- `docs/TOPIC-GROUPS-report.md`: this report.

### Tests
- `tests/test_store.py`: added `TopicGroupsTest` (runs every case in `docs/topic_groups_cases.json` checking cleaned ids, `clean` fields, and item assignments; tests `group_by="group"`, `group` filter on `list()`/`report()`, topic grouping by `topic_key` with most recent spelling, and top-10 topics cap).
- `tests/test_reports.py`: updated `VALID_FORMATS` expectation (`("markdown", "csv")`) and added `TestTopicGroupReportsAndCsv` (group-filtered stats, `by_group`, `daily.by_group`, `group_weekly`, `group_agent`, `group_trend`, Markdown `## By group`, CSV RFC 4180 + formula injection guard + group filter).
- `tests/test_mcp_server.py`: updated `FakeStore` to accept `group=None` and added `TopicGroupsMcpTests` (`SERVER_VERSION == "0.2.0"`, schema checks ensuring write tools have no `group` param, `agents_read_history` gating, forwarding `group` and `group_by="group"`, stripping `group` from write-tool outputs).
- `tests/test_monitor.py`: added `TestMonitorTopicGroups` (config writes keep all other/unknown keys, reset removes `topic_groups` key, add/rename/move/delete with confirm, regex validation, pin topic, `history`/`stats`/`export` with `group` and `csv`).
- `tests/test_model.js`: added unit checks for `GROUP_ICONS`, `groupIconGlyph`, `validateRegex`, `dailyBars(..., "group", ...)`, and `weeklyBars`.

## 2. Test Results

Ran from the repo root (with `umask 0022` in the sandboxed shell):
```sh
python3 -m unittest tests.test_store tests.test_mcp_server tests.test_connect tests.test_reports tests.test_monitor
node tests/test_model.js
/usr/lib/qt6/bin/qmllint MonitorView.qml BarWidget.qml
```
- Python unit tests: **294 tests, OK** (0 failures, 0 errors).
- JavaScript unit tests (`tests/test_model.js`): **all checks passed**.
- QML static check (`qmllint`): **0 errors** (only expected missing-import warnings for shell-provided `qs.Commons`/`qs.Ui`/`Quickshell` modules).
- Verified all 57 literal `root.tx(...)` strings in `MonitorView.qml` plus the 8 default group names (65 total) are listed uniquely in `docs/TOPIC-GROUPS-strings.txt`.

## 3. Deviations and Spec Points Found Unclear

1. **Empty `icon: ""` on a default group id (§2):**
   - §2 says: `color`: `#rrggbb` or `""` (default colour of the id, else a palette colour by position); `icon`: one of the names in §5's icon list, or `""` (folder).
   - For `icon: ""` on a default group id (e.g. `coding`), `group_display()` resolves to the default icon of that id (`"code"`) and falls back to `"folder"` for user groups, mirroring `name` and `color`. In stored/cleaned config, `icon` remains `""` if saved as `""`.
2. **CSV `group` column value (§4):**
   - §4 lists column `group` without stating whether it should hold the group id (`coding`) or display name (`Vibe coding`). Since CSV is a user-facing spreadsheet export (and user groups have opaque ids like `g-0a1b2c3d`), we write the resolved display name (e.g. `Vibe coding`, `Uncategorised`).
3. **CSV row count cap:**
   - `reports.export(..., fmt="csv")` uses `store.list(..., limit=100)` via the public store API (matching `reports.history()` and Markdown export). If exports of more than 100 rows are desired later, `Store.list()` would need a higher limit or pagination.
4. **Regex subject for `field: "topic"` (§2):**
   - §2 specifies comparing `contains`/`is` against the topic key for `topic` and against the folded value for `title`/`agent`, and `regex` as case-insensitive search. For `regex` with `field == "topic"`, we match against `topic_key(topic)` (so empty topics become `"general"` and leading/trailing spaces don't break `^...` anchors), while `title` and `agent` regexes match against the raw strings with `re.IGNORECASE`.
5. **Previous period for `group_trend` when `period == "all"` (§4):**
   - `"all"` has no preceding period of the same length, so `group_trend` returns `[]` for `period == "all"`. For `"7d"` and `"30d"`, previous-period totals are computed via `report(days=2*N) - report(days=N)` through the public `store.report()` API (open works appear in both and cancel out, leaving finished works from `[now - 2N, now - N)`).
6. **File locking on `config.json`:**
   - `scripts/monitor.py` has no `flock` file lock in the existing codebase; all existing writers (`write_settings`, `write_billing`, `write_muted_topic`) go through `write_config()` (atomic `mkstemp` + `fchmod 0600` + `fsync` + `os.replace`). All `topic_groups` writes reuse `write_config()` verbatim.
7. **`I18n.tr()` placeholder formatting for untranslated keys:**
   - Existing `I18n.js` returns `key` directly without calling `format(key, args)` when `key` is not yet in `STRINGS`. Rather than editing `I18n.js` or the i18n repo, `MonitorView.qml` wraps `I18n.tr()` in `tx(text, args)` so `{0}` placeholders still render cleanly in English until the catalog is updated.
8. **Step 6 (AI suggestions):**
   - Intentionally omitted per instructions.

---

## Round 2

Verified all 7 review findings and implemented every §8 Round 2 decision on the Python/QML side.

### Findings Verified & Fixed

1. **HIGH — CSV export row cap & order (§8.12):**
   - Verified: `reports.export(..., fmt="csv")` previously used `store.list(..., limit=100)` (newest first).
   - Fixed: added `Store.export_works(..., limit=EXPORT_LIMIT)` (`EXPORT_LIMIT = 50_000`) ordering `started_at ASC, id ASC` (oldest first), and switched `reports.export(..., fmt="csv")` to it.
2. **HIGH — Shared regex subset & folded regex subject (§8.5, §8.6, §8.7):**
   - Verified: `store.validate_group_regex` and `Model.validateRegex` accepted engine-specific syntax; `title`/`agent` regexes matched raw text.
   - Fixed: implemented the identical recursive-descent §8.6 regex subset parser in both `scripts/store.py` (`validate_group_regex`) and `Model.js` (`validateRegex`), verified against all 26 `docs/topic_groups_cases.json["regex_syntax"]` cases plus 85 cross-checked edge patterns (0 mismatches). Regex rules are stored exact (no trim; control chars/empty/>80 refused); `_GroupMatcher` matches regexes against the folded subject (`topic_key` for `topic`, casefolded + space-folded text for `title`/`agent`) cut to 200 characters.
3. **MEDIUM — Locked config writes, 64 KiB cap, 1000 total pinned topics (§8.1, §8.2):**
   - Verified: `monitor.write_config()` had no `flock`, no encoded-size cap, and no 1000-topic total cap.
   - Fixed: `write_config()` now takes an exclusive `fcntl.flock` on `~/.config/ai-monitor/config.json.lock` (`O_NOFOLLOW | O_CREAT | O_RDWR | O_CLOEXEC | O_NONBLOCK`, 0600, regular file owned by current euid, no group/other write bits) around check → read → change → size check → atomic replace. Writes whose UTF-8 JSON exceeds 64 KiB (`CONFIG_MAX_BYTES`) are refused with `"Too many topic groups, topics or rules."` without touching `config.json`. Added `MAX_TOTAL_GROUP_TOPICS = 1000` enforced on both read (`store.clean_topic_groups`) and write (`monitor.write_topic_groups`, `monitor.pin_topic_to_group`).
4. **MEDIUM — Unknown `topic_groups.version` handling (§8.3):**
   - Verified: `clean_topic_groups()` returned defaults when `version != 1`, causing the next write to overwrite newer-version groups.
   - Fixed: missing or JSON `1`/`1.0` (`bool` excluded) is normal; any other `version` still reads and cleans `groups` in `clean_topic_groups()`, while all `topic_groups` mutations in `scripts/monitor.py` check `store.topic_groups_version_unknown()` under the config lock and refuse changes (`"made by a newer version"`) except Reset (`topic_groups_reset` / `write_topic_groups(None)`). Other `config.json` keys can still be written without disturbing unknown-version `topic_groups`.
5. **MEDIUM — Matcher cache & one-pass stats (§8.16):**
   - Verified: `topic_groups()` re-read `config.json` and rebuilt `_GroupMatcher` per call, and `reports.stats()` called `store.report()` 5–70+ times.
   - Fixed: added content-keyed caching (`_read_config_bytes`, `_cached_topic_groups_and_matcher`, `_matcher_for_groups`) in `scripts/store.py` so the compiled matcher is built once per config content. Added `Store.stats_data()` computing `totals`, `by_agent`, `by_topic`, `by_group`, `by_billing`, `daily`, `group_weekly`, `group_agent`, and `group_trend` in a single lightweight SQL query and one Python pass; `reports.stats()` delegates to it.
6. **MEDIUM — CSV cell formatting (§8.12):**
   - Verified: `cost_usd` used `str(float)` (`1e-05`, `2.0`), `_CONTROL_INLINE` flattened newlines, `outcome` fell back to `status` on open works.
   - Fixed: added `_format_cost_decimal()` (plain decimal, no exponent, trailing zeros removed, at most 6 decimals, empty when `None`), preserved `\n` inside RFC 4180 quoted cells (`_CONTROL_MULTI`), left `outcome` empty for open works (`work.get("outcome")`), and wrote the shown (translated) group name (`group_names` passed from `MonitorView.qml` when exporting from the UI, falling back to `group_display(...)["name"]`).
7. **LOW — MCP `group`, Settings Esc, Sort now all-time, `Model.signature`, rule editor (§8.13, §8.14, §8.15):**
   - `scripts/mcp_server.py`: changed `group` schema `maxLength` from 40 to 32 on `work_list` and `work_report`; stopped lowercasing `group` (also in `Store._clean_group_filter`); empty string `""` applies no filter (`None`); unknown group id (including wrong case like `"CODING"`) returns a tool error (`isError: True`).
   - `MonitorView.qml`: `goBack()` in Settings now cancels pending confirmations (`confirmResetGroups`, `confirmDeleteGroupId`, `confirmClear`, `confirmReadHistory`, `topicConfirmKey`) and open editors (`addingGroup`, rule editor, `editingGroupId`) before closing Settings; `deleteRule()` and `handleResult` for `topic_group_rule_delete` close the rule editor so edit-then-delete cannot leave a stale editor; `onSnapshotChanged` invalidates cached `statsData` when inactive; updated Help text (`docs/TOPIC-GROUPS-strings.txt`) and `README.md` to state that both Markdown and CSV follow the active view filters.
   - `scripts/monitor.py`: `_uncategorised_topics()` always queries all time (`days=None`) across `history`, `topic_groups`, and mutations.
   - `Model.js`: `signature()` hashes the entire `[snapshot.topic_groups, snapshot.topic_groups_custom === true]` JSON so any content edit (rule text/match/field, pinned topic, order, custom flag) triggers a view regroup/refresh.

### Differential Alignments Implemented (§8.4, §8.5, §8.8, §8.9, §8.11)

- **§8.4:** `clean_topic_groups()` slices the first 32 raw `groups`, first 20 raw `rules`, and first 500 raw `topics` (invalid entries count toward the raw slice; remaining entries are ignored).
- **§8.5:** non-regex rule texts convert control characters to spaces, fold spaces and trim, and validate length `1..80` after cleaning; regex rule texts are stored exact without trimming and refused if empty, >80, or containing control characters.
- **§8.8:** `clean_group_name()` uses `sanitize_text(value, 40)` (control chars, secret redaction, `"…"` suffix when cut at 40).
- **§8.9:** colour and icon validation in `store.py` and `monitor.py` require exact values without trimming; `default_topic_groups()` emits `""` for `color` and `icon` so first writes persist `""` on untouched default groups.
- **§8.11:** `Store.report(group_by="group")` and `Store.stats_data()` set `key` = group id, `tokens` = `0` when none, sort group rows by `seconds` desc then group position, emit top topics as `{topic, topic_key, works, seconds, cost_usd}` sorted by `seconds` desc then `topic_key` asc (`MonitorView.qml` updated to read `cost_usd`), and set each `group_by="topic"` row's `group` (and `color`) to the group of the topic's latest work.

### Skipped Findings

- None — all 7 review findings held on code inspection and were fixed.

### Test Results (Round 2)

```sh
umask 0022
python3 -m unittest tests.test_store tests.test_mcp_server tests.test_connect tests.test_reports tests.test_monitor
python3 -m unittest discover -s tests -p "test_*.py"
node tests/test_model.js
/usr/lib/qt6/bin/qmllint MonitorView.qml BarWidget.qml
```

- Python unit tests: **304 tests, OK** (10 new Round 2 test methods covering all 7 findings, `regex_syntax` fixture, §8 cleaning/limits/version/sorting/caching, >100-row CSV oldest-first & cell formatting, single-query one-pass stats, flock/size/1000-topic caps, unknown version read/refuse/reset, all-time Sort now, and MCP `group` validation).
- JavaScript unit tests (`tests/test_model.js`): **all checks passed** (including all 26 `regex_syntax` fixture cases and full `Model.signature` content-change checks).
- QML static check (`qmllint`): **0 errors** (exit code 0; only expected shell-provided `qs.Commons`/`qs.Ui` import warnings).
- Strings catalog: all 66 strings in `docs/TOPIC-GROUPS-strings.txt` verified against `MonitorView.qml` (0 missing).

---

## Round 3

Verified all 6 second-review findings and implemented every §9 Round 3 decision across Python, `Model.js`, and `MonitorView.qml`.

### Findings Verified & Fixed

1. **HIGH — Runaway regexes (§9.1):**
   - Verified: `store._parse_regex_subset` and `Model.validateRegex` accepted quantified groups containing `|` (`(a|a)*b`, `(a|aa)*c`, `((a|b))+`), multiple unbounded quantifiers (`.*.*.*.*.*x`, `.*x.+`, `a{2,}b*`), and >3-digit brace counts (`a{0005}`, `a{1,0100}`).
   - Fixed: updated both `scripts/store.py` (`_parse_regex_subset`) and `Model.js` (`validateRegex`) to refuse quantified groups containing `|` (including nested alternations), refuse more than one unbounded quantifier (`*`, `+`, `{n,}`) across the whole pattern, and restrict brace numbers to 1–3 digits (`<= 100`).
2. **MEDIUM — Shared control-character set & code-point length (§9.2):**
   - Verified: `scripts/store.py` already used the exact §9.2 control-character set (`_RULE_CTRL_RE`) for `_clean_rule_text`, `_fold_text` (both rule text and item `title`/`agent`), and `validate_group_regex`, with code-point `len()`. However, `MonitorView.qml` (`ruleDraftError`, `saveRule`, Save button `enabled`, and `maximumLength: 80`) used UTF-16 `.length` and `\s+` without replacing the §9.2 control/format characters.
   - Fixed: added `codePointLength()` and `cleanRuleText()` in `Model.js` using the exact §9.2 control-character set (including lone surrogates), and wired `MonitorView.qml` (`ruleDraftError`, `saveRule`, Save button `enabled`, `maximumLength: 160`) to use them.
3. **MEDIUM — `Model.js` emoji refusal & UTF-16 length (§9.2):**
   - Verified: `Model.js` had `\ud800-\udfff` in `_REGEX_CTRL` without `/u`, counted UTF-16 code units (`s.length > 80`), and indexed character-class ranges by UTF-16 code units (which also broke astral ranges like `[😀-🙏]`).
   - Important Qt6 QV4 finding: testing directly under `qml6` revealed that Qt6's QV4 engine has bugs in both `/[\ud800-\udfff]/u` (still matches valid surrogate pairs like `🚀`) and `Array.from("🚀").length` (returns `2`).
   - Fixed: implemented explicit UTF-16 surrogate-pair decoding (`_codePoints()`) and `_isRuleCtrl(cp)` in `Model.js`, iterating `validateRegex` over Unicode code points (`cps`/`chars`). This handles emojis (`🚀`, `[😀-🙏]`, 80 vs 81 emojis) and lone surrogates identically in both Qt6 QV4 (`qml6` / Quickshell) and Node/V8.
4. **MEDIUM — Stale editors on outside changes & old-rule CAS (§9.4):**
   - Verified: `MonitorView.qml` kept `editingGroupId`/`editingRuleIndex` open when `topic_groups` changed from outside, and `topic_group_rule_update` overwrote `rules[index]` without checking the old rule.
   - Fixed: added `Model.topicGroupsSignature()` and `closeTopicGroupEditors()` in `MonitorView.qml`; `onSnapshotChanged` and `handleResult` close open group/rule editors whenever `topic_groups` changes from outside (or another view, or after a failed stale update), while keeping the group editor open for this view's own successful edits. `startEditRule()` captures `editingRuleOld = {field, match, text}` and `saveRule()` sends `old_rule` on `topic_group_rule_update`; `scripts/monitor.py` (`update_topic_group_rule`) requires `old_rule` and refuses the update under the config lock when the rule at `index` differs.
5. **LOW — Sticky `topicGroupsCustom` fallback (§9.5):**
   - Verified: `MonitorView.qml` used `root.snapshot.topic_groups_custom === true || root.topicGroupsCustomFallback`, keeping `topicGroupsCustom` stuck `true` after a reset when the fallback had been `true`.
   - Fixed: changed to `typeof root.snapshot.topic_groups_custom === "boolean" ? root.snapshot.topic_groups_custom : root.topicGroupsCustomFallback` so the snapshot value is always authoritative when present.
6. **LOW — Verbatim CSV cells & stored topic in report/stats rows (§9.3):**
   - Verified: `scripts/reports.py` (`_csv_cell`) stripped `_CONTROL_MULTI` and converted `\r` to `\n`, and `scripts/store.py` (`Store.report()` and `Store.stats_data()`) ran `sanitize_text(r["topic"], CAPS["topic"])` on stored topics.
   - Fixed: `_csv_cell` now keeps stored string values verbatim (only applying the spreadsheet formula guard and RFC 4180 quoting), and `Store.report()` / `Store.stats_data()` use `r["topic"]` as stored (falling back to `DEFAULT_TOPIC` only when empty/null).

### Skipped Findings

- None — all 6 review findings held on code inspection and were fixed.

### Test Results (Round 3)

Added regression tests for every finding across `tests/test_store.py`, `tests/test_reports.py`, `tests/test_monitor.py`, `tests/test_model.js`, and a new Qt6 offscreen QML test runner `tests/test_model.qml` (also invoked from `tests/test_monitor.py` via `qml6`, so `Model.js` and the full 43-entry `docs/topic_groups_cases.json` `regex_syntax` fixture are verified directly in Qt6's QV4 engine without requiring `node`).

```sh
umask 0022
python3 -m unittest discover -s tests
QT_QPA_PLATFORM=offscreen QML_XHR_ALLOW_FILE_READ=1 qml6 tests/test_model.qml
node tests/test_model.js
/usr/lib/qt6/bin/qmllint MonitorView.qml BarWidget.qml tests/test_model.qml
```

- Python unit tests: **309 tests, OK** (0 failures, 0 errors; includes all `docs/topic_groups_cases.json` cases, all 43 `regex_syntax` entries, and the offscreen `qml6 tests/test_model.qml` suite).
- QML offscreen JS suite (`qml6 tests/test_model.qml`): **all checks passed (43 `regex_syntax` cases, §9.1/§9.2/§9.4/§9.5 checks)**.
- Node JS suite (`node tests/test_model.js`): **all checks passed**.
- QML static check (`qmllint`): **0 errors** (exit code 0; `tests/test_model.qml` has 0 warnings).

---

## Round 4

Implemented both Round 4 spec additions from `docs/TOPIC-GROUPS.md`: **§11 Regex safety, final rule** (including §11.1–§11.7) and **§10 Stats "all": This period vs last**, with 8-language strings and regression + timing tests.

### Part A — §11 Regex safety, final rule

- **`scripts/store.py` (`_parse_regex_subset`, `REGEX_TOO_COMPLEX_ERROR`) and `Model.js` (`validateRegex`, `REGEX_TOO_COMPLEX`):**
  - Quantifiers are now accepted **only** after a single atom (literal character, allowed escape, character class `[...]`, or `.`). Any quantifier after a group `(...)` / `(?:...)` — including fixed counts such as `(ab){2}` — is refused immediately with §11.4's error message (`"Too complex: use at most one ?, *, + or {n,m}, and only after a single character or class."`).
  - Replaced unbounded-quantifier counting and removed the now-unnecessary nested-quantifier (`any_quant`) and quantified-group-alternation (`any_alt`) tracking with a single `variable_count` limit: at most **one** variable quantifier (`?`, `*`, `+`, `{n,}`, or `{n,m}` with `n < m`; an optional lazy `?` belongs to that same quantifier; fixed `{n}` and `{n,n}` do not count).
  - Kept 1–3 digit brace numbers `≤ 100` with `n ≤ m` (§11.3), and implemented §11.5–§11.7 identically in Python and JS: at most one group containing `|` (`(a|b)(c|d)` refused; top-level `|` stays allowed), sum of all brace counts `≤ 100` (`{n}`/`{n,}` add `n`, `{n,m}` adds `m`), and branch budget `top_alts × group_alts × (brace_total + 1) ≤ 200`.
- **UI & i18n (`MonitorView.qml`, `I18n.js`, `docs/TOPIC-GROUPS-strings.txt`):**
  - Added `"Too complex: use at most one ?, *, + or {n,m}, and only after a single character or class."` in all 8 languages (`en`, `de`, `fr`, `es`, `it`, `pt`, `nl`, `pl`) in `I18n.js` and added it to `docs/TOPIC-GROUPS-strings.txt`.
  - Updated `MonitorView.qml`'s `ruleDraftError` so `Model.REGEX_TOO_COMPLEX` (and the 80-char error) is translated directly through `root.tx(...)` without prepending a duplicate prefix.

### Part B — §10 Stats "all": This period vs last

- **`scripts/store.py` (`Store.stats_data`) and `scripts/reports.py` (`_build_group_trend`):**
  - For `period == "all"`, `group_trend` is no longer empty: it compares the **last 30 days** (`now - 30 * 86400`, matching the exact boundaries of `period == "30d"`, including open works) against the **30 days before that** (`[now - 60 * 86400, now - 30 * 86400)`), with the same fields, sorting, and `group` filter, while still computing all `period == "all"` series in a single SQL query and one pass.
  - Updated the `_build_group_trend()` fallback in `scripts/reports.py` (used for custom stores without `stats_data`) identically.
  - Neither Markdown export nor MCP `work_report` renders a trend section today, so they were left unchanged per §10.
- **UI & i18n (`MonitorView.qml`, `I18n.js`, `docs/TOPIC-GROUPS-strings.txt`):**
  - Updated the Stats trend section header in `MonitorView.qml` to show `root.tx("This period vs last (last 30 days)").toUpperCase()` when `statsPeriod === "all"` (and `root.tx("This period vs last").toUpperCase()` for `7d`/`30d`).
  - Added `"This period vs last (last 30 days)"` in all 8 languages (`en`, `de`, `fr`, `es`, `it`, `pt`, `nl`, `pl`) in `I18n.js` and `docs/TOPIC-GROUPS-strings.txt`.

### Test Results (Round 4)

```sh
umask 0022
python3 -m unittest discover -s tests
QT_QPA_PLATFORM=offscreen QML_XHR_ALLOW_FILE_READ=1 QT_FORCE_STDERR_LOGGING=1 qml6 tests/test_model.qml
node tests/test_model.js
/usr/lib/qt6/bin/qmllint MonitorView.qml BarWidget.qml tests/test_model.qml
```

- Python unit tests: **312 tests, OK** (0 failures, 0 errors):
  - `tests/test_store.py`: runs all **72** `docs/topic_groups_cases.json` `regex_syntax` entries, checks exact §11.4 error text for all §11.1–§11.7 refusal categories, verifies fixed `{n}`/`{n,n}` and lazy `?`, and times worst accepted patterns on a 200-char subject (e.g. `(a|a|...×20).*a{9}!` ~5.8 ms, `[^!]*[a-z]{100}!` ~3.2 ms, `(?:a|a).*.{99}!` ~0.16 ms — all well under 50 ms).
  - `tests/test_reports.py`: verifies `period="all"` `group_trend` matches `period="30d"` identically (last 30d vs previous 30d, excludes >60d works from trend while keeping them in all-time totals/by_group, respects `group` filter, remains single-query, and matches in the `_build_group_trend` fallback).
  - `tests/test_monitor.py`: verifies `topic_group_rule_add` returns `REGEX_TOO_COMPLEX_ERROR`, `stats` with `period="all"` returns 30d-vs-prev-30d `group_trend` (with and without `group` filter), and invokes `qml6 tests/test_model.qml`.
- QML offscreen JS suite (`qml6 tests/test_model.qml`): **all checks passed** (all 72 `regex_syntax` fixture cases, §11.1–§11.7 checks, worst-case timing, and 8-language `I18n.js` verification for both new strings).
- Cross-check between Python `store.validate_group_regex` and `Model.validateRegex`: **123 patterns, 0 mismatches**.
- Node JS suite (`node tests/test_model.js`): **all checks passed**.
- QML static check (`qmllint MonitorView.qml BarWidget.qml tests/test_model.qml`): **0 errors** (exit code 0; `tests/test_model.qml` has 0 warnings).
- Strings catalog: all 68 strings in `docs/TOPIC-GROUPS-strings.txt` verified against `MonitorView.qml` (0 missing).
