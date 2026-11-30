"""The checks that came from the harness article: an empty test run and a print-only one-liner are no proof, the new
commands (`review-packet`, `stats`, `cite-check`) work from the command line, and the event log written by the Node
hooks reads back in Python. Every test uses temp folders; nothing here touches the real home or the real log."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from bossku.cli import main
from bossku.doctor import GATE_SWITCHES, format_doctor_success
from bossku.events import project_key, read_events, render, summarize
from bossku.evidence import summarize as evidence
from bossku.gate import EMPTY_RUN, _is_check, _trivial_run, decide

ROOT = Path(__file__).resolve().parents[1]
NODE = unittest.skipUnless(shutil.which("node"), "node is not on PATH")
GIT = unittest.skipUnless(shutil.which("git"), "git is not installed")


def use(name, id, **args):
    return json.dumps({"type": "assistant", "timestamp": "2026-01-01T00:00:01Z",
                       "message": {"content": [{"type": "tool_use", "id": id, "name": name, "input": args}]}})


def result(id, content="ok", is_error=False):
    return json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": id, "content": content, "is_error": is_error}]}})


def prompt(text):
    return json.dumps({"type": "user", "message": {"role": "user", "content": text}})


def run_main(*argv, stdin=""):
    """(exit code, stdout) of `bossku <argv>`."""
    out = io.StringIO()
    with mock.patch("sys.stdin", io.StringIO(stdin)), contextlib.redirect_stdout(out):
        code = main(list(argv))
    return code, out.getvalue()


# The same inputs as "stop gate: a test run that collected nothing..." in tests/hooks.test.mjs.
EMPTY_RUNS = [
    ("python -m unittest discover -s nothing", "\n-----\nRan 0 tests in 0.000s\n\nOK\n"),
    ("pytest -k nope", "collected 0 items\n\n============ no tests ran in 0.01s ============"),
    ("npx mocha missing/", "\n\n  0 passing (1ms)\n"),
    ("npx jest --passWithNoTests x", "No tests found, exiting with code 0"),
    ("npx vitest run --passWithNoTests", "No test files found, exiting with code 0\r\n"),
    ("node --test nothing/", "\u2139 tests 0\r\n\u2139 suites 0\r\n\u2139 pass 0\r\n"),
    ("phpunit --filter Nope", "No tests executed!"),
]
REAL_RUNS = [
    ("python -m unittest", "Ran 12 tests in 0.300s\n\nOK"),
    ("pytest", "collected 10 items\n10 passed in 0.2s"),
    ("npx mocha", "  10 passing (12ms)"),
    ("cargo test", "running 0 tests\n\ntest result: ok. 0 passed\n\nrunning 3 tests\ntest result: ok. 3 passed"),
    ("go test ./...", "?   \texample.com/x\t[no test files]\nok  \texample.com/y\t0.2s"),
    ("node --test", "\u2139 tests 104\n\u2139 pass 103"),
    ("npm test", "Ran 0 tests\n" + "x" * 5000),   # only the end of the output is read
    # one package of a monorepo has no tests, another ran 41: the run as a whole is real
    ("npx jest", "No tests found, exiting with code 0\n\nTests:       41 passed, 41 total"),
    ("npx mocha -r pkg/a -r pkg/b", "  0 passing (1ms)\n\n  12 passing (30ms)"),
    ("pytest", "collected 0 items\n\ncollected 7 items\n7 passed in 0.1s"),
    # the words in a linter's or a build's output are not a test run at all
    ("npx eslint .", "src/a.test.js  1:1  warning  No tests found in this file"),
    ("npm run build", "0 passing checks skipped\nbuilt in 2s"),
]
# The same inputs as "stop gate: a one-liner that only prints a literal..." in tests/hooks.test.mjs.
TRIVIAL = ['python -c "print(1)"', "python -c 'print(\"ok\")'", 'python3 -c "pass"', "node -e \"console.log('done')\"",
           'node -e "console.log(1 + 1)"', 'py -c ""', "ruby -e \"puts 'ok'\"", 'C:/Python312/python.exe -c "print(42)"']
NOT_TRIVIAL = ['python -c "import app; print(app.total([1]))"', 'python -c "print(app.total([1]))"',
               "node -e \"require('./a.js')\"", "python check.py", 'python -c "print(1)" && npm test',
               "python - <<'E'\nprint(1)\nE"]


class EmptyRunTests(unittest.TestCase):
    def state(self, command, output):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            path.write_text("\n".join([prompt("fix"), use("Edit", "e1", file_path="a.py"), result("e1"),
                                       use("Bash", "b1", command=command), result("b1", output)]), encoding="utf-8")
            return evidence(str(path))

    def test_a_run_that_collected_nothing_is_an_empty_verification(self):
        for command, output in EMPTY_RUNS:
            with self.subTest(command=command):
                got = self.state(command, output)
                self.assertEqual(got["state"], "empty_verification")
                self.assertEqual(got["checks"][-1]["ok"], "no_tests")

    def test_a_real_run_or_a_per_package_zero_is_still_verified(self):
        for command, output in REAL_RUNS:
            with self.subTest(command=command):
                self.assertEqual(self.state(command, output)["state"], "verified")

    def test_the_last_check_decides_and_the_reminder_names_the_command(self):
        empty = [prompt("fix"), use("Edit", "e1", file_path="a.py"), use("Bash", "b1", command="pytest -k nope"),
                 result("b1", "collected 0 items")]
        kind, reason = decide(empty, ".")
        self.assertEqual(kind, "verify")
        self.assertIn("you ran `pytest -k nope` after your last change and it ran no tests", reason)
        self.assertTrue(reason.startswith("BosskuAI verify gate: you "))   # the marker that counts the reminder
        rerun = empty + [use("Bash", "b2", command="pytest"), result("b2", "3 passed")]
        self.assertEqual(decide(rerun, ".")[0], "security")   # the run is settled: the next reminder is another kind

    def test_an_error_result_is_a_failure_not_an_empty_run(self):
        lines = [prompt("fix"), use("Edit", "e1", file_path="a.py"), use("Bash", "b1", command="pytest -k nope"),
                 result("b1", "collected 0 items\nno tests ran", is_error=True)]
        self.assertIn("and it failed", decide(lines, ".")[1])

    def test_the_patterns_match_the_node_gate(self):
        text = (ROOT / "hooks" / "stop-gate.mjs").read_text(encoding="utf-8")
        for phrase in ("Ran 0 tests", "collected 0 items", "no tests ran", "No tests found", "No test files found",
                       "No tests executed", "0 passing"):
            self.assertIn(phrase, text)
            self.assertIn(phrase, EMPTY_RUN.pattern)


class TrivialRunTests(unittest.TestCase):
    def test_a_one_liner_that_only_prints_a_literal_is_not_a_check(self):
        for command in TRIVIAL:
            self.assertFalse(_is_check("Bash", {"command": command}), command)
        for command in NOT_TRIVIAL:
            self.assertTrue(_is_check("Bash", {"command": command}), command)

    def test_an_edit_followed_only_by_a_print_is_unverified(self):
        lines = [prompt("fix"), use("Edit", "e1", file_path="a.py"), use("Bash", "b1", command='python -c "print(1)"'),
                 result("b1", "1")]
        self.assertEqual(decide(lines, ".")[0], "verify")
        self.assertFalse(_trivial_run("python manage.py test"))

    def test_a_long_run_of_spaces_in_the_argument_is_read_in_no_time(self):
        # A nested pattern took seconds on this input and minutes on a longer one, past the hook's time limit.
        import time
        for width in (200, 20_000):
            command = 'python -c "print(' + " " * width + 'x)"'
            started = time.perf_counter()
            self.assertFalse(_trivial_run(command))
            self.assertTrue(_is_check("Bash", {"command": command}))
            self.assertLess(time.perf_counter() - started, 1.0, width)


class NewCommandTests(unittest.TestCase):
    @GIT
    def test_review_packet_prints_the_change_and_json_on_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q",
                                         "--allow-empty", "-m", "first"]):
                subprocess.run(["git", *args], cwd=tmp, check=True, capture_output=True)
            (Path(tmp) / "app.py").write_text("print('x')\n", encoding="utf-8")
            code, text = run_main("review-packet", "--project", tmp, "--scope", "docs,lib/x.py")
            self.assertEqual(code, 0)
            self.assertIn("Review packet: 1 changed file(s) against HEAD", text)
            self.assertIn("source changed but no test file changed", text)
            self.assertIn("Outside the stated scope:\n- app.py", text)
            self.assertIn("+print('x')", text)
            code, raw = run_main("review-packet", "--project", tmp, "--json")
            self.assertEqual((code, [f["path"] for f in json.loads(raw)["files"]]), (0, ["app.py"]))

    def test_review_packet_outside_a_repo_says_so_and_still_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch("bossku.packet._git", return_value=(128, "")):
            code, text = run_main("review-packet", "--project", tmp)
        self.assertEqual(code, 0)
        self.assertIn("Review packet unavailable", text)

    def test_cite_check_reads_a_file_or_stdin_and_fails_on_a_bad_citation(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.py").write_text("one\ntwo\n", encoding="utf-8")
            notes = Path(tmp) / "notes.md"
            notes.write_text("see a.py:2 and a.py:9 and gone.py:1\n", encoding="utf-8")
            code, text = run_main("cite-check", str(notes), "--project", tmp)
            self.assertEqual(code, 1)
            self.assertIn("3 citations checked: 1 ok, 2 not found", text)
            code, raw = run_main("cite-check", "--project", tmp, "--json", stdin="a.py:1 is the entry point")
            self.assertEqual((code, json.loads(raw)), (0, {"checked": 1, "ok": 1, "bad": []}))

    def test_stats_reads_only_the_home_it_is_given(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ):
            os.environ.pop("BOSSKU_EVENTS_FILE", None)
            code, text = run_main("--home", tmp, "stats")
            self.assertEqual(code, 0)
            self.assertIn("No hook events in the last 7 days", text)
            self.assertIn(str(Path(tmp) / ".bosskuai" / "events.jsonl"), text)
            code, raw = run_main("--home", tmp, "stats", "--json", "--days", "0")
            self.assertEqual((code, json.loads(raw)["events"]), (0, 0))

    def test_the_python_stop_hook_logs_its_block_under_the_given_home(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ):
            os.environ.pop("BOSSKU_EVENTS_FILE", None)
            os.environ.pop("BOSSKU_EVENTS", None)
            transcript = Path(tmp) / "t.jsonl"
            transcript.write_text("\n".join([prompt("fix the secret-feature"), use("Edit", "e1", file_path="a.py")]),
                                  encoding="utf-8")
            payload = {"transcript_path": str(transcript), "cwd": tmp}
            code, out = run_main("--home", tmp, "verify-gate", stdin=json.dumps({**payload, "session_id": "s-9"}))
            self.assertEqual((code, json.loads(out)["decision"]), (0, "block"))
            run_main("--home", tmp, "verify-gate", stdin=json.dumps(payload))   # no session id: a hand run, not logged
            events = read_events(Path(tmp), days=0)
            self.assertEqual([(e["hook"], e["event"], e["kinds"], e["session"], e["project"]) for e in events],
                             [("verify-gate", "block", ["verify"], "s-9", project_key(tmp))])
            raw = (Path(tmp) / ".bosskuai" / "events.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("secret-feature", raw)
            self.assertNotIn("a.py", raw)
            with mock.patch.dict(os.environ, {"BOSSKU_EVENTS": "off"}):
                run_main("--home", tmp, "verify-gate", stdin=json.dumps({**payload, "session_id": "s-9"}))
            self.assertEqual(len(read_events(Path(tmp), days=0)), 1)

    def test_a_purge_deletes_the_event_log_and_a_plain_uninstall_keeps_it(self):
        from bossku.install import uninstall_user
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            folder = home / ".bosskuai"
            folder.mkdir()
            for name in ("events.jsonl", "events.jsonl.1"):
                (folder / name).write_text("{}\n", encoding="utf-8")
            uninstall_user(root=ROOT, home=home)
            self.assertTrue((folder / "events.jsonl").is_file())
            uninstall_user(root=ROOT, home=home, purge=True)
            self.assertEqual([p.name for p in folder.iterdir() if p.name.startswith("events")], [])

    def test_doctor_lists_the_new_switches_and_counts_hook_errors(self):
        for name in ("BOSSKU_REVIEW_LOOK", "BOSSKU_EVENTS", "BOSSKU_SECURITY_GATE"):
            self.assertIn(name, GATE_SWITCHES)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ):
            os.environ.pop("BOSSKU_EVENTS_FILE", None)
            home = Path(tmp)
            self.assertIn("  hook errors in the last 7 days: 0", format_doctor_success(ROOT, home, version="x"))
            log = home / ".bosskuai" / "events.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            log.write_text(json.dumps({"v": 1, "ts": now, "hook": "guard", "event": "error", "session": "s",
                                       "project": "", "message": "TypeError: x"}) + "\n", encoding="utf-8")
            self.assertIn("  hook errors in the last 7 days: 1; `bossku stats` lists them",
                          format_doctor_success(ROOT, home, version="x"))


@NODE
class NodeAndPythonAgreeTests(unittest.TestCase):
    def node(self, script, payload, env):
        return subprocess.run(["node", str(ROOT / "hooks" / script)], input=json.dumps(payload), capture_output=True,
                              text=True, encoding="utf-8", env={**os.environ, **env}, timeout=60)

    def test_the_project_key_is_the_same_in_both(self):
        paths = ["C:/Proj/App", "C:\\Proj\\App\\", "c:/proj/app", "/srv/www/site/", "relative/folder"]
        script = ("import { projectKey } from " + json.dumps((ROOT / "hooks" / "_lib.mjs").as_uri()) + ";"
                  "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(projectKey)));")
        done = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(paths)], capture_output=True,
                              text=True, encoding="utf-8", timeout=60, cwd=str(ROOT))
        self.assertEqual(done.returncode, 0, done.stderr)
        with contextlib.chdir(ROOT):   # a relative path is made absolute from the folder both run in
            self.assertEqual(json.loads(done.stdout), [project_key(p) for p in paths])

    def test_events_the_node_hooks_write_are_read_and_summed_in_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "events.jsonl"
            env = {"BOSSKU_EVENTS_FILE": str(log)}
            who = {"session_id": "s-1", "cwd": tmp}
            unverified, verified = Path(tmp) / "u.jsonl", Path(tmp) / "v.jsonl"
            edit = [prompt("fix"), use("Edit", "e1", file_path="C:/proj/src/app.ts"), result("e1")]
            look = [use("Bash", "d1", command="git diff"), result("d1")]
            unverified.write_text("\n".join(edit) + "\n", encoding="utf-8")
            verified.write_text("\n".join(edit + [use("Bash", "t1", command="npm test"), result("t1")] + look) + "\n",
                                encoding="utf-8")
            reviewed = "Done.\nReview: CLEAN\nSecurity gate: PASS"
            self.assertEqual(self.node("stop-gate.mjs", {**who, "transcript_path": str(unverified),
                                                         "last_assistant_message": "Done."}, env).returncode, 2)
            self.assertEqual(self.node("stop-gate.mjs", {**who, "transcript_path": str(verified),
                                                         "last_assistant_message": reviewed}, env).returncode, 0)
            self.node("guard.mjs", {**who, "tool_name": "Bash", "tool_input": {"command": "git reset --hard"}}, env)
            with mock.patch.dict(os.environ, env):
                events = read_events(days=0)
                mine = read_events(days=0, project=tmp)
                other = read_events(days=0, project=str(Path(tmp) / "elsewhere"))
            self.assertEqual([(e["hook"], e["event"]) for e in events],
                             [("stop-gate", "block"), ("stop-gate", "pass"), ("guard", "deny")])
            self.assertEqual((len(mine), len(other)), (3, 0))
            summary = summarize(events)
            self.assertEqual((summary["stop_gate"]["turns_with_edits"], summary["stop_gate"]["blocked"],
                              summary["stop_gate"]["by_kind"], summary["guard"]["rules"]),
                             (2, 1, {"verify": 1, "security": 1, "review": 1}, {"destroys uncommitted changes": 1}))
            text = render(summary, 0)
            self.assertIn("Turns that changed code: 2.", text)
            self.assertIn("destroys uncommitted changes: 1", text)


if __name__ == "__main__":
    unittest.main()
