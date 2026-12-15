# Changelog

## 1.5.0 (2026-12-15)

Protocol 2. Everything is additive: a 1.4.x client sees the same verbs,
replies and exit codes, plus keys it ignores. `capabilities` tells a client
whether a host has the rest; an older host answers it with exit 2 (`usage:`),
which means protocol 1.

- `claude-mgr capabilities`: `protocol` (2; 1 for a keeper without the verb),
  `keeperVersion`, the exact `verbs` this binary accepts (the `repo-scan`
  pass-through verbs included), `providers` (`claude`, `codex` installed),
  `features` and `limits`.
- `status` gains `bootId` (the kernel boot id) and `bootTime` (ISO 8601 UTC),
  so a client can tell a host restart from a network blip. `null` when the host
  has no source, never an error.
- `start` and `codex-start` accept an optional `requestId` in their stdin JSON.
  The same id within 24 hours returns the first call's stored result with
  `"replayed": true` and starts nothing again; failures are not stored; a call
  racing the first gets `inProgress`. Records live in
  `~/.local/state/claude-keeper/requests/` (mode 600, pruned after 24 hours,
  at most 1000). Without a `requestId` nothing changes.
- Session entries in `status` gain `stopIntent`: `true` when the session was
  ended with `claude-mgr stop` and has not been started since, `false` while
  it runs, `null` when keeper doesn't know. Recorded in
  `~/.local/state/claude-keeper/stops.json`; restore and respawn behavior is
  unchanged.
- PROTOCOL.md documents the protocol number, the new verb and fields, and the
  rule that clients ignore unknown keys and read an unknown verb (exit 2) as
  unsupported; INTEGRATING.md has a section on negotiating with a host.

## 1.4.1 (2026-12-14)

- `repo-scan repos` no longer reports leftovers as failures. Broken work tree
  stubs (an empty or malformed `.git` file, a linked work tree whose git
  directory is gone), unreadable directories, and failures inside cache or
  agent-tool directories go to a new `skipped` list (`path`, `reason`,
  `error`) and are left out of `repos` and `errors`. `errors` keeps real
  failures: a timeout, a git error in a repository someone keeps. Additive:
  readers that ignore `skipped` still work.
- git now runs with `GIT_NO_LAZY_FETCH=1`: reading a partial clone never
  fetches missing blobs (the scanner makes no network calls), so read-only
  partial clones scan normally instead of failing `git status`.

## 1.4.0 (2026-12-14)

- `repo-scan`, a read-only inventory as JSON, one Python 3.8+ file with no
  dependencies: `version`, `repos` (every git repository under the scan
  roots: head, last commit, root commits, status counts and dirty mtimes,
  upstream, branches, remotes with credentials stripped and ssh aliases
  resolved, fetch age, stashes, worktrees, AGENTS.md counts), `sizes`
  (`du` with per-path and total budgets), `docker` (containers with
  allow-listed labels and mounts, repo digests, volume sizes; never env or
  command lines), `sessions` (Claude Code and Codex session metadata, paged)
  and `sessions-index`. Every path must resolve under the home directory,
  `/srv` or `/opt` (never `/`, system directories or `~/.ssh`); git runs
  with `GIT_OPTIONAL_LOCKS=0` so reading never rewrites an index. It can be
  a server's forced command on its own (`install.sh --repo-scan-only`).
- claude-mgr passes `version`, `repos`, `sizes`, `docker`, `sessions` and
  `sessions-index` through to `repo-scan`, and adds `git` (`fetch`;
  `pull` as `merge --ff-only` on a clean tree; `push` of the checked-out
  branch only when the remote branch exists and is an ancestor of `HEAD`,
  never to GitHub, never forced, no tags) and `codex-start`.
- `codex-start` decision (checked on Codex CLI 0.177.4 against the managed
  app-server daemon): a thread started through the daemon is recorded with
  source `vscode`, so the Codex clients' default list shows it, and its turn
  finishes after the caller disconnects. `codex exec --remote unix://` also
  records `vscode`, but refuses `--cd` and runs in the daemon's own folder,
  so `codex-start` uses **proxy mode**: the app-server protocol
  (`thread/start` with `cwd`, then `turn/start`) over the daemon's control
  socket, which speaks WebSocket. Plain `codex exec --cd` (source `exec`,
  hidden from the clients' default list) is only the fallback when the
  daemon cannot be reached.
- claude-mgr `status` has a `codex` block: Codex threads with a turn in
  progress, from a read-only query of Codex's state database.
- `install.sh` installs `repo-scan`; `--repo-scan-only` installs only it.
  `claude-keeper uninstall` removes it.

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
