"""Tests for repo-scan, the read-only scanner: the JSON shape of every verb,
the path rules (traversal, symlink escape, /, ~/.ssh), that reading leaves
.git/index untouched, credential stripping and the forced-command parser.
Each test runs the real program in a throwaway HOME.
Run: python3 -m unittest discover -s tests -v"""
import importlib.machinery, importlib.util, json, os, shutil, sqlite3, subprocess, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCAN = os.path.join(HERE, "..", "bin", "repo-scan")
loader = importlib.machinery.SourceFileLoader("repo_scan", SCAN)
rs = importlib.util.module_from_spec(importlib.util.spec_from_loader("repo_scan", loader))
loader.exec_module(rs)

GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
          "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_NOSYSTEM": "1"}


class Home(unittest.TestCase):
    """A throwaway HOME with helpers to build repositories in it."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rs-")
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.home)
        os.makedirs(self.bin)
        self.env = {"HOME": self.home, "PATH": self.bin + ":/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
                    **GIT_ID}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sh(self, *args, cwd=None):
        return subprocess.run(list(args), cwd=cwd, env=self.env, check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE).stdout.decode()

    def repo(self, rel, files=None, remote=None):
        path = os.path.join(self.home, rel)
        os.makedirs(path, exist_ok=True)
        self.sh("git", "init", "-q", "-b", "main", path)
        for name, text in (files or {"README": "hi\n"}).items():
            with open(os.path.join(path, name), "w") as f:
                f.write(text)
        self.sh("git", "add", "-A", cwd=path)
        self.sh("git", "commit", "-qm", "feat: first", cwd=path)
        if remote:
            self.sh("git", "remote", "add", "origin", remote, cwd=path)
        return path

    def scan(self, verb, req=None, forced=None, expect=0):
        env = dict(self.env)
        args = [SCAN] if forced is not None else [SCAN, verb]
        if forced is not None:
            env["SSH_ORIGINAL_COMMAND"] = forced
        p = subprocess.run(args, env=env, input=json.dumps(req).encode() if req is not None else b"",
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        self.assertEqual(p.returncode, expect, p.stdout.decode() + p.stderr.decode())
        return json.loads(p.stdout)


class Version(Home):
    def test_shape(self):
        d = self.scan("version")
        for k in ("ok", "scanner", "version", "host", "user", "home", "time", "python", "git", "docker",
                  "claude", "codex"):
            self.assertIn(k, d)
        self.assertEqual((d["scanner"], d["home"]), ("repo-scan", os.path.realpath(self.home)))
        self.assertRegex(d["git"], r"^\d+\.\d+\.\d+$")


class Forced(Home):
    def test_verb_from_ssh_command(self):
        self.assertTrue(self.scan(None, forced="version")["ok"])
        self.assertTrue(self.scan(None, forced="repo-scan version")["ok"])

    def test_rejects(self):
        for cmd in ("version; id", "rm -rf /", "repos extra", "", "version 'x"):
            d = self.scan(None, forced=cmd, expect=2)
            self.assertFalse(d["ok"])

    def test_stdin_limits(self):
        p = subprocess.run([SCAN, "repos"], env=self.env, input=b"x" * (65 * 1024), stdout=subprocess.PIPE)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self.scan("repos", req=None, expect=0)["ok"], True)   # empty stdin: defaults
        p = subprocess.run([SCAN, "repos"], env=self.env, input=b"[1]", stdout=subprocess.PIPE)
        self.assertEqual(p.returncode, 2)


class Paths(Home):
    def test_resolve(self):
        os.environ["HOME"], old = self.home, os.environ.get("HOME")
        try:
            os.makedirs(os.path.join(self.home, ".ssh"))
            os.makedirs(os.path.join(self.home, "code", "a"))
            os.symlink("/etc", os.path.join(self.home, "code", "etc-link"))
            os.symlink(os.path.join(self.home, ".ssh"), os.path.join(self.home, "code", "ssh-link"))
            h = os.path.realpath(self.home)
            self.assertEqual(rs.resolve("~/code/a"), (os.path.join(h, "code", "a"), None))
            self.assertEqual(rs.resolve("~"), (h, None))
            for bad in ("/", "/etc", "/proc/self", "~/.ssh", "~/.ssh/authorized_keys", "~/code/etc-link",
                        "~/code/ssh-link", "~/../..", "~/code/../../x", "code/a", "", "~/a\0b", None,
                        "/root" if h != "/root" else "/proc", "x" * 2000):
                self.assertEqual(rs.resolve(bad), (None, "not allowed"), bad)
        finally:
            os.environ["HOME"] = old

    def test_repos_roots_refused(self):
        os.makedirs(os.path.join(self.home, ".ssh", "keys", ".git"))
        os.symlink("/etc", os.path.join(self.home, "etc-link"))
        d = self.scan("repos", {"roots": ["/", "~/.ssh", "/etc", "~/../..", "~/etc-link", "~/missing"]})
        got = {r["root"]: (r["exists"], r["error"]) for r in d["roots"]}
        for r in ("/", "~/.ssh", "/etc", "~/../..", "~/etc-link"):
            self.assertEqual(got[r], (False, "not allowed"), r)
        self.assertEqual(got["~/missing"], (False, "missing"))
        self.assertEqual(d["repos"], [])

    def test_symlinks_not_followed_in_discovery(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(os.path.join(outside, "secret", ".git"))
        os.makedirs(os.path.join(self.home, "code"))
        os.symlink(outside, os.path.join(self.home, "code", "escape"))
        d = self.scan("repos", {"roots": ["~/code"]})
        self.assertEqual(d["repos"], [])


class Repos(Home):
    def setUp(self):
        Home.setUp(self)
        self.bare = os.path.join(self.home, "srv-remote.git")
        self.sh("git", "init", "-q", "--bare", "-b", "main", self.bare)
        self.app = self.repo("code/app", {"README": "hi\n", "AGENTS.md": "# app\n2026-01-02 did x\nrun bd ready\n"},
                             remote=self.bare)
        self.sh("git", "push", "-q", "origin", "main", cwd=self.app)
        self.sh("git", "fetch", "-q", "origin", cwd=self.app)
        self.sh("git", "branch", "-q", "--set-upstream-to=origin/main", cwd=self.app)
        self.sh("git", "remote", "add", "forge", "https://alice:s3cret-token@git.example.com/alice/app.git",
                cwd=self.app)
        self.sh("git", "remote", "add", "tokenonly", "https://ghp_abc123@github.com/alice/app.git", cwd=self.app)
        self.sh("git", "remote", "add", "gh", "git@github.com:alice/app.git", cwd=self.app)
        self.sh("git", "remote", "set-url", "--push", "gh", "ssh://git:pw@github.com/alice/app.git", cwd=self.app)
        with open(os.path.join(self.app, "README"), "a") as f:
            f.write("more\n")
        self.sh("git", "commit", "-qam", "fix: second", cwd=self.app)
        with open(os.path.join(self.app, "README"), "a") as f:
            f.write("dirty\n")
        with open(os.path.join(self.app, "new.txt"), "w") as f:
            f.write("x\n")
        self.sh("git", "worktree", "add", "-q", "-b", "work/x", os.path.join(self.app, ".claude", "worktrees", "x"),
                cwd=self.app)
        self.repo("code/app/vendor-ish/nested")
        self.repo("code/web/node_modules/dep")
        self.repo("code/a/b/c/d/e/f/too-deep")

    def test_shape_and_values(self):
        d = self.scan("repos", {"roots": ["~/code"], "excludes": ["**/node_modules/**"], "maxDepth": 5})
        for k in ("ok", "host", "user", "home", "time", "elapsedMs", "truncated", "roots", "repos", "errors"):
            self.assertIn(k, d)
        self.assertFalse(d["truncated"])
        self.assertEqual(d["roots"][0], {"root": "~/code", "path": os.path.join(os.path.realpath(self.home), "code"),
                                         "exists": True, "complete": True, "error": None})
        by = {os.path.relpath(r["path"], os.path.realpath(self.home)): r for r in d["repos"]}
        self.assertEqual(sorted(by), ["code/app", "code/app/.claude/worktrees/x", "code/app/vendor-ish/nested"])
        a = by["code/app"]
        self.assertIsNone(a["error"])
        self.assertEqual((a["kind"], a["head"]["branch"], a["head"]["detached"], a["defaultBranch"]),
                         ("main", "main", False, "main"))
        self.assertRegex(a["head"]["sha"], r"^[0-9a-f]{40}$")
        self.assertEqual(a["lastCommit"]["subject"], "fix: second")
        self.assertEqual(len(a["roots"]), 1)
        st = a["status"]
        self.assertEqual((st["staged"], st["modified"], st["untracked"], st["conflicted"], st["operation"]),
                         (0, 1, 3, 0, None))   # new.txt, .claude/, the nested repo
        self.assertIsInstance(st["oldestDirtyMtime"], int)
        self.assertEqual(a["upstream"], {"ref": "origin/main", "ahead": 1, "behind": 0})
        self.assertEqual(a["unpushedCommits"], 1)
        self.assertEqual({b["name"] for b in a["branches"]}, {"main", "work/x"})
        main = [b for b in a["branches"] if b["name"] == "main"][0]
        self.assertEqual((main["upstream"], main["ahead"], main["behind"], main["gone"]), ("origin/main", 1, 0, False))
        rem = {r["name"]: r for r in a["remotes"]}
        self.assertEqual(rem["origin"]["head"], {"tracked": True, "ahead": 1, "behind": 0})
        self.assertEqual(rem["forge"]["head"], {"tracked": False, "ahead": None, "behind": None})
        self.assertIsInstance(a["fetchedAt"], int)
        self.assertEqual(a["stashCount"], 0)
        self.assertEqual(a["agentsMd"], {"bytes": 36, "lines": 3, "datedLines": 1, "beadsCommands": True})
        self.assertEqual((a["claudeMd"], a["beadsDir"]), (False, False))
        self.assertEqual([(w["branch"], w["prunable"], w["locked"], w["mergedIntoDefault"]) for w in a["worktrees"]],
                         [("work/x", False, False, True)])
        w = by["code/app/.claude/worktrees/x"]
        self.assertEqual((w["kind"], w["commonDir"], w["worktrees"]), ("worktree", a["commonDir"], []))

    def test_credentials_stripped(self):
        d = self.scan("repos", {"roots": ["~/code/app"], "maxDepth": 1})
        text = json.dumps(d)
        for secret in ("s3cret-token", "alice:", "ghp_abc123", ":pw@"):
            self.assertNotIn(secret, text)
        rem = {r["name"]: r for r in d["repos"][0]["remotes"]}
        self.assertEqual(rem["forge"]["url"], "https://git.example.com/alice/app.git")
        self.assertEqual((rem["forge"]["resolvedHost"], rem["forge"]["path"]), ("git.example.com", "alice/app"))
        self.assertEqual(rem["tokenonly"]["url"], "https://github.com/alice/app.git")
        self.assertEqual(rem["gh"]["url"], "git@github.com:alice/app.git")
        self.assertEqual(rem["gh"]["pushUrl"], "ssh://git@github.com/alice/app.git")
        self.assertEqual(rem["origin"]["resolvedHost"], None)

    def test_read_leaves_index_untouched(self):
        idx = os.path.join(self.app, ".git", "index")
        # A tracked file whose stat no longer matches the index: a plain
        # `git status` refreshes and rewrites the index here.
        old = time.time() - 3600
        os.utime(idx, (old, old))
        os.utime(os.path.join(self.app, "AGENTS.md"), None)
        before = (os.stat(idx).st_mtime_ns, open(idx, "rb").read())
        self.scan("repos", {"roots": ["~/code"]})
        self.scan("sizes", {"paths": [self.app]})
        self.assertEqual((os.stat(idx).st_mtime_ns, open(idx, "rb").read()), before)
        self.assertFalse(os.path.exists(idx + ".lock"))
        self.sh("git", "status", "--porcelain", cwd=self.app)   # control: plain git does write
        self.assertNotEqual(os.stat(idx).st_mtime_ns, before[0])

    def test_operation_and_stash(self):
        self.sh("git", "stash", "-q", cwd=self.app)
        open(os.path.join(self.app, ".git", "MERGE_HEAD"), "w").close()
        d = self.scan("repos", {"roots": ["~/code/app"], "maxDepth": 1})
        a = [r for r in d["repos"] if r["path"].endswith("/code/app")][0]
        self.assertEqual((a["stashCount"], a["status"]["operation"]), (1, "merge"))

    def test_budget_and_limits(self):
        d = self.scan("repos", {"roots": ["~/code"], "maxRepos": 1})
        self.assertEqual(len(d["repos"]), 1)
        self.assertTrue(d["truncated"])
        self.assertFalse(d["roots"][0]["complete"])
        self.scan("repos", {"roots": "~/code"}, expect=2)
        self.scan("repos", {"roots": ["~/code"], "maxDepth": "deep"}, expect=2)

    def test_agents_md_symlink_outside_not_read(self):
        outside = os.path.join(self.tmp, "elsewhere.md")
        with open(outside, "w") as f:
            f.write("2026-01-01\n" * 5)
        p = self.repo("code/linked")
        os.symlink(outside, os.path.join(p, "AGENTS.md"))
        d = self.scan("repos", {"roots": ["~/code/linked"], "maxDepth": 1})
        self.assertIsNone(d["repos"][0]["agentsMd"])


class Skipped(Home):
    """Leftovers nobody keeps on purpose are listed in `skipped`, not `errors`."""

    def stub(self, rel, text):
        d = os.path.join(self.home, rel)
        os.makedirs(d)
        with open(os.path.join(d, ".git"), "w") as f:
            f.write(text)
        return d

    def test_broken_stubs_are_skipped(self):
        self.repo("code/real")
        empty = self.stub("code/tool/.cache/uv/sdists-v1", "")
        gone = self.stub("code/app/.claude/worktrees/agent-1", "gitdir: %s/nowhere/.git/worktrees/x\n" % self.tmp)
        plain = self.stub("code/plain-stub", "not a gitfile\n")
        d = self.scan("repos", {"roots": ["~/code"]})
        self.assertEqual([r["path"] for r in d["repos"]], [os.path.join(self.home, "code/real")])
        self.assertEqual(d["errors"], [])
        got = {s["path"]: s["reason"] for s in d["skipped"]}
        self.assertEqual(sorted(got), sorted([empty, gone, plain]))
        self.assertEqual(got[empty], "invalid .git file")
        self.assertEqual(got[gone], "work tree whose git directory is gone")
        self.assertTrue(all(s["error"] for s in d["skipped"]))
        self.assertFalse(d["truncated"])

    def test_unreadable_directory(self):
        p = self.repo("code/locked")
        os.chmod(p, 0o000)
        try:
            self.assertEqual(rs.skip_reason({"error": "git status failed"}, p), "unreadable directory")
            d = self.scan("repos", {"roots": ["~/code"]})     # discovery cannot enter it: no entry, no error
        finally:
            os.chmod(p, 0o755)
        self.assertEqual((d["repos"], d["errors"]), ([], []))

    def test_real_failures_stay_errors(self):
        self.repo("code/real")
        broken = os.path.join(self.home, "code/corrupt")
        os.makedirs(os.path.join(broken, ".git"))      # a .git directory that is not a repository
        d = self.scan("repos", {"roots": ["~/code"]})
        self.assertEqual([e["path"] for e in d["errors"]], [broken])
        self.assertEqual(d["skipped"], [])
        self.assertIn(broken, [r["path"] for r in d["repos"]])

    def test_skipped_empty_by_default(self):
        self.repo("code/real")
        d = self.scan("repos", {"roots": ["~/code"]})
        self.assertEqual((d["skipped"], d["errors"]), ([], []))

    def test_git_never_fetches_lazily(self):
        self.assertEqual(rs.git_env()["GIT_NO_LAZY_FETCH"], "1")


class Sizes(Home):
    def test_sizes(self):
        app = self.repo("code/app", {"big": "x" * 100000})
        os.makedirs(os.path.join(self.home, ".ssh"))
        os.symlink("/etc", os.path.join(self.home, "etc-link"))
        d = self.scan("sizes", {"paths": [app, os.path.join(self.home, "nope"), "/etc", "~/.ssh",
                                          os.path.join(self.home, "etc-link"), "/", "~/code/../../.."]})
        self.assertEqual(set(d), {"ok", "elapsedMs", "truncated", "sizes"})
        s = d["sizes"]
        self.assertGreater(s[0]["bytes"], 100000)
        self.assertGreater(s[0]["gitBytes"], 0)
        self.assertIsNone(s[0]["error"])
        self.assertEqual(s[1]["error"], "missing")
        for e in s[2:]:
            self.assertEqual((e["bytes"], e["error"]), (None, "not allowed"), e["path"])
        self.scan("sizes", {"paths": ["x"] * 501}, expect=2)


DOCKER_STUB = r"""#!/bin/sh
echo "$@" >> "$HOME/../docker-calls"
case "$1" in
  ps) echo 1111111111111111111111111111111111111111111111111111111111111111 ;;
  inspect)
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' '"1111111111111111111111111111111111111111111111111111111111111111"' '"/app-web-1"' '"ghcr.io/o/app:1.4.2"' '"sha256:aaaa"' '"running"' \
      '{"com.docker.compose.project":"app","com.docker.compose.service":"web","com.docker.compose.config-hash":"zzz","secret.label":"nope","org.opencontainers.image.source":"https://github.com/o/app"}' \
      '[{"Type":"volume","Name":"app_pg","Source":"/var/lib/docker/volumes/app_pg/_data","Destination":"/var/lib/postgresql/data","RW":true}]' \
      '"2026-12-01T00:00:00Z"' '"healthy"' ;;
  image) printf '"sha256:aaaa"\t["ghcr.io/o/other@sha256:bbbb","ghcr.io/o/app@sha256:cccc"]\n' ;;
  system) echo '{"Volumes":[{"Name":"app_pg","Size":"312.5MB","Links":1}]}' ;;
  *) exit 1 ;;
esac
"""


class Docker(Home):
    def test_unavailable(self):
        p = os.path.join(self.bin, "docker")
        with open(p, "w") as f:
            f.write("#!/bin/sh\necho 'permission denied while trying to connect' >&2\nexit 1\n")
        os.chmod(p, 0o755)
        d = self.scan("docker")
        self.assertEqual((d["ok"], d["available"]), (True, False))

    def test_shape_and_allow_list(self):
        p = os.path.join(self.bin, "docker")
        with open(p, "w") as f:
            f.write(DOCKER_STUB)
        os.chmod(p, 0o755)
        d = self.scan("docker")
        self.assertTrue(d["available"])
        c = d["containers"][0]
        self.assertEqual((c["name"], c["image"], c["imageId"], c["state"], c["health"]),
                         ("app-web-1", "ghcr.io/o/app:1.4.2", "sha256:aaaa", "running", "healthy"))
        self.assertEqual(c["repoDigest"], "ghcr.io/o/app@sha256:cccc")
        self.assertEqual(c["labels"], {"com.docker.compose.project": "app", "com.docker.compose.service": "web",
                                       "org.opencontainers.image.source": "https://github.com/o/app"})
        self.assertEqual(c["mounts"], [{"type": "volume", "name": "app_pg",
                                        "source": "/var/lib/docker/volumes/app_pg/_data",
                                        "destination": "/var/lib/postgresql/data", "rw": True}])
        self.assertEqual(d["volumes"], [{"name": "app_pg", "bytes": 312500000, "links": 1}])
        calls = open(os.path.join(self.tmp, "docker-calls")).read()
        for never in ("Env", "Cmd", "Entrypoint", "Args", "Command"):
            self.assertNotIn(never, calls)


class Sessions(Home):
    SID = "11111111-2222-4333-8444-555555555555"

    def claude(self):
        d = os.path.join(self.home, ".claude", "projects", "-home-x-code-app")
        os.makedirs(os.path.join(d, self.SID, "subagents"))
        lines = [
            {"type": "custom-title", "customTitle": "Old title", "sessionId": self.SID},
            {"type": "user", "isMeta": True, "message": {"role": "user", "content": "Caveat: meta"},
             "timestamp": "2026-12-01T10:00:00.000Z", "cwd": "/home/x/code/app", "gitBranch": "main",
             "version": "2.1.346"},
            {"type": "user", "message": {"role": "user", "content": "<command-name>/clear</command-name>"},
             "timestamp": "2026-12-01T10:00:01.000Z"},
            {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "Add a CSV export"}]},
             "timestamp": "2026-12-01T10:00:02.000Z", "cwd": "/home/x/code/app"},
            {"type": "assistant", "message": {"model": "claude-x", "content": [
                {"type": "text", "text": "Working.\n\nDone: export lands in /tmp\n"}]},
             "timestamp": "2026-12-01T10:05:00.000Z"},
            {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "x"}]},
             "timestamp": "2026-12-01T10:05:01.000Z"},
            {"type": "custom-title", "customTitle": "Export button", "sessionId": self.SID},
        ]
        with open(os.path.join(d, self.SID + ".jsonl"), "w") as f:
            for l in lines:
                f.write(json.dumps(l) + "\n")
        with open(os.path.join(d, self.SID, "subagents", "agent-1.jsonl"), "w") as f:
            f.write("{}\n")
        with open(os.path.join(d, "not-a-session.jsonl"), "w") as f:
            f.write("{}\n")

    def codex(self, n=3):
        c = os.path.join(self.home, ".codex")
        os.makedirs(os.path.join(c, "sessions"))
        db = sqlite3.connect(os.path.join(c, "state_5.sqlite"))
        db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, created_at INTEGER, "
                   "updated_at INTEGER, source TEXT, cwd TEXT, title TEXT, archived INTEGER, git_branch TEXT, "
                   "cli_version TEXT, first_user_message TEXT, model TEXT, created_at_ms INTEGER, "
                   "updated_at_ms INTEGER, preview TEXT, attached_thread_parent_id TEXT, name TEXT)")
        hist = sqlite3.connect(os.path.join(c, "thread_history_1.sqlite"))
        hist.execute("CREATE TABLE thread_turns (thread_id TEXT, turn_id TEXT, rollout_ordinal INTEGER, status TEXT, "
                     "final_agent_item_id TEXT)")
        hist.execute("CREATE TABLE thread_items (thread_id TEXT, turn_id TEXT, item_id TEXT, item_json TEXT)")
        rows = []
        for i in range(n):
            tid = "t%d" % i
            rp = os.path.join(c, "sessions", "rollout-%d.jsonl" % i)
            open(rp, "w").write("{}\n")
            rows.append((tid, rp, 1000 + i, 1000 + i, "vscode" if i else "cli", "/home/x/code/app", "Review %d" % i,
                         0, "main", "0.177.4", "Review the importer", "gpt-x", (1000 + i) * 1000,
                         (2000 + i) * 1000, "Review", None, None))
            hist.execute("INSERT INTO thread_turns VALUES (?, 'u1', 1, 'completed', 'm1')", (tid,))
            hist.execute("INSERT INTO thread_items VALUES (?, 'u1', 'm1', ?)",
                         (tid, json.dumps({"type": "agentMessage", "text": "Looked.\nNo blocking issues"})))
        hist.execute("INSERT INTO thread_turns VALUES ('t2', 'u2', 2, 'inProgress', NULL)")
        rows.append(("sub", "", 1, 1, '{"subagent":{"other":"guardian"}}', "/x", "r", 0, None, "", "", None,
                     1000, 3000000, "x", None, None))
        rows.append(("child", "", 1, 1, "vscode", "/x", "r", 0, None, "", "", None, 1000, 3000000, "x", "t1", None))
        rows.append(("empty", "", 1, 1, "vscode", "/x", "", 0, None, "", "", None, 1000, 3000000, "", None, None))
        db.executemany("INSERT INTO threads VALUES (%s)" % ",".join("?" * 17), rows)
        db.commit()
        hist.commit()

    def test_sessions(self):
        self.claude()
        self.codex()
        d = self.scan("sessions", {"since": 0})
        self.assertEqual((d["claude"], d["codex"]["available"], d["codex"]["stateDb"], d["codex"]["error"]),
                         ({"available": True}, True, "state_5", None))
        self.assertIsNone(d["nextCursor"])
        by = {s["id"]: s for s in d["sessions"]}
        self.assertEqual(sorted(by), sorted([self.SID, "t0", "t1", "t2"]))
        c = by[self.SID]
        self.assertEqual((c["tool"], c["cwd"], c["gitBranch"], c["title"], c["firstPrompt"], c["lastSummary"]),
                         ("claude", "/home/x/code/app", "main", "Export button", "Add a CSV export",
                          "Done: export lands in /tmp"))
        self.assertEqual((c["version"], c["model"], c["messageCount"], c["active"]), ("2.1.346", "claude-x", 5, False))
        self.assertEqual(c["startedAt"], rs.iso_ms("2026-12-01T10:00:00.000Z"))
        x = by["t1"]
        self.assertEqual((x["tool"], x["kind"], x["title"], x["firstPrompt"], x["lastSummary"], x["startedAt"],
                          x["lastActivityAt"], x["version"], x["active"]),
                         ("codex", "desktop", "Review 1", "Review the importer", "No blocking issues", 1001000,
                          2001000, "0.177.4", False))
        self.assertEqual(by["t0"]["kind"], "cli")
        self.assertEqual((by["t2"]["active"], by["t2"]["activeReason"]), (True, "turn in progress"))

    def test_paging_and_since(self):
        self.codex(n=5)
        seen, cursor = [], None
        for _ in range(10):
            d = self.scan("sessions", {"limit": 2, "cursor": cursor, "tools": ["codex"]})
            seen += [s["id"] for s in d["sessions"]]
            cursor = d["nextCursor"]
            if not cursor:
                break
        self.assertEqual(seen, ["t0", "t1", "t2", "t3", "t4"])
        d = self.scan("sessions", {"since": 2002000, "tools": ["codex"]})
        self.assertEqual([s["id"] for s in d["sessions"]], ["t3", "t4"])
        self.scan("sessions", {"cursor": "garbage!"}, expect=2)
        self.scan("sessions", {"tools": ["bash"]}, expect=2)

    def test_index(self):
        self.claude()
        self.codex()
        d = self.scan("sessions-index")
        self.assertEqual(d, {"ok": True, "claude": [self.SID], "codex": ["t0", "t1", "t2"]})

    def test_active_for_status(self):
        self.codex()
        old = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        try:
            a = rs.codex_active()
        finally:
            os.environ["HOME"] = old
        self.assertEqual([(t["id"], t["kind"]) for t in a["active"]], [("t2", "desktop")])

    def test_nothing_installed(self):
        d = self.scan("sessions")
        self.assertEqual((d["sessions"], d["claude"]["available"], d["codex"]["available"]), ([], False, False))


class Urls(unittest.TestCase):
    def test_strip(self):
        s = rs.strip_credentials
        self.assertEqual(s("https://u:p@h.example/o/r.git"), "https://h.example/o/r.git")
        self.assertEqual(s("https://tok@h.example/o/r"), "https://h.example/o/r")
        self.assertEqual(s("http://u:p@h.example:8080/o/r"), "http://h.example:8080/o/r")
        self.assertEqual(s("ssh://git@h.example:2222/o/r.git"), "ssh://git@h.example:2222/o/r.git")
        self.assertEqual(s("ssh://git:pw@h.example/o/r.git"), "ssh://git@h.example/o/r.git")
        self.assertEqual(s("git@github.com:o/r.git"), "git@github.com:o/r.git")
        self.assertEqual(s("/srv/git/r.git"), "/srv/git/r.git")

    def test_parse(self):
        p = rs.parse_remote("https://h.example:8443/o/r.git")
        self.assertEqual((p["resolvedHost"], p["port"], p["path"]), ("h.example", 8443, "o/r"))
        self.assertTrue(rs.parse_remote("/srv/git/r.git")["local"])
        self.assertTrue(rs.parse_remote("file:///srv/git/r.git")["local"])
        self.assertTrue(rs.is_github("github.com") and rs.is_github("ssh.github.com"))
        self.assertFalse(rs.is_github("notgithub.com") or rs.is_github(None))

    def test_glob(self):
        g = rs.glob_regex("**/node_modules/**")
        for p in ("node_modules", "a/node_modules", "a/node_modules/b"):
            self.assertTrue(g.match(p), p)
        self.assertFalse(g.match("a/node_modulesx"))
        self.assertTrue(rs.glob_regex("*/dist").match("a/dist"))
        self.assertFalse(rs.glob_regex("*/dist").match("a/b/dist"))


if __name__ == "__main__":
    unittest.main()
