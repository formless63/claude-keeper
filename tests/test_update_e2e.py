"""End to end: keeper-update restarts an idle outdated Claude in a tmux pane into
the same conversation, and leaves a busy one alone. Throwaway HOME, private tmux
server, a compiled stub standing in for claude (tests/fixtures/claude-stub.c).
Skipped without tmux or a C compiler. Run: python3 -m unittest tests.test_update_e2e -v"""
import json, os, shutil, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin", "keeper-update")
CC = shutil.which("cc") or shutil.which("gcc")


@unittest.skipUnless(CC and shutil.which("tmux"), "needs tmux and a C compiler")
class TmuxRestart(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.home = os.path.join(self.t, "home")
        vers = os.path.join(self.home, ".local/share/claude/versions")
        for d in (vers, os.path.join(self.home, ".local/bin"), os.path.join(self.home, ".claude/sessions"),
                  os.path.join(self.home, "work"), os.path.join(self.t, "tmux")):
            os.makedirs(d)
        stub = os.path.join(self.t, "stub")
        subprocess.run([CC, "-O1", "-o", stub, os.path.join(HERE, "fixtures", "claude-stub.c")], check=True)
        for v in ("2.1.1", "2.1.2"):
            shutil.copy(stub, os.path.join(vers, v))
        os.symlink(os.path.join(vers, "2.1.2"), os.path.join(self.home, ".local/bin/claude"))
        self.env = {"HOME": self.home, "TMUX_TMPDIR": os.path.join(self.t, "tmux"), "PATH": "/usr/bin:/bin",
                    "TMUX_KEEPER_NOTIFY": "/nonexistent", "SHELL": "/bin/bash", "TERM": "xterm-256color",
                    "LANG": os.environ.get("LANG", "C.UTF-8")}
        self.tmux("new-session", "-d", "-s", "t", "-x", "120", "-y", "30", "-c", os.path.join(self.home, "work"))
        self.tmux("new-window", "-t", "t", "-c", os.path.join(self.home, "work"))

    def tearDown(self):
        self.tmux("kill-server")
        shutil.rmtree(self.t, ignore_errors=True)

    def tmux(self, *a):
        return subprocess.run(["tmux", *a], env=self.env, capture_output=True, text=True)

    def transcript(self, sid, age):
        d = os.path.join(self.home, ".claude/projects/-work")
        os.makedirs(d, exist_ok=True)
        ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - age))
        with open(os.path.join(d, sid + ".jsonl"), "w") as f:
            for e in ({"type": "user", "timestamp": ts, "message": {"content": "hi"}},
                      {"type": "assistant", "timestamp": ts, "message": {"content": [{"type": "text", "text": "ok"}]}},
                      {"type": "system", "subtype": "turn_duration", "timestamp": ts}):
                f.write(json.dumps(e) + "\n")

    def start(self, window, sid, status):
        self.transcript(sid, 3600)
        vers = os.path.join(self.home, ".local/share/claude/versions/2.1.1")
        self.tmux("send-keys", "-t", f"t:{window}", f"STUB_SID={sid} STUB_STATUS={status} {vers} -n demo{window} --model opus", "Enter")

    def sessions(self):
        out = {}
        d = os.path.join(self.home, ".claude/sessions")
        for n in os.listdir(d):
            with open(os.path.join(d, n)) as f:
                s = json.load(f)
            out[s["sessionId"]] = (s["pid"], os.path.basename(os.readlink(f"/proc/{s['pid']}/exe")))
        return out

    def wait(self, fn, secs=20):
        end = time.time() + secs
        while time.time() < end:
            if fn():
                return True
            time.sleep(0.3)
        return False

    def test_idle_restarts_into_same_session_busy_untouched(self):
        idle, busy = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
        self.start(0, idle, "idle")
        self.start(1, busy, "busy")
        self.assertTrue(self.wait(lambda: len(self.sessions()) == 2))
        before = self.sessions()
        self.assertEqual(before[idle][1], "2.1.1")

        plan = json.loads(subprocess.run([sys.executable, BIN, "plan", "--json"], env=self.env,
                                         capture_output=True, text=True, check=True).stdout)
        acts = {c["id"]: (c["action"], c["reason"]) for c in plan["candidates"]}
        self.assertEqual(acts[idle][0], "restart", acts[idle][1])
        self.assertEqual(acts[busy], ("skip", "status 'busy'"))

        r = subprocess.run([sys.executable, BIN, "restart"], env=self.env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("restarted claude-tmux " + idle, r.stdout)
        after = self.sessions()
        self.assertEqual(after[idle][1], "2.1.2")                 # same conversation, new binary
        self.assertNotEqual(after[idle][0], before[idle][0])
        self.assertEqual(after[busy], before[busy])               # busy one untouched
        with open(os.path.join(self.home, "stub.log")) as f:
            last = f.read().splitlines()[-1]
        self.assertTrue(last.endswith(f"/2.1.2 --resume {idle} --model opus --name demo0"), last)


if __name__ == "__main__":
    unittest.main()
