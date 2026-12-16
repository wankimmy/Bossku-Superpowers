"""Regression tests for the hook installers, the sync hook and the Stop gate (audit items A02, A07, A10, A11, A12,
A15, A29, A30, B03, B13, B16, B25). Every test uses a temporary home; nothing here touches the real one."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from bossku.cli import main
from bossku.gate import VERIFY_REASON, _turn_lines, decide, gate_output
from bossku.hooks import (
    enable_codex_hooks_feature,
    install_hooks,
    read_hook_stdin,
    run_sync_hook,
    uninstall_hooks,
)
from bossku.memory import save_user_config
from bossku.skills import audit_skills

ROOT = Path(__file__).resolve().parents[1]


def command_hook(command):
    return {"hooks": [{"type": "command", "command": command}]}


def settings_of(home):
    return json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))


def commands_in(entries):
    return [h["command"] for e in entries for h in e["hooks"]]



def arrives(path: Path, seconds: float = 60) -> bool:
    """True once a background sync has written `path`."""
    end = time.monotonic() + seconds
    while not path.is_file() and time.monotonic() < end:
        time.sleep(0.1)
    return path.is_file()


class OwnershipTests(unittest.TestCase):
    """A02: only commands bossku wrote count as bossku's, whatever else the user's command is called."""

    def test_claude_install_and_uninstall_keep_a_users_own_hook_named_like_ours(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".claude").mkdir()
            mine = ["node C:/tools/sync-hook.js", "bash ~/scripts/my-sync-hook-notes.sh"]
            existing = {"hooks": {
                "Stop": [command_hook(c) for c in mine],
                "UserPromptSubmit": [command_hook("node ~/tools/skill-hint.js")],
                "SessionStart": [command_hook("echo session-brief")],
            }}
            (home / ".claude" / "settings.json").write_text(json.dumps(existing), encoding="utf-8")

            install_hooks(home=home, tools=("claude_code",))
            hooks = settings_of(home)["hooks"]
            stop = commands_in(hooks["Stop"])
            self.assertEqual(stop[:2], mine)
            self.assertEqual(len(stop), 5)   # the two of the user, the sync, the verify gate and the learn gate
            self.assertEqual(len(hooks["UserPromptSubmit"]), 2)
            self.assertEqual(len(hooks["SessionStart"]), 2)

            uninstall_hooks(home=home, tools=("claude_code",))
            self.assertEqual(settings_of(home)["hooks"], existing["hooks"])

    def test_cursor_install_and_uninstall_keep_a_users_own_hook_named_like_ours(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".cursor").mkdir()
            existing = {"version": 1, "hooks": {"stop": [{"command": "node C:/tools/sync-hook.js"}]}}
            path = home / ".cursor" / "hooks.json"
            path.write_text(json.dumps(existing), encoding="utf-8")

            self.assertEqual(install_hooks(home=home, tools=("cursor",))["cursor"]["status"], "installed")
            self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))["hooks"]["stop"]), 2)
            uninstall_hooks(home=home, tools=("cursor",))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["hooks"], existing["hooks"])

    def test_every_command_shape_bossku_has_written_is_still_removed(self):
        shapes = [
            "bossku sync-hook",
            '"C:/Program Files/Python312/Scripts/bossku.EXE" sync-hook',
            "C:" + chr(92) + "Users" + chr(92) + "x" + chr(92) + "Scripts" + chr(92) + "bossku.EXE sync-hook",
            '"C:/Python 312/python.exe" -m bossku sync-hook',
            "bossku sync-hook # sync-hook",
            "powershell -NoProfile -ExecutionPolicy Bypass -File 'C:" + chr(92) + "Users" + chr(92)
            + "x" + chr(92) + ".bosskuai" + chr(92) + "codex-sync-hook.ps1'",
            "/home/x/.bosskuai/codex-sync-hook.sh",
        ]
        for shape in shapes:
            with self.subTest(shape=shape), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                (home / ".cursor").mkdir()
                path = home / ".cursor" / "hooks.json"
                path.write_text(json.dumps({"version": 1, "hooks": {"stop": [{"command": shape}]}}), encoding="utf-8")
                self.assertEqual(uninstall_hooks(home=home, tools=("cursor",))["cursor"]["status"], "removed")
                self.assertNotIn("stop", json.loads(path.read_text(encoding="utf-8"))["hooks"])


REAL_WHICH = shutil.which
CMD_SHIM = "C:/Users/x/bin/bossku.CMD"   # a hand-written launcher: `shutil.which("bossku")` returns it with PATHEXT's case


def with_launcher(path):
    """`bossku` resolves to `path`; every other program is looked up as usual."""
    return mock.patch("bossku.hooks.shutil.which", side_effect=lambda name, *a, **k: path if name == "bossku" else REAL_WHICH(name, *a, **k))


class LauncherNameTests(unittest.TestCase):
    """A launcher that is not `bossku` or `bossku.exe` (a `.cmd` shim where pip's .exe is blocked) is still ours.
    Before the fix the installers did not know their own command, so every install added one more copy of each hook."""

    OURS = ["sync-hook", "skill-hint", "verify-gate", "session-brief", "learn-gate"]

    def claude_home(self, tmp, hooks=None):
        home = Path(tmp)
        (home / ".claude").mkdir()
        if hooks is not None:
            (home / ".claude" / "settings.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
        return home

    def count(self, home, word):
        return sum(command.endswith(" " + word) for entries in settings_of(home)["hooks"].values() for command in commands_in(entries))

    def test_every_launcher_name_and_quoting_is_ours(self):
        from bossku.hooks import _owner_pattern
        back = "C:" + chr(92) + "Users" + chr(92) + "x" + chr(92) + "bin" + chr(92)
        for launcher in ['"C:/Users/x/bin/bossku.CMD"', '"C:/Users/x/bin/bossku.cmd"', "C:/Users/x/bin/bossku.CMD",
                         back + "bossku.CMD", "'C:/Program Files/b/bossku.bat'", "bossku.bat", "bossku.com", "bossku.ps1",
                         '"C:/x/bossku.EXE"', "bossku.exe", "bossku"]:
            for marker in self.OURS:
                self.assertTrue(_owner_pattern(marker).search(f"{launcher} {marker}"), f"{launcher} {marker}")
            self.assertTrue(_owner_pattern("skill-hint").search(f"{launcher} skill-hint --host codex"), launcher)

    def test_a_users_own_command_named_like_a_launcher_is_not_ours(self):
        from bossku.hooks import _owner_pattern
        for command in ["my-bossku.cmd sync-hook", "C:/tools/notbossku.cmd sync-hook", "bossku.cmd.bak sync-hook",
                        "bossku.cmdline sync-hook", "bossku.cmd sync-hook-notes", "bossku.txt sync-hook",
                        "node C:/tools/bossku.cmd.js sync-hook", "bossku.cmd", "bossku.cmd  remember"]:
            self.assertIsNone(_owner_pattern("sync-hook").search(command), command)

    def test_claude_installing_twice_through_a_cmd_shim_leaves_one_of_each(self):
        with tempfile.TemporaryDirectory() as tmp, with_launcher(CMD_SHIM):
            home = self.claude_home(tmp)
            first = install_hooks(home=home, tools=("claude_code",))["claude_code"]
            self.assertEqual(first["status"], "installed")
            before = (home / ".claude" / "settings.json").read_bytes()
            for _ in range(3):
                self.assertEqual(install_hooks(home=home, tools=("claude_code",))["claude_code"]["status"], "already_installed")
            self.assertEqual((home / ".claude" / "settings.json").read_bytes(), before)
            self.assertEqual({word: self.count(home, word) for word in self.OURS},
                             {"sync-hook": 2, "skill-hint": 1, "verify-gate": 1, "session-brief": 1, "learn-gate": 1})
            self.assertIn(f'"{CMD_SHIM}" sync-hook', commands_in(settings_of(home)["hooks"]["Stop"]))

    def test_copies_an_older_version_left_are_folded_into_one_and_the_users_hooks_stay(self):
        def ours(word, **extra):
            return {"hooks": [{"type": "command", "command": f'"{CMD_SHIM}" {word}', **extra}]}

        mine = command_hook("node C:/tools/sync-hook.js")
        stored = {
            "Stop": [mine] + [ours("sync-hook"), ours("learn-gate", timeout=15)] * 10,
            "SessionEnd": [ours("sync-hook")] * 10,
            "UserPromptSubmit": [ours("skill-hint", timeout=10)] * 10 + [command_hook("echo mine")],
            "SessionStart": [ours("session-brief", timeout=10)] * 10,
        }
        with tempfile.TemporaryDirectory() as tmp, with_launcher(CMD_SHIM):
            home = self.claude_home(tmp, stored)
            result = install_hooks(home=home, tools=("claude_code",))["claude_code"]
            self.assertEqual((result["status"], result["added"], result["copies_removed"]), ("installed", ["verify-gate"], 45))
            hooks = settings_of(home)["hooks"]
            self.assertEqual({word: self.count(home, word) for word in self.OURS},
                             {"sync-hook": 2, "skill-hint": 1, "verify-gate": 1, "session-brief": 1, "learn-gate": 1})
            self.assertEqual(hooks["Stop"][0], mine)
            self.assertIn(command_hook("echo mine"), hooks["UserPromptSubmit"])
            self.assertEqual(hooks["Stop"][2]["hooks"][0]["timeout"], 15)   # the kept copy is the stored one, timeout and all
            backups = [p.name for p in (home / ".claude").iterdir() if ".bak-" in p.name]
            self.assertEqual(len(backups), 1, backups)   # the ten copies are still in the backup
            before = (home / ".claude" / "settings.json").read_bytes()
            self.assertEqual(install_hooks(home=home, tools=("claude_code",))["claude_code"]["status"], "already_installed")
            self.assertEqual((home / ".claude" / "settings.json").read_bytes(), before)

    def test_folding_alone_adds_nothing_and_says_how_many_copies_went(self):
        with tempfile.TemporaryDirectory() as tmp, with_launcher(CMD_SHIM):
            home = self.claude_home(tmp)
            install_hooks(home=home, tools=("claude_code",))
            path = home / ".claude" / "settings.json"
            data = settings_of(home)
            data["hooks"] = {event: entries * 4 for event, entries in data["hooks"].items()}
            path.write_text(json.dumps(data), encoding="utf-8")
            result = install_hooks(home=home, tools=("claude_code",))["claude_code"]
            self.assertEqual(result["status"], "already_installed")
            self.assertNotIn("added", result)
            self.assertEqual(result["copies_removed"], 18)   # six hooks, three extra copies each
            from bossku.cli import _hook_lines
            self.assertIn("already set up (18 duplicate hook copies removed)", _hook_lines({"claude_code": result})[0])
            self.assertIn("(1 duplicate hook copy removed)", _hook_lines({"cursor": {"status": "installed", "copies_removed": 1}})[0])
            warned = {"status": "disabled_by_user", "warning": "hooks = false", "copies_removed": 9}
            self.assertIn("(hooks = false; 9 duplicate hook copies removed)", _hook_lines({"codex": warned})[0])
            self.assertEqual({word: self.count(home, word) for word in self.OURS},
                             {"sync-hook": 2, "skill-hint": 1, "verify-gate": 1, "session-brief": 1, "learn-gate": 1})
            self.assertNotIn("copies_removed", install_hooks(home=home, tools=("claude_code",))["claude_code"])

    def test_only_exact_copies_are_folded_so_nothing_a_user_wrote_is_lost(self):
        ours = f'"{CMD_SHIM}" skill-hint'
        plain = {"hooks": [{"type": "command", "command": ours, "timeout": 10}]}
        slower = {"hooks": [{"type": "command", "command": ours, "timeout": 30}]}
        shared = {"hooks": [{"type": "command", "command": "echo mine"}, {"type": "command", "command": ours, "timeout": 10}]}
        with tempfile.TemporaryDirectory() as tmp, with_launcher(CMD_SHIM):
            home = self.claude_home(tmp, {"UserPromptSubmit": [shared, plain, plain, slower, shared, plain]})
            install_hooks(home=home, tools=("claude_code",))
            self.assertEqual(settings_of(home)["hooks"]["UserPromptSubmit"], [shared, plain, slower])

    def test_an_exe_entry_from_before_the_shim_is_replaced_once(self):
        old = command_hook('"C:/Python312/Scripts/bossku.exe" sync-hook')
        with tempfile.TemporaryDirectory() as tmp, with_launcher(CMD_SHIM):
            home = self.claude_home(tmp, {"Stop": [old], "SessionEnd": [old]})
            for _ in range(3):
                install_hooks(home=home, tools=("claude_code",))
            self.assertEqual(self.count(home, "sync-hook"), 2)
            self.assertNotIn("bossku.exe", json.dumps(settings_of(home)))

    def test_doctor_and_uninstall_see_hooks_written_through_a_cmd_shim(self):
        from bossku.doctor import claude_hook_state
        from bossku.hooks import hooks_status
        with tempfile.TemporaryDirectory() as tmp, with_launcher(CMD_SHIM):
            home = self.claude_home(tmp, {"Stop": [command_hook("echo mine")]})
            install_hooks(home=home, tools=("claude_code",))
            present, missing, problems = claude_hook_state(home)
            self.assertEqual(missing, [])
            self.assertEqual(len(present), 6)
            self.assertTrue(hooks_status(home)["claude_code"])
            self.assertEqual(uninstall_hooks(home=home, tools=("claude_code",))["claude_code"]["status"], "removed")
            self.assertEqual(settings_of(home)["hooks"], {"Stop": [command_hook("echo mine")]})

    def test_doctor_names_stored_copies_until_an_install_folds_them(self):
        from bossku.doctor import gather_doctor_issues
        sync = command_hook(f'"{CMD_SHIM}" sync-hook')
        hint = {"hooks": [{"type": "command", "command": f'"{CMD_SHIM}" skill-hint', "timeout": 10}]}
        codex_hint = {"hooks": [{"type": "command", "command": f"{CMD_SHIM} skill-hint --host codex", "timeout": 10}]}
        # The same command with another timeout is not an exact copy: an install keeps it, so doctor must not count it.
        slower = {"hooks": [{"type": "command", "command": f"{CMD_SHIM} skill-hint --host codex", "timeout": 30}]}
        with tempfile.TemporaryDirectory() as tmp, with_launcher(CMD_SHIM):
            home = self.claude_home(tmp, {"Stop": [sync] * 10, "UserPromptSubmit": [hint] * 3})
            for tool, hooks in ((".codex", {"UserPromptSubmit": [codex_hint] * 10 + [slower]}),
                                (".cursor", {"stop": [{"command": f"{CMD_SHIM} sync-hook"}] * 2})):
                (home / tool).mkdir()
                (home / tool / "hooks.json").write_text(json.dumps({"version": 1, "hooks": hooks}), encoding="utf-8")
            save_user_config({"installed_from": str(ROOT)}, home)

            def repeats():
                return sorted(issue.split(";")[0] for issue in gather_doctor_issues(ROOT, home) if " extra cop" in issue)

            self.assertEqual(repeats(), [
                "claude_code skill-hint hook has 2 extra copies in ~/.claude/settings.json",
                "claude_code sync (Stop) hook has 9 extra copies in ~/.claude/settings.json",
                "codex has 9 extra copies of a Bossku hook in ~/.codex/hooks.json",
                "cursor has 1 extra copy of a Bossku hook in ~/.cursor/hooks.json",
            ])
            install_hooks(home=home, tools=("claude_code", "codex", "cursor"))
            self.assertEqual(repeats(), [])
            kept = json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["UserPromptSubmit"]
            self.assertEqual(kept, [codex_hint, slower])

    def test_a_codex_entry_that_the_repoint_turns_into_a_copy_is_folded_in_the_same_install(self):
        old = {"hooks": [{"type": "command", "command": '"C:/Python 312/python.exe" -m bossku sync-hook', "timeout": 20}]}
        with tempfile.TemporaryDirectory() as tmp, with_launcher(CMD_SHIM):
            home = Path(tmp)
            (home / ".codex").mkdir()
            path = home / ".codex" / "hooks.json"
            install_hooks(home=home, tools=("codex",))
            data = json.loads(path.read_text(encoding="utf-8"))
            data["hooks"]["Stop"].append(old)
            path.write_text(json.dumps(data), encoding="utf-8")
            result = install_hooks(home=home, tools=("codex",))["codex"]
            self.assertEqual(result["copies_removed"], 1)
            self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))["hooks"]["Stop"]), 1)
            before = path.read_bytes()
            self.assertEqual(install_hooks(home=home, tools=("codex",))["codex"]["status"], "already_installed")
            self.assertEqual(path.read_bytes(), before)

    def test_codex_hint_through_a_cmd_shim_is_wired_once_and_ten_stored_copies_become_one(self):
        from bossku.hooks import codex_hint_commands
        hint = f"{CMD_SHIM} skill-hint --host codex"
        with tempfile.TemporaryDirectory() as tmp, with_launcher(CMD_SHIM):
            home = Path(tmp)
            (home / ".codex").mkdir()
            path = home / ".codex" / "hooks.json"
            copy = {"hooks": [{"type": "command", "command": hint, "timeout": 10}]}
            path.write_text(json.dumps({"hooks": {"UserPromptSubmit": [copy] * 10 + [command_hook("echo mine")]}}), encoding="utf-8")
            result = install_hooks(home=home, tools=("codex",))["codex"]
            self.assertEqual((result["added"], result["copies_removed"]), (["Stop", "SessionEnd", "session-brief"], 9))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["hooks"]["UserPromptSubmit"], [copy, command_hook("echo mine")])
            self.assertEqual(codex_hint_commands(home), [hint])
            before = path.read_bytes()
            self.assertEqual(install_hooks(home=home, tools=("codex",))["codex"]["status"], "already_installed")
            self.assertEqual(path.read_bytes(), before)
            uninstall_hooks(home=home, tools=("codex",))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["hooks"], {"UserPromptSubmit": [command_hook("echo mine")]})

    def test_cursor_sync_through_a_cmd_shim_is_wired_once_and_stored_copies_become_one(self):
        from bossku.hooks import CURSOR_EVENTS, hooks_status
        with tempfile.TemporaryDirectory() as tmp, with_launcher(CMD_SHIM):
            home = Path(tmp)
            (home / ".cursor").mkdir()
            path = home / ".cursor" / "hooks.json"
            copy = {"command": f"{CMD_SHIM} sync-hook"}
            path.write_text(json.dumps({"version": 1, "hooks": {"stop": [{"command": "echo mine"}] + [copy] * 10}}), encoding="utf-8")
            result = install_hooks(home=home, tools=("cursor",))["cursor"]
            self.assertEqual((result["status"], result["added"], result["copies_removed"]),
                             ("installed", ["sessionEnd", "afterAgentResponse"], 9))
            hooks = json.loads(path.read_text(encoding="utf-8"))["hooks"]
            self.assertEqual(hooks["stop"], [{"command": "echo mine"}, copy])
            self.assertEqual([len(hooks[event]) for event in CURSOR_EVENTS], [2, 1, 1])
            self.assertTrue(hooks_status(home)["cursor"])
            before = path.read_bytes()
            self.assertEqual(install_hooks(home=home, tools=("cursor",))["cursor"]["status"], "already_installed")
            self.assertEqual(path.read_bytes(), before)
            uninstall_hooks(home=home, tools=("cursor",))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["hooks"], {"stop": [{"command": "echo mine"}]})


class CodexRepairTests(unittest.TestCase):
    """A sync command from an older install is repointed at the wrapper; it may name a Python without bossku."""

    STALE = "C:/uv/python.exe -m bossku sync-hook"

    def install(self, home):
        result = install_hooks(home=home, tools=("codex",))["codex"]
        return result, json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))["hooks"]

    def write_hooks(self, home, hooks):
        (home / ".codex").mkdir()
        (home / ".codex" / "hooks.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")

    def test_a_stale_sync_command_becomes_the_wrapper_and_stays_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.write_hooks(home, {"Stop": [command_hook(self.STALE)]})
            result, hooks = self.install(home)
            self.assertEqual(result["status"], "installed")
            self.assertIn("Stop", result["added"])
            stop = commands_in(hooks["Stop"])
            self.assertEqual(len(stop), 1)
            self.assertIn("codex-sync-hook", stop[0])
            self.assertEqual(stop, commands_in(hooks["SessionEnd"]))
            self.assertEqual(self.install(home)[0]["status"], "already_installed")

    def test_the_users_own_hooks_keep_their_place_and_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            mine = "node C:/tools/sync-hook.js"
            shared = command_hook(mine)
            shared["hooks"].append({"type": "command", "command": self.STALE, "timeout": 7})
            self.write_hooks(home, {"Stop": [command_hook("echo first"), shared]})
            _, hooks = self.install(home)
            stop = commands_in(hooks["Stop"])
            self.assertEqual(stop[:2], ["echo first", mine])
            self.assertIn("codex-sync-hook", stop[2])
            self.assertEqual(len(stop), 3)
            self.assertEqual(hooks["Stop"][1]["hooks"][1]["timeout"], 7)


class HookStdinTests(unittest.TestCase):
    """A07: the payload is UTF-8 bytes; a Windows pipe hands text decoding to the console code page."""

    def project_with_note(self, root, name):
        project = root / name
        (project / ".bossku" / "memory").mkdir(parents=True)
        (project / ".bossku" / "memory" / "decisions.md").write_text(
            "## 2026-01-01\n\nKeep the unique rule about macrons.\n", encoding="utf-8")
        return project

    def run_cli(self, home, command, payload):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
        done = subprocess.run([sys.executable, "-m", "bossku", "--home", str(home), command], input=payload,
                              capture_output=True, env=env, cwd=str(ROOT), timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        return done.stdout.decode("utf-8")

    def test_read_hook_stdin_decodes_utf8_whatever_the_stream_encoding_is(self):
        raw = json.dumps({"cwd": "/work/P" + chr(0x101) + "g" + chr(0x117)}, ensure_ascii=False).encode("utf-8")
        pipe = io.TextIOWrapper(io.BytesIO(raw), encoding="cp1252")   # what a Windows pipe gives
        with mock.patch("sys.stdin", pipe):
            self.assertEqual(json.loads(read_hook_stdin())["cwd"], "/work/P" + chr(0x101) + "g" + chr(0x117))

    def test_sync_hook_and_session_brief_read_a_non_ascii_project_path_from_a_byte_pipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            vault = Path(tmp) / "vault"
            vault.mkdir()
            save_user_config({"obsidian_vault": str(vault)}, home)
            name = "P" + chr(0x101) + "g" + chr(0x117) + "-proj"
            project = self.project_with_note(Path(tmp), name)
            payload = json.dumps({"cwd": str(project)}, ensure_ascii=False).encode("utf-8")

            self.assertEqual(json.loads(self.run_cli(home, "sync-hook", payload)), {"status": "started"})
            self.assertTrue(arrives(vault / "BosskuAI" / name / "decisions.md"))

            brief = json.loads(self.run_cli(home, "session-brief", payload))
            self.assertIn("unique rule about macrons", brief["hookSpecificOutput"]["additionalContext"])

    def test_a_cwd_that_is_not_an_existing_folder_is_skipped_not_a_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            save_user_config({"obsidian_vault": str(home / "vault")}, home)
            (home / "vault").mkdir()
            for cwd in (5, ["x"], str(home / "no-such-folder")):
                with self.subTest(cwd=cwd):
                    with mock.patch("sys.stdin", io.StringIO(json.dumps({"cwd": cwd}))):
                        self.assertEqual(run_sync_hook(home=home)["status"], "skipped")
                    out = io.StringIO()
                    with mock.patch("sys.stdin", io.StringIO(json.dumps({"cwd": cwd}))), contextlib.redirect_stdout(out):
                        self.assertEqual(main(["--home", str(home), "sync-hook"]), 0)
                    self.assertEqual(json.loads(out.getvalue())["status"], "skipped")
            self.assertEqual([p.name for p in (home / "vault").iterdir()], [])

    def test_cursor_payload_with_workspace_roots_syncs_the_workspace_not_the_process_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            vault = Path(tmp) / "vault"
            vault.mkdir()
            save_user_config({"obsidian_vault": str(vault)}, home)
            empty = Path(tmp) / "empty-root"
            empty.mkdir()
            project = self.project_with_note(Path(tmp), "projB")
            payload = json.dumps({"workspace_roots": [str(empty), str(project)]})
            with mock.patch("sys.stdin", io.StringIO(payload)):
                result = run_sync_hook(home=home)
            self.assertEqual(Path(result["vault_dir"]).name, "projB")
            self.assertEqual(result["exported"], ["decisions.md"])


class OpenCodePluginTests(unittest.TestCase):
    """A10: the plugin gets the command as an argument list, and a missing binary must not end the host."""

    def install_plugin(self, tmp, which):
        home = Path(tmp)
        (home / ".config" / "opencode").mkdir(parents=True)
        with mock.patch("bossku.hooks.shutil.which", return_value=which):
            install_hooks(home=home, tools=("opencode",))
        return home / ".config" / "opencode" / "plugins" / "bossku-sync.js"

    def test_a_path_with_spaces_stays_one_argument_and_a_spawn_error_is_handled(self):
        with tempfile.TemporaryDirectory() as tmp:
            spaced = (Path(tmp) / "Program Files" / "bossku.exe").as_posix()
            text = self.install_plugin(tmp, spaced).read_text(encoding="utf-8")
            line = next(l for l in text.splitlines() if l.startswith("const BOSSKU_ARGV = "))
            self.assertEqual(json.loads(line[len("const BOSSKU_ARGV = "):].rstrip(";")), [spaced])
            self.assertIn('child.on("error"', text)

    def test_a_cmd_or_bat_shim_is_swapped_for_the_python_that_runs_the_installer(self):
        # Node refuses to start a .cmd or .bat file without a shell (spawn EINVAL), so the plugin would never sync.
        for shim in ("C:/Users/x/bin/bossku.CMD", "C:/Users/x/bin/bossku.cmd", "C:/Program Files/b/bossku.bat"):
            with self.subTest(shim=shim), tempfile.TemporaryDirectory() as tmp:
                text = self.install_plugin(tmp, shim).read_text(encoding="utf-8")
                line = next(l for l in text.splitlines() if l.startswith("const BOSSKU_ARGV = "))
                self.assertEqual(json.loads(line[len("const BOSSKU_ARGV = "):].rstrip(";")), [sys.executable, "-m", "bossku"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_a_missing_binary_warns_and_the_host_process_keeps_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugin = self.install_plugin(tmp, (Path(tmp) / "no such dir" / "bossku.exe").as_posix())
            module = plugin.with_suffix(".mjs")
            module.write_text(plugin.read_text(encoding="utf-8"), encoding="utf-8")
            script = (f'const plugin = (await import("{module.as_uri()}")).default;'
                      'const p = await plugin.server({ directory: process.cwd() });'
                      'p.event({ event: { type: "session.idle" } });'
                      'await new Promise((done) => setTimeout(done, 500));')
            done = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                                  encoding="utf-8", timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("[bossku-sync]", done.stderr)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_it_syncs_on_opencode_1_idle_and_when_an_opencode_2_run_ends(self):
        # OpenCode 2 loads only a default {id, setup} and has no session.idle; OpenCode 1 calls default.server.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".config" / "opencode").mkdir(parents=True)
            calls, recorder = home / "calls", home / "record.py"
            calls.mkdir()
            # One file per call. The children start together, and on Windows two processes that append to the same
            # file at the same moment can overwrite each other's line, which made this test fail now and then.
            recorder.write_text("import os, sys, tempfile\nfd, _ = tempfile.mkstemp(dir=sys.argv[1])\n"
                                "os.write(fd, ' '.join(sys.argv[2:]).encode('utf-8'))\nos.close(fd)\n", encoding="utf-8")
            with mock.patch("bossku.hooks.resolve_bossku_argv", return_value=[sys.executable, str(recorder), str(calls)]):
                install_hooks(home=home, tools=("opencode",))
            plugin = home / ".config" / "opencode" / "plugins" / "bossku-sync.js"
            module = plugin.with_suffix(".mjs")
            module.write_text(plugin.read_text(encoding="utf-8"), encoding="utf-8")
            script = (f'const plugin = (await import("{module.as_uri()}")).default;'
                      'if (plugin.id !== "bossku-sync" || typeof plugin.setup !== "function") process.exit(3);'
                      'const v1 = await plugin.server({ directory: "/one" });'
                      'v1.event({ event: { type: "session.updated" } });'
                      'v1.event({ event: { type: "session.idle" } });'
                      'async function* events() {'
                      '  yield { type: "session.idle" };'
                      '  yield { type: "session.execution.succeeded", data: { sessionID: "a" } };'
                      '  yield { type: "session.execution.interrupted", data: { sessionID: "b", reason: "shutdown" } };'
                      '  yield { type: "session.execution.failed", location: { directory: "/other" }, data: {} };'
                      '}'
                      'const stop = await plugin.setup({ location: { directory: "/two" }, event: { subscribe: events } });'
                      'await new Promise((done) => setTimeout(done, 200)); stop();')
            done = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True,
                                  encoding="utf-8", timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            want = sorted(f"sync-hook --project {d}" for d in ("/one", "/two", "/other"))

            def recorded() -> list[str]:
                return sorted(p.read_text(encoding="utf-8") for p in calls.iterdir())

            for _ in range(200):   # the children are detached: wait for them, then make sure no fourth one comes
                if len([call for call in recorded() if call]) >= len(want):   # a file is empty until its child writes
                    break
                time.sleep(0.1)
            time.sleep(0.5)
            self.assertEqual(recorded(), want)


class InstallProfileTests(unittest.TestCase):
    """A11: a plain `bossku install` keeps the installed profile; only a new install starts at lean."""

    def run_install(self, home, *flags):
        with mock.patch("bossku.cli.install_user", return_value={"hooks": {}}) as install:
            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["install", "--root", str(ROOT), "--home", str(home), *flags])
        self.assertEqual(code, 0)
        return install.call_args.kwargs["profile"]

    def test_the_installed_profile_is_kept_and_new_installs_get_lean(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertEqual(self.run_install(home), "lean")
            for kept in ("full", "core", "lean"):
                save_user_config({"installed_from": str(ROOT), "profile": kept}, home)
                self.assertEqual(self.run_install(home), kept)
            save_user_config({"profile": "full"}, home)
            self.assertEqual(self.run_install(home, "--profile", "core"), "core")
            save_user_config({"profile": "nonsense"}, home)
            self.assertEqual(self.run_install(home), "lean")


class CodexConfigTests(unittest.TestCase):
    """A15: edit only [features], leave an explicit false alone, never write TOML Codex cannot read."""

    def config(self, tmp, text):
        codex = Path(tmp) / ".codex"
        codex.mkdir()
        path = codex / "config.toml"
        path.write_bytes(text.encode("utf-8"))
        return path

    def test_session_brief_install_and_uninstall_are_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            path = self.config(tmp, "").with_name("hooks.json")
            other = command_hook("echo mine")
            path.write_text(json.dumps({"hooks": {"SessionStart": [other]}}), encoding="utf-8")
            result = install_hooks(home=home, tools=("codex",))["codex"]
            self.assertIn("SessionStart", result["events"])
            data = json.loads(path.read_bytes())["hooks"]
            self.assertEqual(data["SessionStart"][0], other)
            self.assertIn("session-brief", data["SessionStart"][1]["hooks"][0]["command"])
            self.assertEqual(data["SessionEnd"][0]["hooks"][0]["timeout"], 3)
            before = path.read_bytes()
            self.assertEqual(install_hooks(home=home, tools=("codex",))["codex"]["status"], "already_installed")
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(uninstall_hooks(home=home, tools=("codex",))["codex"]["status"], "removed")
            self.assertEqual(json.loads(path.read_bytes())["hooks"], {"SessionStart": [other]})
            self.assertEqual(uninstall_hooks(home=home, tools=("codex",))["codex"]["status"], "not_installed")

    def test_native_memory_setting_preserves_the_rest_of_the_config(self):
        from bossku.install import disable_codex_memories

        variants = [
            ('model = "gpt"\n[other]\nmemories = true\n', True),
            ('[features]\r\nhooks = true\r\nmemories = true # comment\r\n', True),
            ('features.memories = true # comment\nfeatures.hooks = true\n', True),
            ('features = { hooks = true, memories = true }\n', True),
            ('features = { hooks = true }\n', True),
            ('[features]\nmemories = false # leave it\n', False),
        ]
        for original, changed in variants:
            with self.subTest(original=original), tempfile.TemporaryDirectory() as tmp:
                path = self.config(tmp, original)
                parsed = tomllib.loads(original)
                parsed.setdefault("features", {})["memories"] = False
                self.assertEqual(disable_codex_memories(Path(tmp))["changed"], changed)
                raw = path.read_bytes()
                self.assertEqual(tomllib.loads(raw.decode("utf-8")), parsed)
                if "\r\n" in original:
                    self.assertEqual(raw.count(b"\r\n"), raw.count(b"\n"))
                if "# comment" in original:
                    self.assertIn(b"# comment", raw)
                self.assertFalse(disable_codex_memories(Path(tmp))["changed"])
                self.assertEqual(path.read_bytes(), raw)

    def test_missing_memory_setting_is_added_to_a_crlf_features_table(self):
        from bossku.install import disable_codex_memories

        with tempfile.TemporaryDirectory() as tmp:
            path = self.config(tmp, "[features] # keep\r\nhooks = true\r\n")
            self.assertTrue(disable_codex_memories(Path(tmp))["changed"])
            self.assertEqual(path.read_bytes(), b"[features] # keep\r\nmemories = false\r\nhooks = true\r\n")

    def test_config_replace_failure_keeps_the_original_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            save_user_config({"profile": "core"}, home)
            with mock.patch("bossku.paths.os.replace", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    save_user_config({"profile": "full"}, home)
            cfg = home / ".bosskuai" / "config.json"
            self.assertEqual(json.loads(cfg.read_bytes()), {"profile": "core"})
            self.assertEqual(list(cfg.parent.iterdir()), [cfg])

    def test_an_explicit_false_is_kept_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = "[features]\nhooks = false # off on purpose\n"
            path = self.config(tmp, original)
            result = install_hooks(home=Path(tmp), tools=("codex",))["codex"]
            self.assertEqual(path.read_bytes().decode("utf-8"), original)
            self.assertEqual(result["status"], "disabled_by_user")
            self.assertEqual(result["features"]["status"], "disabled_by_user")
            self.assertIn("hooks = false", result["features"]["warning"])
            self.assertFalse(list(path.parent.glob("config.toml.bak-*")))

    def test_only_the_features_table_is_edited_and_other_tables_keep_their_hooks_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.config(tmp, "[other]\nhooks = false\n\n[features]   # flags\nfoo = 1\n")
            result = enable_codex_hooks_feature(Path(tmp))
            self.assertEqual(result["status"], "installed")
            data = tomllib.loads(path.read_text(encoding="utf-8"))
            self.assertIs(data["features"]["hooks"], True)
            self.assertIs(data["other"]["hooks"], False)
            self.assertEqual(data["features"]["foo"], 1)

    def test_a_hooks_key_in_another_table_is_not_taken_for_ours(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.config(tmp, "[other]\nhooks = true\n")
            self.assertEqual(enable_codex_hooks_feature(Path(tmp))["status"], "installed")
            data = tomllib.loads(path.read_text(encoding="utf-8"))
            self.assertIs(data["features"]["hooks"], True)

    def test_windows_line_endings_stay_windows_line_endings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.config(tmp, "[model]\r\nname = \"gpt\"\r\n\r\n[features] # x\r\nfoo = 1\r\n")
            enable_codex_hooks_feature(Path(tmp))
            raw = path.read_bytes()
            self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))
            self.assertIs(tomllib.loads(raw.decode("utf-8"))["features"]["hooks"], True)

    def test_a_utf8_bom_is_kept_and_does_not_block_the_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.config(tmp, chr(0xFEFF) + "[features] # x" + chr(13) + chr(10) + "foo = 1" + chr(13) + chr(10))
            self.assertEqual(enable_codex_hooks_feature(Path(tmp))["status"], "installed")
            raw = path.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf[features]"))
            self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))
            data = tomllib.loads(raw.decode("utf-8-sig"))
            self.assertEqual(data["features"], {"foo": 1, "hooks": True})
            self.assertEqual(enable_codex_hooks_feature(Path(tmp))["status"], "already_installed")

    def test_a_config_that_is_not_valid_toml_is_left_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = "[features\nhooks =\n"
            path = self.config(tmp, broken)
            result = enable_codex_hooks_feature(Path(tmp))
            self.assertEqual(result["status"], "skipped_invalid_toml")
            self.assertIn("warning", result)
            self.assertEqual(path.read_text(encoding="utf-8"), broken)


class SavedAfterAReadTests(unittest.TestCase):
    """A29: `grep x && bossku remember ...` is a save; a read-only command that merely mentions it is not."""

    RULE = "From now on we always run the tests before committing."

    @staticmethod
    def turn(command):
        return [
            json.dumps({"type": "user", "message": {"role": "user", "content": SavedAfterAReadTests.RULE}}),
            json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Bash", "input": {"command": command}}]}}),
        ]

    def test_a_save_chained_after_a_read_only_command_counts(self):
        save = 'bossku remember --kind decision "Always run the tests before committing"'
        for command in (f'grep -rn "tests" docs && {save}', f"ls; {save}", f"cat notes.txt | {save}",
                        f"cd /work && {save} && cat decisions.md"):
            with self.subTest(command=command):
                self.assertIsNone(decide(self.turn(command)))

    def test_commands_that_only_read_or_only_mention_the_save_still_do_not_count(self):
        for command in ('grep -n "bossku remember" README.md', 'echo "x; bossku remember --kind decision y"',
                        'cat a.txt && grep -rn "bossku remember" docs', "ls"):
            with self.subTest(command=command):
                self.assertEqual(decide(self.turn(command))[0], "rule")

    def test_a_line_shlex_cannot_read_is_still_judged(self):
        self.assertIsNone(decide(self.turn('bossku remember --kind decision "unbalanced')))


class SettingsBackupTests(unittest.TestCase):
    """A30 / B16: a backup never replaces an earlier one, and an uninstall makes exactly one."""

    @staticmethod
    def clock(step):
        base = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        ticks = iter(range(10_000))

        class Clock:
            @classmethod
            def now(cls, tz=None):
                return base + timedelta(seconds=step * next(ticks))

        return Clock

    def test_install_then_uninstall_in_the_same_instant_keeps_the_original_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".claude").mkdir()
            settings = home / ".claude" / "settings.json"
            original = json.dumps({"hooks": {"Stop": [command_hook("echo mine")]}}, indent=2)
            settings.write_text(original, encoding="utf-8")
            with mock.patch("bossku.hooks.datetime", self.clock(0)):
                install_hooks(home=home, tools=("claude_code",))
                uninstall_hooks(home=home, tools=("claude_code",))
            backups = list(settings.parent.glob("settings.json.bak-*"))
            self.assertEqual([b.read_text(encoding="utf-8") for b in backups], [original])

    def test_uninstalling_every_claude_hook_makes_one_backup_of_the_full_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".claude").mkdir()
            settings = home / ".claude" / "settings.json"
            with mock.patch("bossku.hooks.datetime", self.clock(1)):
                install_hooks(home=home, tools=("claude_code",))
                before = set(settings.parent.glob("settings.json.bak-*"))
                full_state = settings.read_text(encoding="utf-8")
                self.assertEqual(uninstall_hooks(home=home, tools=("claude_code",))["claude_code"]["status"], "removed")
            made = set(settings.parent.glob("settings.json.bak-*")) - before
            self.assertEqual(len(made), 1)
            self.assertEqual(json.loads(made.pop().read_text(encoding="utf-8")), json.loads(full_state))
            self.assertEqual(settings_of(home)["hooks"], {})


class ExitCodeTests(unittest.TestCase):
    """B13: a hook installer that failed turns into exit code 1; the JSON on stdout stays the same."""

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(list(argv))
        return code, out.getvalue()

    def test_a_corrupt_hook_file_fails_the_command_but_the_other_tools_are_still_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".cursor").mkdir()
            (home / ".cursor" / "hooks.json").write_text("{ not json", encoding="utf-8")
            (home / ".claude").mkdir()
            code, output = self.run_main("--home", str(home), "hooks", "install")
            self.assertEqual(code, 1)
            result = json.loads(output)
            self.assertEqual(result["cursor"]["status"], "error")
            self.assertEqual(result["claude_code"]["status"], "installed")
            self.assertEqual(self.run_main("--home", str(home), "hooks", "uninstall")[0], 1)

    def test_an_unknown_tool_fails_and_a_clean_run_still_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertEqual(self.run_main("--home", str(home), "hooks", "install", "--tools", "bogus")[0], 1)
            self.assertEqual(self.run_main("--home", str(home), "hooks", "install")[0], 0)
            self.assertEqual(self.run_main("--home", str(home), "hooks", "uninstall")[0], 0)

    def test_install_update_and_purge_report_a_hook_failure_in_their_exit_code(self):
        failed = {"cursor": {"status": "error", "message": "boom"}, "codex": {"status": "installed"}}
        fine = {"cursor": {"status": "installed"}}
        with tempfile.TemporaryDirectory() as tmp:
            base = ("--home", tmp, "--root", str(ROOT))
            for target, argv, key in (("bossku.cli.install_user", ("install",), "hooks"),
                                      ("bossku.cli.update_user", ("update",), "hooks"),
                                      ("bossku.cli.uninstall_user", ("uninstall", "--purge"), "hooks_removed")):
                with self.subTest(command=argv[0]):
                    with mock.patch(target, return_value={key: failed}):
                        self.assertEqual(self.run_main(*argv, *base)[0], 1)
                    with mock.patch(target, return_value={key: fine}):
                        self.assertEqual(self.run_main(*argv, *base)[0], 0)
            with mock.patch("bossku.cli.uninstall_user", return_value={"hooks_removed": None}):
                self.assertEqual(self.run_main("uninstall", *base)[0], 0)


class ColdStartAndAuditTests(unittest.TestCase):
    """A15 / B03: every hook run starts with `import bossku.cli`, so what that import loads is paid on each prompt."""

    def test_the_hook_entry_point_does_not_load_tomllib_or_shlex(self):
        code = "import sys, bossku.cli; print(sorted({'tomllib', 'shlex'} & set(sys.modules)))"
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run([sys.executable, "-c", code], cwd=tmp, capture_output=True, text=True,
                                 env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.assertEqual(run.stdout.strip(), "[]", run.stderr)

    def test_the_skill_audit_prints_how_many_descriptions_lack_use_when(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["skills", "audit", "--root", str(ROOT)]), 0)
        missing = len(audit_skills(ROOT)["custom_descriptions_without_use_when"])
        self.assertIn(f"custom descriptions without 'Use when': {missing}", out.getvalue().splitlines())


class BoundedTranscriptReadTests(unittest.TestCase):
    """B25: the gate reads the session from the end; its verdict must equal the one from reading all of it."""

    @staticmethod
    def user(text):
        return json.dumps({"type": "user", "message": {"role": "user", "content": text}}, ensure_ascii=False)

    @staticmethod
    def edit(path):
        return json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Edit", "input": {"file_path": path}}]}})

    @staticmethod
    def shell(command):
        return json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": command}}]}})

    @staticmethod
    def whole_read(path):
        """The gate's read before B25: the whole file, one line per LF (the Node gate splits the same way)."""
        text = path.read_bytes().decode("utf-8", errors="replace")
        return [line.removesuffix("\r") for line in text.split("\n")]

    def transcript(self):
        feedback = json.dumps({"type": "user", "isMeta": True, "message": {"content": "x " + VERIFY_REASON}})
        return [
            self.user("Fix a.py"), self.edit("a.py"), feedback, self.shell("python a.py"),
            self.user("From now on we always lint first. Also add b" + chr(0x2028) + "c"), self.edit("b.py"),
            json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok " + "x" * 400}]}}),
            self.user("Add c.py with a helper function " + "y" * 3000), self.edit("c.py"), feedback,
            self.user("<system-reminder>not typed by a person</system-reminder>"),
            self.shell('grep -n x && bossku remember --kind decision "lint first"'),
            self.user("Now fix d.py"), self.edit("d.py"), "not json", "",
        ]

    def test_every_prefix_of_a_transcript_gets_the_same_verdict_from_the_bounded_read(self):
        lines = self.transcript()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            for newline in ("\n", "\r\n"):
                for count in range(len(lines) + 1):
                    path.write_bytes(newline.join(lines[:count]).encode("utf-8"))
                    whole = decide(self.whole_read(path))
                    for block in (16, 200, 5000, 1 << 19):
                        with self.subTest(count=count, block=block, newline=repr(newline)):
                            self.assertEqual(decide(_turn_lines(str(path), block)), whole)

    def test_a_long_session_is_cut_at_the_latest_prompt(self):
        older = [self.user(f"Question {i}") for i in range(300)]
        recent = [self.user("Fix e.py"), self.edit("e.py")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            path.write_text("\n".join(older + recent), encoding="utf-8")
            self.assertEqual(_turn_lines(str(path), 400), recent)
            self.assertEqual(gate_output(json.dumps({"transcript_path": str(path)}))["decision"], "block")

    def test_a_turn_longer_than_one_block_is_parsed_for_prompts_only_once(self):
        lines = [self.user("Fix f.py")] + [self.edit(f"{i}.py") for i in range(600)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            path.write_text("\n".join(lines), encoding="utf-8")
            with mock.patch("bossku.gate._is_prompt_line", return_value=False) as checked:
                self.assertEqual(_turn_lines(str(path), 1000), lines)   # no prompt in the tail: the whole file
            self.assertLess(checked.call_count, len(lines) // 10)   # the tail block only, not every line again per pass
            self.assertEqual(len({call.args[0] for call in checked.call_args_list}), checked.call_count)

    def test_a_prompt_with_a_raw_line_separator_is_still_one_line(self):
        prompt = self.user("From now on we always lint first. Also add b" + chr(0x2028) + "c")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            path.write_text("\n".join([self.user("Hello")] * 200 + [prompt, self.edit("b.py")]), encoding="utf-8")
            for block in (400, 1 << 19):
                with self.subTest(block=block):
                    lines = _turn_lines(str(path), block)
                    self.assertIn(prompt, lines)
                    self.assertEqual(decide(lines)[0], "verify")

    def test_without_a_prompt_every_line_is_read(self):
        lines = [self.edit(f"{i}.py") for i in range(40)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            path.write_text("\n".join(lines), encoding="utf-8")
            self.assertEqual(_turn_lines(str(path), 64), lines)
            path.write_text("", encoding="utf-8")
            self.assertEqual(_turn_lines(str(path), 64), [])


@unittest.skipUnless(sys.platform == "win32" and shutil.which("powershell"), "Windows PowerShell only")
class CodexWrapperEncodingTests(unittest.TestCase):
    """A07: the PowerShell wrapper must pass a non-ASCII project path on to bossku unchanged."""

    def test_wrapper_syncs_a_project_whose_folder_name_is_not_ascii(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            vault = Path(tmp) / "vault"
            vault.mkdir()
            save_user_config({"obsidian_vault": str(vault)}, home)
            name = "P" + chr(0x101) + "g" + chr(0x117) + "-proj"
            project = Path(tmp) / name
            (project / ".bossku" / "memory").mkdir(parents=True)
            (project / ".bossku" / "memory" / "decisions.md").write_text("## 2026-01-01\n\nA rule.\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
            env.update(USERPROFILE=str(home), HOME=str(home), PYTHONPATH=str(ROOT))
            done = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(ROOT / "scripts" / "codex-sync-hook.ps1")],
                input=json.dumps({"cwd": str(project)}, ensure_ascii=False).encode("utf-8"),
                capture_output=True, env=env, cwd=str(ROOT), timeout=180)
            self.assertIn(b'"continue"', done.stdout)
            synced = sorted(str(p.relative_to(vault)) for p in vault.rglob("*"))
            self.assertTrue(arrives(vault / "BosskuAI" / name / "decisions.md"),
                            f"wrapper stderr={done.stderr!r} vault={synced!r}")


class BomPayloadTests(unittest.TestCase):
    """Some PowerShell setups (the GitHub windows-latest runner) put a UTF-8 BOM before a payload piped to a native
    command. The JSON parse failed on it, and the hook quietly synced its own working folder instead."""

    def test_a_payload_that_starts_with_a_bom_still_names_the_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            vault = Path(tmp) / "vault"
            vault.mkdir()
            save_user_config({"obsidian_vault": str(vault)}, home)
            project = Path(tmp) / "bom-proj"
            (project / ".bossku" / "memory").mkdir(parents=True)
            (project / ".bossku" / "memory" / "decisions.md").write_text("## 2026-01-01\n\nA rule.\n", encoding="utf-8")
            env = dict(os.environ, USERPROFILE=str(home), HOME=str(home), PYTHONPATH=str(ROOT))
            payload = b"\xef\xbb\xbf" + json.dumps({"cwd": str(project)}).encode("utf-8")
            done = subprocess.run([sys.executable, "-m", "bossku", "sync-hook"], input=payload,
                                  capture_output=True, env=env, cwd=str(ROOT), timeout=180)
            self.assertIn(b'"started"', done.stdout, done.stdout + done.stderr)
            self.assertTrue(arrives(vault / "BosskuAI" / "bom-proj" / "decisions.md"))


if __name__ == "__main__":
    unittest.main()
