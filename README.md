# AI Journal

> **Your private, plain-language journal of everything your AI assistants do for you.**

An Omarchy bar widget and pop-out window that keeps a clean, searchable diary of the work your AI assistants finish: writing and editing texts, research, planning, learning, translating, emails, spreadsheets, smart home, images, websites, and coding.

![AI Journal v0.3.32: Live Journal & Map with receiving indicators, Exact-day History with Task Spans & Edit/Delete, Time/Tokens/Cost Stats with opt-in Energy & Water estimates, and Everyday / Developer Mode](preview.png)

**Starts simple for everyone — grows with you when you want Developer power:**

- **Analyze (Rules · Skills · MCPs · Token Impact):** Look inside your AI setup without opening a terminal. See what each assistant loads before your first message, what is inside every Skill (`SKILL.md`), Rule file, and MCP tool, and catch heavy rules or missing MCP commands — 100% read-only, never spawns third-party MCP servers, and never reads secret env values.
- **Everyday Mode (default):** Plain words, zero jargon. See what your AI assistants finished today, log quick notes from browser AIs (ChatGPT, Claude, Gemini web), search past notes in an instant, and copy a clean recap to continue in another AI chat. No tokens, regexes, or Git noise in your way.
- **Developer Mode (1-click switch in Settings):** Unlock per-agent token collection toggles, normalized cache read/write & reasoning token breakdowns with coverage counts, unified **Time / Tokens / Cost** daily charts with exact-day drill-down, Group × Agent matrices, CSV exports, custom regex topic rules, optional Git/GitHub links, and opt-in **Energy & Water scenario estimates** (with transparent sources and manual pasted-JSON updates).
- **Live data-reception indicators:** A green indicator in the bar icon and on the Map shows when an assistant is actively sending data, expiring automatically once the cooldown window ends.
- **Edit & delete finished entries:** Fix a title or summary inline (preserving `<`, `>`, `&` on untouched fields) or delete a finished entry from Today or History (database-trigger revision-checked; retries WAL truncation and reports honestly if concurrent readers keep WAL cleanup pending; never exposed to connected assistants over MCP).
- **Connect by dragging (or 1 click):** Click **Connect detected assistants** on the Welcome card, or drag an agent onto **AI Journal** in the middle of the Map. AI Journal updates the config safely, saves a backup, and **Undo** puts it back.
- **Copy for another AI:** Never re-explain your work when switching assistants. One click on any task card copies a clean handoff recap ready to paste into any chat (passes `--sensitive` so compatible clipboard managers skip history; the text remains available to paste until the clipboard is replaced or cleared).
- **Private topics stay private:** Switch any topic off in Settings → Topics and AI Journal stores nothing about it from then on. Everything stays 100% local on your machine.
- **Where you want it:** A quick look from the bar, or the same pages as a normal window you can move, tile, or maximize.
- **Built-in help in 8 languages** (English, German, French, Spanish, Italian, Portuguese, Dutch, Polish).

| Map & Today | Custom group Stats | History & CSV | Settings & Topics |
|---|---|---|---|
| ![Map in the window](docs/screenshots/window-map.png) | ![Stats](docs/screenshots/window-stats.png) | ![History with group filters](docs/screenshots/window-history.png) | ![Settings with topics](docs/screenshots/window-settings.png) |

## For everyone

### What it is

When an AI assistant finishes a task, it writes a short note into AI Journal:
what it did, a short summary and how long it took. For example
“Write the newsletter”, “Plan the holiday trip”, “Research e-bikes” or
“Fix the website”. You can also log quick notes by hand for browser AIs like
ChatGPT, Claude, or Gemini web. A click on the bar icon shows these notes:

- **Today**: the tasks running now (with a clock), today's finished tasks, a
  **+ Quick note** button for browser AIs, and a 1-click **Welcome** card when
  no assistant is connected yet. Click any card to see its full summary,
  highlights, and **Copy for another AI** (plus Git repository / branch /
  commit range and GitHub link in Developer mode).
- **History**: earlier days with instant **plain-text search** (across titles,
  summaries, highlights, topics, assistants, and repository names) plus exact
  day filtering (click any Stats day bar to drill in), cursor pagination (**Load
  more**, up to 2,000 rows in Markdown export), and time span, group, topic and
  agent filters. A DST-accurate multi-lane **Task Spans** bar under each day
  shows when the work happened (carrying midnight-crossing spans cleanly into
  the next day's timeline, with an overlap chooser when blocks stack). Click any
  finished card to edit its title/summary, delete it securely, or copy a handoff
  recap. Each card's topic chip shows its group colour and opens **Put into
  group…** to pin the topic; uncategorised topics appear in a **Sort now**
  banner. *Copy as text* puts the list shown on the clipboard; *Save* (Markdown,
  hiding token/cost lines in Everyday mode) and (in Developer mode) *Export CSV*
  (up to 50,000 rows, oldest first, including cache & reasoning token columns)
  write into `~/Documents/AI Monitor`.
- **Map**: AI Journal in the middle, your AI assistants around it. A line means
  the assistant is connected. An assistant that is working or sending data glows
  green with a live receiving badge; point at it to see its task. In Developer
  mode, each agent card also includes a per-agent **Collect token usage** toggle.
- **Stats**: how many tasks and how much time, per agent, per topic, per group
  and per payment type (subscriptions with their plan, e.g. “covered by your
  subscription (Claude Max)”), for 7 days, 30 days or everything kept, with an
  optional group filter. In Developer mode, includes a unified **Time / Tokens /
  Cost** daily stacked chart (coloured by agent or by group; click any bar to
  drill into that day in History), normalized cache read/write and reasoning
  token totals with entry coverage, topic token counts, expandable *By group*
  totals, *Groups by week*, *This period vs last*, a *Group × agent* table, and
  an opt-in **Energy & Water (Scenario Range)** card (low/mid/high energy plus
  direct and indirect water from a versioned factor table).
- **Opt-in Energy & Water sources & bounded paste (`scripts/impact_factors.py`,
  `scripts/clip_paste.py`)**: Zero network access. Enable the card in **Settings
  → Energy & water estimates** (Developer mode only). **Sources & Update** shows
  the primary references, lets you copy a static research prompt, paste a JSON
  factor table via explicit bounded clipboard paste (`Ctrl+V` / `Shift+Insert`
  calls `scripts/clip_paste.py` — argv-only `wl-paste`, 2 s deadline, 24 KiB
  in the paste field / 64 KiB cap in the helper, no shell), preview the exact
  diff, apply atomically (`0600`, `O_NOFOLLOW` + `fstat` + `flock`), roll back,
  or reset to defaults.
- **Analyze**: a 100% read-only inspector of your **Rules** (`CLAUDE.md`,
  `GEMINI.md`, `AGENTS.md`, etc.), **Skills** (`SKILL.md` across `~/.agents`,
  `~/.claude`, `~/.gemini`, `~/.codex`, `~/.pi`), and **MCP tools**. Explains
  always-on vs on-demand token weight per assistant, shows what is inside each
  rule/skill/MCP (headings, descriptions, local vs remote, missing commands,
  env key names only — never secret values), and surfaces actionable health
  tips.

The bar icon turns green while an agent is working; its tooltip names the task
and the agent.

**Open in window** (the button left of ⓘ in the panel) shows the same pages as
a normal window that you can move, tile, maximize, make fullscreen or put on
another workspace; it opens at its last size, and Esc there only goes back.

### Getting started in 3 steps

1. Click the bar icon and open the **Map** tab.
2. Drag your agent onto AI Monitor in the middle (or click the agent and press
   **Connect**; Codex and Goose show copy-and-paste steps instead). A line
   shows that it is connected. Close the agent and start it again, so it
   notices the change.
3. Work as usual. When the agent finishes a task, it writes a short note, and
   the task appears under **Today**.

Agents that connect with one click: Claude Code, Antigravity, Gemini CLI,
OpenCode, GitHub Copilot CLI, LM Studio and Pi. Codex and Goose are set up by
hand: click them on the Map and their card shows two short texts with **Copy**
buttons and where to paste them. If Maprisma agent add-ons are installed on the
computer, any installed or connected add-on agent also appears automatically on
the Map (with one-click Connect for standard JSON configs, or copy-and-paste
steps for TOML, YAML or hook-managed configs).

### What is stored

- **Recorded**: the title and topic of each task, a short summary with a few
  highlights, start and end times, the agent's name, the payment type you set
  for that agent, and token counts or costs if the agent reports them.
- **Not meant to be recorded**: AI Monitor asks agents not to send your
  chats, files, code or passwords. It cannot check what an agent writes.
- Text that looks like an access key or password is replaced with
  `[REDACTED]` before it is saved.
- Where: a database in `~/.local/share/ai-monitor` (or
  `$XDG_DATA_HOME/ai-monitor`). Settings are in `~/.config/ai-monitor`.
- Finished tasks are deleted after the time chosen in **Settings → Keep
  history** (365 days unless you change it). **Clear all history…** deletes
  every finished task at once.

**Choose what is recorded**: in **Settings → Topics** you can switch a topic
off. AI Monitor then stores nothing for it; the agent is told the topic is not
recorded. Tasks already kept stay until you delete them.

**Who can read it back**: a connected assistant can only write its own notes;
it cannot read the tasks back. Only if you switch on **Settings → Assistants
may read the history** can every connected assistant read the titles and
summaries of all tasks, also those of other assistants. An assistant may send
what it reads to its provider (for example an online AI service), so it is off
unless you switch it on.

### Time, tokens and costs: what the numbers mean

- **Time** is measured by AI Monitor itself: from the start of a task to its
  end, excluding pauses. If an agent forgets to finish a task, AI Monitor
  closes it when the agent quits, so that time may only be a rough estimate.
- **Tokens and costs** appear only when the agent reports them. Most agents do
  not know their own usage, so these are often empty. AI Monitor does not
  estimate them.
- **Payment type** (Subscription, Pay per use, Local model, Free) is what you
  set for each agent in its card on the Map. AI Monitor cannot check your
  subscription or your bills: “covered by your subscription” only means that
  you said this agent runs on one. Each task keeps the setting that was true
  when it started.
- Your real bills are on the provider's website.

### Help and troubleshooting

The ⓘ button in the panel opens the full help in your language.
Keys in the panel: **1** to **4** switch between Map, Today, History and Stats,
**?** opens the help, **Esc** goes back or closes.
Drag the corner to make the panel bigger; **Settings → Panel size** to reset.
Drag the top of the panel (or ⠿) to move it; **Reset position** puts it back under the icon.

- **An agent writes no notes**: close the agent and start it again after
  connecting, and check on the Map that it has a line to AI Monitor.
- **Still nothing**: ask the agent “please log this work in AI Monitor”. A
  connected agent can do that at any time.
- **No earlier history or skipped tasks**: AI Monitor only records new work
  after you connect and restart an agent — older chats are not imported. Agents
  with many tools enabled may also hide extra tools or ask for permission first;
  approve the AI Monitor prompt once, or disconnect and reconnect the agent to
  update its rules and tool permissions.
- **“Agent not found”**: the program is not installed on this computer.
  Install it, then open the panel again.
- **“Connect is not possible”**: the reason is shown next to it (for example
  a settings file that belongs to another account or is damaged). Fix that
  file, or set the agent up by hand: click **What does this change?** in the
  agent's card to copy the entry and the rule text.
- Tasks left open because an agent was closed or crashed are finished
  automatically and marked “closed automatically” (a crashed agent's task
  within about a minute while the bar runs, else the next time it starts).
- **The settings file cannot be used** (Settings shows why): AI Monitor then
  deletes no old tasks and does not overwrite the file. Fix or delete
  `~/.config/ai-monitor/config.json`.

## Languages & Settings

The panel speaks English, German, French, Spanish, Italian, Portuguese, Dutch
and Polish; it follows the system language unless you pick one in
**Settings** (the gear). The step-by-step texts for connecting an agent by
hand (and “What does this change?”) are shown in English in this version; the
panel says so.

Settings:

- **Experience mode**: **Everyday** (default — clean plain-language journal,
  hides tokens, CSV export, Group × agent matrix, and Git details) or
  **Developer** (adds tokens/costs, CSV export, Group × agent matrix, and
  optional Git/GitHub repository context). Stored under `ui_mode` in
  `~/.config/ai-monitor/config.json` (shared with Maprisma AI Journal).
- **Language**: system or one of the eight.
- **Keep history**: 30, 90 or 365 days, or forever. A shorter choice deletes
  older finished tasks right away.
- **Corners**: the shape of cards and controls.
- **F12 takes a screenshot**: off by default. Switched on, pressing **F12**
  captures the current panel or window, lets you add an optional note, and
  saves it to `~/Pictures/AI Monitor`.
- **Panel size**: width 380 to 900 px (450 by default) and height (Auto, or
  360 to 1000 px), also set by dragging the panel's corner; **Reset size**, and
  **Reset position** for a panel you moved.
  From 680 px wide the pages use two columns: the Map beside the agent card
  (or what runs now and what finished today), cards side by side, taller
  timelines with titles, and on Stats summary cards and, for 30 days or All,
  a 30-day chart.
- **Topics**: every topic of the tasks kept, each with a **Recorded** switch
  and a **Group** picker. Switched off, a topic gets no new entries (also not a
  task that started before you switched it off). A topic that is off and still
  has kept tasks offers **Also delete its N tasks…**, which asks twice.
- **Topic groups**: organise topics into groups (eight defaults such as *Vibe
  coding*, *Mail & Office*, *Images & Media* and *Smart home*, plus an
  always-visible *Uncategorised* bucket). Groups are computed when reading
  history, so pinning a topic, editing rules (contains, equals or regex on
  topic, title or agent) or reordering groups updates past history and stats at
  once. Saved under `topic_groups` in `~/.config/ai-monitor/config.json` (shared
  with Maprisma AI Monitor); **Reset to default** removes custom rules and pins.
- **Assistants may read the history**: off by default. Switched on (it asks
  once more), every connected assistant gets two more tools to list and sum up
  all tasks, also those of other assistants, and may send them to its provider.
  An assistant notices it switched on the next time it starts; switched off,
  reading is refused at once.
- **Clear all history…**: asks twice, then deletes every finished task.
  Tasks still running stay until they finish.

Language, corners, the F12 screenshot switch, panel size and position are kept in the widget's entry in the shell settings;
the rest in `~/.config/ai-monitor/config.json`.

## Install & remove

```sh
omarchy plugin add https://github.com/uBruckhaus/omarchy-ai-monitor
omarchy plugin enable ubruckhaus.ai-monitor
```

Needs `python3` (standard library only) and `wl-copy`, both on Omarchy.

To remove it:

1. **Disconnect your agents first** (Map → drag each agent away, or press
   Disconnect). Otherwise their settings keep an `ai-monitor` entry that points
   to the removed plugin folder. For Codex, Goose and any hand-configured
   add-on agents, delete the lines you
   pasted.
2. `omarchy plugin remove ubruckhaus.ai-monitor`
3. Delete what AI Monitor kept, if you want to:
   - the work log and the Undo files: `~/.local/share/ai-monitor`
     (or `$XDG_DATA_HOME/ai-monitor`)
   - the settings: `~/.config/ai-monitor`
   - the copies made before the first change to an agent's file:
     `<file>.ai-monitor.bak` next to each file in the table below
   - saved lists: `~/Documents/AI Monitor`

## Capabilities & Privacy

AI Monitor makes **no network connections** and asks for no network
permission. It runs `python3` helpers from its own folder and `wl-copy` for
the clipboard (text is passed on stdin, never on a command line; handoff
recaps and history text copies pass `--sensitive` — requiring `wl-clipboard`
with `--sensitive` support — so compatible clipboard managers skip recording
them, while the text remains available to paste until the clipboard is replaced
or cleared).

**Files it reads, and when**

| File | When | Why |
| --- | --- | --- |
| `~/.local/share/ai-monitor/ai-monitor.sqlite3` (+ `-wal`, `-shm`) | while the bar runs (checked every 2 s) | the work log for the bar, its tooltip and the panel |
| `~/.config/ai-monitor/config.json` | whenever the work log changes or a setting is saved, when an agent starts, updates, finishes or logs a task, and on every request of a connected agent (tool, resource or prompt list or call) | Keep history, the payment type per agent, the topics switched off (`muted_topics`) and whether agents may read the history (`agents_read_history`) |
| `~/.local/state/omarchy/current/theme/colors.toml` | while the bar runs | the theme's green |
| `/proc/<pid>/stat` of the process that opened a task | when the bar starts, then every 60 s while a task is open; also when an agent's AI Monitor server starts | is that agent still running? (only processes of your own account; it never sends them signals) |
| `/proc/self/stat` | when an agent starts its AI Monitor server | the server's own start time, to tell its tasks apart |
| file names in `~/.config/omarchy/theme-manager` and `~/.local/state/omarchy/toggles/hypr` | while the bar runs (the folders are watched) | whether the panel should be see-through (only the names `popup-glass`, `window-glassy.lua`, `window-opaque.lua`; no content) |
| `PATH` and the agents' own folders (`~/.claude`, `~/.gemini/antigravity-cli`, `~/.config/opencode`, `~/.copilot`, `~/.lmstudio`, `~/.codex`, `~/.config/goose`, `~/.pi/agent`, plus any data folders declared by trusted Maprisma add-ons) | while the panel is open | is the agent installed? |
| `~/.local/lib/maprisma/addons/agent-*/agent.toml` and `/usr/share/maprisma/addons/agent-*/agent.toml` (max 64 KiB each, non-symlink regular files owned by your account or root inside non-group/other-writable directories) | while the panel is open, and when changing agent connections or billing | discovers installed Maprisma agent add-ons dynamically (only `[mcp]` path/format/key/shape/write under `~` or `$XDG_CONFIG_HOME`, `command`, `name`/`label`, and `data`) |
| User skill folders (`~/.agents/skills`, `~/.claude/skills`, `~/.gemini/config/skills`, `~/.gemini/skills`, `~/.gemini/antigravity-cli/skills`, `~/.config/opencode/skills`, `~/.copilot/skills`, `~/.codex/skills`, `~/.config/goose/skills`, `~/.pi/agent/skills`, `~/.cursor/skills`, `~/.codeium/windsurf/skills`, plus `<addon data>/skills` — `SKILL.md` up to 256 KiB each) | **only when you open the Analyze tab** (or press Refresh scan) | read-only inspection of skill names, descriptions, headings and estimated token weight (never executes scripts; `redact_secrets()` applied; follows symlinks only to user-owned regular files/directories outside system paths with hop-by-hop trusted, non-group/other-writable ancestors) |
| Analyze-only MCP configs and add-on rules (`~/.cursor/mcp.json`, `~/.codeium/windsurf/mcp_config.json`, `<addon data>/AGENTS.md`, up to 1 MiB each / 256 KiB for rules) | **only when you open the Analyze tab** (or press Refresh scan) | read-only inspection of additional installed assistants' rules and MCP server names/transports/env key names (same hop-by-hop symlink/ownership checks; Analyze-only unless a trusted Maprisma add-on declares one as its MCP config) |
| every agent MCP config and rule file in the table below (up to 8 MiB for `~/.claude.json`, 1 MiB for the others) | **only while the panel is open** (when it opens, and at most once a minute when the panel refreshes), on **Analyze** scan, and on Connect, Disconnect and Undo | is the `ai-monitor` entry and the rule block there, plus read-only Analyze inspection of rule size/headings and JSON/TOML MCP server names/transports/env key names (YAML MCP configs such as Goose's `config.yaml` are not scanned by Analyze; follows symlinks on Analyze only under the same hop-by-hop user-owned checks; env values, HTTP headers, and URL credentials are excluded from the summary and never returned or displayed; never spawns MCP binaries). (`~/.claude/settings.json` is not read while the panel is open; it is read and updated only on Connect, Disconnect and Undo for Claude Code.) |
| `~/.local/share/ai-monitor/connect-undo.json`, `connect-state.json` | on Connect, Disconnect and Undo | what the last changes were |

**Files it changes, and when**

| File | When | What |
| --- | --- | --- |
| the work log (above) | when a connected agent starts, updates or finishes a task (a task whose topic is switched off is deleted instead); on Settings → Keep history (deletes older finished tasks), Clear all history and a topic's Also delete its tasks… | folder 0700, files 0600 |
| `~/.config/ai-monitor/config.json` (+ `.lock`) | only when you change Keep history or an agent's payment type, switch a topic on or off, edit topic groups, or switch Assistants may read the history | written atomically under an exclusive file lock (`config.json.lock`, 0600, max 64 KiB); a damaged file, or one other accounts can change, is never overwritten. `muted_topics`: up to 100 topics, stored in lower case with single spaces (60 characters at most) |
| `~/.local/share/ai-monitor/connect-undo.json`, `connect-state.json` | only on Connect, Disconnect and Undo | the last 20 changes, and what Connect created (0600) |
| `~/Documents/AI Monitor/ai-monitor-<date>.md` (or `.csv`) | only when you press Save or Export CSV | the folder is created (or set to) 0700, the file 0600 |
| `~/Pictures/AI Journal/<timestamp>.png` (and optional `.txt` note), staged via `$XDG_RUNTIME_DIR/ubruckhaus.ai-monitor-shot` | only when **Settings → F12 takes a screenshot** is switched on (off by default) and you press **F12** | captures the open panel or window via `shot_save.py` |
| the agent settings and rule files below, and `<file>.ai-monitor.bak` next to each | **only on Connect, Disconnect and Undo**, for that one agent | see below |

Nothing else is written. Language, corners, the panel's size and position and
the window's size are kept in the widget's entry in the shell settings, which the shell itself writes. The ⓘ page's “More
plugins” cards open `https://plugins.omarchy.org/…` in your browser only when
you click one.

**The window** (*Open in window*) is a normal window of the shell (title “AI
Journal”). While it is open, AI Journal reads exactly what it reads while the
panel is open (the rows marked “while the panel is open” above apply to the
window too); the only thing it adds is its size, saved as `windowWidth` and
`windowHeight` in the widget's entry in the shell settings. To bring an open
window to the front, it looks for its own title in the shell's list of open
windows.

**What a connected agent can do** (the `ai-monitor` MCP server):

| | Always | Only with Settings → Assistants may read the history |
| --- | --- | --- |
| Tools | `work_start`, `work_update`, `work_finish`, `work_log`: write its own tasks. `work_update` and `work_finish` change only tasks that this connection started; their answers and error messages carry only that task (what the agent sent plus ids, times and its own totals), never another agent's titles or summaries | `work_list`, `work_report`: the titles, summaries, topics, times and token counts of **all** tasks, of every agent |
| Resources | none | `aimonitor://active`, `aimonitor://recent` (the same data) |
| Prompts | `finish_and_summarize` (no data) | `work_digest` |

The switch is read from `config.json` on every request, so turning it off
refuses reading at once (the reply is a fixed text, "Reading the history is
switched off in AI Monitor (Settings → Assistants may read the history).", with
no data). A missing, damaged or unsafe `config.json` counts as off. What an
agent reads enters its context, and a hosted agent may send it to its
provider.

**Agent settings that Connect, Disconnect and Undo change** (only for the
agent you act on; MCP config and rule files are read while the panel is open,
while `~/.claude/settings.json` is touched only on Connect, Disconnect and Undo
for Claude Code):

| Agent | MCP server entry `ai-monitor` | Short rule text |
| --- | --- | --- |
| Claude Code | `~/.claude.json` (`mcpServers`); `~/.claude/settings.json` (`permissions.allow` for the 4 write-only logging tools only) | `~/.claude/CLAUDE.md` |
| Antigravity | `~/.gemini/config/mcp_config.json` (`mcpServers`) | `~/.gemini/GEMINI.md` |
| Gemini CLI | `~/.gemini/settings.json` (`mcpServers`) | `~/.gemini/GEMINI.md` |
| OpenCode | `~/.config/opencode/opencode.json` (`mcp`; `opencode.jsonc` is only checked for) | `~/.config/opencode/AGENTS.md` |
| GitHub Copilot CLI | `~/.copilot/mcp-config.json` (`mcpServers`) | `~/.copilot/copilot-instructions.md` |
| LM Studio | `~/.lmstudio/mcp.json` (`mcpServers`) | none |
| Codex (by hand) | `~/.codex/config.toml` (`[mcp_servers.ai-monitor]`) | `~/.codex/AGENTS.md` |
| Goose (by hand) | `~/.config/goose/config.yaml` (`extensions.ai-monitor`) | `~/.config/goose/.goosehints` |
| Pi | `~/.pi/agent/mcp.json` (`mcpServers`, with `"exposure": "direct"`) | `~/.pi/agent/AGENTS.md` |
| Installed Maprisma agent add-ons (dynamic) | `[mcp].path` from `agent.toml` (bounded inside `~` or `$XDG_CONFIG_HOME`; one-click only for standard JSON configs, copy-and-paste for TOML, YAML, dotted-key, or hook-managed configs) | none |

- Connect adds one entry named `ai-monitor`, a short rule block between
  `<!-- ai-monitor:start -->` and `<!-- ai-monitor:end -->`, and for Claude Code
  pre-allows only the four write-only AI Monitor tools (`work_start`, `work_update`,
  `work_finish`, `work_log`) in `~/.claude/settings.json` (never read tools).
  Everything else in these files stays as it was.
- Before the first change to a file, a copy is saved next to it as
  `<file>.ai-monitor.bak`.
- **Disconnect** removes only that entry, that rule block, and the write-only
  permissions AI Monitor added (and a file or section AI Monitor created itself,
  when nothing else is left in it).
- **Undo** reverses the last connect or disconnect.
- Symlinked, foreign-owned, group-writable or damaged settings files are not
  touched; the Map shows the reason instead. AI Monitor never changes the
  agents set up by hand (Codex, Goose, or manual add-on agents); you paste their texts yourself and
  delete them to disconnect.

## For developers

- **MCP server** (`scripts/ai-monitor-mcp` → `scripts/mcp_server.py`, stdio,
  Python stdlib only). Tools: `work_start`, `work_update`, `work_finish`,
  `work_log`; prompt `finish_and_summarize`. Only with `agents_read_history`
  (Settings → Assistants may read the history): tools `work_list`,
  `work_report`, resources `aimonitor://active`, `aimonitor://recent`, prompt
  `work_digest`.
- **Store** (`scripts/store.py`): SQLite store (schema v4, additive migrations;
  optional `repo_name`, `repo_branch`, `git_base_sha`, `git_head_sha`,
  `github_url` validated to `https://github.com|gitlab.com|codeberg.org`).
  - `scripts/connect.py`: Connect, Disconnect, Undo and the copy guides.
  - `scripts/reports.py`: today, history, stats and export.
  - `scripts/monitor.py`: the panel's helper (JSON lines on stdin/stdout).
  - `BarWidget.qml`: the bar icon; it owns the one helper process.
  - `MonitorView.qml`: all pages, shared by the panel and the window.
  - `Panel.qml`: the bar panel (size, position, corner grip).
  - `MonitorWindow.qml`, `WindowHub.js`: the pop-out window (one per shell).
  - `Model.js`: the panel's pure view logic.
  - `I18n.js`: built from `~/Projects/omarchy-plugin-i18n/strings/ai_monitor.py`
    (do not edit it by hand).
  - `CompactDropdown.qml`, `KeyTextField.qml`, `MorePlugins.qml`, `PanelShot.qml`, `PopupGlass.qml`, `corners.js`, `shot_save.py`:
    shared kit files.
- **Contract**: `docs/CONTRACT.md`. **Rules for contributors and agents**:
  `docs/RULES-agents.md`.
- **Tests**:

  ```sh
  python3 -m unittest tests.test_store tests.test_mcp_server tests.test_connect tests.test_reports tests.test_monitor tests.test_shot_save
  node tests/test_model.js
  ```

  Tests run under a temporary HOME and never touch real agent settings.

## License

MIT, see [LICENSE](LICENSE).
