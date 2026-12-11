"""Tests for keeper-update's safety invariant: a session is restarted only when it
is on an older version and every idle check passed; busy or unknown means skip.
Run: python3 -m unittest discover -s tests -v"""
import importlib.machinery, importlib.util, json, os, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
loader = importlib.machinery.SourceFileLoader("keeper_update", os.path.join(HERE, "..", "bin", "keeper-update"))
ku = importlib.util.module_from_spec(importlib.util.spec_from_loader("keeper_update", loader))
loader.exec_module(ku)

NOW = 1_800_000_000.0
IDLE = ku.IDLE_SECS


def bg(**kw):
    """An idle background session on an old version: the one case that restarts."""
    c = {"kind": "claude-bg", "id": "1a2b3c4d", "running": "2.1.332", "installed": "2.1.346",
         "status": "idle", "state": "blocked", "turn": "closed", "lastActivity": NOW - IDLE - 60,
         "workChildren": []}
    c.update(kw)
    return c


def pane(**kw):
    p = {"pane": "%1", "shellParent": True, "cwdMatch": True, "dead": False, "inMode": False,
         "lastKey": None, "busyHint": False, "dialog": False, "composer": "empty", "shellCwd": "/x"}
    p.update(kw)
    return p


def tmux_session(pane_kw=None, **kw):
    c = bg(kind="claude-tmux", id="S1", status="idle", pane=pane(**(pane_kw or {})))
    del c["state"]
    c.update(kw)
    return c


class Versions(unittest.TestCase):
    def test_order(self):
        self.assertTrue(ku.is_older("2.1.332", "2.1.346"))
        self.assertTrue(ku.is_older("2.1.99", "2.1.100"))           # numeric, not string order
        self.assertTrue(ku.is_older("0.172.0-x86_64-unknown-linux-musl", "0.174.0"))
        self.assertTrue(ku.is_older("0.178.0-alpha.2", "0.178.0"))
        self.assertTrue(ku.is_older("0.178.0-alpha.2", "0.178.0-beta"))

    def test_same_or_newer_is_not_older(self):
        self.assertFalse(ku.is_older("2.1.346", "2.1.346"))
        self.assertFalse(ku.is_older("2.1.347", "2.1.346"))
        self.assertFalse(ku.is_older("0.174.0-x86_64-unknown-linux-musl", "0.174.0"))

    def test_unknown(self):
        self.assertIsNone(ku.is_older(None, "2.1.346"))
        self.assertIsNone(ku.is_older("2.1.346", None))
        self.assertIsNone(ku.is_older("claude", "2.1.346"))
        self.assertIsNone(ku.is_older("2.1", "2.1.346"))


class Decide(unittest.TestCase):
    def check(self, c, action):
        got, why = ku.decide(c, NOW)
        self.assertEqual(got, action, why)
        return why

    def test_idle_outdated_restarts(self):
        self.check(bg(), "restart")
        self.check(tmux_session(), "restart")

    def test_current_or_newer_left_alone(self):
        self.check(bg(running="2.1.346"), "current")
        self.check(bg(running="2.1.347"), "current")

    def test_unknown_version_skips(self):
        self.check(bg(running=None), "skip")
        self.check(bg(installed=None), "skip")

    def test_busy_status_skips(self):
        self.check(bg(status="busy"), "skip")
        self.check(bg(status=None), "skip")
        self.check(bg(status="something-new"), "skip")
        self.check(bg(state="working"), "skip")
        self.check(bg(state="needs_permission"), "skip")

    def test_turn_not_closed_skips(self):
        self.check(bg(turn="open"), "skip")
        self.check(bg(turn="unknown"), "skip")
        c = bg(); del c["turn"]
        self.check(c, "skip")

    def test_recent_activity_skips(self):
        self.check(bg(lastActivity=NOW - IDLE + 30), "skip")
        self.check(bg(lastActivity=None), "skip")
        self.check(bg(lastActivity="yesterday"), "skip")

    def test_threshold_is_twenty_minutes(self):
        self.assertEqual(IDLE, 1200)
        self.check(bg(lastActivity=NOW - 1199), "skip")
        self.check(bg(lastActivity=NOW - 1201), "restart")

    def test_children_skip(self):
        self.check(bg(workChildren=["bash (pid 9, started 2 min ago)"]), "skip")
        self.check(bg(workChildren=None), "skip")
        c = bg(); del c["workChildren"]
        self.check(c, "skip")

    def test_opt_outs(self):
        self.check(bg(optedOut=True), "skip")
        self.check(bg(limitPending=True), "skip")
        self.check(bg(unsupported="managed daemon"), "skip")

    def test_pane_checks(self):
        self.check(tmux_session(pane=None), "skip")
        for kw in ({"shellParent": False}, {"cwdMatch": False}, {"dead": True}, {"inMode": True},
                   {"lastKey": NOW - 60}, {"busyHint": True}, {"dialog": True},
                   {"composer": "draft"}, {"composer": "unknown"}, {"composer": None}):
            self.check(tmux_session(pane_kw=kw), "skip")
        self.check(tmux_session(pane_kw={"lastKey": NOW - IDLE - 5}), "restart")

    def test_codex_server_has_no_status(self):
        c = bg(kind="codex-app-server", running="0.172.0", installed="0.174.0")
        del c["status"], c["state"]
        self.check(c, "restart")
        self.check(dict(c, turn="open"), "skip")


class Children(unittest.TestCase):
    def proc(self, comm, age, argv=None, state="S"):
        return {"pid": 2, "ppid": 1, "comm": comm, "state": state, "start": NOW - age, "argv": argv or [comm]}

    def test_long_lived_mcp_server_is_not_work(self):
        self.assertFalse(ku.is_work_child(self.proc("mcp-server", 86400, ["/usr/bin/mcp-server", "--stdio"]), NOW))
        self.assertFalse(ku.is_work_child(self.proc("codex-code-mode", 86400), NOW))

    def test_shells_sandboxes_and_new_processes_are_work(self):
        self.assertTrue(ku.is_work_child(self.proc("bash", 86400), NOW))
        self.assertTrue(ku.is_work_child(self.proc("bwrap", 86400), NOW))
        self.assertTrue(ku.is_work_child(self.proc("codex-linux-san", 86400), NOW))
        self.assertTrue(ku.is_work_child(self.proc("node", 60), NOW))
        self.assertTrue(ku.is_work_child(self.proc("x", 86400, ["/bin/x", "/home/u/.claude/shell-snapshots/s.sh"]), NOW))

    def test_zombie_is_not_work(self):
        self.assertFalse(ku.is_work_child(self.proc("bash", 5, state="Z"), NOW))

    def test_work_children_only_direct(self):
        t = {1: self.proc("claude", 9999), 2: self.proc("bash", 10)}
        t[1].update(pid=1, ppid=0)
        self.assertEqual(len(ku.work_children(1, t, NOW)), 1)
        self.assertEqual(ku.work_children(2, t, NOW), [])


def jl(*entries):
    return [json.dumps(e) for e in entries]


class ClaudeTurn(unittest.TestCase):
    def test_closed_after_turn_duration(self):
        self.assertEqual(ku.claude_turn(jl(
            {"type": "user", "message": {"content": "hi"}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}},
            {"type": "system", "subtype": "stop_hook_summary"},
            {"type": "system", "subtype": "turn_duration"},
            {"type": "artifact-autoreact-ledger"})), "closed")

    def test_open_while_tool_runs_or_prompt_pending(self):
        self.assertEqual(ku.claude_turn(jl(
            {"type": "user", "message": {"content": "hi"}})), "open")
        self.assertEqual(ku.claude_turn(jl(
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}})), "open")
        self.assertEqual(ku.claude_turn(jl(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "message": {"content": [{"type": "tool_result"}]}})), "open")
        self.assertEqual(ku.claude_turn(jl({"type": "system", "subtype": "api_error"})), "open")

    def test_assistant_text_without_turn_end_is_open(self):
        # streamed blocks are written one by one; only turn_duration ends a turn
        self.assertEqual(ku.claude_turn(jl(
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "part"}]}})), "open")

    def test_idle_compaction_and_interrupt_are_closed(self):
        self.assertEqual(ku.claude_turn(jl(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "system", "subtype": "compact_boundary"},
            {"type": "user", "isCompactSummary": True, "message": {"content": "This session is being continued"}},
            {"type": "system", "subtype": "informational"})), "closed")
        self.assertEqual(ku.claude_turn(jl(
            {"type": "user", "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}})), "closed")
        self.assertEqual(ku.claude_turn(jl(
            {"type": "assistant", "isApiErrorMessage": True, "message": {"content": [{"type": "text", "text": "limit"}]}})), "closed")

    def test_sidechain_ignored_and_empty_unknown(self):
        self.assertEqual(ku.claude_turn(jl(
            {"type": "system", "subtype": "turn_duration"},
            {"type": "user", "isSidechain": True, "message": {"content": "sub"}})), "closed")
        self.assertEqual(ku.claude_turn([]), "unknown")
        self.assertEqual(ku.claude_turn(["not json"]), "unknown")


class CodexTurn(unittest.TestCase):
    def ev(self, t):
        return {"type": "event_msg", "payload": {"type": t}}

    def test_states(self):
        self.assertEqual(ku.codex_turn(jl(self.ev("task_started"), {"type": "response_item"})), "open")
        self.assertEqual(ku.codex_turn(jl(self.ev("task_started"), self.ev("task_complete"))), "closed")
        self.assertEqual(ku.codex_turn(jl(self.ev("task_started"), self.ev("turn_aborted"))), "closed")
        self.assertEqual(ku.codex_turn(jl(self.ev("task_complete"), self.ev("task_started"))), "open")

    def test_no_task_events(self):
        self.assertEqual(ku.codex_turn(jl({"type": "session_meta"})), "closed")
        self.assertEqual(ku.codex_turn(jl({"type": "session_meta"}), truncated=True), "unknown")


# Screens as `tmux capture-pane -p -e` returns them (Claude Code 2.1.323).
RULE = "\x1b[38;5;244m" + "─" * 40
FOOT = "\x1b[39m  \x1b[38;5;246mOpus 5.5 \x1b[2m·\x1b[0m\x1b[38;5;246m app\x1b[39m"
PLACEHOLDER = [RULE, "\x1b[39m❯\xa0\x1b[2mfix the failing test\x1b[0m", RULE, FOOT]
DRAFT = [RULE, "\x1b[39m❯\xa0half a sentence I am typing", RULE, FOOT]
TRUECOLOR_DRAFT = [RULE, "\x1b[39m❯\xa0\x1b[38;2;200;200;200mtyped text\x1b[39m", RULE, FOOT]
EMPTY = [RULE, "\x1b[39m❯\xa0", RULE, FOOT]
DIALOG = ["  Do you want to proceed?", "\x1b[39m❯ 1. Yes", "  2. No", "", "  Esc to cancel", RULE, FOOT]


class Screen(unittest.TestCase):
    def facts(self, lines):
        return ku.screen_facts("\n".join(lines), ("❯", ">"))

    def test_placeholder_is_empty(self):
        self.assertEqual(self.facts(PLACEHOLDER)["composer"], "empty")
        self.assertEqual(self.facts(EMPTY)["composer"], "empty")

    def test_draft_detected(self):
        self.assertEqual(self.facts(DRAFT)["composer"], "draft")
        # 38;2;r;g;b colour arguments must not be read as SGR 2 (faint)
        self.assertEqual(self.facts(TRUECOLOR_DRAFT)["composer"], "draft")

    def test_dialog_and_busy(self):
        f = self.facts(DIALOG)
        self.assertTrue(f["dialog"])
        self.assertNotEqual(f["composer"], "empty")
        self.assertTrue(self.facts(PLACEHOLDER + ["  ✻ Working… (esc to interrupt)"])["busyHint"])
        self.assertFalse(self.facts(PLACEHOLDER)["busyHint"])

    def test_no_prompt_visible(self):
        self.assertEqual(self.facts(["some output", "more output"])["composer"], "unknown")


class CodexArgs(unittest.TestCase):
    def test_resume_id_and_flags_kept(self):
        tid, keep, problem = ku.codex_tui_args(["codex", "-m", "gpt-x", "resume", "01a26312-bb1a-7bd3-ab20-bc676987e32e",
                                                "--search", "-c", "a=b"])
        self.assertEqual(tid, "01a26312-bb1a-7bd3-ab20-bc676987e32e")
        self.assertEqual(keep, ["-m", "gpt-x", "--search", "-c", "a=b"])
        self.assertIsNone(problem)

    def test_prompt_dropped(self):
        tid, keep, problem = ku.codex_tui_args(["codex", "--model=gpt-x", "fix the tests"])
        self.assertIsNone(tid)
        self.assertEqual(keep, ["--model=gpt-x"])

    def test_not_tui(self):
        self.assertIn("not the interactive TUI",
                      ku.codex_tui_args(["codex", "-c", "features.x=true", "app-server", "--listen", "unix://"])[2])
        self.assertIsNotNone(ku.codex_tui_args(["codex", "-i", "a.png", "b.png", "go"])[2])


class Prune(unittest.TestCase):
    def test_claude_keeps_current_newest_and_in_use(self):
        root = os.path.realpath(ku.CLAUDE_VERSIONS)
        vs = ["2.1.323", "2.1.332", "2.1.337", "2.1.340", "2.1.345", "2.1.346", "notes.txt"]
        used = {os.path.join(root, "2.1.323"), os.path.join(root, "2.1.337")}
        self.assertEqual(ku.prune_claude_plan(vs, "2.1.340", used), ["2.1.332"])

    def test_codex_keeps_current_previous_and_in_use(self):
        root = os.path.realpath(ku.CODEX_RELEASES)
        rs = ["0.159.2-x", "0.172.0-x", "0.174.0-x", "0.177.1-x", ".staging.1"]
        used = {os.path.join(root, "0.159.2-x", "bin", "codex")}
        self.assertEqual(ku.prune_codex_plan(rs, "0.177.1-x", "0.174.0-x", used), ["0.172.0-x"])


if __name__ == "__main__":
    unittest.main()
