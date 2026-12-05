# Notes on Milestone 4 (`reports.py` + `monitor.py`)

Notes recorded against `docs/CONTRACT.md` (without editing `docs/CONTRACT.md` or `scripts/store.py`):

1. **`stats(store, period="all")` ceiling**: `store.report()` clamps `days` to `1..365` (`MAX_DAYS = 365`). Accordingly `period="all"` queries `days=365`, which matches the default `retention_days = 365`. If a future version needs `period="all"` beyond 365 days when `retention_days` is `null`, `store.report()` would need an unbounded window option.
2. **`history()` and `export()` item ceiling**: `store.list()` clamps `limit` to `1..100` (`MAX_LIMIT = 100`). Both `history()` and `export()` therefore list up to the latest 100 works in the requested window, while `stats()` and export header `totals` reflect all works in the window via `store.report()`. When `totals["works"]` exceeds the exported work count, Markdown export appends a note and JSON export sets `"truncated": true`.
3. **`work` command id**: `docs/CONTRACT.md` names both the result correlation field and `work{id}` as `id`. `monitor.py` keeps one form only: `{"cmd": "work", "id": "<req-id>", "work_id": "<work-id>"}`. `id` is always the request id; there are no `req_id`, `command` or nested `params` aliases. (Suggested contract wording: `work{work_id}`.)
4. **Guide texts**: `config_snippet` and `rule_text` are sent verbatim apart from control characters and the length cap (indentation and `< > &` are kept, because the user pastes them into config files). QML must show them with `textFormat: Text.PlainText`; every other text has `< > &` removed.
5. **Snapshot triggers**: besides database/WAL changes, a new local day pushes a snapshot (so "today" rolls over at midnight), and a database that was removed or replaced (new inode) is reopened.
