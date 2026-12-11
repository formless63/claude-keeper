# How it works

## Saving

- **tmux layout**: tmux-resurrect's `save.sh`, run by `tmux-keeper tick` every
  2 minutes (`tmux-keeper-save.timer`) and by continuum every 5 minutes while
  a client is attached. Files: `~/.local/share/tmux/resurrect/`.
- **Claude panes**: resurrect's post-save hook runs `tmux-keeper save`. It
  matches each live Claude process's `~/.claude/sessions/<pid>.json` (session
  id, cwd, tmux pane) to the pane list and writes
  `~/.local/state/tmux-keeper/claude.json` (previous one kept as
  `claude.prev.json`). Each entry also keeps the process's Claude flags:
  positional prompts and one-shot flags (`-c`, `-r`, `--session-id`, `-p`,
  `--fork-session`, `--bg`) are dropped, everything else is replayed, and a
  name you set comes back with `--name`.
- **Background sessions**: `tick` also runs `tmux-keeper save-bg`, which writes
  the running ones from `claude agents --json` to `bg.json`, and pins new ones
  (auto-pin, below).

## Restoring at boot

1. Linger starts your user manager at boot, which starts `tmux-server.service`
   (`tmux new-session -d`).
2. The server loads `~/.tmux.conf`, TPM loads continuum, and continuum
   restores the last save. Resurrect then kills the unnamed boot session `0`.
3. Resurrect's post-restore hook runs `tmux-keeper resume`. It waits up to
   20 s for panes to settle, then types `claude --resume <id> <flags>` into
   each saved pane that is a plain shell in the saved cwd and not already
   running Claude. For 3 minutes afterwards `save` does nothing, so the
   resumed sessions can register before the map is overwritten.
4. `tmux-keeper-bg.service` runs `claude respawn <id>` for each background
   session in `bg.json`. `claude respawn --all` only covers sessions that are
   running, so after a reboot it finds nothing; per-id respawn works. The
   Claude supervisor it starts lives in that unit's cgroup, which is why the
   unit stays "active (exited)" and must not be restarted.

## Shutdown

`tmux-server.service` runs `tmux-keeper tick` in `ExecStop`, before
`tmux kill-server`, so the final save sees every pane and Claude process.
Since tmux 3.4, every pane runs in its own transient
`tmux-spawn-<uuid>.scope`. Without ordering, systemd stops those scopes at the
same time as the server unit: the panes die first, the server exits with its
last pane, and `ExecStop` finds no server, so the last save is up to 2 minutes
old. The prefix drop-in `tmux-spawn-.scope.d/50-tmux-keeper.conf` sets
`Before=tmux-server.service` on every such scope, so systemd stops the server
unit (and runs its save) first.

`save` never replaces the map with a smaller one while the system is stopping,
and `save-bg` changes nothing in the first 5 minutes after boot or while
stopping, because sessions are still coming up or already going down.

## Auto-pin

Claude stops unpinned background sessions after they have been idle for a
while (8 h observed with 2.1.32x), and a stopped session isn't respawned after a
reboot. `save-bg` pins each background session once, the first time it sees it
running, by adding its short id to `~/.claude/jobs/pins.json`, the same list
agent view's Ctrl+T edits. The ids it has seen go in `autopin-seen.json`, so
a session you unpin stays unpinned. To turn it off on a machine:
`touch ~/.config/tmux-keeper/no-autopin`.

## Auto-update (keeper-update)

Both tools update their binaries but never their running processes: a Claude
session keeps the version it started with (one host ran four at once), and
Codex Desktop's `codex app-server` (started over SSH by the desktop client,
parent pid 1) runs until someone kills it. `keeper-update.timer` fixes both
about once an hour (`OnUnitActiveSec=1h`, `RandomizedDelaySec=15min`).

**Updating.** `claude update` when `~/.local/bin/claude` is the native
installer's symlink into `~/.local/share/claude/versions/`. For Codex it
compares the installed release (`~/.local/bin/codex` ->
`~/.codex/packages/standalone/releases/<v>-<target>/`) with the `tag_name` at
`https://releases.openai.com/codex/channels/latest` and runs `codex update`
only when that is newer (`codex update` runs the official installer with
`CODEX_NON_INTERACTIVE=1`). The unit puts `~/.local/bin` first on `PATH`,
because the Codex installer edits a shell profile when it isn't there.

**Who is outdated.** `/proc/<pid>/exe` of each session process, resolved to a
version directory, against the launcher's target.

**Who is idle.** `decide()` in `bin/keeper-update` is the single place that
says restart; every fact it needs must be present and pass, otherwise the
answer is skip with a reason (`tests/test_update.py` pins this down):

| Check | Claude | Codex |
|---|---|---|
| Own status | `status` idle (session file or `claude agents --json`), turn state idle/blocked/done | - |
| Turn finished | transcript's last turn ends in `turn_duration` / `stop_hook_summary` / `away_summary`, an interrupt or an API error | last `task_started` has a `task_complete` / `turn_aborted` |
| Quiet 20 min | newest timestamp in the transcript and newest subagent transcript mtime | newest rollout timestamp (TUI: its thread; server: every rollout it holds open and every rollout written in the last two days) |
| No work | no child that is a shell, a sandbox (`bwrap`, `codex-linux-sandbox`) or younger than 20 min; long-lived MCP servers and Codex's code-mode host don't count | same |
| tmux pane | started from the pane's shell, in that shell's folder; not in copy mode; no client key press in that tmux session for 20 min; no "esc to interrupt", no dialog; the prompt line holds nothing but dim placeholder text | same, prompt glyph `›` |

Transcript metadata lines (artifact ledgers, bridge records) rewrite the file
without a timestamp, so file mtime is not used for Claude transcripts.

**Restarting.** Each candidate is gathered and decided again right before
acting.

- Background: `claude respawn <id>` (documented as the way to pick up a new
  binary), only while the daemon is running, then wait for the id to come back
  with a new pid.
- tmux Claude: touch tmux-keeper's `resumed` mark (so a save in the gap
  doesn't drop the pane), SIGTERM, wait for the pane's shell, type
  tmux-keeper's resume line, wait for the session file to reappear.
- tmux Codex: the thread id comes from `codex resume <id>` on the command
  line, an open rollout (`--no-daemon`), or the single thread in that folder
  updated since the process started (`state_*.sqlite`, read-only). Ctrl-C
  twice (SIGTERM if it hasn't quit in 15 s), then `codex resume <id> <flags>`.
- Codex app-server: SIGTERM, then SIGTERM to the `codex app-server proxy`
  processes that were connected to it. The client reconnects within seconds
  and starts both on the new release. A daemon run by `codex app-server daemon`
  (`~/.codex/packages/app-server-daemon/`) has its own updater and is skipped.
- Claude daemon: not restarted. It restarts itself when
  `~/.local/bin/claude` changes ("binary ... changed — self-restart" in
  `~/.claude/daemon.log`) and keeps the workers, which is exactly why
  background sessions need `respawn`.

Commands that can start a daemon run under `systemd-run --user --scope`, and
the unit has `KillMode=process`, so the end of a run never kills a session it
started. A failed restart is logged and sent to `~/.claude/bin/notify` when
that exists.

**Pruning.** Claude: keep the launcher's target, the two newest and anything a
process runs; Codex: keep current, previous (`selection-history`) and anything
a process runs or sits in; a release is renamed aside and checked again
before it is deleted. Nothing is deleted when a possible Claude or Codex
process can't be inspected.

**State.** `~/.local/state/claude-keeper/update.json`: last run, versions,
each outdated session with its action and reason. `claude-mgr status` reads it.

## Signing the daemon in again (claude-mgr auth)

The Claude daemon refreshes its OAuth token by itself. When that fails it
writes `~/.claude/daemon-auth-status.json` (`auth_required`), logs "headless
daemon cannot complete OAuth" and re-reads the stored credentials every 30 s;
the background sessions stop working until someone signs in.

`claude-mgr auth start` forks a helper (new session, stdio on /dev/null, so
it survives the SSH call) that runs `claude auth login` in a pty with
`BROWSER=/bin/false`, reads the sign-in URL from its output (escape codes
stripped) and listens on a unix socket. State is
`~/.local/state/claude-keeper/auth/<handle>.json` and `<handle>.sock` (dir 700,
files 600). `auth finish` sends the code over the socket; the helper types it
into the pty, waits for "Login successful." and exit status 0, and replies.
The pty echoes the code, so the helper drops every line containing it. The
helper exits after one code, on cancel, or after 10 minutes, and removes its
files. A flock on `auth/lock` keeps it to one sign-in at a time. The daemon
then finds the new credentials at its next 30 s re-check.

The daemon does not delete the status file when it recovers, so claude-mgr
takes the newest of that file and the daemon log's auth lines.

A `claude setup-token` token is no substitute: it is inference-only, and
Remote Control needs a full sign-in.

On a host whose logind sets `KillUserProcesses=yes`, processes left behind by
an SSH session are killed when it closes, which would end the helper; that is
not the default.

## Odd-looking choices

- **The unit is `tmux-server.service`, not `tmux.service`.** With
  `@continuum-boot` off, continuum runs `systemctl --user disable tmux.service`
  every time the config loads.
- **The boot session is unnamed.** Resurrect kills session `0` after a restore
  from scratch; a named boot session would be left behind empty.
- **tmux before 3.5 escapes control characters in `-F` output.** The field
  separator `\x1f` comes out as the text `\037`; `tmux-keeper` maps it back.
- **The installer reloads a running server instead of restarting it.** A
  restart ends every session. A server started before the install is saved
  by the timer, and moves under the unit at the next boot.
