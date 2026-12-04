import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from bossku.brief import memory_brief, session_output
from bossku.cli import main
from bossku.hooks import install_hooks, uninstall_hooks
from bossku.install import AUTO_MEMORY_BLOCK
from bossku.init_project import init_project
from bossku.memory import memory_directory, remember, save_user_config

ROOT = Path(__file__).resolve().parents[1]


class MemoryBriefTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.project = Path(self.tmp.name) / "app"
        init_project(self.project, root=ROOT, home=self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_fresh_project_has_nothing_to_say(self):
        self.assertEqual(memory_brief(self.project, home=self.home), "")

    def test_newest_entries_come_first_and_each_is_labelled(self):
        remember(self.project, "decision", "Use SQLite for the cache.", home=self.home)
        remember(self.project, "learning", "The export job fails when the file name has a colon.", home=self.home)
        brief = memory_brief(self.project, home=self.home)
        self.assertIn("[decision", brief)
        self.assertIn("Use SQLite for the cache.", brief)
        self.assertIn("[learning", brief)
        self.assertNotIn("Durable decisions only.", brief)
        self.assertIn("do not read the memory files again", brief)

    def test_the_budget_is_respected_and_long_notes_are_clipped(self):
        for index in range(30):
            remember(self.project, "decision", f"Decision number {index}: " + "reason " * 80, home=self.home)
        brief = memory_brief(self.project, home=self.home, limit=700)
        self.assertLessEqual(len(brief), 700 + 140)
        self.assertIn("...", brief)

    def test_a_long_rule_is_not_cut_before_its_exact_name(self):
        rule = ("Custom exception classes end in Failure, never Error, because the Error suffix collides with names "
                "our monitoring tool reserves, and the on-call rota greps for it. Every custom exception derives from one base class "
                "PaymentFailure.")
        self.assertGreater(len(rule), 220)
        remember(self.project, "decision", rule, home=self.home)
        brief = memory_brief(self.project, home=self.home)
        self.assertIn("PaymentFailure.", brief)
        remember(self.project, "learning", "Gotcha " + "word " * 80, home=self.home)
        self.assertIn("...", memory_brief(self.project, home=self.home))   # other kinds still clip at 220

    def test_the_intro_says_a_request_with_different_wording_does_not_cancel_a_rule(self):
        remember(self.project, "decision", "Env vars are prefixed OPSX_.", home=self.home)
        brief = memory_brief(self.project, home=self.home)
        self.assertIn("apply to this request even when its own wording differs", brief)
        self.assertIn("explicit instruction to change or drop a rule", brief)
        self.assertNotIn("unless the request says otherwise", brief)

    def test_no_vault_or_missing_folder_stays_quiet(self):
        (self.home / ".bosskuai").mkdir(parents=True, exist_ok=True)
        (self.home / ".bosskuai" / "config.json").write_text(
            json.dumps({"memory_storage": "obsidian", "obsidian_vault": str(Path(self.tmp.name) / "missing")}), encoding="utf-8")
        self.assertEqual(memory_brief(self.project, home=self.home), "")

    def test_bad_notes_are_reported_individually(self):
        folder = memory_directory(self.project, home=self.home)
        (folder / "decisions.md").write_bytes(b"\xff")
        (folder / "plans.md").unlink()
        (folder / "plans.md").mkdir()
        remember(self.project, "learning", "The remaining notes still load.", home=self.home)
        brief = memory_brief(self.project, home=self.home)
        for name in ("decisions.md", "plans.md"):
            self.assertEqual(sum(name in line for line in brief.splitlines()), 1)
        self.assertIn("The remaining notes still load.", brief)

    def test_claude_index_is_read_from_the_project_vault_in_both_storage_modes(self):
        vault = Path(self.tmp.name) / "vault"
        index = vault / "BosskuAI" / self.project.name / "claude-memory" / "MEMORY.md"
        index.parent.mkdir(parents=True)
        index.write_text("# Memory\n- [Build notes](build.md) — Run the local build.\n"
                         + "- Other entry " + "word " * 120 + "\n", encoding="utf-8")
        for mode in ("repo", "obsidian"):
            with self.subTest(mode=mode):
                save_user_config({"memory_storage": mode, "obsidian_vault": str(vault),
                                  "memory_project_roots": [str(self.project)]}, self.home)
                result = memory_brief(self.project, home=self.home)
                self.assertIn("Run the local build.", result)
                self.assertNotIn("# Memory", result)
                self.assertEqual(sum("Other entry" in line for line in result.splitlines()), 1)
                self.assertLess(len(result), 850)

    def test_claude_index_follows_auto_memory_directory_when_it_is_set(self):
        vault = Path(self.tmp.name) / "vault"
        mirror = vault / "BosskuAI" / self.project.name / "claude-memory" / "MEMORY.md"
        mirror.parent.mkdir(parents=True)
        mirror.write_text("- [Old](old.md) — The old mirrored copy.\n", encoding="utf-8")
        save_user_config({"memory_storage": "obsidian", "obsidian_vault": str(vault),
                          "memory_project_roots": [str(self.project)]}, self.home)
        live = vault / "Projects" / "_agent-memory"
        live.mkdir(parents=True)
        (live / "MEMORY.md").write_text("- [Deploy](deploy.md) — Deploy with git pull.\n", encoding="utf-8")
        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps({"autoMemoryDirectory": str(live)}), encoding="utf-8")
        result = memory_brief(self.project, home=self.home)
        self.assertIn("Deploy with git pull.", result)
        self.assertNotIn("The old mirrored copy.", result)
        # a ~/ value resolves under the home folder
        home_live = self.home / "mem"
        home_live.mkdir()
        (home_live / "MEMORY.md").write_text("- [Home](h.md) — Home-relative memory.\n", encoding="utf-8")
        settings.write_text(json.dumps({"autoMemoryDirectory": "~/mem"}), encoding="utf-8")
        self.assertIn("Home-relative memory.", memory_brief(self.project, home=self.home))
        # unset, relative, missing or broken: the mirrored copy is used
        for text in ("{}", json.dumps({"autoMemoryDirectory": "relative/dir"}),
                     json.dumps({"autoMemoryDirectory": str(vault / "nope")}), "{broken"):
            with self.subTest(settings=text):
                settings.write_text(text, encoding="utf-8")
                self.assertIn("The old mirrored copy.", memory_brief(self.project, home=self.home))

    def test_session_hook_output_has_the_shape_claude_code_expects(self):
        remember(self.project, "plan", "Ship the importer next.", home=self.home)
        out = session_output(json.dumps({"cwd": str(self.project)}), home=self.home)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("Ship the importer next.", out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(session_output("", home=self.home), {})
        self.assertEqual(session_output("not json", home=self.home), {})
        self.assertEqual(session_output(json.dumps({"cwd": str(Path(self.tmp.name) / "empty")}), home=self.home), {})

    def test_cli_prints_the_brief_or_says_there_is_none(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main(["--home", str(self.home), "memory-brief", "--project", str(self.project)])
        self.assertIn("No project notes yet.", out.getvalue())
        remember(self.project, "learning", "Retries need jitter.", home=self.home)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main(["--home", str(self.home), "memory-brief", "--project", str(self.project)])
        self.assertIn("Retries need jitter.", out.getvalue())

    def test_session_hook_is_installed_and_removed_with_the_others(self):
        (self.home / ".claude").mkdir()
        result = install_hooks(home=self.home, tools=("claude_code",))["claude_code"]
        self.assertIn("session-brief", result["added"])
        settings = json.loads((self.home / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertIn("session-brief", json.dumps(settings["hooks"]["SessionStart"]))
        uninstall_hooks(home=self.home, tools=("claude_code",))
        settings = json.loads((self.home / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertNotIn("SessionStart", settings["hooks"])


HANDOFF = f"""# Handoff - {date.today()} - Claude Code

- **Goal:** Move the importer to the queue.
- **Done:** Queue worker written, tests green.
- **Not done / blocked:** Retry policy.
- **Decisions made (and why):** Keep one worker; ordering matters.
- **Files / artifacts:** app/importer.py
- **Verification:** passed
- **Risks / unknowns:** none
- **Suggested skills:** bosskuai-tdd-loop

FOR_NEXT_MODEL
Next (ordered):
  1. Add retry with jitter to app/importer.py.
  2. Run the importer tests.
"""


class HandoffBlockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.project = Path(self.tmp.name) / "app"
        init_project(self.project, root=ROOT, home=self.home)
        self.handoff = memory_directory(self.project, home=self.home) / "handoff.md"

    def tearDown(self):
        self.tmp.cleanup()

    def test_stale_handoff_uses_newest_heading_even_when_the_file_was_rewritten(self):
        newest = date.today() - timedelta(days=15)
        older = newest - timedelta(days=3)
        self.handoff.write_text(f"# Handoff {newest}\nSome detail\n## {older}\nOlder detail\n", encoding="utf-8")
        result = memory_brief(self.project, home=self.home)
        self.assertIn(f"stale handoff from {newest}, check before using", result)
        self.assertNotIn("Some detail", result)

    def test_undated_handoff_uses_mtime_and_keeps_day_fourteen(self):
        self.handoff.write_text("# Handoff\nCurrent work\n", encoding="utf-8")
        for age in (14, 15):
            day = date.today() - timedelta(days=age)
            seconds = datetime.combine(day, datetime.min.time()).timestamp()
            os.utime(self.handoff, (seconds, seconds))
            result = memory_brief(self.project, home=self.home)
            self.assertEqual("Current work" in result, age == 14)
            self.assertEqual(f"stale handoff from {day}, check before using" in result, age == 15)

    def test_the_next_steps_and_for_next_model_survive(self):
        self.handoff.write_text(HANDOFF, encoding="utf-8")
        brief = memory_brief(self.project, home=self.home)
        self.assertIn("FOR_NEXT_MODEL", brief)
        self.assertIn("1. Add retry with jitter", brief)
        self.assertIn("2. Run the importer tests.", brief)
        self.assertLessEqual(len(brief), 1300 + 400)

    def test_a_long_handoff_is_cut_at_a_line_with_a_marker_and_keeps_the_next_steps(self):
        filler = "\n".join(f"- **Note {i}:** " + "detail " * 10 for i in range(30))
        self.handoff.write_text(HANDOFF.replace("- **Risks / unknowns:** none", filler), encoding="utf-8")
        brief = memory_brief(self.project, home=self.home)
        self.assertIn("[handoff cut]", brief)
        self.assertIn("1. Add retry with jitter", brief)
        self.assertNotIn("Note 29", brief)
        self.assertLessEqual(len(brief), 1300 + 400)

    def test_a_long_next_list_after_a_short_head_is_not_cut_silently(self):
        steps = "\n".join(f"  {i}. step {i} " + "word " * 18 for i in range(1, 13))
        self.handoff.write_text("# Handoff\n- **Goal:** x\n\nFOR_NEXT_MODEL\nNext (ordered):\n" + steps + "\n", encoding="utf-8")
        lines = memory_brief(self.project, home=self.home).splitlines()
        self.assertTrue(any("step 4 " in line for line in lines))
        self.assertFalse(any("step 12 " in line for line in lines))
        last = max(i for i, line in enumerate(lines) if line.startswith("  ") and "step" in line)
        self.assertEqual(lines[last + 1], "[handoff cut]")
        self.assertLessEqual(len("\n".join(lines)), 1300 + 400)

    def test_a_one_paragraph_handoff_still_shows_its_start(self):
        self.handoff.write_text("# Handoff\n" + "The importer moved to the queue and the retry policy is next. " * 15,
                                encoding="utf-8")
        self.assertIn("The importer moved to the queue", memory_brief(self.project, home=self.home))

    def test_a_handoff_that_is_not_utf8_does_not_hide_the_decisions(self):
        self.handoff.write_bytes("# Handoff\n- Goal: x\n".encode("utf-16"))
        remember(self.project, "decision", "use the queue", home=self.home)
        self.assertIn("use the queue", memory_brief(self.project, home=self.home))

    def test_a_heading_style_for_next_model_tail_is_found(self):
        fields = "\n".join(f"- **F{i}:** " + "detail " * 12 for i in range(14))
        self.handoff.write_text(f"# Handoff\n{fields}\n## FOR_NEXT_MODEL\nNext (ordered):\n  1. do the thing\n",
                                encoding="utf-8")
        self.assertIn("1. do the thing", memory_brief(self.project, home=self.home))

    def test_one_long_for_next_model_line_stays_in_budget_and_keeps_the_decisions(self):
        self.handoff.write_text("# Handoff\n- **Goal:** x\nFOR_NEXT_MODEL: " + "do the thing " * 2000, encoding="utf-8")
        remember(self.project, "decision", "invoice numbers start with INV-2026", home=self.home)
        brief = memory_brief(self.project, home=self.home)
        self.assertIn("INV-2026", brief)
        self.assertIn("[handoff cut]", brief)
        self.assertIn("- **Goal:** x", brief)   # the clipped line leaves the head its room
        self.assertLessEqual(len(brief), 1300 + 400)

    def test_a_secret_in_a_hand_edited_note_is_masked(self):
        self.handoff.write_text(HANDOFF + "  3. deploy with --password hunter2 on prod\n", encoding="utf-8")
        (self.handoff.parent / "learnings.md").write_text(
            "# Learnings\n\n## 2026-01-01 00:00 UTC\n\nrun mysql -pS3cretPw -e x\n", encoding="utf-8")
        brief = memory_brief(self.project, home=self.home)
        self.assertNotIn("hunter2", brief)
        self.assertNotIn("S3cretPw", brief)


class MemoryBlockTests(unittest.TestCase):
    def test_block_asks_for_rules_meant_for_later_work_with_exact_values_first(self):
        flat = " ".join(AUTO_MEMORY_BLOCK.split())
        self.assertIn("exact names and values first", flat)
        self.assertIn("also when it only applies to work you have not done yet", flat)
        self.assertLess(len(AUTO_MEMORY_BLOCK), 1100)   # always-on text: keep it small


if __name__ == "__main__":
    unittest.main()
