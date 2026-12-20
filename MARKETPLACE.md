# Omarchy Plugin Marketplace — AI Journal

## Listing Headline & Tagline

**Name:** AI Journal  
**Tagline:** *A private, plain-language journal of everything your AI assistants do for you — simple for everyday users, powerful when you switch to Developer mode.*

**Manifest Description (460 / 500 chars):**
> A private, plain-language journal of what your AI assistants do — plus a read-only Analyze tab for Rules, Skills, and MCP tools. Drag to connect assistants, see live receiving indicators, log quick notes, edit/delete entries, and search exact-day history with timelines and AI handoff recaps. Developer mode adds per-agent token settings, cache/reasoning breakdowns, Time/Tokens/Cost charts, CSV export, Git links, and opt-in energy & water scenario estimates.

---

## Why Users Love AI Journal

Most AI tools show raw token counters or buried terminal logs. **AI Journal** answers the three questions real people actually ask every day:

1. **"What did my AI assistants help me finish today?"**  
   Every finished task arrives as a short, readable note — title, plain-language summary, highlights, and time spent. No code diffs, no clutter.
2. **"Where was that answer from last week — and how do I continue it in another AI?"**  
   Instant plain-text search finds any past task across all your assistants. One click on **Copy for another AI** copies a clean recap so you never start from scratch when switching chats.
3. **"Is my subscription worth it — and what about browser AIs?"**  
   Track tasks by topic group and payment type (Subscription, Pay per use, Local model, Free), and use **+ Quick note** to log sessions from ChatGPT, Claude, or Gemini in the browser from Day 1.
4. **"What are my Rules, Skills, and MCPs actually doing — and how many tokens do they burn on startup?"**  
   Open the **Analyze** tab to look inside every Rule file, Skill (`SKILL.md`), and MCP tool in plain words. See estimated always-on vs on-demand token impact per assistant and catch oversized rules, long skill descriptions, or broken MCP commands — 100% read-only without ever spawning MCP servers or exposing secret env values.

### Starts Simple, Grows With You
- **Everyday Mode (default):** Clean Today view, 1-click *Connect detected assistants*, Quick Note, searchable History, and simple weekly recaps.
- **Developer Mode (1-click switch in Settings):** Unlocks per-agent token collection toggles, cache/reasoning breakdowns with coverage counts, unified **Time / Tokens / Cost** daily charts with exact-day drill-down, Group × Agent matrices, CSV spreadsheet exports (with cache/reasoning columns), custom regex topic rules, optional Git/GitHub links, and opt-in **Energy & Water scenario estimates** (zero network, pasted JSON only, versioned factor table with diff/apply/rollback).
- **Live Receiving & Editing (both modes):** Green bar/Map indicators show active data reception with automatic cooldown expiry. Finished entries can be edited inline (preserving `<`, `>`, `&` on untouched fields) or deleted with database-level revision checks and honest WAL cleanup reporting (never exposed over MCP).

### Privacy-First & 100% Local
- **Zero network connections.** Everything stays in `~/.local/share/ai-monitor/ai-monitor.sqlite3` (`0600`) and `~/.config/ai-monitor/config.json` (`0600`).
- **Private topics stay private:** Mute any topic in Settings → Topics and nothing is stored for it.
- **Automatic secret redaction:** Keys, tokens, and passwords are replaced with `[REDACTED]` before saving.
- **Write-only by default:** Connected assistants cannot read your journal unless you explicitly enable *Assistants may read the history*.
- **8 built-in languages:** English, German, French, Spanish, Italian, Portuguese, Dutch, and Polish.

---

## Ready-to-Submit `[Plugin]: AI Journal` Issue Body

```markdown
### Plugin Name
AI Journal

### Repository URL
https://github.com/uBruckhaus/omarchy-ai-monitor

### Plugin ID
ubruckhaus.ai-monitor

### Version
0.3.33

### Category
Tools

### Short Description
A private, plain-language journal of what your AI assistants do — with live receiving indicators, read-only Analyze tab, exact-day history & Task Spans, edit/delete, per-agent token settings, Time/Tokens/Cost charts, and opt-in energy/water scenario estimates.

### Maintainer Notes (Capabilities & Privacy)
- **No network access:** AI Journal makes zero network connections. External URLs (`https://github.com`, `https://gitlab.com`, `https://codeberg.org` only, validated by regex without `..`) are opened in the user's browser only on explicit click.
- **Local helper processes:** Runs `python3` (stdlib only) helpers from its own plugin folder (`scripts/monitor.py`, `scripts/mcp_server.py`, `scripts/clip_paste.py`, `shot_save.py`) and `wl-copy` (text passed via stdin only; `--sensitive` is passed for handoff recaps and history text copies — requiring `wl-clipboard` with `--sensitive` support — so compatible clipboard managers skip recording them, while the text remains on the active clipboard until replaced or cleared). `scripts/clip_paste.py` runs argv-only `wl-paste --type text --no-newline` with a 2 s monotonic deadline and 64 KiB cap (no shell), triggered only on explicit `Ctrl+V` / `Shift+Insert` inside the factor-table JSON paste field.
- **Agent config edits (user-initiated only):** Connect / Disconnect / Undo modifies only the chosen agent's MCP config and rule file, saving `<file>.ai-monitor.bak` first and refusing symlinks or foreign/group-writable files.
- **Shared local storage:** Uses `~/.local/share/ai-monitor/ai-monitor.sqlite3` (`0700`/`0600`) and `~/.config/ai-monitor/` (`config.json`, `impact_factors.json`, `impact_factors.prev.json`, `impact_factors.lock`; `0600`, `O_NOFOLLOW`/`fstat`, `fcntl.flock`, atomic writes), shared with Maprisma AI Journal.
```
