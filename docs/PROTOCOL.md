# claude-mgr protocol

`claude-mgr` is one command with a fixed set of verbs. Each call prints exactly
one JSON object on stdout and exits.

- Exit 0: `"ok": true`.
- Exit 1: the request was understood but failed: `{"ok": false, "error": "<message>", ...}`.
  Extra keys (`id`, `path`, `detail`, `stderr`) give context. `detail` and `stderr`
  are at most the last 300 characters of Claude's own output.
- Exit 2: bad usage (unknown verb, wrong number of arguments), with the same
  error shape.

Treat a non-JSON stdout or any other exit code as a transport failure.

## Calling it

Locally: `claude-mgr <verb> [arg]`.

Over SSH with a forced-command key (see [INTEGRATING.md](INTEGRATING.md)): the
command you send arrives as `SSH_ORIGINAL_COMMAND` and is parsed with Python's
`shlex`, never run by a shell. Send `status`, `stop 1a2b3c4d`, and so on; a
leading `claude-mgr` is accepted and ignored. Anything else, including shell
syntax like `stop x; id`, is rejected.

## Ids

`<id>` is either a background session's short id (8 lowercase hex, `1a2b3c4d`)
or any session's full session id (a UUID). Anything else gets
`"bad session id"`; a valid id that matches nothing gets `"no such session"`.

## status

```
claude-mgr status
```

```json
{
 "ok": true,
 "host": "devbox",
 "user": "alice",
 "time": 1794700000000,
 "claudeVersion": "2.1.325 (Claude Code)",
 "keeperVersion": "1.1.0",
 "projectsDir": "/home/alice/projects",
 "auth": {
  "account": {"loggedIn": true, "authMethod": "claude.ai", "apiProvider": "firstParty",
              "email": "alice@example.com", "orgName": "...", "subscriptionType": "max",
              "loginExpiresAt": "2027-01-03T17:36:15.079Z", "checkedAt": 1794699900000},
  "daemon": {"state": "ok", "since": 1794600000000,
             "lastEvent": {"time": 1794600000000, "message": "proactive refresh succeeded"},
             "nextRefreshAt": 1794628560000},
  "credentialsUpdatedAt": 1794600000000,
  "signIn": null
 },
 "updates": {
  "enabled": true, "dryRun": false, "lastRun": 1794699000000,
  "claude": {"installed": "2.1.346", "daemon": "2.1.346"},
  "codex": {"installed": "0.177.1", "latest": "0.177.1"},
  "pending": [
   {"kind": "claude-tmux", "id": "1a2b3c4d-....", "name": "refactor-auth", "running": "2.1.332",
    "installed": "2.1.346", "action": "skip", "reason": "unsent text in the prompt"}
  ]
 },
 "sessions": [
  {
   "id": "1a2b3c4d",
   "shortId": "1a2b3c4d",
   "sessionId": "1a2b3c4d-....-....-....-............",
   "kind": "background",
   "name": "refactor-auth",
   "cwd": "/home/alice/code/app",
   "status": "idle",
   "turnState": "blocked",
   "running": true,
   "pid": 12345,
   "pinned": true,
   "startedAt": 1794690000000,
   "tmux": null,
   "remoteControlUrl": "https://claude.ai/code/session_...",
   "claudeVersion": "2.1.325",
   "runningVersion": "2.1.325",
   "updatePending": false
  }
 ]
}
```

| Field | Meaning |
|---|---|
| `time`, `startedAt` | Milliseconds since the epoch. |
| `keeperVersion` | The installed claude-keeper version, or `null` when claude-mgr was installed by hand. |
| `projectsDir` | Where `create` makes folders (`$CLAUDE_MGR_PROJECTS`, default `~/projects`). |
| `auth` | The host's sign-in, as in [`auth status`](#auth). Everything but `account` is read from files; `account` is the last `claude auth status`, reused for up to 10 minutes unless the stored login changed since (`account.checkedAt` says when it was read). Cheap to poll. |
| `updates` | Auto-update ([README](../README.md#auto-update)). `enabled` is false when keeper-update isn't installed or is switched off. `claude.installed` / `codex.installed` are read now; `claude.daemon`, `codex.latest` and `pending` come from keeper-update's last run (`lastRun`, ms). `pending` lists sessions still on an older version: `action` `"restart"` (due at the next run) or `"skip"` with the `reason`. `kind`: `claude-bg`, `claude-tmux`, `codex-tmux`, `codex-app-server`. |
| `id` | Short id when there is one, else the session id. Use it for the other verbs. |
| `shortId` | Background sessions only; `null` for interactive ones. |
| `kind` | As reported by `claude agents --json`: `"background"` or an interactive kind. |
| `status` | Claude's own status for a running session (for example `"working"`, `"idle"`); `"stopped"` when not running. |
| `turnState` | Claude's turn state when it reports one, for example `"blocked"` when it waits for input. |
| `running`, `pid` | Whether a process is alive, and its pid. |
| `pinned` | In `~/.claude/jobs/pins.json`. Only background sessions can be pinned. |
| `tmux` | `"session:@window.%pane"`-style location for sessions running in tmux, else `null`. |
| `remoteControlUrl` | Opens the session in Claude's web/mobile Remote Control, when it is connected. |
| `runningVersion` | The Claude version the session's process runs (native installs), else `null`. |
| `updatePending` | `runningVersion` is older than the installed version: keeper-update restarts it once it is idle. |

Sorted: running first, background before interactive, newest first. `status`,
`turnState` and `kind` values come straight from Claude Code; show them, don't
switch on an exhaustive list. Fields may be added; ignore ones you don't know.

## stop

```
claude-mgr stop <id>
```

Background: `claude stop <short id>`. Interactive: SIGTERM to the session's
process after checking it is a `claude` executable (the tmux pane stays open,
back at a shell). Already stopped: ok with `"result": "already stopped"`.

`{"ok": true, "id": "1a2b3c4d", "result": "..."}`

A stopped background session is left out of the next reboot's respawn.

## pin / unpin

```
claude-mgr pin <id>
claude-mgr unpin <id>
```

Background sessions only. Pinned sessions are not stopped when idle and so
come back after a reboot. `{"ok": true, "id": "1a2b3c4d", "pinned": true}`

## respawn

```
claude-mgr respawn <id>
```

Restarts a stopped background session with the same id and conversation:
`claude respawn <short id>`. `{"ok": true, "id": "1a2b3c4d", "result": "..."}`

## remove

```
claude-mgr remove <id>
```

Takes a stopped background session off the list with Claude Code's own
`claude rm <short id>`, which deletes `~/.claude/jobs/<id>` (and, if it is
safe, a worktree the session made). The conversation transcript is kept, so
`claude --resume` still lists it. Before that, claude-mgr copies the job dir
to `~/.claude/jobs-archive/<id>-<UTC timestamp>` (modes kept, folder mode
700); afterwards it drops the id from `~/.claude/jobs/pins.json` and from
tmux-keeper's respawn list (`bg.json`).

`{"ok": true, "id": "1a2b3c4d", "result": "removed 1a2b3c4d", "archive": "/home/alice/.claude/jobs-archive/1a2b3c4d-20261207T154929Z"}`

Refused (exit 1, nothing changed) when the session is running (`stop` it
first), when it is interactive (an interactive session leaves the list by
itself when it exits), when the daemon roster still has a live worker for it,
or when `claude rm` refuses; then `detail` is Claude's reason (for example a
worktree with unpushed commits, or "the background service may be
restarting": try again). claude-mgr never passes `claude rm`'s discard or
force options. `archive` is `null` when there was no job dir to copy.

## create

```
claude-mgr create   < request.json
```

stdin is one JSON object:

| Key | Required | Rule |
|---|---|---|
| `folder` | yes | `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`: one path segment, created under `projectsDir`; must not exist yet. |
| `name` | no (default: `folder`) | `^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$`, the session name. |
| `notes` | no | Up to 20,000 characters, written into `AGENTS.md`. |
| `prompt` | no | Up to 8,000 characters, the first message. Default: read AGENTS.md and ask before building. |
| `pin` | no (default `true`) | Pin the new session. |

It creates the folder, writes `AGENTS.md` (from
`~/.config/claude-mgr/new-project.md` if present; placeholders `{name}`,
`{date}`, `{host}`, `{path}`, `{notes}`) and `CLAUDE.md` (`@AGENTS.md`), runs
`git init`, marks that one folder as trusted in `~/.claude.json` (otherwise
`claude --bg` refuses with "Workspace not trusted"), and starts
`claude --bg --name <name> <prompt>` in it.

`{"ok": true, "path": "/home/alice/projects/idea", "id": "1a2b3c4d", "name": "idea", "pinned": true}`

`id` can be `null` if the new session couldn't be identified; it will still
show in the next `status`. Not idempotent: retrying after a timeout fails with
`"folder already exists"`. Allow about 2 minutes for it.

## projects

```
claude-mgr projects
```

Existing folders a session can be started in (for [`start`](#start)): the
folders sessions ran in (from `claude agents --json --all`), plus git
repositories one level under `projectsDir` and `~/code`. Only existing folders
strictly under `$HOME` (symlinks resolved, `~/.claude` left out). Newest use
first, then by name; at most 500. Runs `claude agents` once, so don't poll it
with `status`; fetch it when a picker opens.

```json
{"ok": true, "projectsDir": "/home/alice/projects", "projects": [
 {"path": "/home/alice/code/app", "name": "app", "lastUsed": 1794690000000, "sessionCount": 3, "git": true}
]}
```

`lastUsed` is the newest session's `startedAt` (ms), `null` for a repository
no session has used.

## start

```
claude-mgr start   < request.json
```

A new background session in a folder that already exists. stdin is one JSON
object:

| Key | Required | Rule |
|---|---|---|
| `path` | yes | Absolute, at most 1024 characters. Symlinks are resolved; the result must be an existing directory strictly under `$HOME`, not `$HOME` itself and not inside `~/.claude`. |
| `name` | no (default: the folder's name) | Same rule as `create`'s `name`. |
| `prompt` | no | Up to 8,000 characters, the first message. Empty: the session starts waiting for its first message (Claude shows "send a prompt to start"). |
| `pin` | no (default `true`) | Pin the new session. |

Nothing is written into the folder (no `AGENTS.md`, no `git init`). If that
exact folder is not trusted in `~/.claude.json`, it is trusted the way
`create` does it (otherwise `claude --bg` refuses). Then
`claude --bg --name <name> [prompt]`. The reply is `create`'s, with `path` the
resolved folder:

`{"ok": true, "path": "/home/alice/code/app", "id": "1a2b3c4d", "name": "app", "pinned": true}`

## auth

The Claude daemon runs the background sessions. When its OAuth refresh fails
it cannot sign in by itself: it writes `~/.claude/daemon-auth-status.json`
(`{"status": "auth_required"}`), logs "headless daemon cannot complete OAuth"
and re-reads the stored credentials every 30 s. These verbs let a dashboard
sign the host in again: the dashboard shows the URL, the user signs in in
their browser and pastes the code back. Tokens never leave the host.

```
claude-mgr auth status
claude-mgr auth start
claude-mgr auth finish <handle>   < {"code": "..."}
claude-mgr auth cancel <handle>
```

### auth status

```json
{
 "ok": true,
 "host": "devbox",
 "time": 1794700000000,
 "account": {"loggedIn": true, "authMethod": "claude.ai", "apiProvider": "firstParty",
             "email": "alice@example.com", "orgName": "...", "subscriptionType": "max",
             "loginExpiresAt": null, "checkedAt": 1794700000000},
 "daemon": {"state": "auth_required", "since": 1794690000000,
            "lastEvent": {"time": 1794690000000, "message": "headless daemon cannot complete OAuth ..."},
            "nextRefreshAt": null},
 "credentialsUpdatedAt": 1794600000000,
 "signIn": {"handle": "0123456789abcdef", "expiresAt": 1794700600000}
}
```

| Field | Meaning |
|---|---|
| `account` | From `claude auth status`, only these keys, plus `checkedAt` (ms). `loggedIn` is `null` (with `error`) when it gave no JSON. It shows the stored login, not whether the daemon has picked it up. |
| `account.loginExpiresAt` | ISO time when the sign-in (the refresh login) runs out, or `null` when Claude doesn't know. It is not the access token, which renews by itself every few hours. Claude Code's own wording: the sign-in ends between 3 days before this date and this date, renewing does not move it, and it starts warning 10 days ahead. After that, sign in again. |
| `daemon.state` | `"ok"`, `"auth_required"` (show a "signed out" badge) or `"unknown"` (no status file and no auth lines in `~/.claude/daemon.log`, for example the daemon never ran). |
| `daemon.since` | When the current state began (ms). |
| `daemon.lastEvent` | The newest auth event: its time and the daemon's own message. |
| `daemon.nextRefreshAt` | When the daemon plans its next access-token renewal (its last "scheduling proactive refresh in Ns" log line), or `null`. |
| `credentialsUpdatedAt` | When the stored login was last written (a sign-in, or a token renewal by any Claude process): the mtime of `~/.claude/.credentials.json`, whose contents are never read. `null` when there is no such file. |
| `signIn` | The sign-in in progress, or `null`. |

The daemon does not clear the status file when it recovers, so the state is
whichever is newest: the file, or the daemon log's last auth line ("token
found via keychain re-check", "proactive refresh succeeded", ... = ok).

### auth start

Starts `claude auth login` in a pty under a detached helper process that
outlives the call (the login's PKCE state lives in that process). Returns the
URL to open:

`{"ok": true, "handle": "0123456789abcdef", "url": "https://claude.ai/oauth/authorize?z-...", "expiresAt": 1794700600000, "reused": false}`

One sign-in per host: while one is in progress, `start` returns it again with
`"reused": true`. It ends after 10 minutes (`expiresAt`), after one `finish`,
or on `cancel`. Takes a few seconds.

### auth finish

```
claude-mgr auth finish <handle>   < {"code": "..."}
```

stdin is `{"code": "..."}`: the code claude.ai shows after signing in, 8 to
1024 printable characters without spaces. It is on stdin so it never appears
in a command line, and it is never written to disk or echoed. `finish` types
it into the waiting login and waits for it to end (up to about 60 s), then
returns the `auth status` object plus:

| Field | Meaning |
|---|---|
| `handle` | As given. |
| `result` | `"success"`, `"rejected"` (the code wasn't accepted) or `"error"`. |
| `detail` | Claude's last lines, at most 300 characters. |

Success exits 0. Anything else exits 1 with `"ok": false` and `error`. Each
sign-in takes one code: after a failure, `start` again for a new URL. An
unknown, finished or expired handle: `"no such sign-in ..."`.

After success, `account.loggedIn` is true at once; the daemon picks the new
login up within about 30 s, so poll `auth status` until `daemon.state` is
`"ok"`. The handle is 16 lowercase hex characters; anything else gets
`"bad handle"`.

### auth cancel

`{"ok": true, "handle": "...", "result": "cancelled"}` (or `"not running"` when
there was nothing to cancel).

## Limits to set on the client

The reference client (the dashboard this was built for) uses an 8 s connect
deadline, 20 s per command (120 s for `create`, `start` and `remove`, 60 s for `auth start`, 120 s for
`auth finish`) and caps stdout at 2 MiB.
`status` on a busy host is a few kilobytes.
