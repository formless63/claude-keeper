# Building a dashboard on claude-mgr

This is how to give your own app (a web dashboard, a phone app, a bot) a
"Claude sessions" page: see every Claude Code session on each of your
machines, and stop, pin, unpin, respawn or start them. It describes the
design that the original dashboard uses; the app side is yours to build. You
can hand this file and [PROTOCOL.md](PROTOCOL.md) to a coding agent working in
your app's repository.

## The shape

```
your app ──SSH (its own key, forced command)──▶ host: claude-mgr ──▶ claude agents / stop / respawn …
          ◀──────────── one JSON object ─────────────
```

- Each host runs claude-keeper, which installs `~/.local/bin/claude-mgr`.
- Your app holds one SSH key per host. On the host, that key's
  `authorized_keys` line forces `claude-mgr`, so the key can call its verbs and
  nothing else: no shell, no port forwarding, no file access.
- Your app keeps no copy of the session list. It asks each host when the page
  is open.

## Host side (once per host)

1. Install claude-keeper on the host (see the README).
2. Get the host's SSH host key fingerprint out of band, from the host itself
   or a trusted network:
   `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` (on the host), or
   `ssh-keyscan -t ed25519 HOST | ssh-keygen -lf -`.
3. Have the app generate a key pair for this host (below) and show the
   `authorized_keys` line. On the host:
   `claude-keeper add-key 'command="~/.local/bin/claude-mgr",restrict ssh-ed25519 AAAA… myapp@host'`.
   You can limit where it may connect from by adding `,from="192.0.2.10"`
   after `restrict`.
4. Revoke at any time: `claude-keeper remove-key myapp@host`.

## App side: what to build

### 1. A host record

Store per host: label, address, port (22), SSH user, the pinned host key
fingerprint (`SHA256:…`), and the private key. Encrypt the private key at
rest, and keep it out of logs, API responses and the browser.

Generate the key inside the app (Ed25519) so no copy exists anywhere else, and
show only the public half as the ready-made line
`command="~/.local/bin/claude-mgr",restrict ssh-ed25519 <public key> <app>@<label>`.
Offer "rotate key" (new pair, new line to install, old line removed) and
"re-pin host key" for a reinstalled machine.

### 2. One SSH exec per request

Use an SSH library in your server process (for Node, `ssh2`; Python,
`paramiko` or `asyncssh`; Go, `golang.org/x/crypto/ssh`), not a shell-out to
`ssh` with a key file on disk.

- **Pin the host key.** Compare the presented host key's SHA256 with the stored
  fingerprint during the handshake and refuse a mismatch before
  authenticating. Don't trust on first use and don't use `known_hosts`. Show
  both fingerprints in the error.
- Key from memory; no agent, no password or keyboard-interactive auth.
- Send the verb line as the exec command (`status`, `stop 1a2b3c4d`). For
  `create`, write the JSON to the channel's stdin and close it.
- Deadlines: about 8 s to connect, 20 s per command, 120 s for `create`. Cap
  stdout (2 MiB is plenty) and keep a little stderr for diagnostics.
- Parse exactly one JSON object. Exit 0 with `"ok": true` is success; exit 1 or
  2 with `"ok": false` is a clean failure whose `error` you can show; anything
  else is a transport error.
- **Validate on your side too**: ids are 8 lowercase hex or a UUID; folder,
  name and size rules for `create` are in PROTOCOL.md. Build the verb line
  only from validated values. claude-mgr validates again; it is the last line
  of defense, not the only one.

### 3. The page

- Ask every host in parallel, about every 15 seconds while the page is open.
  One unreachable host shows as an error on that host's section and never
  breaks the page.
- Group by host. Per session: name, folder, kind (background or interactive,
  and the tmux location when there is one), status and turn state (call out
  "waiting for input"), pinned, age.
- Row actions: **Stop** (ask for confirmation), **Pin / Unpin** and **Respawn**
  (background sessions only, as PROTOCOL.md says), **Remove** on stopped
  background sessions (confirm; `claude rm`, the conversation stays
  resumable), and **Open** when `remoteControlUrl` is set. That link opens the session in Claude on the
  phone or web, which is how you actually talk to it.
- **New session** form: host, folder, optional name, notes and first prompt,
  pin (on by default). Offer **existing project** too: a picker from
  `projects` (fetched when the form opens) plus a typed path, then `start`
  with an optional first message. A "new session here" action on a session
  row can prefill its host and folder. Don't retry `create` automatically: it isn't
  idempotent.
- **Versions**: show `updatePending` as a small "update pending" badge on
  the row, and the host's `updates.pending` reasons in a tooltip (why a
  session hasn't been moved to the new version yet).
- Show names and folders only. claude-mgr never returns transcripts, and the
  page shouldn't try to get them.
- **Sign-in**: `status` carries `auth`: the account (email, plan,
  `loginExpiresAt`), the daemon state and when the stored login was last
  renewed. `loginExpiresAt` is when the sign-in itself runs out, not the
  short-lived access token: Claude says it ends between 3 days before that
  date and the date, and renewing does not move it. When `auth.daemon.state`
  is `"auth_required"`, show a badge on the host. Offer **Re-authenticate**
  on every host (confirm first on a signed-in host: it replaces the login):
  call `auth start` (allow 60 s), show its `url` as a link that opens
  in a new tab, and a field for the code claude.ai shows after sign-in. Send
  it with `auth finish <handle>` as `{"code": "..."}` on stdin (allow 120 s);
  never put the code in the verb line, a URL, a log or the audit record.
  Show `result` / `error` / `detail`. On success, poll `auth status` until
  `daemon.state` is `"ok"` (about 30 s). Offer **Cancel** (`auth cancel`).
  A failed code needs a new `auth start`.

### 3a. Negotiating with a host (keeper 1.5.0 and later)

Hosts run mixed keeper versions, so ask before you rely on anything newer than
1.4.x:

- Call `capabilities` once per host and cache the reply. `protocol` (an
  integer), `verbs` and `providers` say what you may call; `features` names
  the optional additions. If it exits 2 with a `usage:` error the host is on
  protocol 1: it works, it just has none of the new things. That is "unsupported",
  not "failed". The same rule covers any other verb you find missing.
- Ignore keys you don't know in every reply. New fields are added without
  notice (see [PROTOCOL.md](PROTOCOL.md#protocol-versions-and-compatibility)).
- Compare `status.bootId` between polls. Unchanged: a network blip, the
  sessions you saw are still there. Changed: the host restarted; its sessions
  are gone until tmux-keeper restores them, so wait a few minutes (it saves
  every 2 minutes) before concluding anything, and don't `start` a replacement
  for a session you already track by `sessionId`. `null` means the host can't say.
- Send a fresh `requestId` (a UUID) with every `start` and `codex-start`, and
  reuse it when you retry that same launch after a timeout or a dropped
  connection. A replayed answer has `"replayed": true`; no second session is
  started. Don't reuse an id for a different launch. Without a `requestId`
  `start` is not safe to retry blindly.
- `sessions[].stopIntent` is `true` when a `stop` through claude-mgr ended the
  session, `false` while it runs, `null` when keeper can't tell. Use it to
  show "stopped by you" apart from "died"; don't treat `null` as either.
- Versions older than 1.5.0 send none of this: treat missing `bootId`,
  `stopIntent` and `replayed` as "unknown".

### 4. Access and audit

- Only the owner (admins) may use the page and its server endpoints.
- Record every action (stop, pin, unpin, respawn, remove, create, start, success or failure)
  with who, when, which host and session, and the outcome. For `create`
  record the folder and the lengths of notes and prompt, not their text.
  Record `auth start`, `finish` (result only, never the code) and `cancel`
  too. Reads don't need auditing.

### 5. A repository inventory (optional)

`repo-scan` ([PROTOCOL.md](PROTOCOL.md#repository-inventory-repo-scan-and-the-claude-mgr-pass-through))
lets the app list every git repository, container and Claude Code / Codex
session on a host, and keep that list itself (unlike sessions, this is
inventory worth storing: copies, remotes, sync state, history).

- **Agent hosts** (claude-keeper installed): nothing new to install or
  authorize. The existing claude-mgr key reaches `repos`, `sizes`, `docker`,
  `sessions`, `sessions-index` and `version`, plus `git` and `codex-start`.
- **Other servers**: copy `bin/repo-scan` to `~/.local/bin/repo-scan`
  (`chmod 755`; or `install.sh --repo-scan-only` from a checkout), run
  `~/.local/bin/repo-scan version` there, and authorize a second app key
  forced to it:
  `command="~/.local/bin/repo-scan",restrict ssh-ed25519 AAAA… myapp-repo-scan@host`.
  Append that line to `~/.ssh/authorized_keys` yourself (back the file up
  first); `claude-keeper add-key` only accepts claude-mgr lines. That key can
  read and nothing else: repo-scan has no verb that writes.
- **Scan on a schedule** (every 10 minutes is plenty) with `repos`, `docker`
  and `sessions` (send the newest `lastActivityAt` you have as `since`, and
  page with `nextCursor`); run `sizes` and `sessions-index` less often (daily).
  Use the deadlines and output caps in PROTOCOL.md's limits table.
- **Actions** (owner only, confirm each, audit each): **Fetch**, **Pull**
  (fast-forward only) and **Push** (fast-forward only; refused for GitHub
  remotes, so a public push stays behind your own publish checks) through
  `git`; **Launch Codex** through `codex-start`, which starts a thread in the
  host's Codex app-server that the owner's Codex apps then show. Show the
  `refusal` sentence when one comes back. Audit the action, path, remote and
  result; for `codex-start` the prompt's length, not its text.
- **Redact** `firstPrompt`, `lastSummary` and `title` with your own secret
  patterns before storing them; repo-scan caps them but does not redact.

## What this does and doesn't give the app

- It can: list sessions; stop one; pin, unpin, respawn or remove background ones; start a
  pinned background session in any existing folder under the home directory; make
  a project folder under `~/projects` and start a pinned background session
  there with a prompt; see whether the host's Claude is signed in, and sign it
  in again with a code from the browser.
- With claude-keeper 1.4.0 it can also: list the host's repositories,
  containers and session history; fetch any repository under the scan
  roots; fast-forward pull a clean one; fast-forward push a branch to an
  existing non-GitHub remote branch; start a Codex thread in an existing
  folder. A `repo-scan` key on a server can only read.
- It can't: run a shell or any other program, read or write other files,
  forward ports, or use the host as a jump box. It never force-pushes,
  pushes tags, deletes branches or pushes to GitHub.
- Be clear about the remaining power: someone who takes over the app (with its
  key store) can start Claude sessions with prompts of their choosing on every
  connected host. That is the feature. Protect the app like the hosts it
  controls, audit actions, and revoke a host by removing its line.
- The same holder could sign a host's Claude in to *their own* account with
  `auth start` / `finish`, and then reach its sessions through Remote Control.
  That is no more than starting sessions already allows, but check
  `account.email` after a sign-in.

## A prompt for your coding agent

> Add a "Claude sessions" page to this app, following
> `claude-keeper/docs/INTEGRATING.md` and the JSON contract in
> `claude-keeper/docs/PROTOCOL.md`. Use this app's existing patterns for
> admin-only pages, encrypted credentials, background polling and audit logs.
> Server side: a host record (label, address, port, user, pinned host key
> fingerprint, encrypted private key generated in-app, Ed25519); an SSH client
> that pins the host key during the handshake, runs one claude-mgr verb per
> request with the deadlines and output cap from INTEGRATING.md, and parses
> the single JSON reply; input validation matching PROTOCOL.md. A setup command
> or form that creates a host record and prints the `authorized_keys` line.
> Client side: per-host sections polled every ~15 s, actions with confirm on
> Stop, an Open link from `remoteControlUrl`, and a New session form.
> Include tests with a fake transport: host key mismatch, timeout, oversized
> output, `ok:false` replies, and rejection of invalid ids before sending.
