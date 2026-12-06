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
