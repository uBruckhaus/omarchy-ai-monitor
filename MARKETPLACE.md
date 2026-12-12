# Omarchy Plugin Marketplace — AI Journal

## Listing Headline & Tagline

**Name:** AI Journal  
**Tagline:** *A private, plain-language journal of everything your AI assistants do for you — simple for everyday users, powerful when you switch to Developer mode.*

**Manifest Description (437 / 500 chars):**
> A private, plain-language journal of what your AI assistants do for you — plus a read-only Analyze tab that explains your Rules, Skills, and MCP tools and their startup token impact. Connect assistants by dragging on a map, log quick notes from browser AIs, search history, copy recaps for another AI, and switch between Everyday mode and Developer mode (tokens, CSV export, Git/GitHub links). Opens from the bar or as a window.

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
- **Developer Mode (1-click switch in Settings):** Unlocks token & cost breakdowns, Group × Agent matrices, CSV spreadsheet exports, custom regex topic rules, and optional Git/GitHub repository, branch, commit range (`base..head`), and clickable GitHub links.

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
0.3.26

### Category
Tools

### Short Description
A private, plain-language journal of what your AI assistants do for you, with Everyday and Developer modes, drag-to-connect map, quick notes for browser AIs, searchable history, and 1-click handoff recaps.

### Maintainer Notes (Capabilities & Privacy)
- **No network access:** AI Journal makes zero network connections. External URLs (`https://github.com`, `https://gitlab.com`, `https://codeberg.org` only, validated by regex without `..`) are opened in the user's browser only on explicit click.
- **Local helper processes:** Runs `python3` (stdlib only) helpers from its own plugin folder (`scripts/monitor.py`, `scripts/mcp_server.py`, `shot_save.py`) and `wl-copy` (text passed via stdin only).
- **Agent config edits (user-initiated only):** Connect / Disconnect / Undo modifies only the chosen agent's MCP config and rule file, saving `<file>.ai-monitor.bak` first and refusing symlinks or foreign/group-writable files.
- **Shared local storage:** Uses `~/.local/share/ai-monitor/ai-monitor.sqlite3` (`0700`/`0600`) and `~/.config/ai-monitor/config.json` (`0600`, atomic lock-guarded writes), shared with Maprisma AI Journal.
```
