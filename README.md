# AI Monitor

An Omarchy bar widget that keeps a simple diary of the work your AI assistants
do for you: writing and editing texts, research, planning, learning,
translating, emails, spreadsheets, home automation, pictures, websites and more.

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
  *Copy as text* puts the list on the clipboard; *Save* writes a file into
  `~/Documents/AI Monitor`.
- **Stats**: how many tasks and how much time, per agent, per topic and per
  payment type, for 7 days, 30 days or everything kept, plus a small chart of
  the last seven days.

The bar icon turns green while an agent is working; its tooltip names the task
and the agent.

### Getting started in 3 steps

1. Click the bar icon and open the **Map** tab.
2. Drag your agent onto AI Monitor in the middle (or click the agent and press
   **Connect**). A line shows that it is connected. Close the agent and start
   it again, so it notices the change.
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
- **Never recorded**: your chats, files, code or passwords.
- Text that looks like a key or password is replaced with `[REDACTED]` before
  it is saved.
- Where: a database in `~/.local/share/ai-monitor` (or
  `$XDG_DATA_HOME/ai-monitor`). Settings are in `~/.config/ai-monitor`.
- Finished tasks are deleted after the time chosen in **Settings → Keep
  history** (365 days unless you change it). **Clear all history…** deletes
  every finished task at once.

### Time, tokens and costs: what the numbers mean

- **Time** is measured by AI Monitor itself: from the start of a task to its
  end, without pauses. If an agent forgets to finish a task, AI Monitor closes
  it when the agent quits, so that time can be too short or too long.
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

- **An agent writes no notes**: close the agent and start it again after
  connecting, and check on the Map that it has a line to AI Monitor.
- **Still nothing**: ask the agent “please log this work in AI Monitor”. A
  connected agent can do that at any time.
- **“Agent not found”**: the program is not installed on this computer.
  Install it, then open the panel again.
- **“Connect is not possible”**: the reason is shown next to it (for example
  a settings file that belongs to another account or is damaged). Fix that
  file, or set the agent up by hand.
- Tasks left open because an agent was closed are finished automatically and
  marked “closed automatically”.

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
- **Clear all history…**: asks twice, then deletes every finished task.
  Tasks still running stay until they finish.

Language and corners are kept in the widget's entry in the shell settings;
the rest in `~/.config/ai-monitor/config.json`.

## Capabilities & Privacy

AI Monitor makes **no network connections** and asks for no network
permission. It runs `python3` helpers from its own folder and `wl-copy` for
the clipboard (text is passed on stdin, never on a command line).

**Files it reads and writes**

| File | What |
| --- | --- |
| `~/.local/share/ai-monitor/ai-monitor.sqlite3` (+ `-wal`, `-shm`) | the work log (folder 0700, files 0600) |
| `~/.local/share/ai-monitor/connect-undo.json` | the last 20 connect/disconnect changes, for Undo (0600) |
| `~/.local/share/ai-monitor/connect-state.json` | what Connect created, so Disconnect removes exactly that (0600) |
| `~/.config/ai-monitor/config.json` | Keep history and the payment type per agent (0600, written atomically) |
| `~/Documents/AI Monitor/*.md` | only when you press Save (0600) |
| `~/.local/state/omarchy/current/theme/colors.toml` | read only, for the theme's green |

**Agent settings that Connect changes** (only for the agent you connect):

| Agent | MCP server entry `ai-monitor` | Short rule text |
| --- | --- | --- |
| Claude Code | `~/.claude.json` (`mcpServers`) | `~/.claude/CLAUDE.md` |
| Antigravity | `~/.gemini/config/mcp_config.json` (`mcpServers`) | `~/.gemini/GEMINI.md` |
| Gemini CLI | `~/.gemini/settings.json` (`mcpServers`) | `~/.gemini/GEMINI.md` |
| OpenCode | `~/.config/opencode/opencode.json` (`mcp`) | `~/.config/opencode/AGENTS.md` |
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
  agents set up by hand; you paste their texts yourself and delete them to
  disconnect.

## For developers

- **MCP server** (`scripts/ai-monitor-mcp` → `scripts/mcp_server.py`, stdio,
  Python stdlib only). Tools: `work_start`, `work_update`, `work_finish`,
  `work_log`, `work_list`, `work_report`. Resources `aimonitor://active`,
  `aimonitor://recent`; prompts `finish_and_summarize`, `work_digest`.
- **Files**:
  - `scripts/store.py`: SQLite store (schema v2, additive migrations).
  - `scripts/connect.py`: Connect, Disconnect, Undo and the copy guides.
  - `scripts/reports.py`: today, history, stats and export.
  - `scripts/monitor.py`: the panel's helper (JSON lines on stdin/stdout).
  - `BarWidget.qml`: the bar icon; it owns the one helper process.
  - `Panel.qml`: the panel.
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
