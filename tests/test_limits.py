"""Unit tests for tmux-keeper's usage-limit resume. Run: python3 -m unittest discover -s tests -v"""
import importlib.machinery, importlib.util, json, os, tempfile, unittest
from datetime import datetime
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")
loader = importlib.machinery.SourceFileLoader("tmux_keeper", os.path.join(HERE, "..", "bin", "tmux-keeper"))
tk = importlib.util.module_from_spec(importlib.util.spec_from_loader("tmux_keeper", loader))
loader.exec_module(tk)
NY = ZoneInfo("America/New_York")


def lines(name):
    return open(os.path.join(FIX, name)).read().splitlines()


def ny(*a):
    return int(datetime(*a, tzinfo=NY).timestamp())


class Parse(unittest.TestCase):
    ref = ny(2026, 12, 5, 16, 30)  # 4:30 PM ET

    def test_clock_time_with_tz_rolls_to_next_day(self):
        self.assertEqual(tk.parse_reset("You've hit your limit · resets 3pm (America/New_York)", self.ref), ny(2026, 12, 6, 15, 0))

    def test_clock_time_later_today(self):
        self.assertEqual(tk.parse_reset("limit reached, resets at 9:10 PM (America/New_York)", self.ref), ny(2026, 12, 5, 21, 10))

    def test_date_and_time(self):
        self.assertEqual(tk.parse_reset("You've hit your weekly limit · resets Dec 8, 10am (America/New_York)", self.ref), ny(2026, 12, 8, 10, 0))

    def test_legacy_epoch(self):
        self.assertEqual(tk.parse_reset("Claude AI usage limit reached|1738425600", self.ref), 1738425600)

    def test_noon_midnight(self):
        self.assertEqual(tk.parse_reset("resets 12am (America/New_York)", self.ref), ny(2026, 12, 6, 0, 0))
        self.assertEqual(tk.parse_reset("resets 12pm (America/New_York)", self.ref), ny(2026, 12, 6, 12, 0))

    def test_unparsable(self):
        self.assertIsNone(tk.parse_reset("API Error: Rate limit reached", self.ref))


class Detect(unittest.TestCase):
    def test_hit(self):
        h = tk.stalled_on_limit(lines("limit-hit.jsonl"))
        self.assertEqual(h["uuid"], "a2")
        self.assertIn("resets 3pm", h["text"])

    def test_user_moved_on(self):
        self.assertIsNone(tk.stalled_on_limit(lines("limit-then-user.jsonl")))

    def test_ordinary_mention_is_not_a_stall(self):
        self.assertIsNone(tk.stalled_on_limit(lines("normal-assistant.jsonl")))

    def test_empty(self):
        self.assertIsNone(tk.stalled_on_limit([]))


class Schedule(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        tk.LIMITS = os.path.join(self.d, "limit-resume.json")
        tk.NO_LIMIT_RESUME = os.path.join(self.d, "no-limit-resume")
        tk.LIMIT_SKIP = os.path.join(self.d, "skip")
        tk.LIMIT_PROMPT = os.path.join(self.d, "prompt")
        tk.STATE = self.d
        os.environ["TMUX_KEEPER_NOTIFY"] = "/nonexistent"
        self.status = "idle"
        tk.live_claude_by_pane = lambda: {"%3": {"sessionId": "S1", "pid": 1, "name": "infra", "status": self.status}}
        self.sent = []
        self.send = lambda pane, text: self.sent.append((pane, text))
        self.lines = lines("limit-hit.jsonl")
        self.tr = lambda sid: self.lines
        # message written 4:30 PM ET Dec 5 (21:30Z) -> resets 3 PM Dec 6 ET
        self.reset = ny(2026, 12, 6, 15, 0)

    def run_(self, now):
        tk.limits(now=now, send=self.send, transcript=self.tr)
        if not os.path.exists(tk.LIMITS):
            return {}
        with open(tk.LIMITS) as f:
            return json.load(f)

    def test_full_cycle(self):
        st = self.run_(self.reset - 3600)
        self.assertEqual(st["S1"]["resumeAt"], self.reset + 120)
        self.assertEqual(self.sent, [])
        self.run_(self.reset + 60)            # before grace
        self.assertEqual(self.sent, [])
        st = self.run_(self.reset + 130)      # after grace
        self.assertEqual(self.sent, [("%3", tk.DEFAULT_PROMPT)])
        self.assertTrue(st["S1"]["fired"])
        self.run_(self.reset + 400)           # no double fire
        self.assertEqual(len(self.sent), 1)
        self.lines = lines("limit-then-user.jsonl")  # session moved on: state cleared
        self.assertEqual(self.run_(self.reset + 500), {})

    def test_busy_session_waits(self):
        self.run_(self.reset - 10)
        self.status = "busy"
        self.run_(self.reset + 200)
        self.assertEqual(self.sent, [])
        self.status = "idle"
        self.run_(self.reset + 300)
        self.assertEqual(len(self.sent), 1)

    def test_global_opt_out(self):
        open(tk.NO_LIMIT_RESUME, "w").close()
        self.assertEqual(self.run_(self.reset + 500), {})
        self.assertEqual(self.sent, [])

    def test_per_session_skip_by_name(self):
        open(tk.LIMIT_SKIP, "w").write("# comment\ninfra\n")
        self.assertEqual(self.run_(self.reset + 500), {})
        self.assertEqual(self.sent, [])

    def test_custom_prompt(self):
        open(tk.LIMIT_PROMPT, "w").write("go on\n")
        self.run_(self.reset - 1); self.run_(self.reset + 200)
        self.assertEqual(self.sent, [("%3", "go on")])

    def test_unparsable_reset_uses_fallback(self):
        self.lines = [json.dumps({"type": "assistant", "uuid": "x", "isApiErrorMessage": True,
                                  "timestamp": "2026-12-05T21:30:00Z",
                                  "message": {"content": [{"type": "text", "text": "API Error: Rate limit reached"}]}})]
        st = self.run_(1000.0)
        self.assertEqual(st["S1"]["resumeAt"], 1000.0 + tk.LIMIT_FALLBACK)

    def test_gives_up_after_repeated_limit_stops(self):
        now = self.reset - 10
        for i in range(tk.LIMIT_MAX_ATTEMPTS + 1):
            self.lines = [json.dumps({"type": "assistant", "uuid": f"e{i}", "isApiErrorMessage": True,
                                      "timestamp": "2026-12-05T21:30:00Z",
                                      "message": {"content": [{"type": "text", "text": "You've hit your limit · resets 3pm (America/New_York)"}]}})]
            st = self.run_(now); now += 1
        self.assertTrue(st["S1"]["fired"])
        self.assertEqual(st["S1"]["attempts"], tk.LIMIT_MAX_ATTEMPTS + 1)


if __name__ == "__main__":
    unittest.main()
