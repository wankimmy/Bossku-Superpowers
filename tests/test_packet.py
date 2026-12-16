"""The review packet: files, flags, risk lines, skip markers, scope, criteria, redaction and the size cap."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bossku.packet import SKIP_MARKER, build_packet, render_packet

SECRET = "API_KEY=sk-live-1234567890abcdef1234"


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=root,
                   capture_output=True, check=True)


def write(root: Path, rel: str, text: str | bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8", newline="\n")


def by_path(packet: dict) -> dict:
    return {f["path"]: f for f in packet["files"]}


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class PacketTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        git(self.root, "init", "-q")

    def commit(self, **files: str):
        for rel, text in files.items():
            write(self.root, rel.replace("__", "/"), text)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "c")

    def test_no_changes_gives_an_empty_packet_and_one_line(self):
        self.commit(**{"a.py": "x = 1\n"})
        packet = build_packet(self.root)
        self.assertTrue(packet["git"])
        self.assertEqual(packet["base"], "HEAD")
        self.assertEqual(packet["files"], [])
        self.assertEqual(packet["diff"], "")
        self.assertEqual(render_packet(packet), "Nothing to review: no uncommitted changes against HEAD.")

    def test_a_modified_tracked_file_has_counts_and_a_diff(self):
        self.commit(**{"a.py": "one\ntwo\nthree\n"})
        write(self.root, "a.py", "one\nTWO\nthree\nfour\n")
        packet = build_packet(self.root)
        self.assertEqual(packet["files"], [
            {"path": "a.py", "status": "M", "added": 2, "removed": 1, "flags": []}])
        self.assertIn("+TWO", packet["diff"])
        self.assertIn("-two", packet["diff"])
        self.assertTrue(packet["source_changed"])

    def test_a_staged_only_change_is_listed(self):
        self.commit(**{"a.py": "one\n"})
        write(self.root, "a.py", "one\ntwo\n")
        git(self.root, "add", "a.py")
        packet = build_packet(self.root)
        self.assertEqual(by_path(packet)["a.py"]["status"], "M")
        self.assertEqual(by_path(packet)["a.py"]["added"], 1)

    def test_a_new_untracked_file_is_listed_with_its_content(self):
        self.commit(**{"a.py": "one\n"})
        write(self.root, "new.py", "print('hi')\n")
        packet = build_packet(self.root)
        self.assertEqual(by_path(packet)["new.py"]["status"], "??")
        self.assertEqual(by_path(packet)["new.py"]["added"], 1)
        self.assertIn("+print('hi')", packet["diff"])
        self.assertIn("new file", packet["diff"])

    def test_an_ignored_untracked_file_is_left_out(self):
        self.commit(**{".gitignore": "junk.txt\n"})
        write(self.root, "junk.txt", "x\n")
        self.assertEqual(build_packet(self.root)["files"], [])

    def test_a_deleted_file_has_status_d(self):
        self.commit(**{"a.py": "one\ntwo\n"})
        (self.root / "a.py").unlink()
        packet = build_packet(self.root)
        self.assertEqual(by_path(packet)["a.py"]["status"], "D")
        self.assertEqual(by_path(packet)["a.py"]["removed"], 2)

    def test_a_renamed_file_has_status_r_and_the_new_path(self):
        self.commit(**{"old_name.py": "".join(f"line {i}\n" for i in range(20))})
        git(self.root, "mv", "old_name.py", "new_name.py")
        packet = build_packet(self.root)
        self.assertEqual([f["path"] for f in packet["files"]], ["new_name.py"])
        self.assertEqual(packet["files"][0]["status"], "R")

    def test_names_with_a_space_or_a_non_ascii_letter_are_kept_whole(self):
        self.commit(**{"my file.py": "a\n", "café.py": "a\n"})
        write(self.root, "my file.py", "a\nb\n")
        write(self.root, "café.py", "a\nb\n")
        write(self.root, "sp ace/ñ.txt", "new\n")
        packet = build_packet(self.root)
        self.assertEqual(sorted(by_path(packet)), ["café.py", "my file.py", "sp ace/ñ.txt"])
        self.assertEqual(by_path(packet)["café.py"]["added"], 1)
        self.assertIn("+b", packet["diff"])
        self.assertIn("+new", packet["diff"])

    def test_a_repo_with_no_commit_uses_staged_and_untracked_files(self):
        write(self.root, "staged.py", "a\nb\n")
        git(self.root, "add", "staged.py")
        write(self.root, "loose.py", "c\n")
        packet = build_packet(self.root)
        self.assertTrue(packet["git"])
        self.assertEqual(packet["base"], "none")
        self.assertEqual(by_path(packet)["staged.py"]["status"], "A")
        self.assertEqual(by_path(packet)["loose.py"]["status"], "??")
        self.assertIn("+a", packet["diff"])
        self.assertIn("+c", packet["diff"])

    def test_a_folder_that_is_not_a_git_repo_says_so(self):
        with tempfile.TemporaryDirectory() as other:
            packet = build_packet(Path(other))
            self.assertFalse(packet["git"])
            self.assertTrue(packet["error"])
            self.assertEqual(packet["files"], [])
            text = render_packet(packet)
            self.assertIn(packet["error"], text)
            self.assertIn("list of changed files", text)

    def test_a_missing_folder_does_not_raise(self):
        packet = build_packet(self.root / "nope")
        self.assertFalse(packet["git"])

    def test_flags_are_set_for_each_kind_of_file(self):
        self.commit(**{"README.md": "x\n"})
        cases = {
            "package.json": ["security", "manifest"],
            "Dockerfile": ["security", "infra"],
            "db/migrations/001_init.py": ["migration"],
            "schema.sql": ["migration"],
            "app/login_controller.py": ["auth"],
            "app/billing.py": ["payments"],
            "tests/test_x.py": ["test"],
            "web/__tests__/a.js": ["test"],
            "web/a.spec.ts": ["test"],
            "pkg/a_test.go": ["test"],
            "src/FooTest.php": ["test"],
            "src/plain.py": [],
        }
        for rel in cases:
            write(self.root, rel, "x\n")
        files = by_path(build_packet(self.root))
        for rel, flags in cases.items():
            self.assertEqual(sorted(files[rel]["flags"]), sorted(flags), rel)

    def test_source_changed_without_a_test_is_a_risk(self):
        self.commit(**{"a.py": "a\n"})
        write(self.root, "a.py", "b\n")
        packet = build_packet(self.root)
        self.assertEqual(packet["risk"], ["source changed but no test file changed"])
        self.assertFalse(packet["tests_changed"])

    def test_a_test_file_changed_with_the_source_clears_that_risk(self):
        self.commit(**{"a.py": "a\n"})
        write(self.root, "a.py", "b\n")
        write(self.root, "tests/test_a.py", "def test_a():\n    pass\n")
        packet = build_packet(self.root)
        self.assertEqual(packet["risk"], [])
        self.assertTrue(packet["tests_changed"])

    def test_docs_only_change_needs_no_test(self):
        self.commit(**{"README.md": "a\n"})
        write(self.root, "README.md", "b\n")
        packet = build_packet(self.root)
        self.assertFalse(packet["source_changed"])
        self.assertEqual(packet["risk"], [])

    def test_skip_markers_are_counted_and_the_deep_security_line_lists_the_flags(self):
        self.commit(**{"README.md": "a\n"})
        write(self.root, "tests/test_login.py", "import pytest\n@pytest.mark.skip\ndef test_a():\n    pass\n")
        write(self.root, "db/migrations/1.sql", "select 1;\n")
        write(self.root, "src/payment.py", "x = 1\n")
        write(self.root, "package.json", "{}\n")
        packet = build_packet(self.root)
        self.assertEqual(packet["risk"], [
            "1 skip marker(s) added in tests (a skipped test proves nothing)",
            "deep security pass: auth, payments, migration, manifest",
        ])

    def test_risk_lines_come_in_the_stated_order(self):
        self.commit(**{"README.md": "a\n"})
        write(self.root, "src/app.py", "x = 1\n")
        write(self.root, "tests/a.spec.js", "it.skip('x', () => {})\n")
        write(self.root, ".github/workflows/ci.yml", "on: push\n")
        risk = build_packet(self.root)["risk"]
        self.assertEqual(len(risk), 2)   # a test file changed, so no "no test" line
        self.assertTrue(risk[0].startswith("1 skip marker(s)"))
        self.assertEqual(risk[1], "deep security pass: infra")

    def test_skip_markers_are_found_only_on_added_lines_in_test_files(self):
        self.commit(**{"tests__test_a.py": "import unittest\n@unittest.skip('old')\ndef a(): pass\n",
                       "src__b.py": "x = 1\n"})
        write(self.root, "tests/test_a.py", "import unittest\ndef a(): pass\n@pytest.mark.skip\ndef b(): pass\n")
        write(self.root, "src/b.py", "x = 1\n@pytest.mark.skip\n")   # not a test file
        packet = build_packet(self.root)
        self.assertEqual(packet["skip_markers"], [{"path": "tests/test_a.py", "text": "@pytest.mark.skip"}])

    def test_a_skip_marker_in_a_new_untracked_test_file_is_found(self):
        self.commit(**{"README.md": "a\n"})
        write(self.root, "web/a.test.js", "describe.skip('x', () => {})\n")
        packet = build_packet(self.root)
        self.assertEqual([m["path"] for m in packet["skip_markers"]], ["web/a.test.js"])

    def test_the_skip_marker_pattern_matches_the_hook_cases(self):
        for text in ("it.skip('a')", "describe.skip('a')", "xit('a')", "xdescribe ('a')", "test.todo('a')",
                     "@pytest.mark.skip", "@pytest.mark.skip(reason='x')", "@pytest.mark.xfail", "@unittest.skip('x')",
                     "@unittest.expectedFailure", "#[ignore]", "@Disabled", "@Ignore"):
            self.assertTrue(SKIP_MARKER.search(text), text)
        # A skip with a condition is how a suite handles a missing tool: not a test switched off.
        for text in ("def skipper(): pass", "@pytest.mark.skipif(sys.platform == 'win32')", "pytest.skip('no docker')",
                     "@unittest.skipUnless(shutil.which('git'), 'git is not installed')", "@unittest.skipIf(x, 'y')",
                     "self.skipTest('no network')", "t.Skip()", "$this->markTestSkipped()", "exit('a')"):
            self.assertIsNone(SKIP_MARKER.search(text), text)

    def test_every_file_the_guard_calls_a_credential_is_listed_and_never_shown(self):
        # The names come from hooks/guard.mjs (SECRET_NAME, the .env rule, .keystore, .aws/credentials): a file the
        # guard refuses to commit must not be printed into the agent's context by the packet either.
        self.commit(**{"README.md": "a\n", "tracked.pem": "old\n"})
        secret = "hunter2-PACKET-SECRET"
        names = [".env", ".env.local", ".pgpass", "_netrc", ".netrc", "creds.md", "id_rsa", "id_dsa", "id_ecdsa",
                 "id_ed25519", "id_ecdsa.pub", "store.p12", "store.pfx", "store.jks", "release.keystore", "server.key",
                 "ca.pem", "secrets.json", "credentials.json", ".npmrc", ".pypirc", ".htpasswd", "vpn.ovpn",
                 ".aws/credentials", "deep/nested/.env.production"]
        for rel in names:
            write(self.root, rel, f"password={secret}\n")
        write(self.root, "tracked.pem", f"new {secret}\n")
        write(self.root, "notes.txt", f"-----BEGIN OPENSSH PRIVATE KEY-----\n{secret}\n-----END OPENSSH PRIVATE KEY-----\n")
        for rel in (".env.example", ".env.d.ts", "debug.keystore", "aws/credentials.md"):   # meant to be committed
            write(self.root, rel, "SHOWN-ON-PURPOSE\n")
        # Code that only names the marker is not a key: the packet must still show it.
        write(self.root, "scan.py", 'MARKER = "PRIVATE KEY-----"  # SHOWN-CODE\n')
        packet = build_packet(self.root)
        text = render_packet(packet) + json.dumps(packet)
        self.assertNotIn(secret, text)
        withheld = {c["path"] for c in packet["cut"] if "withheld on purpose" in c["reason"]}
        self.assertEqual(withheld, {*names, "tracked.pem", "notes.txt"})
        self.assertEqual(text.count("SHOWN-ON-PURPOSE") // 2, 4)   # once in the text, once in the JSON, per file
        self.assertIn("SHOWN-CODE", text)
        listed = {f["path"] for f in packet["files"]}
        self.assertTrue({*names, "notes.txt"} <= listed)

    def test_the_test_folders_are_the_ones_the_post_edit_hook_knows(self):
        from bossku.packet import _is_test
        for path in ("test/a.js", "tests/a.py", "src/__tests__/a.tsx", "spec/a_spec.rb", "Tests/Unit/ATest.php",
                     "pkg/a_test.go", "src/a.spec.ts", "test_a.py"):
            self.assertTrue(_is_test(path), path)
        for path in ("src/latest/a.js", "contest/a.py", "src/attest.py"):
            self.assertFalse(_is_test(path), path)
        self.commit(**{"test/a.js": "it('a', () => {});\n"})
        write(self.root, "test/a.js", "it.skip('a', () => {});\n")
        packet = build_packet(self.root)
        self.assertEqual([m["path"] for m in packet["skip_markers"]], ["test/a.js"])

    def test_auth_means_login_code_not_any_path_with_the_letters_in_it(self):
        from bossku.packet import _flags
        for path in ("app/auth/guard.py", "src/LoginController.php", "api/oauth2/callback.ts", "lib/password_reset.rb",
                     "app/Policies/InvoicePolicy.php", "auth/session.py", "src/tokens/refresh.ts", "permissions.py",
                     "src/SignIn.tsx", "app/sign_in.py", "pages/sign-up.vue", "views/log_out.html"):
            self.assertIn("auth", _flags(path), path)
        for path in ("hooks/session-start.mjs", "lib/tokenizer.py", "docs/author.md", "src/sessionless_cache.py",
                     "src/authority_map.py", "lib/signals.py"):
            self.assertNotIn("auth", _flags(path), path)

    def test_a_link_is_not_followed_and_a_huge_new_file_is_not_read(self):
        from bossku import packet as module
        self.commit(**{"README.md": "a\n"})
        outside = self.root.parent / (self.root.name + "-outside.txt")
        outside.write_text("OUTSIDE-CONTENT\n", encoding="utf-8")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        try:
            (self.root / "link.txt").symlink_to(outside)
            linked = True
        except (OSError, NotImplementedError):   # Windows without the right to make links
            linked = False
        write(self.root, "big.txt", "BIG-CONTENT\n" * 50)
        with mock.patch.object(module, "_MAX_READ_BYTES", 100):
            packet = build_packet(self.root)
        text = render_packet(packet)
        reasons = {c["path"]: c["reason"] for c in packet["cut"]}
        self.assertIn("not read", reasons["big.txt"])
        self.assertNotIn("BIG-CONTENT", text)
        if linked:
            self.assertEqual(reasons["link.txt"], "symbolic link, not followed")
            self.assertNotIn("OUTSIDE-CONTENT", text)

    def test_scope_with_a_file_entry_and_a_folder_entry(self):
        self.commit(**{"README.md": "a\n"})
        for rel in ("src/a.py", "src/deep/b.py", "src2/c.py", "other.py", "lib/x.py"):
            write(self.root, rel, "x\n")
        packet = build_packet(self.root, scope=["src", "lib/x.py"])
        self.assertEqual(packet["outside_scope"], ["other.py", "src2/c.py"])
        self.assertIn("Outside the stated scope", render_packet(packet))

    def test_outside_scope_is_absent_when_no_scope_is_given(self):
        self.commit(**{"a.py": "a\n"})
        write(self.root, "a.py", "b\n")
        self.assertNotIn("outside_scope", build_packet(self.root))
        self.assertNotIn("criteria", build_packet(self.root))

    def test_brief_criteria_are_the_numbered_and_bulleted_lines(self):
        self.commit(**{"a.py": "a\n"})
        brief = self.root.parent / (self.root.name + "-brief.md")
        brief.write_text("# Goal\nSome prose.\n1. First thing\n  2) Second thing\n- a bullet\n* star\n"
                         "[ ] open box\n**bold** not a criterion\n", encoding="utf-8")
        self.addCleanup(brief.unlink)
        packet = build_packet(self.root, brief=brief)
        self.assertEqual(packet["criteria"], ["1. First thing", "2) Second thing", "- a bullet", "* star", "[ ] open box"])

    def test_brief_criteria_stop_at_forty(self):
        brief = self.root.parent / (self.root.name + "-long.md")
        brief.write_text("".join(f"- item {i}\n" for i in range(60)), encoding="utf-8")
        self.addCleanup(brief.unlink)
        self.assertEqual(len(build_packet(self.root, brief=brief)["criteria"]), 40)

    def test_an_unreadable_brief_is_reported_in_one_entry(self):
        packet = build_packet(self.root, brief=self.root / "missing.md")
        self.assertEqual(len(packet["criteria"]), 1)
        self.assertIn("could not be read", packet["criteria"][0])

    def test_a_dot_env_file_is_listed_but_its_content_never_appears(self):
        self.commit(**{"a.py": "a\n"})
        write(self.root, ".env", "DB_PASSWORD=hunter2-very-secret\n")
        write(self.root, "key.pem", "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkq\n")
        write(self.root, ".env.example", "DB_PASSWORD=changeme\n")
        packet = build_packet(self.root)
        files = by_path(packet)
        self.assertIn(".env", files)
        self.assertIn("key.pem", files)
        text = render_packet(packet) + repr(packet)
        self.assertNotIn("hunter2", text)
        self.assertNotIn("MIIEvQIBADANBgkq", text)
        self.assertIn("+++ b/.env.example", packet["diff"])   # a template is not credential-like
        self.assertNotIn(".env.example", {c["path"] for c in packet["cut"]})
        cut = {c["path"]: c["reason"] for c in packet["cut"]}
        self.assertIn("withheld", cut[".env"])
        self.assertIn("withheld", cut["key.pem"])

    def test_a_tracked_dot_env_change_is_withheld_too(self):
        self.commit(**{".env": "TOKEN=old-secret-value\n"})
        write(self.root, ".env", "TOKEN=new-secret-value\n")
        packet = build_packet(self.root)
        self.assertEqual(by_path(packet)[".env"]["status"], "M")
        text = render_packet(packet) + repr(packet)
        self.assertNotIn("secret-value", text)
        self.assertEqual([c["path"] for c in packet["cut"]], [".env"])

    def test_a_secret_in_a_diff_line_is_masked(self):
        self.commit(**{"a.py": "a\n"})
        write(self.root, "a.py", f"a\n{SECRET}\n")
        write(self.root, "b.py", f"{SECRET}\n")
        packet = build_packet(self.root)
        self.assertNotIn("sk-live-1234567890abcdef1234", packet["diff"])
        self.assertNotIn("sk-live-1234567890abcdef1234", render_packet(packet))
        self.assertIn("a.py", packet["diff"])

    def test_a_binary_file_is_listed_and_cut_without_content(self):
        self.commit(**{"a.py": "a\n"})
        write(self.root, "blob.bin", b"\x00\x01\x02binary-payload")
        write(self.root, "tracked.bin", b"\x00\x01old")
        git(self.root, "add", "tracked.bin")
        git(self.root, "commit", "-q", "-m", "bin")
        write(self.root, "tracked.bin", b"\x00\x02new-binary-payload")
        packet = build_packet(self.root)
        self.assertEqual(sorted(by_path(packet)), ["blob.bin", "tracked.bin"])
        self.assertIsNone(by_path(packet)["tracked.bin"]["added"])
        cut = {c["path"]: c["reason"] for c in packet["cut"]}
        self.assertEqual(cut["blob.bin"], "binary file")
        self.assertEqual(cut["tracked.bin"], "binary file")
        self.assertNotIn("binary-payload", packet["diff"])

    def test_a_big_untracked_file_is_cut_at_200_lines(self):
        self.commit(**{"a.py": "a\n"})
        write(self.root, "big.txt", "".join(f"l{i}\n" for i in range(500)))
        packet = build_packet(self.root)
        self.assertEqual(by_path(packet)["big.txt"]["added"], 500)
        self.assertIn("+l199\n", packet["diff"])
        self.assertNotIn("+l200\n", packet["diff"])
        self.assertEqual([c["path"] for c in packet["cut"]], ["big.txt"])

    def test_a_wide_untracked_file_is_cut_at_8_kb(self):
        self.commit(**{"a.py": "a\n"})
        write(self.root, "wide.txt", "".join(f"{i:03d}" + "x" * 97 + "\n" for i in range(150)))
        packet = build_packet(self.root)
        self.assertEqual([c["path"] for c in packet["cut"]], ["wide.txt"])
        self.assertLessEqual(len(packet["diff"].encode()), 8 * 1024 + 300)

    def test_a_big_diff_is_cut_by_file_and_stays_inside_the_cap(self):
        self.commit(**{"README.md": "a\n"})
        for name in ("a", "b", "c"):
            write(self.root, f"{name}.txt", "".join(f"{name} line number {i}\n" for i in range(150)))
        cap = 5000
        packet = build_packet(self.root, max_diff_bytes=cap)
        self.assertLessEqual(len(packet["diff"].encode()), cap)
        self.assertTrue(packet["diff"].endswith("\n"))
        cut_paths = [c["path"] for c in packet["cut"]]
        self.assertTrue(cut_paths)
        self.assertTrue(any("size" in c["reason"] for c in packet["cut"]))
        for path in cut_paths:
            self.assertIn(path, by_path(packet))
        self.assertIn("git diff -- <path>", render_packet(packet))

    def test_a_tracked_big_diff_is_cut_never_mid_line(self):
        self.commit(**{"a.txt": "start\n"})
        write(self.root, "a.txt", "start\n" + "".join(f"added line {i}\n" for i in range(400)))
        packet = build_packet(self.root, max_diff_bytes=1000)
        self.assertEqual([c["path"] for c in packet["cut"]], ["a.txt"])
        self.assertLessEqual(len(packet["diff"].encode()), 1000)
        for line in packet["diff"].splitlines():
            self.assertTrue(line.startswith(("diff ", "index ", "--- ", "+++ ", "@@", "+", " ", "-")), line)
            if line.startswith("+added"):
                self.assertRegex(line, r"^\+added line \d+$")

    def test_render_shows_the_header_table_risk_and_diff(self):
        self.commit(**{"a.py": "a\n"})
        write(self.root, "a.py", "b\n")
        write(self.root, "Dockerfile", "FROM x\n")
        text = render_packet(build_packet(self.root))
        self.assertTrue(text.startswith("Review packet: 2 changed file(s) against HEAD"))
        self.assertIn("M  +1/-1  a.py", text)
        self.assertIn("??", text)
        self.assertIn("[security, infra]", text)
        self.assertIn("Risk:", text)
        self.assertIn("Diff:", text)
        self.assertIn("+FROM x", text)

    # Gate edits: a check removed, silenced or loosened is listed as a fact for the reviewer, never judged here.
    def test_a_removed_test_declaration_is_a_gate_edit(self):
        self.commit(**{"tests/test_a.py": "def test_one():\n    assert 1\n\ndef test_two():\n    assert 2\n"})
        write(self.root, "tests/test_a.py", "def test_two():\n    assert 2\n")
        packet = build_packet(self.root)
        self.assertEqual(packet["gate_edits"], [
            {"path": "tests/test_a.py", "kind": "test removed", "text": "def test_one():"}])
        self.assertIn("1 gate edit(s): a check was removed, silenced or loosened; restore it or say why it is right",
                      packet["risk"])
        text = render_packet(packet)
        self.assertIn("Gate edits (judge each one):", text)
        self.assertIn("- tests/test_a.py [test removed]: def test_one():", text)

    def test_a_test_renamed_in_place_is_not_a_removal(self):
        self.commit(**{"tests/test_a.py": "it('a', () => {\n  expect(1).toBe(1)\n})\n"})
        write(self.root, "tests/test_a.py", "it('b', () => {\n  expect(1).toBe(1)\n})\n")
        self.assertEqual(build_packet(self.root)["gate_edits"], [])

    def test_a_test_moved_to_another_file_is_not_a_removal(self):
        self.commit(**{"tests/test_a.py": "def test_x():\n    assert 1\n", "tests/test_b.py": ""})
        write(self.root, "tests/test_a.py", "")
        write(self.root, "tests/test_b.py", "def test_x():\n    assert 1\n")
        self.assertEqual(build_packet(self.root)["gate_edits"], [])

    def test_a_deleted_test_file_is_one_gate_edit(self):
        self.commit(**{"tests/test_a.py": "def test_one():\n    pass\n\ndef test_two():\n    pass\n"})
        (self.root / "tests" / "test_a.py").unlink()
        self.assertEqual(build_packet(self.root)["gate_edits"], [
            {"path": "tests/test_a.py", "kind": "test removed", "text": "file deleted"}])

    def test_a_focused_test_is_a_gate_edit_but_only_in_a_test_file(self):
        self.commit(**{"tests/a.spec.js": "describe('a', () => {})\n", "src/app.js": "x()\n"})
        write(self.root, "tests/a.spec.js",
              "describe('a', () => {})\ndescribe.only('b', () => {})\nfit('c', () => {})\n")
        write(self.root, "src/app.js", "describe.only('z', () => {})\n")
        self.assertEqual([(g["path"], g["kind"], g["text"]) for g in build_packet(self.root)["gate_edits"]], [
            ("tests/a.spec.js", "test focused", "describe.only('b', () => {})"),
            ("tests/a.spec.js", "test focused", "fit('c', () => {})"),
        ])

    def test_a_suppression_pragma_is_a_gate_edit_only_when_added(self):
        self.commit(**{"a.py": "x = 1  # noqa\ny = 2\n", "tests/test_b.py": "def test_x():\n    pass\n"})
        write(self.root, "a.py", "x = 1\ny = 2\n")   # removing a pragma is not a suppression
        write(self.root, "tests/test_b.py", "def test_x():\n    # type: ignore\n    pass\n")
        self.assertEqual([(g["path"], g["kind"], g["text"]) for g in build_packet(self.root)["gate_edits"]],
                         [("tests/test_b.py", "check suppressed", "# type: ignore")])

    def test_ci_weakening_is_a_gate_edit_only_where_a_check_runs(self):
        self.commit(**{".github/workflows/ci.yml": "on: push\n", "deploy.sh": "make\n",
                       "package.json": '{\n  "scripts": {\n    "test": "jest"\n  }\n}\n', "src/app.py": "x = 1\n"})
        write(self.root, ".github/workflows/ci.yml",
              "on: push\njobs:\n  a:\n    steps:\n      - run: pytest\n        continue-on-error: true\n")
        write(self.root, "deploy.sh", "make\ngit commit --no-verify -m x\n")
        write(self.root, "package.json", '{\n  "scripts": {\n    "test": "jest --passWithNoTests"\n  }\n}\n')
        write(self.root, "src/app.py", "x = 1  # || true\n")
        write(self.root, ".circleci/config.yml", "jobs:\n  t:\n    allow_failure: true\n")
        self.assertEqual([(g["path"], g["kind"], g["text"]) for g in build_packet(self.root)["gate_edits"]], [
            (".circleci/config.yml", "CI check weakened", "allow_failure: true"),
            (".github/workflows/ci.yml", "CI check weakened", "continue-on-error: true"),
            ("deploy.sh", "CI check weakened", "git commit --no-verify -m x"),
            ("package.json", "CI check weakened", '"test": "jest --passWithNoTests"'),
        ])

    def test_a_relaxed_limit_is_a_gate_edit(self):
        self.commit(**{"tests/test_a.py": "timeout = 5000\nmaxRetries = 2\nmin_score = 0.5\n"})
        write(self.root, "tests/test_a.py", "timeout = 30000\nmaxRetries = 5\nmin_score = 0.1\n")
        self.assertEqual([(g["path"], g["kind"], g["text"]) for g in build_packet(self.root)["gate_edits"]], [
            ("tests/test_a.py", "limit relaxed", "timeout = 5000 -> timeout = 30000"),
            ("tests/test_a.py", "limit relaxed", "maxRetries = 2 -> maxRetries = 5"),
            ("tests/test_a.py", "limit relaxed", "min_score = 0.5 -> min_score = 0.1"),
        ])

    def test_a_limit_moved_the_hard_way_or_not_named_at_all_is_silent(self):
        self.commit(**{"tests/test_a.py": "threshold = 0.5\ntimeout = 5000\ndeadline = 1\noutlines = 2\n"})
        write(self.root, "tests/test_a.py", "threshold = 0.8\ntimeout = 100\ndeadline = 9\noutlines = 7\n")
        self.assertEqual(build_packet(self.root)["gate_edits"], [])

    def test_a_coverage_floor_lowered_in_a_config_file_is_a_gate_edit(self):
        self.commit(**{"pyproject.toml": "[tool.coverage]\ncoverage = 95\n"})
        write(self.root, "pyproject.toml", "[tool.coverage]\ncoverage = 50\n")
        self.assertEqual([(g["path"], g["kind"], g["text"]) for g in build_packet(self.root)["gate_edits"]],
                         [("pyproject.toml", "limit relaxed", "coverage = 95 -> coverage = 50")])

    def test_a_swallowed_error_is_a_gate_edit(self):
        self.commit(**{"a.js": "function f() {\n  run();\n}\n", "b.py": "def f():\n    run()\n",
                       "c.rb": "def f\n  run\nend\n"})
        write(self.root, "a.js",
              "function f() {\n  try { run() } catch (e) {}\n  try { g() } catch (e) { report(e) }\n}\n")
        write(self.root, "b.py", "def f():\n    try:\n        run()\n    except ValueError:\n        pass\n")
        write(self.root, "c.rb", "def f\n  run\nrescue nil\nend\n")
        self.assertEqual([(g["path"], g["kind"], g["text"]) for g in build_packet(self.root)["gate_edits"]], [
            ("a.js", "error swallowed", "try { run() } catch (e) {}"),
            ("b.py", "error swallowed", "except ValueError:"),
            ("c.rb", "error swallowed", "rescue nil"),
        ])

    def test_a_test_only_branch_is_a_gate_edit_outside_infra_and_config(self):
        self.commit(**{"a.py": "x = 1\n", "Dockerfile": "FROM x\n", "vite.config.ts": "export default {}\n"})
        write(self.root, "a.py", "x = 1\nif process.env.CI:\n    x = 2\nnode_env = NODE_ENV == \"test\"\n")
        write(self.root, "Dockerfile", "FROM x\nENV NODE_ENV === 'test'\n")
        write(self.root, "vite.config.ts", "export default { ci: process.env.CI }\n")
        self.assertEqual([(g["path"], g["kind"], g["text"]) for g in build_packet(self.root)["gate_edits"]], [
            ("a.py", "test-only branch", "if process.env.CI:"),
            ("a.py", "test-only branch", "node_env = NODE_ENV == \"test\""),
        ])

    def test_prose_files_are_never_scanned_for_gate_edits(self):
        self.commit(**{"README.md": "a\n", "guide.mdx": "a\n", "notes.txt": "a\n", "doc.rst": "a\n"})
        body = "never use eslint-disable, catch {} or process.env.CI here\n"
        for rel in ("README.md", "guide.mdx", "notes.txt", "doc.rst"):
            write(self.root, rel, "a\n" + body)
        self.assertEqual(build_packet(self.root)["gate_edits"], [])

    def test_a_secret_on_a_gate_edit_line_is_masked(self):
        self.commit(**{"a.py": "x = 1\n"})
        write(self.root, "a.py", f"x = 1  # noqa  {SECRET}\n")
        packet = build_packet(self.root)
        self.assertNotIn("sk-live-1234567890abcdef1234", json.dumps(packet))
        self.assertEqual([g["kind"] for g in packet["gate_edits"]], ["check suppressed"])
        self.assertIn("[REDACTED]", packet["gate_edits"][0]["text"])

    def test_gate_edits_stop_at_forty_and_the_count_stays_full(self):
        self.commit(**{"README.md": "a\n"})
        write(self.root, "src/many.py", "".join(f"x{i} = 1  # noqa\n" for i in range(50)))
        packet = build_packet(self.root)
        self.assertEqual(len(packet["gate_edits"]), 40)
        self.assertEqual(packet["gate_edits_more"], 10)
        self.assertIn("50 gate edit(s): a check was removed, silenced or loosened; restore it or say why it is right",
                      packet["risk"])
        self.assertIn("- ...and 10 more", render_packet(packet))

    def test_a_gate_edit_survives_the_size_cut(self):
        self.commit(**{"aa.txt": "x\n"})
        write(self.root, "aa.txt", "".join(f"added line {i}\n" for i in range(200)))
        write(self.root, "zz.py", "x = 1  # noqa\n")
        packet = build_packet(self.root, max_diff_bytes=200)
        self.assertNotIn("zz.py", packet["diff"])
        self.assertEqual([(g["path"], g["kind"]) for g in packet["gate_edits"]],
                         [("zz.py", "check suppressed")])

    def test_odd_diffs_do_not_raise(self):
        self.commit(**{"tests/crlf.js": "it('a', () => {})\r\n", "nonl.py": "x = 1",
                       "tests/test_r.py": "def test_r():\n    pass\n", "blob.bin": "old\n"})
        write(self.root, "tests/crlf.js", "it.only('a', () => {})\r\n")
        write(self.root, "nonl.py", "x = 1  # noqa")
        git(self.root, "mv", "tests/test_r.py", "tests/test_renamed.py")
        (self.root / "blob.bin").write_bytes(b"\x00\x01new")
        packet = build_packet(self.root)
        self.assertEqual([(g["path"], g["kind"]) for g in packet["gate_edits"]],
                         [("nonl.py", "check suppressed"), ("tests/crlf.js", "test focused")])

    def test_the_empty_and_error_packets_have_no_gate_edits(self):
        self.assertEqual(build_packet(self.root)["gate_edits"], [])
        with tempfile.TemporaryDirectory() as other:
            packet = build_packet(Path(other))
        self.assertFalse(packet["git"])
        self.assertEqual(packet["gate_edits"], [])

    def test_a_very_long_line_is_scanned_quickly(self):
        self.commit(**{"a.py": "x = 1\n"})
        line = "catch (e) { " * 14000 + "it( " * 6000 + "test(" * 2000 + "# noqa " * 1000
        self.assertGreater(len(line), 200_000)
        write(self.root, "a.py", "x = 1\n" + line + "\n")
        started = time.monotonic()
        build_packet(self.root)
        self.assertLess(time.monotonic() - started, 2)

    def test_render_of_a_repo_with_no_commit_and_no_files_says_nothing_to_review(self):
        text = render_packet(build_packet(self.root))
        self.assertTrue(text.startswith("Nothing to review"))
        self.assertEqual(len(text.splitlines()), 1)

    def test_a_test_switched_to_skip_is_a_skip_marker_and_not_also_a_removal(self):
        self.commit(**{"tests__a.test.js": "it('adds', () => {});\nit('subtracts', () => {});\n"})
        write(self.root, "tests/a.test.js", "it.skip('adds', () => {});\nxit('subtracts', () => {});\n")
        packet = build_packet(self.root)
        self.assertEqual(len(packet["skip_markers"]), 2)
        self.assertEqual(packet["gate_edits"], [])

    def test_a_skip_next_to_a_real_removal_lists_only_the_removal(self):
        self.commit(**{"tests__a.test.js": "it('skip me', () => {})\nit('remove me', () => {})\n"})
        write(self.root, "tests/a.test.js", "it.skip('skip me', () => {})\n")
        self.assertEqual([g["text"] for g in build_packet(self.root)["gate_edits"]], ["it('remove me', () => {})"])

    def test_a_relaxed_limit_is_found_among_many_lines_of_the_same_shape(self):
        self.commit(**{"tests__test_a.py": "timeout = 1\n"})
        write(self.root, "tests/test_a.py", "timeout = 0\n" * 4 + "timeout = 2\n")
        self.assertEqual([g["text"] for g in build_packet(self.root)["gate_edits"]], ["timeout = 1 -> timeout = 2"])


if __name__ == "__main__":
    unittest.main()
