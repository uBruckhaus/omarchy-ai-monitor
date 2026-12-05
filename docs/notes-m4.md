# Notes on Milestone 4 (`reports.py` + `monitor.py`)

Notes recorded against `docs/CONTRACT.md` (without editing `docs/CONTRACT.md` or `scripts/store.py`):

1. **`stats(store, period="all")` ceiling**: `store.report()` clamps `days` to `1..365` (`MAX_DAYS = 365`). Accordingly `period="all"` queries `days=365`, which matches the default `retention_days = 365`. If a future version needs `period="all"` beyond 365 days when `retention_days` is `null`, `store.report()` would need an unbounded window option.
2. **`history()` and `export()` item ceiling**: `store.list()` clamps `limit` to `1..100` (`MAX_LIMIT = 100`). Both `history()` and `export()` therefore list up to the latest 100 works in the requested window, while `stats()` and export header `totals` reflect all works in the window via `store.report()`. When `totals["works"]` exceeds the exported work count, Markdown export appends a note and JSON export sets `"truncated": true`.
3. **`work` command id disambiguation in `monitor.py`**: Because `docs/CONTRACT.md` names both the result correlation field and `work{id}` as `id`, `monitor.py` accepts all three forms:
   - `{"cmd": "work", "id": "<req-id>", "work_id": "<work-id>"}` (preferred for QML)
   - `{"cmd": "work", "req_id": "<req-id>", "id": "<work-id>"}`
   - `{"cmd": "work", "id": "<work-id>"}`
   It also accepts `"command"` as a fallback alias for `"cmd"`, and optional nested `"params": {...}`.
