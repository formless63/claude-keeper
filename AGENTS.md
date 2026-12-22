# claude-keeper

Keeps long-running Claude Code and Codex sessions alive across reboots, auto-updates them, and exposes `claude-mgr`/`repo-scan` for a dashboard.

Public repo, dev project.

## Commands
- Install: `./install.sh`
- Test: `python3 -m unittest discover -s tests`
- Version: `VERSION`, changes in `CHANGELOG.md`

## Rules
- A session that is or might be busy is never restarted or stopped.
- Never `systemctl --user restart tmux-server` or `tmux-keeper-bg` (ends live sessions).

## Docs
`README.md`, `docs/INTEGRATING.md`
