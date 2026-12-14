# Changelog

## 1.3.1 (2026-12-14)

Adds the 1.2.0 work (built 2026-12-07 alongside 1.3.0 and not released
before; there is no separate 1.2.0 release):

- claude-mgr `remove <id>`: takes a stopped background session off the list
  with Claude Code's own `claude rm` (the conversation stays resumable). The
  job dir is copied to `~/.claude/jobs-archive/<id>-<timestamp>` first, and the
  id is dropped from `pins.json` and tmux-keeper's `bg.json`. Refuses running
  and interactive sessions and a live daemon worker, and passes on
  `claude rm`'s own refusals (never uses its discard/force options).
- claude-mgr `projects` (existing folders: where sessions ran, plus git repos
  under the projects dir and `~/code`) and `start` (a new background session in
  an existing folder under `$HOME`, optional first message, pinned by default;
  trusts that one folder if needed, writes nothing into it).
- `create`/`start`: a prompt starting with `-` is no longer read as an option;
  trusting a folder writes through a symlinked `~/.claude.json`.
- `status` and `auth status`: `auth.account` (the last `claude auth status`,
  cached for 10 minutes in `status` unless the stored login changed, with
  `checkedAt`), `auth.credentialsUpdatedAt` (mtime of the stored login: the
  last renewal or sign-in), `auth.daemon.nextRefreshAt` (the daemon's next
  planned token renewal). Docs: `loginExpiresAt` is when the sign-in itself
  ends (Claude: between 3 days before it and it), not the access token.
- claude-mgr `status` carries both `auth.account` (1.2.0) and `updates`
  (1.3.0).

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
