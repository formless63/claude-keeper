# claude-mgr and repo-scan protocol

`claude-mgr` is one command with a fixed set of verbs. Each call prints exactly
one JSON object on stdout and exits.

- Exit 0: `"ok": true`.
- Exit 1: the request was understood but failed: `{"ok": false, "error": "<message>", ...}`.
  Extra keys (`id`, `path`, `detail`, `stderr`) give context. `detail` and `stderr`
  are at most the last 300 characters of Claude's own output.
- Exit 2: bad usage (unknown verb, wrong number of arguments), with the same
  error shape.

Treat a non-JSON stdout or any other exit code as a transport failure.

## Protocol versions and compatibility

The protocol is a small integer, reported by [`capabilities`](#capabilities).
Keeper 1.4.x and older have no such verb and are **protocol 1**; keeper 1.5.0
is **protocol 2**. Changes inside a protocol number only add things:

- **Clients must ignore unknown keys** in every reply (and in `status` session
  entries, `auth`, `repos`, and so on). New fields appear without a protocol
  bump.
- **An unknown verb exits 2** with `{"ok": false, "error": "usage: ..."}`. A
  client that sends `capabilities` to a host that predates it gets exactly
  that: treat it as "protocol 1, verb unsupported", never as a failure of the
  host. Do the same for any verb in a later protocol.
- Existing verbs, replies and exit codes of protocol 1 are unchanged in
  protocol 2. Everything below marked "protocol 2" is optional for callers: a
  request without the new keys behaves exactly as it did.

A client should call `capabilities` once per host (and again after it sees a
different `keeperVersion` or `bootId`), cache the answer, and use the `verbs`
list rather than probing by error.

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
 "bootId": "7f1e0c9a-5d3b-4c0e-9a6f-2b8d1e4c7a10",
 "bootTime": "2026-12-15T04:12:09Z",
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
 "codex": {"available": true, "active": [
  {"id": "01a2…", "cwd": "/home/alice/code/app", "title": "Review the importer",
   "updatedAt": 1794699990000, "kind": "desktop"}]},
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
   "updatePending": false,
   "stopIntent": false
  }
 ]
}
```

| Field | Meaning |
|---|---|
| `time`, `startedAt` | Milliseconds since the epoch. |
| `bootId` | Protocol 2. The kernel's boot id (`/proc/sys/kernel/random/boot_id`), unchanged until the host restarts. A different value than last time means the host rebooted (its sessions were killed and are restored by tmux-keeper); the same value means a network blip. `null` when the host has no such file; never an error. |
| `bootTime` | Protocol 2. When the host booted, ISO 8601 UTC (`2026-12-15T04:12:09Z`, from `/proc/stat`), whole seconds. `null` when unavailable. |
| `keeperVersion` | The installed claude-keeper version, or `null` when claude-mgr was installed by hand. |
| `projectsDir` | Where `create` makes folders (`$CLAUDE_MGR_PROJECTS`, default `~/projects`). |
| `auth` | The host's sign-in, as in [`auth status`](#auth). Everything but `account` is read from files; `account` is the last `claude auth status`, reused for up to 10 minutes unless the stored login changed since (`account.checkedAt` says when it was read). Cheap to poll. |
| `updates` | Auto-update ([README](../README.md#auto-update)). `enabled` is false when keeper-update isn't installed or is switched off. `claude.installed` / `codex.installed` are read now; `claude.daemon`, `codex.latest` and `pending` come from keeper-update's last run (`lastRun`, ms). `pending` lists sessions still on an older version: `action` `"restart"` (due at the next run) or `"skip"` with the `reason`. `kind`: `claude-bg`, `claude-tmux`, `codex-tmux`, `codex-app-server`. |
| `codex` | Codex threads with a turn in progress (the newest turn is `inProgress` and its rollout file changed in the last 30 minutes), at most 50, from a read-only query of Codex's state database. `kind`: `desktop` (source `vscode`), `cli`, `exec`, `appServer`, or `custom:<name>`. `{"available": false}` without Codex. Needs `repo-scan` beside `claude-mgr`. |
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
| `stopIntent` | Protocol 2. `true`: someone ended this session with `claude-mgr stop` and it has not been started since, so it should stay down (a crash or reboot loss is not this). `false`: it is running. `null`: it is stopped and keeper does not know why (it died, was stopped some other way, or was stopped before 1.5.0). Keeper records stops in `~/.local/state/claude-keeper/stops.json` (mode 600, entries dropped after 30 days, cleared by `respawn` and `remove`); a record older than the session's current `startedAt` is ignored. It is information only: restore and respawn behavior is unchanged. |

Sorted: running first, background before interactive, newest first. `status`,
`turnState` and `kind` values come straight from Claude Code; show them, don't
switch on an exhaustive list. Fields may be added; ignore ones you don't know.

## capabilities

Protocol 2.

```
claude-mgr capabilities
```

```json
{
 "ok": true,
 "protocol": 2,
 "keeperVersion": "1.5.0",
 "verbs": ["status", "stop", "pin", "unpin", "respawn", "remove", "create", "projects", "start", "auth",
           "git", "codex-start", "capabilities", "version", "repos", "sizes", "docker", "sessions",
           "sessions-index"],
 "providers": {"claude": true, "codex": false},
 "features": ["boot-id", "request-id", "stop-intent"],
 "limits": {"maxPromptChars": 8000, "maxStdinBytes": 65536, "requestIdTtlSeconds": 86400}
}
```

| Field | Meaning |
|---|---|
| `protocol` | An integer. 2 for this keeper; 1 is how to treat a keeper without this verb. |
| `keeperVersion` | The installed version (the checkout's `VERSION` when claude-mgr was installed by hand). |
| `verbs` | Exactly the top-level verbs this claude-mgr accepts, including the `repo-scan` pass-through verbs (`version`, `repos`, `sizes`, `docker`, `sessions`, `sessions-index`). A verb that is not listed exits 2. `auth` is one verb with subcommands. The list says what the binary accepts, not whether a pass-through's `repo-scan` is installed (that failure is an ordinary `ok: false`). |
| `providers` | Whether the `claude` and `codex` programs are installed on this host. |
| `features` | Names of the protocol 2 additions this keeper has: `boot-id` (`status.bootId`, `bootTime`), `request-id` (`requestId` on `start` and `codex-start`), `stop-intent` (`stopIntent` on sessions). |
| `limits` | `maxPromptChars` (the `prompt` of `start`, `create` and `codex-start`), `maxStdinBytes` (stdin of any verb), `requestIdTtlSeconds` (see [request ids](#request-ids-on-start-and-codex-start)). |

It takes no arguments and is cheap. Over SSH it passes through the same
forced-command parsing as every verb (`shlex`, no shell). It is claude-mgr
only: a standalone `repo-scan` key does not answer it (unknown verb, exit 2).

## stop

```
claude-mgr stop <id>
```

Background: `claude stop <short id>`. Interactive: SIGTERM to the session's
process after checking it is a `claude` executable (the tmux pane stays open,
back at a shell). Already stopped: ok with `"result": "already stopped"`.

`{"ok": true, "id": "1a2b3c4d", "result": "..."}`

A stopped background session is left out of the next reboot's respawn. A
successful `stop` (also the `"already stopped"` reply) is remembered, and
`status` then shows that session with `"stopIntent": true`.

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

`start` also accepts `requestId` (below). `create` does not, and is still not
idempotent.

### Request ids on start and codex-start

Protocol 2. `start` and `codex-start` take an optional `"requestId"` in their
stdin JSON, so a client can retry after a lost connection without starting a
second session.

| Key | Rule |
|---|---|
| `requestId` | A string of 8 to 128 characters: letters, digits, `.`, `_`, `:`, `-` (a UUID works). Anything else is exit 2 (`requestId: ...`) and nothing is started. Generate a new one per intended launch and reuse it only to retry that launch. |

- First call with an id: runs as always. The reply gains `"requestId"` (echoed)
  and `"replayed": false`, and the successful result is stored.
- Any later call with the same id **for the same verb** within 24 hours: the
  stored first result is returned with `"replayed": true`, exit 0, and nothing
  is started. The stored result wins even if the new request's other keys
  differ. The same id on `start` and on `codex-start` are two different
  requests.
- Only successes are stored. A call that fails (exit 1 or 2) leaves nothing
  behind, so retrying the same id runs it again.
- A call with the same id while the first is still running exits 1 with
  `"inProgress": true` and starts nothing; wait and ask again. An unfinished
  claim older than 5 minutes (the first call died) is discarded.
- No `requestId`: nothing changes. No stored state, no new reply keys.
- Storage: `~/.local/state/claude-keeper/requests/`, one file per request,
  directory mode 700, files mode 600, keyed by a hash of verb and id. Files
  older than 24 hours are deleted on the next call that carries an id, and at
  most 1000 are kept. The files hold the reply (ids and paths, never the
  prompt).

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

## Repository inventory: repo-scan and the claude-mgr pass-through

claude-keeper 1.4.0 adds `repo-scan`, a read-only inventory of a host's git
repositories, Docker containers and Claude Code / Codex sessions. It is one
Python 3.8+ file with no dependencies, so it also runs on servers that have no
Claude Code: copy it to `~/.local/bin/repo-scan` (or run
`install.sh --repo-scan-only` from a checkout) and give the dashboard a key
forced to it:

```
command="~/.local/bin/repo-scan",restrict ssh-ed25519 AAAA… myapp-repo-scan@host
```

It has the same calling rules as `claude-mgr` (one JSON object out; exit 0, 1
or 2; the verb from `SSH_ORIGINAL_COMMAND` parsed with `shlex`, a leading
`repo-scan` accepted). Its verbs take no arguments; `repos`, `sizes` and
`sessions` read one JSON object on stdin (at most 64 KiB; empty means the
defaults). It has no verb that writes.

On a host with claude-keeper, `claude-mgr version | repos | sizes | docker |
sessions | sessions-index` run the `repo-scan` installed beside it with the
same stdin and return its reply and exit code unchanged, so the existing
claude-mgr key reaches them. `claude-mgr git` and `claude-mgr codex-start`
(below) are the only verbs that change anything.

### Rules every repo-scan verb follows

- **Paths.** `~` and `~/…` expand to the login user's home. Every path is
  resolved (symlinks followed) and must equal or sit under an allowed prefix:
  the home directory, `/srv` or `/opt`. `/`, `/proc`, `/sys`, `/dev`, `/etc`,
  `/boot`, `/root` (unless it is the home), anything inside `~/.ssh`, relative
  paths and paths with a `..` component are refused as `"not allowed"`.
- **Git.** Every call is `git -c safe.directory=* -c core.fsmonitor=false -c
  core.untrackedCache=false …` with `GIT_OPTIONAL_LOCKS=0` (so `status` never
  rewrites the index), `GIT_TERMINAL_PROMPT=0`, `GIT_ASKPASS=/bin/false`,
  `LC_ALL=C`, `GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=10"`,
  and a 10 s timeout. Read verbs make no network calls.
- **Never read:** `.env*`, compose files, working-tree contents (except
  `AGENTS.md` at a repository's top level, counted, never returned, and only
  when it resolves inside the repository), container environments or command
  lines (`docker inspect` runs with a template that selects only the fields
  below).
- **Remote URLs.** Userinfo is removed before output: all of it for `https`,
  `http`, `git` and other schemes (`https://user:token@host/…` and
  `https://token@host/…` become `https://host/…`); the password only for
  `ssh://` (`ssh://git@host/…` keeps `git@`). scp-style (`git@host:o/r.git`)
  and alias remotes are resolved with `ssh -G <alias>` (reads the ssh config,
  connects to nothing) for `resolvedHost` and `port`.
- **Caps.** Commit subjects 200 characters, prompts 1,000, summaries 300,
  titles 300, errors 300.

### version

```json
{"ok": true, "scanner": "repo-scan", "version": "1.4.1", "host": "devbox", "user": "alice",
 "home": "/home/alice", "time": 1797000000000, "python": "3.12", "git": "2.43.0",
 "docker": true, "claude": true, "codex": true}
```

`docker`, `claude`, `codex`: the program is on the path (or in `~/.local/bin`).

### repos

stdin (all optional; these are the defaults):

```json
{"roots": ["~/code", "~/projects", "~/work", "~/stacks"],
 "excludes": ["**/node_modules/**", "**/.next/**", "**/vendor/**", "**/.venv/**", "**/target/**",
              "**/dist/**", "**/build/**"],
 "maxDepth": 5, "budgetSec": 240, "maxRepos": 2000}
```

At most 20 roots and 100 excludes. Discovery walks each root up to `maxDepth`
(1–8) levels, never follows symlinks, skips `.git` directories and the
`excludes` (globs on the path relative to the root: `**` spans directories,
`*` does not), and treats a directory with a `.git` directory or file as a
repository. It keeps walking inside one, so nested repositories and
`.claude/worktrees/*` are found. A repository reached from two roots is
listed once. `budgetSec` is capped at 280; past it, or past `maxRepos`, the
reply has `"truncated": true`, the affected roots have `"complete": false`
and are listed in `unscanned`.

```json
{"ok": true, "host": "devbox", "user": "alice", "home": "/home/alice", "time": 1797000000000,
 "elapsedMs": 3000, "truncated": false, "unscanned": [],
 "roots": [{"root": "~/code", "path": "/home/alice/code", "exists": true, "complete": true, "error": null}],
 "repos": [{
   "path": "/home/alice/code/app", "root": "/home/alice/code", "kind": "main",
   "commonDir": "/home/alice/code/app/.git",
   "head": {"branch": "main", "sha": "<40 hex>", "detached": false},
   "defaultBranch": "main",
   "lastCommit": {"sha": "<40 hex>", "at": 1796900000000, "subject": "feat: add export"},
   "roots": ["<40 hex>"],
   "status": {"staged": 0, "modified": 2, "untracked": 1, "conflicted": 0,
              "oldestDirtyMtime": 1796000000000, "newestDirtyMtime": 1796800000000, "operation": null},
   "upstream": {"ref": "origin/main", "ahead": 0, "behind": 3},
   "unpushedCommits": 4,
   "branches": [{"name": "main", "sha": "<40 hex>", "upstream": "origin/main", "ahead": 0, "behind": 3,
                 "gone": false, "lastCommitAt": 1796900000000}],
   "branchesTruncated": false,
   "remotes": [{"name": "origin", "url": "git@github.com:owner/app.git", "pushUrl": null,
                "resolvedHost": "github.com", "port": null, "path": "owner/app",
                "head": {"tracked": true, "ahead": 0, "behind": 3}}],
   "fetchedAt": 1796950000000, "stashCount": 0,
   "worktrees": [{"path": "/home/alice/code/app/.claude/worktrees/x", "branch": "work/x", "sha": "<40 hex>",
                  "prunable": false, "locked": false, "mergedIntoDefault": true}],
   "agentsMd": {"bytes": 9100, "lines": 180, "datedLines": 2, "beadsCommands": false},
   "claudeMd": true, "beadsDir": false, "error": null}],
 "errors": [{"path": "/home/alice/code/big", "error": "git status timed out"}],
 "skipped": [{"path": "/home/alice/code/app/.claude/worktrees/old", "reason": "work tree whose git directory is gone",
              "error": "not a git repository"}]}
```

| Field | Meaning |
|---|---|
| `roots[].error` | `null`, `"not allowed"` (outside the allowed prefixes, see above) or `"missing"`. |
| `kind` | `main` (its own git directory) or `worktree` (a linked work tree; `commonDir` is the main copy's). |
| `head` | `branch` is `null` when detached; `sha` is `null` in a repository without commits. |
| `defaultBranch` | `origin/HEAD`'s branch when it exists locally, else `main` or `master`, else the checked-out branch. |
| `roots` | Root commits (`rev-list --max-parents=0 HEAD`), at most 5, sorted. |
| `status` | Counts from `status --porcelain=v2` (untracked directories count once; ignored files never). The mtimes are of at most 200 dirty paths. `operation`: `merge`, `rebase`, `cherry-pick`, `revert`, `bisect` or `null`. |
| `upstream` | The checked-out branch's upstream with ahead/behind as of the last fetch (`null` counts when it is gone), or `null`. |
| `unpushedCommits` | Commits on local branches that are on no remote-tracking branch. |
| `branches` | At most 200 local branches; `ahead`/`behind` are `null` without an upstream; `gone` when the upstream no longer exists. |
| `remotes[].head` | `HEAD` against `refs/remotes/<name>/<checked-out branch>`, when that ref exists. |
| `remotes[].path` | The URL's path without leading `/` and trailing `.git`. Local remotes: `resolvedHost` `null`, `path` the URL. |
| `fetchedAt` | `FETCH_HEAD`'s mtime: when this copy last fetched anything. |
| `worktrees` | Main copies only: their linked work trees; `mergedIntoDefault` is whether the work tree's commit is in the default branch. |
| `agentsMd` | `AGENTS.md` at the top level: size, lines, lines with a `20YY-MM-DD` date, and whether it mentions `bd ready|create|show|close|update|list`. `null` when absent or a symlink out of the repository. |
| `error` | Why this repository's entry is partial (a git timeout, not a work tree), else `null`. Also listed in the top-level `errors`. |

`errors` lists repositories the scan could not read for real (a git timeout
or failure in a repository someone keeps). `skipped` (added in 1.4.1, at
most 1000 entries, `[]` when none) lists leftovers that are not worth a
failure; each is dropped from `repos` and `errors`: `path`, `reason` and
`error` (what the entry would have said). Reasons: `invalid .git file` (empty
or malformed), `work tree whose git directory is gone`, `unreadable
directory`, `failed inside a cache or tooling directory` (a path below
`.cache`, `cache`, `.npm`, `.gradle`, `.tox`, `__pycache__`, or an agent
tool's `.claude/worktrees` or `.codex/worktrees`) and `partial clone: status
needs the network`. Git runs with `GIT_NO_LAZY_FETCH=1`, so a partial clone
(missing blobs) is read without fetching and usually scans normally. A
reader should treat `skipped` as informational: it is not a reason to mark a
scan partial.

Roughly 60 ms per repository; a few hundred kilobytes for 50 repositories.

### sizes

stdin `{"paths": ["/home/alice/code/app", "/srv/app/data"], "budgetSec": 180, "perPathSec": 30}`
(at most 500 paths; `budgetSec` capped at 280, `perPathSec` at 120). Runs
`du -s -B1 -x` per path; for a directory with a `.git` directory also on
that.

```json
{"ok": true, "elapsedMs": 41000, "truncated": false,
 "sizes": [{"path": "/home/alice/code/app", "bytes": 734003200, "gitBytes": 52428800, "error": null},
           {"path": "/srv/app/data", "bytes": 1048576, "gitBytes": null, "error": "permission"},
           {"path": "/etc", "bytes": null, "gitBytes": null, "error": "not allowed"}]}
```

`error`: `timeout` (also for paths skipped once the budget ran out, with
`"truncated": true`), `not allowed`, `missing`, `permission` (some files
could not be read: `bytes` is what could be counted).

### docker

No stdin. Needs the login user to reach the Docker daemon; otherwise
`{"ok": true, "available": false}`.

```json
{"ok": true, "available": true, "elapsedMs": 4000,
 "containers": [{"id": "<64 hex>", "name": "app-web-1", "image": "ghcr.io/owner/app:1.4.2",
   "imageId": "sha256:<64 hex>", "repoDigest": "ghcr.io/owner/app@sha256:<64 hex>", "state": "running",
   "health": "healthy", "createdAt": "2026-12-01T00:00:00.000000000Z",
   "labels": {"com.docker.compose.project": "app", "com.docker.compose.service": "web",
              "com.docker.compose.project.working_dir": "/home/alice/stacks/app",
              "com.docker.compose.project.config_files": "/home/alice/stacks/app/compose.yaml",
              "org.opencontainers.image.source": "https://github.com/owner/app"},
   "mounts": [{"type": "volume", "name": "app_pg", "source": "/var/lib/docker/volumes/app_pg/_data",
               "destination": "/var/lib/postgresql/data", "rw": true}]}],
 "volumes": [{"name": "app_pg", "bytes": 312500000, "links": 1}]}
```

Only these labels are returned: compose project, service, working_dir,
config_files; OCI source, revision, version, created, title. `health` is
`null` without a health check. `repoDigest` prefers the digest of the
image's own repository. Volume sizes come from `docker system df -v` (60 s;
on a timeout every volume is listed with `bytes: null`).

### sessions

stdin `{"since": 1796000000000, "cursor": null, "limit": 200, "tools": ["claude", "codex"]}`
(`limit` at most 300). Sessions whose last activity is after `since`, oldest
first; page until `nextCursor` is `null` (the cursor is opaque).

```json
{"ok": true, "nextCursor": null,
 "claude": {"available": true}, "codex": {"available": true, "stateDb": "state_5", "error": null},
 "sessions": [
  {"tool": "claude", "id": "<uuid>", "cwd": "/home/alice/code/app", "gitBranch": "main",
   "title": "Export button", "firstPrompt": "Add a CSV export to …", "lastSummary": "Done: export lands in …",
   "startedAt": 1796000000000, "lastActivityAt": 1796100000000, "model": "claude-…", "version": "2.1.346",
   "kind": null, "archived": false, "messageCount": 214, "bytes": 1830000, "active": true,
   "activeReason": "process running"},
  {"tool": "codex", "id": "<thread id>", "cwd": "/home/alice/code/app", "gitBranch": "main",
   "title": "Review the importer", "firstPrompt": "Review …", "lastSummary": "No blocking issues …",
   "startedAt": 1796200000000, "lastActivityAt": 1796210000000, "model": "<model>", "version": "0.177.4",
   "kind": "desktop", "archived": false, "messageCount": null, "bytes": 420000, "active": true,
   "activeReason": "turn in progress"}]}
```

- **Claude Code:** `~/.claude/projects/*/<uuid>.jsonl` (top level only;
  subagent folders are skipped), by file mtime. The first 256 KiB give the
  first user message that is plain text (not a tool result, not `isMeta`, not
  a `<command-…>`/`<local-command-…>` wrapper), `cwd`, `gitBranch`, `version`
  and the first timestamp; the last 256 KiB give the last timestamp, the
  newest title (`custom-title`, else `ai-title`, else `summary`), the model
  and the last assistant text, whose last non-empty line is `lastSummary`.
  `messageCount` counts `user` and `assistant` lines and is `null` for a file
  larger than the two windows. `active`: a live Claude process has this
  session (`~/.claude/sessions/*.json`).
- **Codex:** the newest `~/.codex/state_*.sqlite` (or `$CODEX_HOME`) with a
  usable `threads` table, opened read-only. Skipped: subagent and review
  threads (a JSON `source` naming a subagent, or an attached parent thread)
  and threads that never got a first message. `lastSummary` from
  `thread_history_*.sqlite` (the newest completed turn's final agent
  message), else the rollout file's last agent message. `active`: the
  newest turn is `inProgress` and the rollout file changed in the last 30
  minutes. `kind` maps `source`: `vscode` → `desktop`, `{"custom":"x"}` →
  `custom:x`, otherwise the source (`cli`, `exec`, `appServer`). Without a
  usable state database (`codex.error` says why) the rollout files under
  `~/.codex/sessions` are read instead (`session_meta` line, same skip rule).

Free text is capped but not redacted: redact on your side before storing.

### sessions-index

No stdin. Every top-level session id the host still has, at most 20,000
each (use it to notice transcripts the host has deleted):

`{"ok": true, "claude": ["<uuid>", …], "codex": ["<thread id>", …]}`

### git (claude-mgr only)

```
claude-mgr git   < {"action": "push", "path": "/home/alice/code/app", "roots": ["~/code"], "remote": "forge"}
```

| Key | Rule |
|---|---|
| `action` | `fetch`, `pull` or `push`. |
| `path` | Absolute. Resolved, it must be under an allowed prefix (as above), under one of `roots` (themselves resolved under the allowed prefixes; default the `repos` default roots), and be the top level of a git work tree. |
| `remote` | `^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$` and an existing remote. Required for `push`; for `fetch`, absent means `--all`; ignored by `pull` (it uses the branch's upstream remote). |

| Action | Precondition | Commands |
|---|---|---|
| `fetch` | — | `git fetch <remote>` (or `--all`). 60 s. |
| `pull` | no `index.lock`; a branch is checked out with an upstream; no staged, modified or conflicted files (untracked files are fine); no operation in progress | `git fetch <upstream remote>`, then, when the upstream is ahead and `HEAD` is its ancestor, `git merge --ff-only --no-edit @{upstream}` (never `git pull`, so `pull.rebase` cannot apply). 90 s in all. |
| `push` | `remote` given; none of its fetch or push URLs (after `insteadOf`) resolves to `github.com` or a subdomain, ssh aliases included; a branch is checked out; no operation in progress | `git fetch <remote>`; `refs/remotes/<remote>/<branch>` must exist and be an ancestor of `HEAD`; when `HEAD` is not ahead the result is `up to date`; else `git -c push.followTags=false -c remote.<remote>.mirror=false push --porcelain <remote> refs/heads/<branch>:refs/heads/<branch>`. Never `--force`, `--force-with-lease`, `--tags`, `--mirror` or `--delete`, never a `+` refspec. 90 s in all. |

Repository hooks run as they would for the owner.

```json
{"ok": true, "action": "push", "path": "/home/alice/code/app", "remote": "forge", "branch": "main",
 "result": "pushed 3 commits", "before": "<40 hex>", "after": "<40 hex>", "repo": {"…": "one entry of repos"}}
```

`result`: `fetched`; `fast-forwarded N commits` or `up to date`; `pushed N
commits` or `up to date`. `before`/`after`: for `fetch` the upstream's commit
(`null` without one), for `pull` `HEAD`, for `push` the remote branch.
`remote` in a `pull` reply is the upstream's remote. `repo` is the copy's
fresh `repos` entry.

Refusal (exit 1, nothing changed except what a fetch brings in):
`{"ok": false, "error": "<sentence>", "refusal": "<code>", "detail": "<git's last 300 characters or null>"}`
with `refusal` one of `outside_roots`, `not_a_repo`, `detached_head`,
`no_upstream`, `dirty`, `operation_in_progress`, `github_push`,
`no_remote_branch`, `not_fast_forward`, `locked`, `auth`, `timeout`,
`git_failed` (also: no remote with that name). A malformed request is exit 2.

### codex-start (claude-mgr only)

```
claude-mgr codex-start   < {"path": "/home/alice/code/app", "prompt": "Review the importer and fix …"}
```

`path` follows the [`start`](#start) rule (an existing folder strictly under
the home directory, outside `~/.claude`); `prompt` is 1 to 8,000
characters and is never put on a command line.

1. `codex` must be installed (`~/.local/bin/codex` or on the path), else
   refusal `codex_missing`.
2. Connect to the managed app-server daemon's control socket
   (`~/.codex/app-server-control/app-server-control.sock`). If it does not
   answer, run `codex app-server daemon start` (15 s) and try once more.
3. **`proxy` mode** (the default): speak the app-server protocol over that
   socket, which is WebSocket over a Unix socket (the bytes
   `codex app-server proxy` relays): `initialize` (client name
   `claude-keeper`), `initialized`, `thread/start {"cwd": path}`,
   `turn/start {"threadId", "input": [{"type": "text", "text": prompt}]}`,
   wait for `turn/started`, disconnect. The daemon keeps running the turn.
4. **`local` mode**, only when the daemon cannot be reached at all: a
   detached `codex exec --cd <path> --json -` with the prompt on stdin and
   output in `~/.local/state/claude-keeper/codex-launch/<UTC stamp>-<8 hex>.jsonl`
   (mode 600; files older than 7 days are removed), waiting up to 30 s for its
   `thread.started` event.

```json
{"ok": true, "threadId": "<thread id>", "path": "/home/alice/code/app", "mode": "proxy", "pid": null}
```

`pid` is the `codex exec` process in `local` mode, else `null`. An optional
`requestId` works as for [`start`](#request-ids-on-start-and-codex-start): the
same id within 24 hours returns this reply with `"replayed": true` and starts
no second thread. Refusals:
`codex_missing`, `outside_home`, `no_thread` (with `detail`, and `threadId`
when the thread started but its first turn did not). Approvals and sandbox
follow the host's Codex configuration; no bypass flag is ever passed.

**Why proxy mode.** Checked on Codex CLI 0.177.4 against a managed daemon: a
thread started through the daemon is recorded in `~/.codex/state_5.sqlite`
with `source = "vscode"` and the requested `cwd`, it is returned by the
app-server's default `thread/list` (what the Codex clients show; `codex
resume`'s picker shows the same interactive sources), and its turn ran to
completion after the connection closed.
`codex exec --remote unix://` also lands in the daemon with source `vscode`,
but it refuses `--cd` ("configure other agent settings on the server") and
the thread then runs in the daemon's own working directory, not the
requested folder. `thread/start` carries `cwd`, so `codex-start` uses the
protocol directly. Plain `codex exec` (the `local` fallback) records source
`exec`, which the clients' default list and `codex resume` hide
(`--include-non-interactive` shows them).

## Limits to set on the client

The reference client (the dashboard this was built for) uses an 8 s connect
deadline, 20 s per command (120 s for `create`, `start` and `remove`, 60 s for `auth start`, 120 s for
`auth finish`) and caps stdout at 2 MiB.
`status` on a busy host is a few kilobytes.

For the inventory verbs:

| Verb | Command deadline | Output cap |
|---|---|---|
| `version`, `sessions-index` | 20 s | 2 MiB |
| `repos` | 300 s | 8 MiB |
| `sizes` | 300 s | 2 MiB |
| `docker` | 90 s | 4 MiB |
| `sessions` | 60 s | 4 MiB |
| `git` | 120 s | 2 MiB |
| `codex-start` | 60 s | 64 KiB |
| `capabilities` | 20 s | 2 MiB |

