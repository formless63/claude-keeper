#!/usr/bin/env bash
# Install, re-run, use and uninstall claude-keeper in a throwaway HOME with a
# private tmux socket and a stub `claude`. Doesn't touch systemd or your tmux.
# Needs network access to clone the tmux plugins.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"
export HOME="$T/home" TMUX_TMPDIR="$T/tmux" CLAUDE_KEEPER_NO_SYSTEMD=1
export PATH="$HOME/.local/bin:/usr/bin:/bin"
unset TMUX
mkdir -p "$HOME/.local/bin" "$TMUX_TMPDIR"
pass=0 failn=0
ok()   { pass=$((pass + 1)); echo "ok   $*"; }
bad()  { failn=$((failn + 1)); echo "FAIL $*"; }
check() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$d"; else bad "$d"; fi; }
cleanup() { tmux kill-server 2>/dev/null || true; rm -rf "$T"; }
trap cleanup EXIT

# A stub claude. `agents` prints ~/.stub-agents.json (default: no sessions).
# `rm <id>` deletes ~/.claude/jobs/<id> like 2.1.337 does, unless the job dir
# holds a file named `refuse`. `auth login` prints a sign-in URL the way
# 2.1.337 does (hyperlink and colour escapes) and reads one code: good-code*
# signs in, anything else is refused. Every `auth status` is counted.
cat > "$HOME/.local/bin/claude" <<'EOF'
#!/bin/sh
case "$1 $2" in
  "rm "*)
    if [ -e "$HOME/.claude/jobs/$2/refuse" ]; then
      echo "couldn't remove $2 - its worktree has unpushed commits"; exit 1
    fi
    rm -rf "$HOME/.claude/jobs/$2"; echo "removed $2" ;;
  "auth status")
    echo x >> "$HOME/.stub-auth-status-calls"
    if [ -e "$HOME/.claude/.stub-creds" ]; then
      echo '{"loggedIn": true, "authMethod": "claude.ai", "email": "a@example.com", "accessToken": "nope"}'
    else
      echo '{"loggedIn": false, "authMethod": "none"}'
    fi ;;
  "auth login")
    u='https://claude.ai/oauth/authorize?z-stub123'
    printf 'Opening browser to sign in...\r\nIf the browser did not open, visit:\r\n\033]8;;%s\007\033[94m%s\033[39m\033]8;;\007\r\nPaste code here if prompted > ' "$u" "$u"
    read -r code
    printf 'Signing in...\r\n'
    case "$code" in
      good-code*) mkdir -p "$HOME/.claude"; touch "$HOME/.claude/.stub-creds"; printf 'Login successful.\r\n'; exit 0 ;;
      *) printf "Couldn't log in: That code wasn't accepted.\r\n"; exit 1 ;;
    esac ;;
  agents*) cat "$HOME/.stub-agents.json" 2>/dev/null || echo '[]' ;;
  --version*) echo '0.0.0 (stub)' ;;
  "--bg --name")
    { printf 'cwd=%s\n' "$PWD"; for a in "$@"; do printf 'arg=[%s]\n' "$a"; done; } > "$HOME/.stub-bg.log"
    echo '[{"id": "7e7e7e7e", "kind": "background", "sessionId": "7e7e7e7e-0000-4000-8000-000000000000", "pid": 1, "status": "idle", "startedAt": 9}]' > "$HOME/.stub-agents.json"
    echo "Started in the background: 7e7e7e7e" ;;
  *) exit 1 ;;
esac
EOF
chmod +x "$HOME/.local/bin/claude"
printf 'set -g history-limit 5000\n' > "$HOME/.tmux.conf"

out="$("$REPO/install.sh" --dry-run 2>&1)"
check "dry run changes nothing" test ! -e "$HOME/.local/bin/tmux-keeper"
check "dry run lists actions" grep -q "would" <<<"$out"

"$REPO/install.sh" > "$T/first.log" 2>&1 || { cat "$T/first.log"; bad "install"; }
for f in .local/bin/tmux-keeper .local/bin/claude-mgr .local/bin/claude-keeper .local/bin/repo-scan .config/tmux/keeper.conf \
         .config/systemd/user/tmux-server.service .config/systemd/user/tmux-spawn-.scope.d/50-tmux-keeper.conf \
         .tmux/plugins/tpm/tpm .tmux/plugins/tmux-resurrect/scripts/save.sh .local/state/claude-keeper/installed.json; do
  check "installed $f" test -e "$HOME/$f"
done
check "own tmux.conf kept" grep -qx 'set -g history-limit 5000' "$HOME/.tmux.conf"
check "tmux.conf backed up" compgen -G "$HOME/.tmux.conf.bak-*-claude-keeper"
check "source line is last" test "$(grep -vE '^[[:space:]]*(#|$)' "$HOME/.tmux.conf" | tail -1)" = 'source-file ~/.config/tmux/keeper.conf'

"$REPO/install.sh" --update > "$T/second.log" 2>&1
check "second run: already up to date" grep -q "Already up to date" "$T/second.log"
check "source line added once" test "$(grep -cxF 'source-file ~/.config/tmux/keeper.conf' "$HOME/.tmux.conf")" = 1

# A real (sandboxed) tmux server with the config loaded: save must work.
tmux new-session -d -s alpha -c "$HOME"
tmux new-session -d -s beta
sleep 1
"$REPO/install.sh" --update > "$T/third.log" 2>&1
check "tick saved the layout" test -e "$HOME/.local/share/tmux/resurrect/last"
check "layout has both sessions" sh -c "grep -q alpha '$HOME/.local/share/tmux/resurrect/last' && grep -q beta '$HOME/.local/share/tmux/resurrect/last'"
check "tmux-keeper show runs" tmux-keeper show

# claude-mgr
check "status ok" sh -c 'claude-mgr status | python3 -c "import json,sys; d=json.load(sys.stdin); assert d[\"ok\"] and d[\"keeperVersion\"]"'
check "forced: shell syntax rejected" sh -c '! SSH_ORIGINAL_COMMAND="stop x; id" claude-mgr'
check "forced: unknown verb rejected" sh -c '! SSH_ORIGINAL_COMMAND="rm -rf /" claude-mgr'
check "forced: bad id rejected" sh -c 'SSH_ORIGINAL_COMMAND="stop ../../x" claude-mgr | grep -q "bad session id"'
check "forced: status allowed" sh -c 'SSH_ORIGINAL_COMMAND="claude-mgr status" claude-mgr | grep -q "\"ok\": true"'
check "create: bad folder rejected" sh -c "echo '{\"folder\":\"../x\"}' | claude-mgr create | grep -q folder"
check "status has a codex block" sh -c 'claude-mgr status | python3 -c "import json,sys; d=json.load(sys.stdin); assert \"available\" in d[\"codex\"]"'

# repo-scan: the read-only scanner, alone (servers) and through claude-mgr
check "repo-scan: forced version" sh -c 'SSH_ORIGINAL_COMMAND="repo-scan version" repo-scan | grep -q "\"scanner\":\"repo-scan\""'
check "repo-scan: forced shell syntax rejected" sh -c '! SSH_ORIGINAL_COMMAND="repos; id" repo-scan'
check "repo-scan: no write verb" sh -c '! SSH_ORIGINAL_COMMAND="git" repo-scan'
check "repo-scan: / refused as a root" sh -c "echo '{\"roots\":[\"/\"]}' | repo-scan repos | grep -q 'not allowed'"
check "claude-mgr: repos passed through" sh -c "echo '{\"roots\":[\"~\"],\"maxDepth\":1}' | SSH_ORIGINAL_COMMAND=repos claude-mgr | grep -q '\"ok\":true'"
check "claude-mgr: git refuses a path outside the roots" sh -c "echo '{\"action\":\"fetch\",\"path\":\"/etc\"}' | claude-mgr git | grep -q outside_roots"
mkdir -p "$T/scanonly"
check "install --repo-scan-only" sh -c "HOME='$T/scanonly' '$REPO/install.sh' --repo-scan-only | grep -q sha256 && test -x '$T/scanonly/.local/bin/repo-scan' && test ! -e '$T/scanonly/.local/bin/claude-mgr'"

# claude-mgr auth, against the stub login (nothing real is signed in or out)
j() { python3 -c 'import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {"d": d}))' "$1"; }
is() { local want="$1"; shift; test "$("$@")" = "$want"; }
A="$HOME/.local/state/claude-keeper/auth"
mkdir -p "$HOME/.claude"
st=$(claude-mgr auth status)
check "auth status: unknown without daemon files" is "('unknown', False)" j 'd["daemon"]["state"], d["account"]["loggedIn"]' <<<"$st"
check "auth status: only listed account keys" sh -c '! grep -q accessToken' <<<"$st"
echo '{"status":"auth_required","since":1000}' > "$HOME/.claude/daemon-auth-status.json"
printf '[2026-12-06T10:35:00.000Z] [supervisor] auth: headless daemon cannot complete OAuth - run claude auth login to refresh\n' > "$HOME/.claude/daemon.log"
check "auth status: auth_required" is "('auth_required', 1000)" j 'd["daemon"]["state"], d["daemon"]["since"]' <<<"$(claude-mgr auth status)"
check "status carries the daemon auth state" is auth_required j 'd["auth"]["daemon"]["state"]' <<<"$(claude-mgr status)"
check "auth: unknown subcommand rejected" sh -c '! claude-mgr auth login'
check "auth: bad handle rejected" sh -c 'echo "{\"code\":\"good-code-1\"}" | claude-mgr auth finish ../x | grep -q "bad handle"'
check "auth: forced shell syntax rejected" sh -c '! SSH_ORIGINAL_COMMAND="auth start; id" claude-mgr'

s1=$(claude-mgr auth start); h1=$(j 'd["handle"]' <<<"$s1")
check "auth start: sign-in URL" is 'https://claude.ai/oauth/authorize?z-stub123' j 'd["url"]' <<<"$s1"
check "auth start: expires in 10 minutes" is True j 'abs(d["expiresAt"] / 1000 - __import__("time").time() - 600) < 30' <<<"$s1"
check "auth state dir is private" is 700 stat -c %a "$A"
check "auth state file is private" is 600 stat -c %a "$A/$h1.json"
check "auth socket is private" is 600 stat -c %a "$A/$h1.sock"
check "auth start: a second start reuses it" is "('$h1', True)" j 'd["handle"], d["reused"]' <<<"$(claude-mgr auth start)"
check "status shows the pending sign-in" is "$h1" j 'd["auth"]["signIn"]["handle"]' <<<"$(claude-mgr status)"
if f1=$(echo '{"code":"wrong-code-1"}' | claude-mgr auth finish "$h1"); then bad "auth finish: wrong code exits 1"; else ok "auth finish: wrong code exits 1"; fi
check "auth finish: wrong code rejected" is "('rejected', False)" j 'd["result"], d["account"]["loggedIn"]' <<<"$f1"
check "auth finish: code not echoed back" sh -c '! grep -q wrong-code-1' <<<"$f1"
check "auth finish: sign-in gone afterwards" test ! -e "$A/$h1.sock"

s2=$(SSH_ORIGINAL_COMMAND="auth start" claude-mgr); h2=$(j 'd["handle"]' <<<"$s2")
check "auth start: new handle after a failed sign-in" sh -c "test -n '$h2' && test '$h2' != '$h1'"
f2=$(echo '{"code":"good-code-2#state"}' | SSH_ORIGINAL_COMMAND="claude-mgr auth finish $h2" claude-mgr)
check "auth finish (forced): signed in" is "(True, 'success', True)" j 'd["ok"], d["result"], d["account"]["loggedIn"]' <<<"$f2"
check "auth: code not in stdout" sh -c '! grep -q good-code-2' <<<"$f2"
check "auth: code not in any state file" sh -c "! grep -rq good-code-2 '$A'"
printf '[2026-12-06T10:40:05.000Z] [supervisor] auth: token found via keychain re-check\n' >> "$HOME/.claude/daemon.log"
check "auth status: daemon ok once it re-reads the login" is "('ok', 'token found via keychain re-check')" j 'd["daemon"]["state"], d["daemon"]["lastEvent"]["message"]' <<<"$(claude-mgr auth status)"

h3=$(claude-mgr auth start | j 'd["handle"]')
check "auth cancel" is cancelled j 'd["result"]' <<<"$(claude-mgr auth cancel "$h3")"
check "auth cancel: nothing left" sh -c "test ! -e '$A/$h3.sock' && test ! -e '$A/$h3.json'"
check "auth finish after cancel: no such sign-in" sh -c "echo '{\"code\":\"good-code-3\"}' | claude-mgr auth finish $h3 | grep -q 'no such sign-in'"
h4=$(CLAUDE_MGR_AUTH_TIMEOUT=2 claude-mgr auth start | j 'd["handle"]')
sleep 4
check "auth start: times out" sh -c "test \"\$(claude-mgr auth status | python3 -c 'import json,sys; print(json.load(sys.stdin)[\"signIn\"])')\" = None && test ! -e '$A/$h4.sock'"
check "auth: no helper or login left running" sh -c "! pgrep -f '$HOME/.local/bin/[c]laude' >/dev/null"

# status: the cached account, credentials mtime, next renewal
calls() { wc -l < "$HOME/.stub-auth-status-calls"; }
rm -f "$HOME/.local/state/claude-keeper/account.json"
printf '[2026-12-06T10:41:00.000Z] [supervisor] auth: scheduling proactive refresh in 3600s\n' >> "$HOME/.claude/daemon.log"
touch -d '2026-12-06 10:40:00' "$HOME/.claude/.credentials.json"
s1=$(claude-mgr status); n1=$(calls)
check "status: account from auth status" is "(True, 'a@example.com')" j 'd["auth"]["account"]["loggedIn"], d["auth"]["account"]["email"]' <<<"$s1"
check "status: next renewal from the daemon log" is True j 'd["auth"]["daemon"]["nextRefreshAt"] == 1796553660000 + 3600000' <<<"$s1"
check "status: credentials mtime" is True j 'd["auth"]["credentialsUpdatedAt"] == int(__import__("os").stat(__import__("os").path.expanduser("~/.claude/.credentials.json")).st_mtime * 1000)' <<<"$s1"
check "status: account cache is private" is 600 stat -c %a "$HOME/.local/state/claude-keeper/account.json"
claude-mgr status >/dev/null
check "status: account cached between polls" is "$n1" calls
sleep 0.05; touch "$HOME/.claude/.credentials.json"
claude-mgr status >/dev/null
check "status: a changed login is read again" test "$(calls)" -gt "$n1"

# remove: stopped background sessions only, via `claude rm`, job dir archived
J="$HOME/.claude/jobs"; mkdir -p "$J/1a2b3c4d/tmp" "$J/5e6f7a8b" "$J/9c9c9c9c" "$HOME/.claude/projects/p"
echo '{"name":"old"}' > "$J/1a2b3c4d/state.json"; chmod 600 "$J/1a2b3c4d/state.json"; touch "$J/1a2b3c4d/tmp/x"
echo '{}' > "$J/9c9c9c9c/state.json"; touch "$J/9c9c9c9c/refuse"
echo t > "$HOME/.claude/projects/p/11111111-2222-3333-4444-555555555555.jsonl"
echo '["1a2b3c4d", "5e6f7a8b", "9c9c9c9c"]' > "$J/pins.json"
mkdir -p "$HOME/.local/state/tmux-keeper"
echo '{"saved": "x", "sessions": [{"id": "1a2b3c4d"}, {"id": "5e6f7a8b"}]}' > "$HOME/.local/state/tmux-keeper/bg.json"
cat > "$HOME/.stub-agents.json" <<'JSON'
[{"id": "1a2b3c4d", "kind": "background", "sessionId": "11111111-2222-3333-4444-555555555555", "state": "done", "startedAt": 1},
 {"id": "5e6f7a8b", "kind": "background", "sessionId": "5e6f7a8b-2222-3333-4444-555555555555", "pid": 1, "status": "idle", "startedAt": 2},
 {"id": "9c9c9c9c", "kind": "background", "sessionId": "9c9c9c9c-2222-3333-4444-555555555555", "state": "stopped", "startedAt": 3},
 {"kind": "interactive", "sessionId": "aaaaaaaa-2222-3333-4444-555555555555", "pid": 1, "startedAt": 4}]
JSON
check "remove: running session refused" sh -c 'claude-mgr remove 5e6f7a8b | grep -q "running"'
check "remove: interactive session refused" sh -c 'claude-mgr remove aaaaaaaa-2222-3333-4444-555555555555 | grep -q "only background"'
check "remove: forced bad id rejected" sh -c 'SSH_ORIGINAL_COMMAND="remove ../x" claude-mgr | grep -q "bad session id"'
mkdir -p "$HOME/.claude/daemon"
echo "{\"workers\": {\"1a2b3c4d\": {\"pid\": $$}}}" > "$HOME/.claude/daemon/roster.json"
check "remove: live daemon worker refused" sh -c 'claude-mgr remove 1a2b3c4d | grep -q "live worker"'
echo '{"workers": {"1a2b3c4d": {"pid": 999999999}}}' > "$HOME/.claude/daemon/roster.json"
if r9=$(claude-mgr remove 9c9c9c9c); then bad "remove: claude rm refusal exits 1"; else ok "remove: claude rm refusal exits 1"; fi
check "remove: claude's reason passed on" grep -q "unpushed commits" <<<"$r9"
check "remove: a refused one keeps its pin, no archive" sh -c "grep -q 9c9c9c9c '$J/pins.json' && ! ls '$HOME/.claude/jobs-archive' | grep -q 9c9c9c9c"
r1=$(SSH_ORIGINAL_COMMAND="remove 1a2b3c4d" claude-mgr)
check "remove (forced): ok" is "(True, '1a2b3c4d', 'removed 1a2b3c4d')" j 'd["ok"], d["id"], d["result"]' <<<"$r1"
arch=$(j 'd["archive"]' <<<"$r1")
check "remove: job dir gone" test ! -e "$J/1a2b3c4d"
check "remove: job dir archived beside it" sh -c "test -f '$arch/state.json' && test -f '$arch/tmp/x' && test \"\$(dirname '$arch')\" = '$HOME/.claude/jobs-archive'"
check "remove: archive keeps modes" is 600 stat -c %a "$arch/state.json"
check "remove: archive dir is private" is 700 stat -c %a "$HOME/.claude/jobs-archive"
check "remove: unpinned" is "['5e6f7a8b', '9c9c9c9c']" j 'd' < "$J/pins.json"
check "remove: off tmux-keeper's respawn list" is "['5e6f7a8b']" j '[x["id"] for x in d["sessions"]]' < "$HOME/.local/state/tmux-keeper/bg.json"
check "remove: transcript untouched" grep -qx t "$HOME/.claude/projects/p/11111111-2222-3333-4444-555555555555.jsonl"
rm -f "$HOME/.stub-agents.json"

# projects + start: a session in an existing folder
mkdir -p "$HOME/projects/alpha/.git" "$HOME/code/beta/.git" "$HOME/code/notgit" "$HOME/work/x" "$HOME/code/.hidden/.git"
ln -s /etc "$HOME/code/etc-link"; ln -s "$HOME/code/beta" "$HOME/beta-link"
cat > "$HOME/.stub-agents.json" <<JSON
[{"id": "1a1a1a1a", "kind": "background", "cwd": "$HOME/projects/alpha", "startedAt": 50, "pid": 1, "status": "idle"},
 {"id": "2a2a2a2a", "kind": "background", "cwd": "$HOME/projects/alpha", "startedAt": 40, "state": "done"},
 {"kind": "interactive", "cwd": "$HOME/work/x", "startedAt": 30, "pid": 1},
 {"kind": "interactive", "cwd": "/etc", "startedAt": 60, "pid": 1},
 {"kind": "interactive", "cwd": "$HOME", "startedAt": 70, "pid": 1}]
JSON
pj=$(SSH_ORIGINAL_COMMAND="projects" claude-mgr)
check "projects: sessions' folders first, newest first" is "['alpha', 'x', 'beta']" j '[p["name"] for p in d["projects"]]' <<<"$pj"
check "projects: count, last used, git" is "(2, 50, True)" j '(d["projects"][0]["sessionCount"], d["projects"][0]["lastUsed"], d["projects"][0]["git"])' <<<"$pj"
check "projects: repo without sessions" is "(0, None)" j '(d["projects"][2]["sessionCount"], d["projects"][2]["lastUsed"])' <<<"$pj"
rm -f "$HOME/.stub-agents.json"
[ -e "$HOME/.claude.json" ] || echo '{}' > "$HOME/.claude.json"
st() { echo "$1" | claude-mgr start; }
s1=$(st "{\"path\": \"$HOME/beta-link\"}")
check "start: ok, named after the folder, pinned" is "(True, '7e7e7e7e', 'beta', True, '$HOME/code/beta')" j '(d["ok"], d["id"], d["name"], d["pinned"], d["path"])' <<<"$s1"
check "start: runs in the resolved folder" grep -qx "cwd=$HOME/code/beta" "$HOME/.stub-bg.log"
check "start: no prompt means no first message" is 3 grep -c '^arg=' "$HOME/.stub-bg.log"
check "start: folder trusted" is True j 'd["projects"]["'"$HOME"'/code/beta"]["hasTrustDialogAccepted"]' < "$HOME/.claude.json"
check "start: no AGENTS.md or git init" sh -c "test ! -e '$HOME/code/beta/AGENTS.md' && test ! -e '$HOME/code/beta/CLAUDE.md'"
check "start: pinned" grep -q 7e7e7e7e "$HOME/.claude/jobs/pins.json"
s2=$(echo "{\"path\": \"$HOME/work/x\", \"name\": \"fix it\", \"prompt\": \"-v look\", \"pin\": false}" | SSH_ORIGINAL_COMMAND="start" claude-mgr)
check "start (forced): name, prompt, unpinned" is "('fix it', False)" j '(d["name"], d["pinned"])' <<<"$s2"
check "start: a prompt starting with - is not an option" grep -qx 'arg=\[ -v look\]' "$HOME/.stub-bg.log"
for bad in "$HOME" /etc "$HOME/.claude" "$HOME/nope" "relative/x" "$HOME/code/etc-link"; do
  check "start: refuses $bad" sh -c "echo '{\"path\": \"$bad\"}' | claude-mgr start | grep -q '\"ok\": false'"
done
check "start: bad name refused" sh -c "echo '{\"path\": \"$HOME/work/x\", \"name\": \"x;id\"}' | claude-mgr start | grep -q 'name:'"
c1=$(echo '{"folder": "newidea", "notes": "an idea"}' | claude-mgr create)
check "create: new folder, AGENTS.md, first prompt, pinned" sh -c "test -f '$HOME/projects/newidea/AGENTS.md' && grep -q 'arg=\[Read AGENTS.md' '$HOME/.stub-bg.log'"
check "create: result" is "('newidea', True)" j '(d["name"], d["pinned"])' <<<"$c1"
rm -f "$HOME/.stub-agents.json"

# Dashboard keys
K='ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGBV1h1j9pQ9oZ8d1cOq0Yt6m0yJ2n5X7hYv0sZr1aB7 test-dash@box'
check "add-key: unrestricted key refused" sh -c "! claude-keeper add-key '$K'"
check "add-key: forced key added" claude-keeper add-key "command=\"~/.local/bin/claude-mgr\",restrict $K"
check "add-key: second add is a no-op" sh -c "claude-keeper add-key 'command=\"~/.local/bin/claude-mgr\",restrict $K' | grep -q already"
check "list-keys shows it" sh -c 'claude-keeper list-keys | grep -q test-dash@box'
check "remove-key" claude-keeper remove-key test-dash@box
check "key gone" sh -c '! grep -q test-dash "$HOME/.ssh/authorized_keys"'

check "status shows install time and updates" sh -c 'claude-keeper status | grep -q "^installed:" && claude-keeper status | grep -q "^updates:"'

# update from a git checkout without upstream: reinstalls what is there
check "update without upstream" sh -c 'claude-keeper update 2>&1 | grep -q "no upstream\|up to date"'

# uninstall
claude-keeper uninstall > "$T/un.log" 2>&1 || true
check "uninstall removed scripts" sh -c 'test ! -e "$HOME/.local/bin/tmux-keeper" && test ! -e "$HOME/.local/bin/repo-scan"'
check "uninstall removed tmux.conf line" sh -c "! grep -qF keeper.conf '$HOME/.tmux.conf'"
check "uninstall kept own settings" grep -qx 'set -g history-limit 5000' "$HOME/.tmux.conf"
check "tmux sessions still running" tmux has-session -t alpha

echo "$pass passed, $failn failed"
[ "$failn" = 0 ]
