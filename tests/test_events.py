"""The hook event log: path, writer, reader, summary and the plain-text report."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from bossku import events


def _ts(now: datetime, days_ago: float = 0.0) -> str:
    stamp = now - timedelta(days=days_ago)
    return stamp.strftime("%Y-%m-%dT%H:%M:%S.") + f"{stamp.microsecond // 1000:03d}Z"


NOW = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
PAYLOAD = {"session_id": "s1", "cwd": "C:/Proj/App"}


class EventsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = mock.patch.dict(os.environ, clear=False)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("BOSSKU_EVENTS_FILE", None)
        os.environ.pop("BOSSKU_EVENTS", None)

    def lines(self) -> list[str]:
        return events.events_path(self.home).read_text(encoding="utf-8").splitlines()

    def write_raw(self, *rows: str, name: str = "events.jsonl") -> None:
        folder = self.home / ".bosskuai"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("\n".join(rows) + "\n", encoding="utf-8")


class PathAndKeyTests(EventsTestCase):
    def test_the_path_is_under_the_home_folder_by_default(self) -> None:
        self.assertEqual(events.events_path(self.home), self.home / ".bosskuai" / "events.jsonl")

    def test_the_environment_variable_overrides_the_path(self) -> None:
        with mock.patch.dict(os.environ, {"BOSSKU_EVENTS_FILE": str(self.home / "x.jsonl")}):
            self.assertEqual(events.events_path(self.home), self.home / "x.jsonl")

    def test_an_empty_environment_variable_is_ignored(self) -> None:
        with mock.patch.dict(os.environ, {"BOSSKU_EVENTS_FILE": ""}):
            self.assertEqual(events.events_path(self.home), self.home / ".bosskuai" / "events.jsonl")

    def test_one_folder_written_three_ways_has_one_key(self) -> None:
        keys = {events.project_key(p) for p in ("C:\\Proj\\App", "c:/proj/app/", "C:/Proj/App")}
        self.assertEqual(len(keys), 1)
        self.assertRegex(keys.pop(), r"^[0-9a-f]{12}$")

    def test_another_folder_has_another_key(self) -> None:
        self.assertNotEqual(events.project_key("C:/Proj/App"), events.project_key("C:/Proj/Other"))

    def test_an_empty_project_has_an_empty_key(self) -> None:
        self.assertEqual(events.project_key(""), "")


class LogEventTests(EventsTestCase):
    def test_a_logged_event_has_exactly_the_agreed_fields(self) -> None:
        events.log_event(PAYLOAD, "guard", "deny", home=self.home, rule="rm -rf")
        (line,) = self.lines()
        item = json.loads(line)
        self.assertEqual(set(item), {"v", "ts", "hook", "event", "session", "project", "rule"})
        self.assertEqual((item["v"], item["hook"], item["event"], item["session"], item["rule"]),
                         (1, "guard", "deny", "s1", "rm -rf"))
        self.assertEqual(item["project"], events.project_key("C:/Proj/App"))
        self.assertRegex(item["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")

    def test_a_conversation_id_counts_as_a_session_id(self) -> None:
        events.log_event({"conversation_id": "c9"}, "learn-gate", "ask", home=self.home)
        self.assertEqual(json.loads(self.lines()[0])["session"], "c9")

    def test_a_payload_without_a_session_id_writes_nothing(self) -> None:
        events.log_event({"cwd": "C:/x"}, "guard", "deny", home=self.home)
        events.log_event({"session_id": ""}, "guard", "deny", home=self.home)
        self.assertFalse(events.events_path(self.home).exists())

    def test_each_off_value_writes_nothing(self) -> None:
        for value in ("off", "0", "false", "OFF"):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"BOSSKU_EVENTS": value}):
                events.log_event(PAYLOAD, "guard", "deny", home=self.home)
                self.assertFalse(events.events_path(self.home).exists())

    def test_a_value_that_is_not_json_does_not_raise_or_write(self) -> None:
        events.log_event(PAYLOAD, "guard", "deny", home=self.home, rule=object())
        self.assertFalse(events.events_path(self.home).exists())

    def test_a_bad_payload_type_does_not_raise(self) -> None:
        events.log_event(None, "guard", "deny", home=self.home)  # type: ignore[arg-type]
        events.log_event("text", "guard", "deny", home=self.home)  # type: ignore[arg-type]

    def test_a_target_whose_parent_is_a_file_does_not_raise(self) -> None:
        blocker = self.home / "file"
        blocker.write_text("x", encoding="utf-8")
        with mock.patch.dict(os.environ, {"BOSSKU_EVENTS_FILE": str(blocker / "events.jsonl")}):
            events.log_event(PAYLOAD, "guard", "deny", home=self.home)

    def test_the_folder_is_created_when_missing(self) -> None:
        events.log_event(PAYLOAD, "guard", "ask", home=self.home)
        self.assertTrue((self.home / ".bosskuai").is_dir())

    def test_unicode_is_kept_as_utf8(self) -> None:
        events.log_event(PAYLOAD, "x", "error", home=self.home, message="rosak \u2713 \u4e2d")
        self.assertEqual(json.loads(self.lines()[0])["message"], "rosak \u2713 \u4e2d")

    def test_a_file_over_the_limit_is_rotated_and_the_reader_sees_both(self) -> None:
        old = {"v": 1, "ts": _ts(datetime.now(timezone.utc), 0.001), "hook": "guard", "event": "deny",
               "session": "s", "project": "", "rule": "old"}
        self.write_raw(json.dumps(old) + " " * events.MAX_BYTES)
        events.log_event(PAYLOAD, "guard", "ask", home=self.home, rule="new")
        rotated = events.events_path(self.home).with_name("events.jsonl.1")
        self.assertTrue(rotated.exists())
        self.assertEqual(len(self.lines()), 1)
        found = events.read_events(self.home)
        self.assertEqual([e["rule"] for e in found], ["old", "new"])

    def test_a_second_rotation_replaces_the_older_copy(self) -> None:
        for _ in range(2):
            self.write_raw("x" * (events.MAX_BYTES + 1))
            events.log_event(PAYLOAD, "guard", "ask", home=self.home, rule="r")
        self.assertEqual(len(list((self.home / ".bosskuai").glob("events.jsonl*"))), 2)

    def test_two_threads_appending_200_events_each_leave_400_good_lines(self) -> None:
        def work(name: str) -> None:
            for i in range(200):
                events.log_event(PAYLOAD, "guard", "deny", home=self.home, rule=f"{name}{i}")
        threads = [threading.Thread(target=work, args=(n,)) for n in "ab"]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        lines = self.lines()
        self.assertEqual(len(lines), 400)
        self.assertEqual(len({json.loads(line)["rule"] for line in lines}), 400)


class ReadEventsTests(EventsTestCase):
    def row(self, days_ago: float = 0, project: str = "", **extra) -> str:
        item = {"v": 1, "ts": _ts(NOW, days_ago), "hook": "guard", "event": "deny", "session": "s",
                "project": project, **extra}
        return json.dumps(item)

    def test_a_missing_file_gives_an_empty_list(self) -> None:
        self.assertEqual(events.read_events(self.home, now=NOW), [])

    def test_bad_lines_are_skipped(self) -> None:
        self.write_raw("", "not json", "[1, 2]", '"text"', json.dumps({"hook": "guard"}),
                       json.dumps({"ts": "nonsense"}), json.dumps({"ts": 5}), self.row(rule="ok"))
        found = events.read_events(self.home, now=NOW)
        self.assertEqual([e["rule"] for e in found], ["ok"])

    def test_only_events_inside_the_window_are_kept(self) -> None:
        self.write_raw(self.row(10, rule="old"), self.row(6, rule="in"), self.row(0, rule="now"))
        self.assertEqual([e["rule"] for e in events.read_events(self.home, days=7, now=NOW)], ["in", "now"])

    def test_days_zero_or_less_keeps_everything(self) -> None:
        self.write_raw(self.row(400, rule="a"), self.row(0, rule="b"))
        for days in (0, -3):
            self.assertEqual(len(events.read_events(self.home, days=days, now=NOW)), 2)

    def test_the_project_filter_keeps_only_that_project(self) -> None:
        mine = events.project_key("C:/Proj/App")
        self.write_raw(self.row(project=mine, rule="mine"), self.row(project="other", rule="theirs"))
        found = events.read_events(self.home, project="c:\\proj\\app\\", now=NOW)
        self.assertEqual([e["rule"] for e in found], ["mine"])

    def test_events_come_back_oldest_first_across_both_files(self) -> None:
        self.write_raw(self.row(3, rule="first"), name="events.jsonl.1")
        self.write_raw(self.row(1, rule="third"), self.row(2, rule="second"))
        found = events.read_events(self.home, now=NOW)
        self.assertEqual([e["rule"] for e in found], ["first", "second", "third"])

    def test_an_unreadable_file_gives_an_empty_list(self) -> None:
        (self.home / ".bosskuai" / "events.jsonl").mkdir(parents=True)   # a folder where the file should be
        self.assertEqual(events.read_events(self.home, now=NOW), [])

    def test_recent_errors_counts_error_events_in_the_window(self) -> None:
        now = datetime.now(timezone.utc)
        rows = [{"ts": _ts(now, d), "hook": "guard", "event": e} for d, e in
                ((0.1, "error"), (1, "error"), (1, "deny"), (30, "error"))]
        self.write_raw(*(json.dumps(r) for r in rows))
        self.assertEqual(events.recent_errors(self.home, days=7), 2)
        self.assertEqual(events.recent_errors(self.home, days=0), 3)


def _e(hook: str, event: str, ts: str = "2026-11-30T01:00:00.000Z", **extra) -> dict:
    return {"v": 1, "ts": ts, "hook": hook, "event": event, "session": "s", "project": "", **extra}


class SummarizeTests(unittest.TestCase):
    def test_an_empty_list_gives_zeros(self) -> None:
        s = events.summarize([])
        self.assertEqual((s["events"], s["first"], s["last"]), (0, None, None))
        self.assertEqual(s["stop_gate"]["turns_with_edits"], 0)
        self.assertEqual(s["errors"], {})
        self.assertEqual(s["last_errors"], [])

    def test_every_counter_is_filled(self) -> None:
        evs = [
            _e("stop-gate", "block", "2026-11-30T01:00:00.000Z", kinds=["verify", "security"], failed=True),
            _e("stop-gate", "block", "2026-11-30T02:00:00.000Z", kinds=["review"], empty=True, subagent=True),
            _e("stop-gate", "pass", via="check"),
            _e("stop-gate", "pass", via="statement"),
            _e("stop-gate", "after-block", still=[]),
            _e("stop-gate", "after-block", still=["verify", "review"]),
            _e("verify-gate", "block", kinds=["verify", "paste", "rule"]),
            _e("guard", "deny", rule="b"), _e("guard", "deny", rule="a"), _e("guard", "ask", rule="a"),
            _e("post-edit", "syntax"), _e("post-edit", "slop"), _e("post-edit", "warn", kind="slop"),
            _e("learn-gate", "ask"),
            _e("guard", "error", "2026-11-30T03:00:00.000Z", message="boom"),
            _e("stop-gate", "error", "2026-11-30T05:00:00.000Z", message="m" * 500),
        ]
        s = events.summarize(evs)
        self.assertEqual(s["events"], 16)
        self.assertEqual((s["first"], s["last"]), ("2026-11-30T01:00:00.000Z", "2026-11-30T05:00:00.000Z"))
        stop = s["stop_gate"]
        self.assertEqual((stop["turns_with_edits"], stop["passed"], stop["passed_on_statement"], stop["blocked"]),
                         (4, 2, 1, 2))
        self.assertEqual(stop["by_kind"], {"verify": 1, "security": 1, "review": 1})
        self.assertEqual((stop["failed_check"], stop["empty_run"], stop["subagent_blocks"]), (1, 1, 1))
        self.assertEqual(stop["after_block"], {"seen": 2, "met": 1, "still": {"verify": 1, "security": 0, "review": 1}})
        self.assertEqual(s["verify_gate"]["blocked"], 1)
        self.assertEqual(s["verify_gate"]["by_kind"]["paste"], 1)
        self.assertEqual(s["verify_gate"]["by_kind"]["rule"], 1)
        self.assertEqual(s["guard"], {"deny": 2, "ask": 1, "rules": {"a": 2, "b": 1}})
        self.assertEqual(list(s["guard"]["rules"]), ["a", "b"])
        self.assertEqual(s["post_edit"], {"syntax": 1, "slop": 1, "warn": 1})
        self.assertEqual(s["learn_gate"], {"ask": 1})
        self.assertEqual(s["errors"], {"guard": 1, "stop-gate": 1})
        self.assertEqual([r["hook"] for r in s["last_errors"]], ["stop-gate", "guard"])
        self.assertEqual(len(s["last_errors"][0]["message"]), 200)

    def test_only_the_five_newest_errors_are_listed(self) -> None:
        evs = [_e("guard", "error", f"2026-11-30T0{i}:00:00.000Z", message=str(i)) for i in range(7)]
        s = events.summarize(evs)
        self.assertEqual([r["message"] for r in s["last_errors"]], ["6", "5", "4", "3", "2"])
        self.assertEqual(s["errors"]["guard"], 7)

    def test_wrong_types_and_unknown_names_never_raise(self) -> None:
        evs = [
            _e("stop-gate", "block", kinds="verify", failed="yes", empty=1, subagent=None),
            _e("stop-gate", "after-block", still="verify"),
            _e("stop-gate", "after-block", still=["nope", 5, ["x"]]),
            _e("stop-gate", "pass", via=["statement"]),
            _e("verify-gate", "block", kinds=7),
            _e("guard", "deny", rule=["x"]),
            _e("guard", "error", message=123),
            _e("mystery", "thing"), _e("guard", "mystery"), {"hook": 5, "event": []}, "junk", None,
        ]
        s = events.summarize(evs)
        self.assertEqual(s["events"], 12)
        stop = s["stop_gate"]
        self.assertEqual((stop["blocked"], stop["failed_check"], stop["empty_run"], stop["subagent_blocks"]),
                         (1, 0, 0, 0))
        self.assertEqual(stop["by_kind"], {"verify": 0, "security": 0, "review": 0})
        self.assertEqual(stop["after_block"]["seen"], 1)
        self.assertEqual(stop["after_block"]["met"], 1)
        self.assertEqual(stop["passed"], 1)
        self.assertEqual(stop["passed_on_statement"], 0)
        self.assertEqual(s["guard"], {"deny": 1, "ask": 0, "rules": {}})
        self.assertEqual(s["last_errors"][0]["message"], "")


class RenderTests(EventsTestCase):
    def test_no_events_says_so_and_names_the_switch_and_the_file(self) -> None:
        with mock.patch.dict(os.environ, {"BOSSKU_EVENTS_FILE": str(self.home / "e.jsonl")}):
            text = events.render(events.summarize([]), 7)
        self.assertEqual(len(text.splitlines()), 1)
        self.assertIn("last 7 days", text)
        self.assertIn("BOSSKU_EVENTS=off", text)
        self.assertIn(str(self.home / "e.jsonl"), text)

    def test_a_small_denominator_shows_counts_without_a_percentage(self) -> None:
        evs = [_e("stop-gate", "block", kinds=["verify"], failed=True), _e("stop-gate", "pass", via="statement"),
               _e("stop-gate", "after-block", still=[])]
        text = events.render(events.summarize(evs), 7)
        self.assertNotIn("%", text)
        self.assertIn("Turns that changed code: 2", text)
        self.assertIn("Sent back: 1", text)
        self.assertIn("1 of 1 seen", text)
        self.assertIn("\"not verified\" statement: 1 of 1", text)
        self.assertIn("failed check: 1", text)
        self.assertIn("no tests: 0", text)

    def test_a_large_denominator_shows_a_percentage(self) -> None:
        evs = [_e("stop-gate", "block", kinds=["review"]) for _ in range(2)]
        evs += [_e("stop-gate", "pass", via="check") for _ in range(8)]
        evs += [_e("stop-gate", "after-block", still=[]) for _ in range(4)] + [_e("stop-gate", "after-block", still=["review"])]
        text = events.render(events.summarize(evs), 30)
        self.assertIn("last 30 days", text)
        self.assertIn("Sent back: 2 (20%)", text)
        self.assertIn("4 of 5 seen (80%)", text)
        self.assertRegex(text, r"Still unmet.*review 1")

    def test_other_areas_and_errors_appear_only_when_they_have_data(self) -> None:
        evs = [_e("guard", "deny", rule="rm -rf"), _e("guard", "error", message="boom"), _e("learn-gate", "ask")]
        text = events.render(events.summarize(evs), 7)
        self.assertIn("Guard", text)
        self.assertIn("rm -rf: 1", text)
        self.assertIn("Learn gate", text)
        self.assertIn("boom", text)
        self.assertNotIn("Stop gate", text)
        self.assertNotIn("Verify gate", text)
        self.assertIsNone(re.search(r"[^\x00-\x7f]", text))


if __name__ == "__main__":
    unittest.main()
