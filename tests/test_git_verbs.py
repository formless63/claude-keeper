"""Tests for claude-mgr's write verbs: `git` (fetch, fast-forward pull,
fast-forward push; never to GitHub, never forced) against a local bare
remote, and `codex-start` against a fake Codex app-server. Every git call
claude-mgr makes goes through a logging wrapper so the tests can check that no
forcing flag is ever passed.
Run: python3 -m unittest discover -s tests -v"""
import base64, hashlib, json, os, shutil, socket, struct, subprocess, tempfile, threading, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MGR = os.path.join(HERE, "..", "bin", "claude-mgr")
GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
          "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_NOSYSTEM": "1"}
REAL_GIT = shutil.which("git")
FORCING = ("--force", "-f", "--force-with-lease", "--force-if-includes", "--mirror", "--tags", "--delete", "-d")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mgr-")
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.home)
        os.makedirs(self.bin)
        self.log = os.path.join(self.tmp, "git-calls")
        # git wrapper: log argv (one JSON list per line), then run the real git
        with open(os.path.join(self.bin, "git"), "w") as f:
            f.write("#!/usr/bin/env python3\nimport json, os, sys\n"
                    "open(%r, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                    "os.execv(%r, [%r] + sys.argv[1:])\n" % (self.log, REAL_GIT, REAL_GIT))
        os.chmod(os.path.join(self.bin, "git"), 0o755)
        self.env = {"HOME": self.home, "PATH": self.bin + ":/usr/bin:/bin", "LANG": "C.UTF-8", **GIT_ID}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sh(self, *args, cwd=None):
        args = [REAL_GIT if a == "git" and i == 0 else a for i, a in enumerate(args)]   # not logged
        return subprocess.run(args, cwd=cwd, env=self.env, check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE).stdout.decode().strip()

    def mgr(self, verb, req, expect=0):
        p = subprocess.run([MGR, verb], env=self.env, input=json.dumps(req).encode(), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=120)
        self.assertEqual(p.returncode, expect, p.stdout.decode() + p.stderr.decode())
        return json.loads(p.stdout)

    def git_calls(self):
        try:
            return [json.loads(l) for l in open(self.log)]
        except OSError:
            return []


class Git(Base):
    def setUp(self):
        Base.setUp(self)
        self.bare = os.path.join(self.home, "remotes", "app.git")
        self.sh("git", "init", "-q", "--bare", "-b", "main", self.bare)
        seed = os.path.join(self.tmp, "seed")
        self.sh("git", "clone", "-q", self.bare, seed)
        self.commit(seed, "a", "first")
        self.sh("git", "push", "-q", "origin", "HEAD:main", cwd=seed)
        self.app = os.path.join(self.home, "code", "app")
        self.sh("git", "clone", "-q", self.bare, self.app)
        self.other = os.path.join(self.tmp, "other")
        self.sh("git", "clone", "-q", self.bare, self.other)
        self.roots = ["~/code"]
        open(self.log, "w").close()

    def commit(self, repo, name, msg):
        with open(os.path.join(repo, name), "a") as f:
            f.write(msg + "\n")
        self.sh("git", "add", name, cwd=repo)
        self.sh("git", "commit", "-qm", msg, cwd=repo)
        return self.sh("git", "rev-parse", "HEAD", cwd=repo)

    def req(self, action, **kw):
        r = {"action": action, "path": self.app, "roots": self.roots}
        r.update(kw)
        return r

    def assert_never_forced(self):
        for argv in self.git_calls():
            for a in argv:
                self.assertNotIn(a, FORCING, argv)
                self.assertFalse(a.startswith("+"), argv)
            if "push" in argv:
                self.assertIn("--porcelain", argv)

    def test_fetch(self):
        new = self.commit(self.other, "b", "upstream change")
        self.sh("git", "push", "-q", "origin", "main", cwd=self.other)
        d = self.mgr("git", self.req("fetch", remote="origin"))
        self.assertEqual((d["ok"], d["action"], d["result"], d["after"], d["branch"]),
                         (True, "fetch", "fetched", new, "main"))
        self.assertEqual(d["repo"]["upstream"]["behind"], 1)
        self.assertEqual(d["repo"]["path"], os.path.realpath(self.app))
        self.assertTrue(self.mgr("git", self.req("fetch"))["ok"])   # no remote: --all
        self.assert_never_forced()

    def test_pull_fast_forward(self):
        before = self.sh("git", "rev-parse", "HEAD", cwd=self.app)
        new = self.commit(self.other, "b", "upstream change")
        self.sh("git", "push", "-q", "origin", "main", cwd=self.other)
        d = self.mgr("git", self.req("pull"))
        self.assertEqual((d["result"], d["before"], d["after"], d["remote"]),
                         ("fast-forwarded 1 commit", before, new, "origin"))
        self.assertEqual(self.mgr("git", self.req("pull"))["result"], "up to date")
        self.assertFalse(any("pull" in c for c in self.git_calls()))   # merge --ff-only, never `git pull`
        self.assert_never_forced()

    def test_pull_refusals(self):
        self.commit(self.other, "b", "upstream change")
        self.sh("git", "push", "-q", "origin", "main", cwd=self.other)
        with open(os.path.join(self.app, "a"), "a") as f:
            f.write("local edit\n")
        self.assertEqual(self.mgr("git", self.req("pull"), expect=1)["refusal"], "dirty")
        self.sh("git", "checkout", "-q", "--", "a", cwd=self.app)
        open(os.path.join(self.app, "untracked"), "w").close()   # untracked files do not block
        self.commit(self.app, "c", "local change")                 # diverged
        d = self.mgr("git", self.req("pull"), expect=1)
        self.assertEqual(d["refusal"], "not_fast_forward")
        open(os.path.join(self.app, ".git", "index.lock"), "w").close()
        self.assertEqual(self.mgr("git", self.req("pull"), expect=1)["refusal"], "locked")
        os.unlink(os.path.join(self.app, ".git", "index.lock"))
        self.sh("git", "checkout", "-q", "-b", "nup", cwd=self.app)
        self.assertEqual(self.mgr("git", self.req("pull"), expect=1)["refusal"], "no_upstream")
        self.sh("git", "checkout", "-q", "--detach", cwd=self.app)
        self.assertEqual(self.mgr("git", self.req("pull"), expect=1)["refusal"], "detached_head")
        self.sh("git", "checkout", "-q", "main", cwd=self.app)
        open(os.path.join(self.app, ".git", "MERGE_HEAD"), "w").close()
        self.assertEqual(self.mgr("git", self.req("pull"), expect=1)["refusal"], "operation_in_progress")

    def test_push_fast_forward(self):
        self.commit(self.app, "c", "one")
        new = self.commit(self.app, "c", "two")
        d = self.mgr("git", self.req("push", remote="origin"))
        self.assertEqual((d["result"], d["after"], d["branch"]), ("pushed 2 commits", new, "main"))
        self.assertEqual(self.sh("git", "rev-parse", "main", cwd=self.bare), new)
        self.assertEqual(d["repo"]["remotes"][0]["head"], {"tracked": True, "ahead": 0, "behind": 0})
        self.assertEqual(self.mgr("git", self.req("push", remote="origin"))["result"], "up to date")
        self.assert_never_forced()

    def test_push_refuses_non_fast_forward(self):
        theirs = self.commit(self.other, "b", "theirs")
        self.sh("git", "push", "-q", "origin", "main", cwd=self.other)
        self.commit(self.app, "c", "mine")
        d = self.mgr("git", self.req("push", remote="origin"), expect=1)
        self.assertEqual(d["refusal"], "not_fast_forward")
        self.assertEqual(self.sh("git", "rev-parse", "main", cwd=self.bare), theirs)
        self.assertFalse(any("push" in c for c in self.git_calls()))
        self.assert_never_forced()

    def test_push_refuses_missing_remote_branch(self):
        self.sh("git", "checkout", "-q", "-b", "feature", cwd=self.app)
        self.commit(self.app, "c", "feature work")
        d = self.mgr("git", self.req("push", remote="origin"), expect=1)
        self.assertEqual(d["refusal"], "no_remote_branch")
        self.assertNotIn("feature", self.sh("git", "branch", "--list", cwd=self.bare))
        self.assert_never_forced()

    def test_push_refuses_github(self):
        self.commit(self.app, "c", "mine")
        for name, url in (("gh", "git@github.com:o/app.git"), ("gh2", "https://tok@github.com/o/app.git"),
                          ("gh3", "ssh://git@ssh.github.com:443/o/app.git")):
            self.sh("git", "remote", "add", name, url, cwd=self.app)
            d = self.mgr("git", self.req("push", remote=name), expect=1)
            self.assertEqual(d["refusal"], "github_push", name)
            self.assertNotIn("tok@", json.dumps(d))
        # a GitHub push URL behind a harmless fetch URL is caught too
        self.sh("git", "remote", "set-url", "--push", "origin", "git@github.com:o/app.git", cwd=self.app)
        self.assertEqual(self.mgr("git", self.req("push", remote="origin"), expect=1)["refusal"], "github_push")
        self.assertFalse(any("push" in c for c in self.git_calls()))

    def test_push_needs_branch_and_remote(self):
        self.mgr("git", self.req("push"), expect=2)
        self.mgr("git", self.req("push", remote="-oProxyCommand=x"), expect=2)
        self.mgr("git", self.req("push", remote="a b"), expect=2)
        self.assertEqual(self.mgr("git", self.req("push", remote="nope"), expect=1)["refusal"], "git_failed")
        self.sh("git", "checkout", "-q", "--detach", cwd=self.app)
        self.assertEqual(self.mgr("git", self.req("push", remote="origin"), expect=1)["refusal"], "detached_head")

    def test_path_rules(self):
        os.makedirs(os.path.join(self.home, ".ssh"))
        self.sh("git", "init", "-q", os.path.join(self.home, ".ssh", "repo"))
        os.symlink(self.other, os.path.join(self.home, "code", "escape"))
        os.makedirs(os.path.join(self.home, "elsewhere"))
        notroot = os.path.join(self.home, "elsewhere", "app")
        self.sh("git", "clone", "-q", self.bare, notroot)
        cases = {
            os.path.join(self.app, "sub"): "not_a_repo",
            os.path.join(self.home, "code"): "not_a_repo",
            os.path.join(self.home, ".ssh", "repo"): "outside_roots",
            os.path.join(self.home, "code", "escape"): "outside_roots",
            os.path.join(self.home, "code", "..", "elsewhere", "app"): "outside_roots",
            notroot: "outside_roots",
            "/": "outside_roots",
            "/etc": "outside_roots",
            "code/app": "outside_roots",
        }
        os.makedirs(os.path.join(self.app, "sub"))
        for path, code in cases.items():
            d = self.mgr("git", {"action": "fetch", "path": path, "roots": self.roots}, expect=1)
            self.assertEqual(d["refusal"], code, path)
        d = self.mgr("git", {"action": "fetch", "path": self.app, "roots": ["/"]}, expect=1)
        self.assertEqual(d["refusal"], "outside_roots")
        d = self.mgr("git", {"action": "fetch", "path": notroot, "roots": ["~/elsewhere"]})
        self.assertTrue(d["ok"])
        self.mgr("git", {"action": "reset", "path": self.app}, expect=2)


class FakeAppServer(threading.Thread):
    """Accepts one WebSocket connection on a Unix socket and answers
    initialize, thread/start and turn/start like Codex's app-server."""

    def __init__(self, path):
        threading.Thread.__init__(self, daemon=True)
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(path)
        self.srv.listen(1)
        self.got = []

    def frame(self, conn, buf):
        while len(buf) < 2:
            buf += conn.recv(4096)
        n = buf[1] & 0x7F
        off = 2
        if n == 126:
            n, off = struct.unpack(">H", buf[2:4])[0], 4
        while len(buf) < off + 4 + n:
            d = conn.recv(65536)
            if not d:
                return None, b""
            buf += d
        mask, data = buf[off:off + 4], buf[off + 4:off + 4 + n]
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return (buf[0] & 0x0F, payload), buf[off + 4 + n:]

    def send(self, conn, obj):
        data = json.dumps(obj).encode()
        hdr = bytes([0x81, len(data)]) if len(data) < 126 else bytes([0x81, 126]) + struct.pack(">H", len(data))
        conn.sendall(hdr + data)

    def run(self):
        conn, _ = self.srv.accept()
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += conn.recv(4096)
        head, buf = buf.split(b"\r\n\r\n", 1)
        key = [l.split(b": ", 1)[1] for l in head.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
        acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        while True:
            f, buf = self.frame(conn, buf)
            if f is None or f[0] == 8:
                break
            m = json.loads(f[1])
            self.got.append(m)
            if m.get("method") == "initialize":
                self.send(conn, {"id": m["id"], "result": {"userAgent": "fake"}})
                self.send(conn, {"method": "configWarning", "params": {"summary": "noise"}})
            elif m.get("method") == "thread/start":
                self.send(conn, {"id": m["id"], "result": {"thread": {"id": "thr-123"}}})
            elif m.get("method") == "turn/start":
                self.send(conn, {"id": m["id"], "result": {"turn": {"id": "turn-1", "status": "inProgress"}}})
                self.send(conn, {"method": "turn/started", "params": {"threadId": "thr-123", "turn": {"id": "turn-1"}}})
        conn.close()


class CodexStart(Base):
    def setUp(self):
        Base.setUp(self)
        self.proj = os.path.join(self.home, "code", "app")
        os.makedirs(self.proj)
        self.codex_log = os.path.join(self.tmp, "codex-calls")
        os.makedirs(os.path.join(self.home, ".local", "bin"))
        stub = os.path.join(self.home, ".local", "bin", "codex")
        # A stub codex: logs argv; `exec` reads its prompt from stdin and
        # reports a thread, `app-server daemon start` does nothing.
        with open(stub, "w") as f:
            f.write("#!/bin/sh\necho \"$@\" >> %s\n"
                    "if [ \"$1\" = exec ]; then cat > %s; echo '{\"type\":\"thread.started\",\"thread_id\":\"loc-9\"}'; fi\n"
                    % (self.codex_log, os.path.join(self.tmp, "exec-stdin")))
        os.chmod(stub, 0o755)

    def test_proxy_mode(self):
        sockdir = os.path.join(self.home, ".codex", "app-server-control")
        os.makedirs(sockdir)
        srv = FakeAppServer(os.path.join(sockdir, "app-server-control.sock"))
        srv.start()
        prompt = "Review the importer; reply ok"
        d = self.mgr("codex-start", {"path": self.proj, "prompt": prompt})
        self.assertEqual(d, {"ok": True, "threadId": "thr-123", "path": os.path.realpath(self.proj), "mode": "proxy",
                             "pid": None})
        srv.join(5)
        methods = [m.get("method") for m in srv.got]
        self.assertEqual(methods, ["initialize", "initialized", "thread/start", "turn/start"])
        self.assertEqual(srv.got[0]["params"]["clientInfo"]["name"], "claude-keeper")
        self.assertEqual(srv.got[2]["params"], {"cwd": os.path.realpath(self.proj)})
        self.assertEqual(srv.got[3]["params"], {"threadId": "thr-123", "input": [{"type": "text", "text": prompt}]})
        self.assertNotIn("dangerously", json.dumps(srv.got))

    def test_local_fallback_prompt_on_stdin(self):
        prompt = "--dangerously-bypass-approvals-and-sandbox should stay text"
        d = self.mgr("codex-start", {"path": self.proj, "prompt": prompt})
        self.assertEqual((d["mode"], d["threadId"]), ("local", "loc-9"))
        self.assertIsInstance(d["pid"], int)
        calls = open(self.codex_log).read().splitlines()
        self.assertEqual(calls[0], "app-server daemon start")
        self.assertEqual(calls[1], "exec --cd %s --json -" % os.path.realpath(self.proj))
        self.assertEqual(open(os.path.join(self.tmp, "exec-stdin")).read(), prompt)
        logs = os.path.join(self.home, ".local", "state", "claude-keeper", "codex-launch")
        self.assertEqual([oct(os.stat(os.path.join(logs, n)).st_mode & 0o777) for n in os.listdir(logs)], ["0o600"])

    def test_refusals(self):
        for path in (self.home, "/etc", os.path.join(self.home, ".claude"), "rel", os.path.join(self.home, "nope")):
            os.makedirs(os.path.join(self.home, ".claude"), exist_ok=True)
            d = self.mgr("codex-start", {"path": path, "prompt": "x"}, expect=1)
            self.assertEqual(d["refusal"], "outside_home", path)
        self.mgr("codex-start", {"path": self.proj, "prompt": ""}, expect=2)
        self.mgr("codex-start", {"path": self.proj, "prompt": "x" * 8001}, expect=2)
        os.unlink(os.path.join(self.home, ".local", "bin", "codex"))
        d = self.mgr("codex-start", {"path": self.proj, "prompt": "x"}, expect=1)
        self.assertEqual(d["refusal"], "codex_missing")


class PassThrough(Base):
    def test_verbs_reach_repo_scan(self):
        d = self.mgr("version", {})
        self.assertEqual(d["scanner"], "repo-scan")
        os.makedirs(os.path.join(self.home, "code"))
        d = self.mgr("repos", {"roots": ["~/code", "/etc"]})
        self.assertEqual([(r["root"], r["error"]) for r in d["roots"]], [("~/code", None), ("/etc", "not allowed")])
        env = dict(self.env, SSH_ORIGINAL_COMMAND="claude-mgr sessions-index")
        p = subprocess.run([MGR], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        self.assertEqual(json.loads(p.stdout)["ok"], True)
        env["SSH_ORIGINAL_COMMAND"] = "repos; id"
        p = subprocess.run([MGR], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
