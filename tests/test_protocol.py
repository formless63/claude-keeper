"""Tests for claude-mgr protocol 2 (keeper 1.5.0): the `capabilities` verb,
`bootId`/`bootTime` and session `stopIntent` in `status`, the optional
`requestId` on `start` and `codex-start`, and a legacy-client check that
everything a 1.4.x client relies on is unchanged. A fake `claude` (and
`codex`) on the path logs each call and answers from a JSON file; every test
runs the real claude-mgr in a throwaway HOME.
Run: python3 -m unittest discover -s tests -v"""
import importlib.machinery, importlib.util, json, os, re, shutil, subprocess, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MGR = os.path.join(HERE, "..", "bin", "claude-mgr")
with open(os.path.join(HERE, "..", "VERSION")) as _f:
    VERSION = _f.read().strip()

# The verbs, exit codes and status keys of keeper 1.4.1 (what an old client uses).
LEGACY_VERBS = ["status", "stop", "pin", "unpin", "respawn", "remove", "create", "projects", "start", "auth", "git",
                "codex-start", "version", "repos", "sizes", "docker", "sessions", "sessions-index"]
LEGACY_STATUS_KEYS = {"ok", "host", "user", "time", "claudeVersion", "keeperVersion", "projectsDir", "auth",
                      "updates", "codex", "sessions"}
LEGACY_SESSION_KEYS = {"id", "shortId", "sessionId", "kind", "name", "cwd", "status", "turnState", "running", "pid",
                       "pinned", "startedAt", "tmux", "remoteControlUrl", "claudeVersion", "runningVersion",
                       "updatePending"}

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
home = os.environ["HOME"]
db = os.path.join(home, "fake-agents.json")
def load():
    try:
        return json.load(open(db))
    except OSError:
        return []
a = sys.argv[1:]
open(os.path.join(home, "claude-calls"), "a").write(json.dumps(a) + "\n")
if a[:1] == ["--version"]:
    print("2.1.0 (Claude Code)")
elif a[:1] == ["agents"]:
    print(json.dumps(load()))
elif a[:1] == ["--bg"]:
    rows = load()
    short = "%08x" % (0xabc00000 + len(rows))
    rows.append({"id": short, "sessionId": short + "-1111-2222-3333-444444444444", "kind": "background",
                 "name": a[2], "cwd": os.getcwd(), "pid": os.getpid(), "status": "idle", "startedAt": 1000})
    json.dump(rows, open(db, "w"))
    print("backgrounded " + short)
elif a[:1] == ["stop"]:
    rows = load()
    for r in rows:
        if r["id"] == a[1]:
            r["pid"] = None
    json.dump(rows, open(db, "w"))
    print("stopped " + a[1])
elif a[:1] == ["respawn"]:
    print("respawned " + a[1])
elif a[:1] == ["daemon"]:
    sys.exit(1)
'''
FAKE_CODEX = ("#!/bin/sh\necho \"$@\" >> \"$HOME/codex-calls\"\n"
              "if [ \"$1\" = exec ]; then cat > /dev/null; echo '{\"type\":\"thread.started\",\"thread_id\":\"loc-9\"}'; fi\n")

loader = importlib.machinery.SourceFileLoader("claude_mgr", MGR)
mgr_mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("claude_mgr", loader))
loader.exec_module(mgr_mod)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="proto-")
        self.home = os.path.join(self.tmp, "home")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.home)
        os.makedirs(self.bin)
        self.fake("claude", FAKE_CLAUDE)
        self.env = {"HOME": self.home, "PATH": self.bin + ":/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.proj = os.path.join(self.home, "code", "app")
        os.makedirs(self.proj)
        self.state = os.path.join(self.home, ".local", "state", "claude-keeper")
        with open(os.path.join(self.home, ".claude.json"), "w") as f:
            json.dump({"projects": {}}, f)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake(self, name, text):
        p = os.path.join(self.bin, name)
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, 0o755)

    def call(self, args, req=None, expect=0, forced=None):
        env = dict(self.env)
        if forced is not None:
            env["SSH_ORIGINAL_COMMAND"] = forced
        p = subprocess.run([MGR] + args, env=env, input=(json.dumps(req).encode() if req is not None else b""),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        self.assertEqual(p.returncode, expect, p.stdout.decode() + p.stderr.decode())
        return json.loads(p.stdout)

    def agents(self, rows):
        with open(os.path.join(self.home, "fake-agents.json"), "w") as f:
            json.dump(rows, f)

    def calls(self, name="claude-calls"):
        try:
            with open(os.path.join(self.home, name)) as f:
                return [l.strip() for l in f]
        except OSError:
            return []

    def bg_starts(self):
        return [c for c in self.calls() if c.startswith('["--bg"')]


class Capabilities(Base):
    def test_shape(self):
        d = self.call(["capabilities"])
        self.assertEqual((d["ok"], d["protocol"], d["keeperVersion"]), (True, 2, VERSION))
        self.assertIs(type(d["protocol"]), int)
        self.assertEqual(d["providers"], {"claude": True, "codex": False})
        self.assertEqual(d["verbs"], list(mgr_mod.VERBS))
        for v in LEGACY_VERBS + ["capabilities"]:
            self.assertIn(v, d["verbs"])
        self.assertEqual(len(d["verbs"]), len(set(d["verbs"])))
        self.assertEqual(d["limits"]["maxPromptChars"], 8000)
        self.assertIn("request-id", d["features"])

    def test_codex_provider_follows_the_binary(self):
        self.fake("codex", FAKE_CODEX)
        self.assertEqual(self.call(["capabilities"])["providers"], {"claude": True, "codex": True})

    def test_forced_command(self):
        d = self.call([], forced="claude-mgr capabilities")
        self.assertEqual(d["protocol"], 2)
        self.assertEqual(self.call([], forced="capabilities")["verbs"], d["verbs"])
        self.call([], forced="capabilities; id", expect=2)
        self.call([], forced="capabilities now", expect=2)
        self.call(["capabilities", "extra"], expect=2)

    def test_unknown_verb_is_exit_2_usage(self):
        d = self.call(["frobnicate"], expect=2)
        self.assertFalse(d["ok"])
        self.assertTrue(d["error"].startswith("usage:"))


class Boot(Base):
    def test_status_has_boot_fields(self):
        d = self.call(["status"])
        if os.path.exists("/proc/sys/kernel/random/boot_id"):
            with open("/proc/sys/kernel/random/boot_id") as f:
                self.assertEqual(d["bootId"], f.read().strip())
            self.assertRegex(d["bootTime"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            self.assertEqual(self.call(["status"])["bootId"], d["bootId"])
        else:
            self.assertEqual((d["bootId"], d["bootTime"]), (None, None))

    def test_missing_sources_are_null_not_errors(self):
        old = mgr_mod.BOOT_ID_FILE, mgr_mod.PROC_STAT
        try:
            mgr_mod.BOOT_ID_FILE = mgr_mod.PROC_STAT = os.path.join(self.tmp, "nope")
            self.assertEqual(mgr_mod.boot_info(), (None, None))
            junk = os.path.join(self.tmp, "stat")
            with open(junk, "w") as f:
                f.write("cpu 1 2 3\nbtime notanumber\n")
            mgr_mod.PROC_STAT = junk
            self.assertEqual(mgr_mod.boot_info(), (None, None))
            with open(junk, "w") as f:
                f.write("btime 1700000000\n")
            self.assertEqual(mgr_mod.boot_info()[1], "2023-11-14T22:13:20Z")
        finally:
            mgr_mod.BOOT_ID_FILE, mgr_mod.PROC_STAT = old


class StopIntent(Base):
    def row(self, d, short):
        return [s for s in d["sessions"] if s["shortId"] == short][0]

    def test_running_stopped_by_us_and_unknown(self):
        sid = "-1111-2222-3333-444444444444"
        base = {"kind": "background", "cwd": self.proj, "status": "idle", "startedAt": 1000}
        self.agents([dict(base, id="aaaa0001", sessionId="aaaa0001" + sid, name="live", pid=os.getpid()),
                     dict(base, id="aaaa0002", sessionId="aaaa0002" + sid, name="dead", pid=None)])
        d = self.call(["status"])
        self.assertIs(self.row(d, "aaaa0001")["stopIntent"], False)
        self.assertIsNone(self.row(d, "aaaa0002")["stopIntent"])   # stopped, keeper does not know why
        self.assertEqual(self.call(["stop", "aaaa0002"])["result"], "already stopped")
        self.assertIs(self.row(self.call(["status"]), "aaaa0002")["stopIntent"], True)
        self.assertEqual(oct(os.stat(os.path.join(self.state, "stops.json")).st_mode & 0o777), "0o600")

    def test_stop_verb_then_respawn_clears_it(self):
        self.call(["start"], {"path": self.proj, "name": "job"})
        short = self.call(["status"])["sessions"][0]["shortId"]
        self.assertIs(self.row(self.call(["status"]), short)["stopIntent"], False)
        self.call(["stop", short])
        d = self.call(["status"])
        self.assertEqual((self.row(d, short)["running"], self.row(d, short)["stopIntent"]), (False, True))
        self.call(["respawn", short])
        self.assertIsNone(self.row(self.call(["status"]), short)["stopIntent"])

    def test_restart_after_the_stop_is_not_intent(self):
        sid = "aaaa0003-1111-2222-3333-444444444444"
        self.agents([{"id": "aaaa0003", "sessionId": sid, "kind": "background", "name": "x", "cwd": self.proj,
                      "pid": None, "status": "idle", "startedAt": 1000}])
        self.call(["stop", "aaaa0003"])
        self.agents([{"id": "aaaa0003", "sessionId": sid, "kind": "background", "name": "x", "cwd": self.proj,
                      "pid": None, "status": "idle", "startedAt": int(time.time() * 1000) + 60000}])
        self.assertIsNone(self.row(self.call(["status"]), "aaaa0003")["stopIntent"])


class RequestId(Base):
    def start(self, rid=None, **kw):
        req = {"path": self.proj, "name": "job"}
        if rid:
            req["requestId"] = rid
        req.update(kw)
        return self.call(["start"], req, expect=kw.pop("expect", 0))

    def record_files(self):
        d = os.path.join(self.state, "requests")
        return [os.path.join(d, n) for n in sorted(os.listdir(d))] if os.path.isdir(d) else []

    def test_replay_does_not_start_again(self):
        first = self.start("req-0000-0001")
        self.assertEqual((first["ok"], first["replayed"], first["requestId"]), (True, False, "req-0000-0001"))
        self.assertEqual(len(self.bg_starts()), 1)
        again = self.start("req-0000-0001")
        self.assertEqual(again, dict(first, replayed=True))
        self.assertEqual(len(self.bg_starts()), 1)
        other = self.start("req-0000-0002")
        self.assertNotEqual(other["id"], first["id"])
        self.assertEqual(len(self.bg_starts()), 2)

    def test_replay_returns_the_stored_result_even_if_the_request_differs(self):
        first = self.start("req-0000-0001", name="job")
        again = self.start("req-0000-0001", name="other")
        self.assertEqual((again["id"], again["name"], again["replayed"]), (first["id"], "job", True))
        self.assertEqual(len(self.bg_starts()), 1)

    def test_store_is_private(self):
        self.start("req-0000-0001")
        files = self.record_files()
        self.assertEqual(len(files), 1)
        self.assertEqual(oct(os.stat(files[0]).st_mode & 0o777), "0o600")
        self.assertEqual(oct(os.stat(os.path.dirname(files[0])).st_mode & 0o777), "0o700")

    def test_no_request_id_behaves_as_before(self):
        a, b = self.start(), self.start()
        self.assertEqual(set(a), {"ok", "path", "id", "name", "pinned"})
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(len(self.bg_starts()), 2)
        self.assertEqual(self.record_files(), [])

    def test_failure_is_not_stored_so_a_retry_runs(self):
        d = self.call(["start"], {"path": os.path.join(self.home, "nope"), "requestId": "req-0000-0001"}, expect=1)
        self.assertFalse(d["ok"])
        self.assertEqual(self.record_files(), [])
        ok = self.start("req-0000-0001")
        self.assertEqual((ok["ok"], ok["replayed"]), (True, False))

    def test_bad_request_id_is_usage_error(self):
        for bad in ("short", "has space 123", "x" * 129, 12345678, ["req-0000-0001"]):
            d = self.call(["start"], {"path": self.proj, "requestId": bad}, expect=2)
            self.assertIn("requestId", d["error"])
        self.assertEqual(self.bg_starts(), [])

    def test_records_expire_after_24_hours(self):
        self.start("req-0000-0001")
        (f,) = self.record_files()
        old = time.time() - 25 * 3600
        os.utime(f, (old, old))
        again = self.start("req-0000-0001")
        self.assertEqual(again["replayed"], False)
        self.assertEqual(len(self.bg_starts()), 2)
        old = time.time() - 23 * 3600   # still inside the window: replayed
        (f,) = self.record_files()
        os.utime(f, (old, old))
        self.assertTrue(self.start("req-0000-0001")["replayed"])
        self.assertEqual(len(self.bg_starts()), 2)

    def test_prune_removes_old_records_of_other_ids(self):
        self.start("req-0000-0001")
        (f,) = self.record_files()
        old = time.time() - 26 * 3600
        os.utime(f, (old, old))
        self.start("req-0000-0002")
        self.assertEqual(len(self.record_files()), 1)
        self.assertNotIn(f, self.record_files())

    def test_call_in_progress_is_refused_until_stale(self):
        self.start("req-0000-0001")
        (f,) = self.record_files()
        with open(f, "w") as fh:
            json.dump({"state": "pending", "verb": "start", "createdAt": int(time.time())}, fh)
        d = self.call(["start"], {"path": self.proj, "requestId": "req-0000-0001"}, expect=1)
        self.assertEqual((d["ok"], d["inProgress"]), (False, True))
        self.assertEqual(len(self.bg_starts()), 1)
        old = time.time() - 600   # the earlier call died
        os.utime(f, (old, old))
        self.assertFalse(self.start("req-0000-0001")["replayed"])
        self.assertEqual(len(self.bg_starts()), 2)

    def test_codex_start_replays_too(self):
        self.fake("codex", FAKE_CODEX)
        req = {"path": self.proj, "prompt": "hello", "requestId": "req-codex-0001"}
        first = self.call(["codex-start"], req)
        self.assertEqual((first["threadId"], first["replayed"]), ("loc-9", False))
        again = self.call(["codex-start"], req)
        self.assertEqual(again, dict(first, replayed=True))
        self.assertEqual(len([c for c in self.calls("codex-calls") if c.startswith("exec")]), 1)
        # the same id on another verb is a different request
        self.assertFalse(self.start("req-codex-0001")["replayed"])

    def test_forced_command_start_with_request_id(self):
        req = {"path": self.proj, "requestId": "req-0000-0009"}
        a = self.call([], req, forced="claude-mgr start")
        b = self.call([], req, forced="start")
        self.assertEqual((a["replayed"], b["replayed"], b["id"]), (False, True, a["id"]))


class LegacyClient(Base):
    """What a keeper 1.4.x client does must still work, byte for byte where it matters."""

    def test_status_keeps_every_old_key(self):
        sid = "-1111-2222-3333-444444444444"
        self.agents([{"id": "aaaa0001", "sessionId": "aaaa0001" + sid, "kind": "background", "name": "n",
                      "cwd": self.proj, "pid": None, "status": "idle", "startedAt": 5}])
        d = self.call(["status"])
        self.assertTrue(LEGACY_STATUS_KEYS <= set(d), LEGACY_STATUS_KEYS - set(d))
        self.assertEqual(set(d) - LEGACY_STATUS_KEYS, {"bootId", "bootTime"})
        s = d["sessions"][0]
        self.assertTrue(LEGACY_SESSION_KEYS <= set(s))
        self.assertEqual(set(s) - LEGACY_SESSION_KEYS, {"stopIntent"})
        self.assertEqual((s["id"], s["shortId"], s["status"], s["running"], s["pinned"]),
                         ("aaaa0001", "aaaa0001", "stopped", False, False))

    def test_legacy_verbs_still_accepted_in_order(self):
        verbs = list(mgr_mod.VERBS)
        self.assertEqual([v for v in verbs if v in LEGACY_VERBS], [v for v in LEGACY_VERBS if v in verbs])
        self.assertEqual(set(LEGACY_VERBS) - set(verbs), set())
        self.assertEqual(set(verbs) - set(LEGACY_VERBS), {"capabilities"})

    def test_exit_codes_unchanged(self):
        self.call(["status"], expect=0)
        self.call([], expect=2)
        self.call(["nope"], expect=2)
        self.call(["stop"], expect=2)                          # wrong argument count
        self.call(["status", "x"], expect=2)
        self.assertEqual(self.call(["stop", "../x"], expect=1)["error"], "bad session id")
        self.assertEqual(self.call(["stop", "aaaaaaaa"], expect=1)["error"], "no such session")
        self.call([], forced="stop x; id", expect=2)           # wrong argument count, never a shell
        self.call(["start"], {"path": "/etc"}, expect=1)
        self.call(["codex-start"], {"path": self.proj, "prompt": ""}, expect=2)

    def test_start_without_request_id_reply_is_the_old_one(self):
        d = self.call(["start"], {"path": self.proj, "name": "job", "prompt": "hi"})
        self.assertEqual(d, {"ok": True, "path": os.path.realpath(self.proj), "id": d["id"], "name": "job",
                             "pinned": True})
        self.assertEqual(self.bg_starts(), ['["--bg", "--name", "job", "hi"]'])

    def test_passthrough_verbs_still_reach_repo_scan(self):
        d = self.call(["version"], {})
        self.assertEqual((d["ok"], d["scanner"]), (True, "repo-scan"))

    def test_unknown_stdin_keys_are_ignored(self):
        d = self.call(["start"], {"path": self.proj, "name": "job", "someFutureKey": 1})
        self.assertTrue(d["ok"])


if __name__ == "__main__":
    unittest.main()
