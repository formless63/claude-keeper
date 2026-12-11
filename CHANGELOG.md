# Changelog

## 1.3.0 (2026-12-11)

- keeper-update + `keeper-update.timer` (hourly): `claude update` and
  `codex update`, then restart every session still on an older version once
  it has been idle for 20 minutes, back into the same conversation (Claude
  background sessions via `claude respawn`; Claude and Codex in tmux panes via
  resume; Codex Desktop's long-lived `codex app-server` via SIGTERM, which its
  client restarts), then delete version directories nothing runs. Busy or
  unknown means skip, with the reason logged. Off switch
  `~/.config/tmux-keeper/no-auto-update`, log-only switch
  `auto-update-dry-run`, per-session `auto-restart-skip`; `keeper-update plan`
  shows what it would do.
- claude-mgr `status`: `updates` block (installed versions, last run, pending
  restarts with reasons) and `runningVersion` / `updatePending` per session.
- `claude-keeper status` shows the auto-update state.

## 1.1.0 (2026-12-07)

- claude-mgr `auth`: `auth status` (the daemon's sign-in state from
  daemon-auth-status.json and daemon.log, plus `claude auth status`),
  `auth start` (runs `claude auth login` in a pty under a detached helper and
  returns the sign-in URL), `auth finish <handle>` (code on stdin, typed into
  the same login), `auth cancel <handle>`. One sign-in per host, 10-minute
  limit, state files mode 600; the code is never written to disk or output.
  `status` gains an `auth` block (daemon state, sign-in in progress).
- tmux-keeper: usage-limit resume. Sessions that stop on a usage limit are
  resumed 2 minutes after the reset time (on by default; opt out per machine or
  per session, see README).
- `claude-keeper status` and `version` show the installed commit's date and
  subject; `status` also shows when it was installed and whether GitHub has
  newer commits.

## 1.0.0 (2026-11-15)

First packaged release of tools that ran on four machines from 2026-11-14:

- tmux-keeper: Claude pane resume, background session respawn, auto-pin,
  shutdown save (scope ordering drop-in), tmux 3.4 separator fix.
- claude-mgr: status/stop/pin/unpin/respawn/create; `create` template and
  first prompt configurable in `~/.config/claude-mgr/`; `status` reports
  `keeperVersion`.
- install.sh (idempotent, never restarts a running tmux server) and the
  `claude-keeper` command: status, update, add-key/list-keys/remove-key,
  uninstall.
