Rules for subagents building AI Monitor (new plugin, /mnt/Data/Projects/omarchy-ai-monitor).
- Python 3 stdlib only. No network code at all. No subprocess with shell=True / sh -c; avoid subprocess entirely in M1/M2.
- Marketplace-reviewer hygiene from the start: bounded reads, O_NOFOLLOW + regular-file + own-uid checks on files we open in user dirs, atomic writes (mkstemp in same dir, fchmod 0600, fsync, os.replace), no privilege words (sudo/pkexec/doas/run0) anywhere, no prompt/user text in argv.
- No locality promises in user-visible text ("stays on this PC", "local only", "offline", "private" claims are banned); describe what is stored and where instead.
- Tests: unittest, failing-first where it is a behaviour, temporary HOME/XDG_* (never the real ~/.local, ~/.config). Run only your own test modules. No GUI, no Qt/GTK imports.
- Don't touch files owned by the other agent. Commit locally on main, one commit, message ends with:
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  No push, no remote, no agy/codex.
- Report: commit SHA, files, public API/behaviour, tests + results, open questions.
