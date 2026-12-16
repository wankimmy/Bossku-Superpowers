"""The per-prompt notice that an instruction file changed after the session loaded it.

Every test uses a temporary home and project. None reads the real ~/.claude, ~/.codex or ~/.bosskuai.
"""

import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bossku import rules_reload
from bossku.hint import hook_output
from bossku.rules_reload import KEEP_SECONDS, changed_rule_notices, state_path, watched_files

MARK = "Rule file changed since this session loaded it:"


class RulesReloadTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name).resolve()   # a Windows CI temp dir is an 8.3 short path
        self.home = base / "home"
        self.project = base / "project"
        (self.home / ".claude").mkdir(parents=True)
        self.project.mkdir()
        self.user_rules = self.home / ".claude" / "CLAUDE.md"
        self.project_rules = self.project / "AGENTS.md"
        self.write(self.user_rules, "# user rules\n")
        self.write(self.project_rules, "# project rules\n")
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("CLAUDE_PROJECT_DIR", None)

    def tearDown(self):
        self.env.stop()
        self._tmp.cleanup()

    @staticmethod
    def write(path, text, mtime=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        stamp = mtime if mtime is not None else time.time() - 3600
        os.utime(path, (stamp, stamp))

    def prompt(self, session="s1", prompt="/clear", host="claude", transcript=""):
        payload = {"prompt": prompt, "session_id": session, "cwd": str(self.project), "transcript_path": transcript}
        out = hook_output(json.dumps(payload), home=self.home, host=host)
        text = out.get("hookSpecificOutput", {}).get("additionalContext", "")
        return [line for line in text.splitlines() if line.startswith(MARK)]

    def touch(self, path, ahead=60):
        stamp = time.time() + ahead
        os.utime(path, (stamp, stamp))

    def test_a_project_path_in_other_letter_case_does_not_repeat_a_notice(self):
        if os.name != "nt":
            self.skipTest("letter case only folds on Windows")
        self.assertEqual(self.prompt(), [])
        self.touch(self.project_rules, 60)
        self.assertEqual(len(self.prompt()), 1)
        payload = {"prompt": "/clear", "session_id": "s1", "cwd": str(self.project).upper(), "transcript_path": ""}
        out = hook_output(json.dumps(payload), home=self.home, host="claude")
        text = out.get("hookSpecificOutput", {}).get("additionalContext", "")
        self.assertNotIn(MARK, text)

    def test_an_edit_after_a_future_mtime_still_notifies(self):
        self.assertEqual(self.prompt(), [])
        self.touch(self.user_rules, 86400)    # a clock ahead stamps the file a day in the future
        self.assertEqual(len(self.prompt()), 1)
        self.touch(self.user_rules, 120)      # the real next edit has an earlier mtime
        self.assertEqual(len(self.prompt()), 1)

    def test_no_change_gives_no_notice(self):
        self.assertEqual(self.prompt(), [])   # first prompt, no transcript: records the baseline quietly
        self.assertEqual(self.prompt(), [])
        self.assertTrue(state_path("s1", home=self.home).is_file())

    def test_edit_after_baseline_notifies_once_then_again_after_a_later_edit(self):
        self.assertEqual(self.prompt(), [])
        self.touch(self.user_rules, 60)
        first = self.prompt()
        self.assertEqual(len(first), 1)
        self.assertIn(self.user_rules.resolve().as_posix(), first[0])
        self.assertRegex(first[0], r"\(changed \d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC\)\. Read it again now with the Read tool")
        self.assertEqual(self.prompt(), [])   # the same change is not repeated
        self.touch(self.user_rules, 120)
        self.assertEqual(len(self.prompt()), 1)
        self.assertEqual(self.prompt(), [])

    def test_sessions_are_tracked_separately(self):
        self.assertEqual(self.prompt("a"), [])
        self.assertEqual(self.prompt("b"), [])
        self.touch(self.project_rules)
        self.assertEqual(len(self.prompt("a")), 1)
        self.assertEqual(len(self.prompt("b")), 1)

    def test_transcript_creation_is_the_baseline_on_the_first_prompt(self):
        transcript = self.project / "t.jsonl"
        began = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        transcript.write_text(json.dumps({"type": "summary"}) + "\n" + json.dumps({"timestamp": began}) + "\n", encoding="utf-8")
        self.touch(self.project_rules, 60)        # edited after the session started
        notices = self.prompt(transcript=str(transcript))
        self.assertEqual(len(notices), 1)
        self.assertIn(self.project_rules.resolve().as_posix(), notices[0])
        self.assertEqual(self.prompt(transcript=str(transcript)), [])

    def test_session_start_is_read_from_the_transcript_when_the_system_has_no_creation_time(self):
        transcript = self.project / "t.jsonl"
        for text, want in (('{"timestamp":"2026-12-16T01:00:00.500Z"}\n{"timestamp":"2026-12-16T02:00:00Z"}\n', 1797382800.5),
                           ('{}\n', None), ('{"timestamp":"2026-99-99T01:00:00Z"}\n', None)):
            transcript.write_text(text, encoding="utf-8")
            with mock.patch.object(rules_reload.os, "stat", return_value=SimpleNamespace(st_birthtime=None)), \
                 mock.patch.object(rules_reload.os, "name", "posix"):
                self.assertEqual(rules_reload._session_start(str(transcript)), want, text)

    def test_home_import_is_watched_and_import_in_code_is_not(self):
        shared = self.home / "rules" / "shared.md"
        example = self.home / "rules" / "example.md"
        inline = self.home / "rules" / "inline.md"
        self.write(shared, "shared\n")
        self.write(example, "example\n")
        self.write(inline, "inline\n")
        self.write(self.user_rules, "# rules\n\n@~/rules/shared.md\n\n```text\n@~/rules/example.md\n```\n\n"
                                    "Write `@~/rules/inline.md` to import.\n")
        watched = {path.resolve() for path in watched_files("claude", str(self.project), home=self.home)}
        self.assertIn(shared.resolve(), watched)
        self.assertNotIn(example.resolve(), watched)
        self.assertNotIn(inline.resolve(), watched)
        self.assertEqual(self.prompt(), [])
        self.touch(example)
        self.touch(inline)
        self.assertEqual(self.prompt(), [])
        self.touch(shared)
        notices = self.prompt()
        self.assertEqual(len(notices), 1)
        self.assertIn(shared.resolve().as_posix(), notices[0])

    def test_relative_import_resolves_against_the_importing_file(self):
        self.write(self.project / "CLAUDE.md", "@AGENTS.md\n@docs/extra.md\n")
        self.write(self.project / "docs" / "extra.md", "extra\n")
        watched = {path.resolve() for path in watched_files("claude", str(self.project), home=self.home)}
        self.assertIn((self.project / "docs" / "extra.md").resolve(), watched)
        self.assertIn(self.project_rules.resolve(), watched)

    def test_project_dir_env_wins_over_cwd(self):
        other = Path(self._tmp.name) / "other"
        self.write(other / "AGENTS.md", "other\n")
        os.environ["CLAUDE_PROJECT_DIR"] = str(other)
        self.assertEqual(self.prompt(), [])
        self.touch(self.project_rules)
        self.assertEqual(self.prompt(), [])
        self.touch(other / "AGENTS.md")
        self.assertEqual(len(self.prompt()), 1)

    def test_missing_session_id_gives_no_notice_and_no_state(self):
        payload = {"prompt": "/clear", "cwd": str(self.project)}
        self.touch(self.user_rules)
        self.assertEqual(hook_output(json.dumps(payload), home=self.home), {})
        self.assertFalse((self.home / ".bosskuai" / "rule-reload").exists())

    def test_corrupt_state_gives_no_notice_and_no_exception(self):
        path = state_path("s1", home=self.home)
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        self.touch(self.user_rules)
        self.assertEqual(self.prompt(), [])
        path.write_text(json.dumps({"baseline": "x", "seen": []}), encoding="utf-8")
        self.assertEqual(self.prompt(), [])
        self.touch(self.user_rules, 120)          # the state was rebuilt, so a later edit is noticed again
        self.assertEqual(len(self.prompt()), 1)

    def test_unreadable_state_gives_no_notice(self):
        path = state_path("s1", home=self.home)
        path.mkdir(parents=True)                 # a folder where the file should be: reading it fails
        self.touch(self.user_rules)
        self.assertEqual(self.prompt(), [])

    def test_codex_watches_its_own_agents_file(self):
        codex = self.home / ".codex" / "AGENTS.md"
        self.write(codex, "codex rules\n")
        watched = {path.resolve() for path in watched_files("codex", str(self.project), home=self.home)}
        self.assertIn(codex.resolve(), watched)
        self.assertIn(self.project_rules.resolve(), watched)
        self.assertNotIn(self.user_rules.resolve(), watched)
        self.assertEqual(self.prompt(host="codex"), [])
        self.touch(codex)
        notices = self.prompt(host="codex")
        self.assertEqual(len(notices), 1)
        self.assertIn(codex.resolve().as_posix(), notices[0])

    def test_typed_prompts_get_the_notice_too(self):
        self.assertEqual(self.prompt(prompt="thanks"), [])
        self.touch(self.user_rules)
        self.assertEqual(len(self.prompt(prompt="<task-notification>done</task-notification>")), 1)
        self.touch(self.user_rules, 120)
        self.assertEqual(len(self.prompt(prompt="thanks")), 1)

    def test_old_state_files_are_removed_when_a_new_session_starts(self):
        old = state_path("old", home=self.home)
        old.parent.mkdir(parents=True)
        old.write_text("{}", encoding="utf-8")
        stamp = time.time() - KEEP_SECONDS - 60
        os.utime(old, (stamp, stamp))
        fresh = state_path("fresh", home=self.home)
        fresh.write_text("{}", encoding="utf-8")
        self.assertEqual(changed_rule_notices({"session_id": "new"}, str(self.project), home=self.home), [])
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())

    def test_odd_session_ids_get_a_safe_file_name(self):
        path = state_path("../../evil id", home=self.home)
        self.assertEqual(path.parent, self.home / ".bosskuai" / "rule-reload")
        self.assertRegex(path.name, r"^[0-9a-f]{64}\.json$")


if __name__ == "__main__":
    unittest.main()
