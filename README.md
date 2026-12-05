# AI Monitor

An Omarchy bar widget that keeps a simple diary of the work your AI assistants
do for you: writing and editing texts, research, planning, learning,
translating, emails, spreadsheets, home automation, pictures, websites and more.

![AI Monitor: the bar panel, the window and the topic switches](preview.png)

**Made for everyone, not only for developers.** You don't need to know what
an MCP server is or edit any settings file:

- **Connect by dragging.** Drag an agent onto AI Monitor in the middle of the
  map. AI Monitor makes the change for you, and **Undo** puts it back.
- **Plain words.** Every finished task comes back as a short note: what was
  done, a summary and how long it took. No code, no diffs.
- **Private topics stay private.** In Settings → Topics you switch a topic
  off, and AI Monitor stores nothing about it from then on.
- **Where you want it.** A quick look from the bar, or the same pages as a
  normal window that you move, tile or maximize.
- **Built-in help in 8 languages**, with a 3-step start.

| The window | Statistics | Choose what is recorded |
|---|---|---|
| ![Map in the window](docs/screenshots/window-map.png) | ![Stats](docs/screenshots/window-stats.png) | ![Settings with topics](docs/screenshots/window-settings.png) |

## For everyone

### What it is

When an AI assistant finishes a task, it writes a short note into AI Monitor:
what it did, a short summary and how long it took. For example
“Write the newsletter”, “Plan the holiday trip”, “Research e-bikes” or
“Fix the website”. A click on the bar icon shows these notes:

- **Map**: AI Monitor in the middle, your AI agents around it. A line means
  the agent is connected. An agent that is working right now glows green;
  point at it to see its task.
- **Today**: the tasks running now (with a clock) and today's finished tasks.
  Click a card to see the whole summary and its highlights.
- **History**: earlier days, with a time span, topic and agent filter. A bar
  under each day shows when the work happened, one colour per agent.
  *Copy as text* puts the list shown on the clipboard; *Save* writes every
  task of the chosen time span (all topics and agents) to a Markdown file in
  `~/Documents/AI Monitor`.
- **Stats**: how many tasks and how much time, per agent, per topic and per
  payment type (subscriptions with their plan, e.g. “covered by your
  subscription (Claude Max)”), for 7 days, 30 days or everything kept, plus a
  small chart of the last seven days.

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
OpenCode, GitHub Copilot CLI and LM Studio. Codex and Goose are set up by hand:
click them on the Map and their card shows two short texts with **Copy**
buttons and where to paste them.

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

- **Language**: system or one of the eight.
- **Keep history**: 30, 90 or 365 days, or forever. A shorter choice deletes
  older finished tasks right away.
- **Corners**: the shape of cards and controls.
- **Panel size**: width 380 to 900 px (450 by default) and height (Auto, or
  360 to 1000 px), also set by dragging the panel's corner; **Reset size**, and
  **Reset position** for a panel you moved.
  From 680 px wide the pages use two columns: the Map beside the agent card
  (or what runs now and what finished today), cards side by side, taller
  timelines with titles, and on Stats summary cards and, for 30 days or All,
  a 30-day chart.
- **Topics**: every topic of the tasks kept, each with a **Recorded** switch.
  Switched off, a topic gets no new entries (also not a task that started
  before you switched it off). A topic that is off and still has kept tasks
  offers **Also delete its N tasks…**, which asks twice.
- **Clear all history…**: asks twice, then deletes every finished task.
  Tasks still running stay until they finish.

Language, corners, panel size and position are kept in the widget's entry in the shell settings;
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
   to the removed plugin folder. For Codex and Goose, delete the lines you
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
the clipboard (text is passed on stdin, never on a command line).

**Files it reads, and when**

| File | When | Why |
| --- | --- | --- |
| `~/.local/share/ai-monitor/ai-monitor.sqlite3` (+ `-wal`, `-shm`) | while the bar runs (checked every 2 s) | the work log for the bar, its tooltip and the panel |
| `~/.config/ai-monitor/config.json` | whenever the work log changes or a setting is saved, and when an agent starts, updates, finishes or logs a task | Keep history, the payment type per agent and the topics switched off (`muted_topics`) |
| `~/.local/state/omarchy/current/theme/colors.toml` | while the bar runs | the theme's green |
| `/proc/<pid>/stat` of the process that opened a task | when the bar starts, then every 60 s while a task is open; also when an agent's AI Monitor server starts | is that agent still running? (only processes of your own account; it never sends them signals) |
| `/proc/self/stat` | when an agent starts its AI Monitor server | the server's own start time, to tell its tasks apart |
| file names in `~/.config/omarchy/theme-manager` and `~/.local/state/omarchy/toggles/hypr` | while the bar runs (the folders are watched) | whether the panel should be see-through (only the names `popup-glass`, `window-glassy.lua`, `window-opaque.lua`; no content) |
| `PATH` and the agents' own folders (`~/.claude`, `~/.gemini/antigravity-cli`, `~/.config/opencode`, `~/.copilot`, `~/.lmstudio`, `~/.codex`, `~/.config/goose`) | while the panel is open | is the agent installed? |
| every agent settings and rule file in the table below (up to 8 MiB for `~/.claude.json`, 1 MiB for the others) | **only while the panel is open** (when it opens, and at most once a minute when the panel refreshes), and on Connect, Disconnect and Undo | is the `ai-monitor` entry and the rule block there? Nothing else from these files is kept, shown or exported. |
| `~/.local/share/ai-monitor/connect-undo.json`, `connect-state.json` | on Connect, Disconnect and Undo | what the last changes were |

**Files it changes, and when**

| File | When | What |
| --- | --- | --- |
| the work log (above) | when a connected agent starts, updates or finishes a task (a task whose topic is switched off is deleted instead); on Settings → Keep history (deletes older finished tasks), Clear all history and a topic's Also delete its tasks… | folder 0700, files 0600 |
| `~/.config/ai-monitor/config.json` | only when you change Keep history or an agent's payment type, or switch a topic on or off | written atomically, 0600; a damaged file, or one other accounts can change, is never overwritten. `muted_topics`: up to 100 topics, stored in lower case with single spaces (60 characters at most) |
| `~/.local/share/ai-monitor/connect-undo.json`, `connect-state.json` | only on Connect, Disconnect and Undo | the last 20 changes, and what Connect created (0600) |
| `~/Documents/AI Monitor/ai-monitor-<date>.md` | only when you press Save | the folder is created (or set to) 0700, the file 0600 |
| the agent settings and rule files below, and `<file>.ai-monitor.bak` next to each | **only on Connect, Disconnect and Undo**, for that one agent | see below |

Nothing else is written. Language, corners, the panel's size and position and
the window's size are kept in the widget's entry in the shell settings, which the shell itself writes. The ⓘ page's “More
plugins” cards open `https://plugins.omarchy.org/…` in your browser only when
you click one.

**The window** (*Open in window*) is a normal window of the shell (title “AI
Monitor”). While it is open, AI Monitor reads exactly what it reads while the
panel is open (the rows marked “while the panel is open” above apply to the
window too); the only thing it adds is its size, saved as `windowWidth` and
`windowHeight` in the widget's entry in the shell settings. To bring an open
window to the front, it looks for its own title in the shell's list of open
windows.

**Agent settings that Connect, Disconnect and Undo change** (only for the
agent you act on; read while the panel is open, see above):

| Agent | MCP server entry `ai-monitor` | Short rule text |
| --- | --- | --- |
| Claude Code | `~/.claude.json` (`mcpServers`) | `~/.claude/CLAUDE.md` |
| Antigravity | `~/.gemini/config/mcp_config.json` (`mcpServers`) | `~/.gemini/GEMINI.md` |
| Gemini CLI | `~/.gemini/settings.json` (`mcpServers`) | `~/.gemini/GEMINI.md` |
| OpenCode | `~/.config/opencode/opencode.json` (`mcp`; `opencode.jsonc` is only checked for) | `~/.config/opencode/AGENTS.md` |
| GitHub Copilot CLI | `~/.copilot/mcp-config.json` (`mcpServers`) | `~/.copilot/copilot-instructions.md` |
| LM Studio | `~/.lmstudio/mcp.json` (`mcpServers`) | none |
| Codex (by hand) | `~/.codex/config.toml` (`[mcp_servers.ai-monitor]`) | `~/.codex/AGENTS.md` |
| Goose (by hand) | `~/.config/goose/config.yaml` (`extensions.ai-monitor`) | `~/.config/goose/.goosehints` |

- Connect adds one entry named `ai-monitor` and a short rule block between
  `<!-- ai-monitor:start -->` and `<!-- ai-monitor:end -->`. Everything else
  in these files stays as it was.
- Before the first change to a file, a copy is saved next to it as
  `<file>.ai-monitor.bak`.
- **Disconnect** removes only that entry and that rule block (and a file or
  section AI Monitor created itself, when nothing else is left in it).
- **Undo** reverses the last connect or disconnect.
- Symlinked, foreign-owned, group-writable or damaged settings files are not
  touched; the Map shows the reason instead. AI Monitor never changes the
  agents set up by hand (Codex, Goose); you paste their texts yourself and
  delete them to disconnect.

## For developers

- **MCP server** (`scripts/ai-monitor-mcp` → `scripts/mcp_server.py`, stdio,
  Python stdlib only). Tools: `work_start`, `work_update`, `work_finish`,
  `work_log`, `work_list`, `work_report`. Resources `aimonitor://active`,
  `aimonitor://recent`; prompts `finish_and_summarize`, `work_digest`.
- **Files**:
  - `scripts/store.py`: SQLite store (schema v3, additive migrations).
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
  - `CompactDropdown.qml`, `MorePlugins.qml`, `PopupGlass.qml`, `corners.js`:
    shared kit files.
- **Contract**: `docs/CONTRACT.md`. **Rules for contributors and agents**:
  `docs/RULES-agents.md`.
- **Tests**:

  ```sh
  python3 -m unittest tests.test_store tests.test_mcp_server tests.test_connect tests.test_reports tests.test_monitor
  node tests/test_model.js
  ```

  Tests run under a temporary HOME and never touch real agent settings.

## License

MIT, see [LICENSE](LICENSE).
