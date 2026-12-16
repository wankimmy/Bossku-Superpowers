"""A hook answers its host at once, whatever the pipe, the vault or the notes do.

2026-12-16: Codex showed "Stop hook failed: hook timed out after 20s" again and again. Two causes: a hook waited for the
end of its input, which never comes when the host keeps the pipe open, and the vault sync ran while Codex waited."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bossku import hooks
from bossku.filelock import locked
from bossku.memory import save_user_config
from bossku.paths import user_config_dir

ROOT = Path(__file__).resolve().parents[1]
ANSWER_WITHIN = 8.0     # seconds; a slow CI runner needs about 2 for PowerShell plus Python, the hosts allow 10 to 20


def hook_commands() -> dict[str, list[str]]:
    """Every command bossku wires into a host, as this checkout would run it."""
    py = [sys.executable, "-m", "bossku"]
    found = {"sync-hook": [*py, "sync-hook"], "skill-hint": [*py, "skill-hint", "--host", "codex"],
             "session-brief": [*py, "session-brief"], "verify-gate": [*py, "verify-gate"], "learn-gate": [*py, "learn-gate"]}
    if shutil.which("node"):
        found["guard"] = ["node", str(ROOT / "hooks" / "guard.mjs"), "--host", "codex"]
        for name in ("guard", "post-edit", "session-start", "stop-gate"):
            found[f"{name}.mjs"] = ["node", str(ROOT / "hooks" / f"{name}.mjs")]
    if sys.platform == "win32" and shutil.which("powershell"):
        found["codex wrapper"] = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                  str(ROOT / "scripts" / "codex-sync-hook.ps1")]
    elif sys.platform != "win32" and shutil.which("bash"):
        found["codex wrapper"] = ["bash", str(ROOT / "scripts" / "codex-sync-hook.sh")]
    return found


class HookAnswersTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        self.vault = Path(self._tmp.name) / "vault"
        self.project = Path(self._tmp.name) / "proj"
        self.vault.mkdir()
        notes = self.project / ".bossku" / "memory"
        notes.mkdir(parents=True)
        (notes / "decisions.md").write_text("## 2026-01-01\n\nA rule.\n", encoding="utf-8")
        save_user_config({"obsidian_vault": str(self.vault)}, self.home)
        self.env = dict(os.environ, USERPROFILE=str(self.home), HOME=str(self.home), PYTHONPATH=str(ROOT))
        self.payload = json.dumps({"cwd": str(self.project), "hook_event_name": "Stop", "prompt": "fix this bug",
                                   "session_id": "s", "tool_name": "Bash", "tool_input": {"command": "git status"}}).encode()

    def copied(self) -> bool:
        return (self.vault / "BosskuAI" / "proj" / "decisions.md").is_file()

    def wait_for_copy(self) -> bool:
        end = time.monotonic() + 60
        while not self.copied() and time.monotonic() < end:
            time.sleep(0.1)
        return self.copied()

    def answer(self, command: list[str], payload: bytes | None = None) -> tuple[float, bytes]:
        """Seconds until the hook has exited and closed its output, with the input pipe left open all along."""
        started = time.monotonic()
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              env=self.env, cwd=str(ROOT)) as child:
            child.stdin.write(self.payload if payload is None else payload)
            child.stdin.flush()
            # Read the output while the input stays open; communicate() would close it.
            got: list[bytes] = []
            reader = threading.Thread(target=lambda: got.append(child.stdout.read()), daemon=True)
            reader.start()
            reader.join(ANSWER_WITHIN + 4)
            took = time.monotonic() - started
            if reader.is_alive():
                child.kill()
            return took, b"".join(got)

    def test_every_hook_answers_while_the_host_keeps_the_pipe_open(self):
        for name, command in hook_commands().items():
            with self.subTest(hook=name):
                took, _ = self.answer(command)
                self.assertLess(took, ANSWER_WITHIN, f"{name} waited for the end of its input")

    def test_odd_messages_do_not_hold_any_hook(self):
        for label, payload in {"nothing": b"", "not JSON": b"hello", "half a message": self.payload[:-9],
                               "a byte-order mark": b"\xef\xbb\xbf" + self.payload,
                               "a long tail of spaces": self.payload + b" " * 5000 + b"\n"}.items():
            for name in ("sync-hook", "guard.mjs", "codex wrapper"):
                command = hook_commands().get(name)
                if command:
                    with self.subTest(hook=name, message=label):
                        self.assertLess(self.answer(command, payload)[0], ANSWER_WITHIN)

    def test_a_complete_message_with_a_long_tail_is_answered_without_waiting(self):
        read, write = os.pipe()
        sender = threading.Thread(target=os.write, args=(write, self.payload + b" " * 5000 + b"\n"), daemon=True)
        sender.start()      # more than a Windows pipe holds, so it needs a reader
        started = time.monotonic()
        got = hooks._read_message(read)
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(json.loads(got)["cwd"], str(self.project))
        # The pipe is left alone: its reader or writer may still be in a call, and reading or closing it here can block.

    def test_a_message_that_never_ends_does_not_hold_any_hook(self):
        for name in ("sync-hook", "guard.mjs", "codex wrapper"):
            command = hook_commands().get(name)
            if not command:
                continue
            with self.subTest(hook=name), subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                                           stderr=subprocess.DEVNULL, env=self.env, cwd=str(ROOT)) as child:
                started = time.monotonic()
                with contextlib.suppress(OSError):      # the hook is gone: the pipe breaks
                    child.stdin.write(self.payload[:-9])
                    while child.poll() is None and time.monotonic() - started < 12:
                        child.stdin.write(b" ")
                        child.stdin.flush()
                        time.sleep(0.4)
                child.poll() is None and child.kill()
                self.assertLess(time.monotonic() - started, 9.5, "the shortest limit a host gives is 10 s")
                with contextlib.suppress(OSError):
                    child.stdin.close()

    def test_an_older_sync_never_hides_a_newer_failure(self):
        hooks._record_sync(self.home, {"status": "error", "reason": "new"}, self.project, 200.0)
        hooks._record_sync(self.home, {"status": "ok"}, self.project, 100.0)
        self.assertEqual(hooks.last_sync(self.home)["reason"], "new")

    def test_a_note_that_cannot_be_replaced_stays_whole_and_is_reported(self):
        from bossku.doctor import sync_problem
        self.assertEqual(hooks.limited_sync(self.project, home=self.home)["status"], "ok")
        copy = self.vault / "BosskuAI" / "proj" / "decisions.md"
        before = copy.read_bytes()
        (self.project / ".bossku" / "memory" / "decisions.md").write_text("## 2026-01-02\n\nNew.\n", encoding="utf-8")
        real = os.replace

        def held(src, dst, **kw):
            if Path(dst).name == "decisions.md":
                raise PermissionError("in use")
            return real(src, dst, **kw)

        with mock.patch("os.replace", held):
            hooks.limited_sync(self.project, home=self.home)
        self.assertEqual(copy.read_bytes(), before)
        self.assertIn("in use", sync_problem(self.home))

    def test_half_a_message_never_syncs_the_folder_the_hook_runs_in(self):
        _, out = self.answer([sys.executable, "-m", "bossku", "sync-hook"], payload=self.payload[:-9])
        self.assertEqual(json.loads(out)["status"], "skipped")

    def test_a_message_that_arrives_slowly_is_read_whole(self):
        read, write = os.pipe()
        def send():
            for part in (self.payload[:20], self.payload[20:40], self.payload[40:]):
                os.write(write, part)
                time.sleep(0.3)
        sender = threading.Thread(target=send)
        sender.start()
        with mock.patch.object(hooks, "STDIN_WAIT", 0.5):     # less than the whole message takes, more than one gap
            got = hooks._read_message(read)
        sender.join()
        os.close(write)
        self.assertEqual(got, self.payload)

    def test_a_sync_stopped_halfway_leaves_the_old_note_whole(self):
        self.assertEqual(hooks.limited_sync(self.project, home=self.home)["status"], "ok")
        copy = self.vault / "BosskuAI" / "proj" / "decisions.md"
        before = copy.read_bytes()
        (self.project / ".bossku" / "memory" / "decisions.md").write_text("## 2026-01-02\n\nA new rule.\n", encoding="utf-8")
        code = ("import os, sys, time; from pathlib import Path; from bossku import hooks\n"
                "hooks.SYNC_LIMIT = 1.0; os.replace = lambda *a, **k: time.sleep(60)\n"     # stuck just before the swap
                "hooks.limited_sync(Path(sys.argv[1]), home=Path(sys.argv[2]))\n")
        subprocess.run([sys.executable, "-c", code, str(self.project), str(self.home)], env=self.env, cwd=str(ROOT), timeout=40)
        self.assertEqual(copy.read_bytes(), before)

    def test_the_codex_wrapper_answers_continue_and_the_notes_still_arrive(self):
        command = hook_commands().get("codex wrapper")
        if not command:
            self.skipTest("no PowerShell or bash")
        took, out = self.answer(command)
        self.assertLess(took, ANSWER_WITHIN)
        self.assertEqual(json.loads(out), {"continue": True})
        self.assertTrue(self.wait_for_copy(), "the background sync did not copy the note")

    @unittest.skipUnless(sys.platform == "win32", "PowerShell only")
    def test_the_wrapper_adds_little_to_powershell_itself(self):
        """Codex allows SessionEnd 3 s in all, so the wrapper is measured against a bare PowerShell on the same machine."""
        bare = min(self.answer(["powershell", "-NoProfile", "-Command", "exit"])[0] for _ in range(3))
        ours = min(self.answer(hook_commands()["codex wrapper"])[0] for _ in range(3))
        self.assertLess(ours - bare, 1.5)

    def test_a_sync_that_hangs_does_not_hold_the_host(self):
        user_config_dir(self.home).mkdir(parents=True, exist_ok=True)
        with locked(user_config_dir(self.home) / "sync.lock"):     # another sync is stuck
            took, out = self.answer([sys.executable, "-m", "bossku", "sync-hook"])
            self.assertLess(took, ANSWER_WITHIN)
            self.assertEqual(json.loads(out)["status"], "started")
            self.assertFalse(self.copied())
        self.assertTrue(self.wait_for_copy(), "it waited for its turn and was not dropped")

    def test_the_first_index_is_never_left_cut(self):
        from bossku import vault
        with mock.patch("os.link", side_effect=KeyboardInterrupt):      # stopped just before it appears
            with self.assertRaises(KeyboardInterrupt):
                vault.write_index(self.vault)
        self.assertEqual(list(self.vault.iterdir()), [])
        self.assertTrue(vault.write_index(self.vault))
        self.assertTrue((self.vault / "Index.md").read_text(encoding="utf-8").startswith("---\ngenerated: true"))

    def test_a_background_sync_has_a_time_limit_and_says_so(self):
        code = ("import sys, time; from pathlib import Path; from bossku import hooks\n"
                "hooks.SYNC_LIMIT = 1.0; hooks.sync_project = lambda *a, **k: time.sleep(60)\n"
                "hooks.limited_sync(Path(sys.argv[1]), home=Path(sys.argv[2]))\n")
        started = time.monotonic()
        subprocess.run([sys.executable, "-c", code, str(self.project), str(self.home)], env=self.env, cwd=str(ROOT), timeout=40)
        self.assertLess(time.monotonic() - started, 20)
        last = hooks.last_sync(self.home)
        self.assertEqual(last["status"], "timeout")
        self.assertIn("1 s", last["reason"])

    def test_the_last_sync_is_recorded_and_doctor_reports_a_failure(self):
        from bossku.doctor import sync_problem
        self.assertIsNone(sync_problem(self.home), "nothing ran yet")
        result = hooks.limited_sync(self.project, home=self.home)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(hooks.last_sync(self.home)["status"], "ok")
        self.assertIsNone(sync_problem(self.home))
        with mock.patch.object(hooks, "sync_project", side_effect=OSError("vault is offline")):
            hooks.limited_sync(self.project, home=self.home)
        self.assertIn("vault is offline", sync_problem(self.home))
        for result in ({"status": "pending", "reason": "vault unavailable"},
                       {"status": "ok", "mirrored": {"status": "error", "reason": "mirror broke"}}):
            with mock.patch.object(hooks, "sync_project", return_value=result):
                hooks.limited_sync(self.project, home=self.home)
            self.assertRegex(sync_problem(self.home), "vault unavailable|mirror broke")
        from bossku.doctor import gather_doctor_issues
        self.assertTrue(any("mirror broke" in issue for issue in gather_doctor_issues(ROOT, self.home)))


class SameHookOnceTests(unittest.TestCase):
    def test_an_older_sync_entry_with_its_own_label_is_folded_into_ours(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".codex").mkdir()
            old = {"hooks": [{"type": "command", "command": "bossku sync-hook", "timeout": 20,
                              "statusMessage": "Syncing Bossku memory to Obsidian"}]}
            mine = {"hooks": [{"type": "command", "command": "node C:/tools/mine.js", "timeout": 5}]}
            path = home / ".codex" / "hooks.json"
            path.write_text(json.dumps({"hooks": {"Stop": [old, mine, old]}}), encoding="utf-8")
            for _ in range(2):
                hooks.install_codex_hook(home)
                stop = json.loads(path.read_text(encoding="utf-8"))["hooks"]["Stop"]
                ours = [e for e in stop if "codex-sync-hook" in json.dumps(e)]
                self.assertEqual(len(ours), 1)
                self.assertIn(mine, stop)


if __name__ == "__main__":
    unittest.main()
