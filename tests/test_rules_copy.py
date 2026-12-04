"""bossku update keeps a global copy of AGENTS.md current, but only text Bossku can prove it wrote."""
import hashlib
import json
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bossku import cli
from bossku import rules_copy as rc
from bossku.install import install_auto_memory_instructions, install_user, uninstall_user, update_user
from bossku.paths import MARKER_END

ROOT = Path(__file__).resolve().parents[1]
REAL_REPLACE = os.replace

SRC = (
    "# Bossku Superpower\n\n"
    "See [`a`](docs/a.md), [b](skills/x/SKILL.md#top), [web](https://x.io), [mail](mailto:a@b.c), [h](#top),\n"
    "[abs](/etc/x), [win](C:/x/y), [winb](C:\\x\\y), [ang](<my file.md>).\n\n"
    "<!-- bosskuai:start -->\nRules are in this file.\n<!-- bosskuai:end -->\n"
)
USER = "\n## Machine default\nMy own words.\n"
BLOCKS = ("\n<!-- bosskuai:memory:start -->\nold memory\n<!-- bosskuai:memory:end -->\n"
          "\n<!-- bosskuai:voice:start -->\nold voice\n<!-- bosskuai:voice:end -->\n")
RESULT_KEYS = {"source_ok", "refreshed", "adopted", "current", "replaced", "skipped"}


def stamp(region: str) -> str:
    return f"<!-- bosskuai:rules-copy sha256={hashlib.sha256(region.encode('utf-8')).hexdigest()} -->"


def managed(region: str, tail: str = USER) -> str:
    return region + "\n" + stamp(region) + "\n" + tail


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "root"
        self.root.mkdir()
        self.home = self.tmp / "home"
        self.home.mkdir()
        (self.root / "AGENTS.md").write_bytes(SRC.encode("utf-8"))
        self.render = rc.render_rules_copy(self.root)
        self.stale = self.render.replace("Bossku Superpower", "Bossku Old")
        self.claude = self.home / ".claude" / "CLAUDE.md"
        self.codex = self.home / ".codex" / "AGENTS.md"
        self.opencode = self.home / ".config" / "opencode" / "AGENTS.md"

    def put(self, path: Path, text: str, nl: str = "\n", bom: bool = False) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = text.replace("\n", nl).encode("utf-8")
        path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + data)
        return path

    def refresh(self, **kw) -> dict:
        return rc.refresh_rules_copy(self.root, self.home, **kw)


class RenderTests(Base):
    def test_links_become_absolute_and_other_kinds_stay(self):
        abs_root = self.root.resolve().as_posix()
        angle = re.search(r"[\s()]", abs_root) is not None
        self.assertIn(f"](<{abs_root}/docs/a.md>)" if angle else f"]({abs_root}/docs/a.md)", self.render)
        for same in ("](https://x.io)", "](mailto:a@b.c)", "](#top)", "](/etc/x)", "](C:/x/y)", "](C:\\x\\y)", "](<my file.md>)"):
            self.assertIn(same, self.render)
        self.assertIn("/skills/x/SKILL.md#top>)" if angle else "/skills/x/SKILL.md#top)", self.render)
        self.assertNotIn("](docs/", self.render)
        self.assertNotIn("](skills/", self.render)
        self.assertTrue(self.render.endswith(MARKER_END))
        self.assertNotIn("\r", self.render)

    def test_crlf_source_and_trailing_whitespace(self):
        (self.root / "AGENTS.md").write_bytes(SRC.replace("\n", "\r\n").encode("utf-8") + b"\r\n  \r\n")
        self.assertEqual(rc.render_rules_copy(self.root), self.render)

    def test_root_with_space_uses_angle_form(self):
        spaced = self.tmp / "my root (x)"
        spaced.mkdir()
        (spaced / "AGENTS.md").write_bytes(SRC.encode("utf-8"))
        out = rc.render_rules_copy(spaced)
        self.assertIn(f"](<{spaced.resolve().as_posix()}/docs/a.md>)", out)
        self.assertIn(f"](<{spaced.resolve().as_posix()}/skills/x/SKILL.md#top>)", out)

    def test_fails_closed(self):
        agents = self.root / "AGENTS.md"
        cases = {
            "no end marker": SRC.replace(MARKER_END, "x").encode(),
            "text after end marker": (SRC + "more\n").encode(),
            "marker twice": (SRC + MARKER_END + "\n").encode(),
            "not utf-8": b"\xff\xfe\x00bad " + MARKER_END.encode(),
        }
        for name, data in cases.items():
            with self.subTest(name):
                agents.write_bytes(data)
                self.assertIsNone(rc.render_rules_copy(self.root))
        agents.unlink()
        self.assertIsNone(rc.render_rules_copy(self.root))

    def test_unsafe_root_names_fail_closed(self):
        for base in ("C:/a\nINJECTED/x", "C:/a>b/x", "C:/a<b/x", "C:/a\tb/x", "C:/a\ud880b/x"):
            with self.subTest(base=base):
                self.assertFalse(rc._base_ok(base))
        self.assertTrue(rc._base_ok("C:/my repo (x)/root"))

    def test_an_unsafe_root_stops_the_render_and_the_refresh(self):
        path = self.put(self.claude, managed(self.stale))
        before = path.read_bytes()
        with mock.patch("bossku.rules_copy._base_ok", return_value=False):
            self.assertIsNone(rc.render_rules_copy(self.root))
            out = self.refresh(replace=True)
        self.assertFalse(out["source_ok"])
        self.assertEqual(path.read_bytes(), before)

    def test_hostile_source_is_not_quadratic(self):
        import time
        (self.root / "AGENTS.md").write_bytes(("](" * 60000 + "\n" + MARKER_END).encode("utf-8"))
        start = time.monotonic()
        self.assertIsNotNone(rc.render_rules_copy(self.root))
        self.assertLess(time.monotonic() - start, 2)

    def test_real_agents_md_links_are_absolute_and_exist(self):
        out = rc.render_rules_copy(ROOT)
        self.assertIsNotNone(out)
        self.assertNotIn("](docs/", out)
        self.assertNotIn("](skills/", out)
        base = ROOT.resolve().as_posix()
        found = 0
        # the angle form may hold a round bracket (a checkout named "repo (1)"), so read the two forms apart
        for target in (a or b for a, b in re.findall(r"\]\(<([^>]+)>\)|\]\(([^)<\s]+)\)", out)):
            if target.startswith(base):
                found += 1
                self.assertTrue(Path(target.split("#")[0]).exists(), target)
        self.assertGreaterEqual(found, 3)   # the trimmed AGENTS.md (2026-12-04) keeps only a few links


class InspectTests(Base):
    def test_states(self):
        r = self.render
        cases = {
            "none": "# My notes\nNo copy here.\n",
            "none_user_marker": f"My own text mentions {MARKER_END} inline\n",
            "current": managed(r),
            "stale": managed(self.stale),
            "adoptable": r + "\n" + USER,
            "unmanaged": self.stale + "\n" + USER,
            "unmanaged_blank_first": "\n\n" + self.stale + "\n",
        }
        want = {"none_user_marker": "none", "unmanaged_blank_first": "unmanaged"}
        for name, text in cases.items():
            with self.subTest(name):
                self.assertEqual(rc.inspect_rules_copy(text, r), want.get(name, name))

    def test_heading_check_ignores_case_and_stamp_must_be_next(self):
        r = self.render
        for head in ("# BOSSKU old", "# bossku old"):
            with self.subTest(head=head):
                self.assertEqual(rc.inspect_rules_copy(head + "\n" + MARKER_END + "\n", r), "unmanaged")
        self.assertEqual(rc.inspect_rules_copy(self.stale + "\n\n" + stamp(self.stale) + "\n", r), "stale")
        far = self.stale + "\nuser text\n" + stamp(self.stale) + "\n"
        self.assertEqual(rc.inspect_rules_copy(far, r), "unmanaged")

    def test_text_on_the_stamp_line_is_not_a_stamp(self):
        for line in (stamp(self.render) + " my note", stamp(self.render) + " <!-- keep -->",
                     "<!-- bosskuai:rules-copy-notes: mine -->"):
            with self.subTest(line=line):
                self.assertEqual(rc.inspect_rules_copy(self.render + "\n" + line + "\n", self.render), "adoptable")

    def test_edited_when_hash_differs(self):
        text = managed(self.stale)
        text = text.replace("Bossku Old", "Bossku Mine")
        self.assertEqual(rc.inspect_rules_copy(text, self.render), "edited")

    def test_invalid_stamp_counts_as_no_stamp(self):
        bad = ("<!-- bosskuai:rules-copy sha256=zzz -->", "<!-- bosskuai:rules-copy sha256=" + "A" * 64 + " -->",
               "<!-- bosskuai:rules-copy -->")
        for line in bad:
            with self.subTest(line):
                self.assertEqual(rc.inspect_rules_copy(self.render + "\n" + line + "\n" + USER, self.render), "adoptable")
                self.assertEqual(rc.inspect_rules_copy(self.stale + "\n" + line + "\n", self.render), "unmanaged")


class RefreshTests(Base):
    def test_none_is_never_created_or_touched(self):
        plain = self.put(self.claude, "# Mine\nno copy\n")
        before = plain.read_bytes()
        for replace in (False, True):
            out = self.refresh(replace=replace)
            self.assertEqual(set(out), RESULT_KEYS)
            self.assertTrue(out["source_ok"])
            for key in RESULT_KEYS - {"source_ok"}:
                self.assertEqual(out[key], [])
            self.assertEqual(plain.read_bytes(), before)
        self.assertFalse(self.codex.exists())
        self.assertFalse(plain.with_name("CLAUDE.md.bossku-bak").exists())

    def test_adoptable_gets_only_the_stamp(self):
        tail = "\n## Mine\nkeep  \n"
        path = self.put(self.claude, self.render + "\n" + tail)
        original = path.read_bytes()
        out = self.refresh()
        self.assertEqual(out["adopted"], [str(self.claude)])
        self.assertEqual(out["refreshed"], [])
        marker_end = original.index(MARKER_END.encode()) + len(MARKER_END)
        expect = original[:marker_end] + b"\n" + stamp(self.render).encode() + original[marker_end:]
        self.assertEqual(path.read_bytes(), expect)

    def test_stale_region_replaced_tail_untouched(self):
        tail = "\n## Mine\nkeep  \n" + BLOCKS
        path = self.put(self.claude, managed(self.stale, tail))
        out = self.refresh()
        self.assertEqual(out["refreshed"], [str(self.claude)])
        data = path.read_bytes().decode("utf-8")
        head = self.render + "\n" + stamp(self.render) + "\n"
        self.assertTrue(data.startswith(head))
        self.assertEqual(data[len(head):], tail)

    def test_current_is_not_written(self):
        path = self.put(self.claude, managed(self.render))
        os.utime(path, ns=(10**18, 10**18))
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        out = self.refresh()
        self.assertEqual(out["current"], [str(self.claude)])
        self.assertEqual(out["refreshed"] + out["adopted"] + out["skipped"] + out["replaced"], [])
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_edited_and_unmanaged_are_skipped(self):
        edited = self.put(self.claude, managed(self.stale).replace("Bossku Old", "Bossku Mine"))
        unmanaged = self.put(self.codex, self.stale + "\n" + USER)
        before = (edited.read_bytes(), unmanaged.read_bytes())
        out = self.refresh()
        self.assertEqual(sorted(out["skipped"], key=lambda s: s["path"]),
                         sorted([{"path": str(edited), "reason": "edited"},
                                 {"path": str(unmanaged), "reason": "unmanaged"}], key=lambda s: s["path"]))
        self.assertEqual((edited.read_bytes(), unmanaged.read_bytes()), before)
        self.assertEqual(out["refreshed"] + out["adopted"] + out["replaced"], [])

    def test_replace_backs_up_then_replaces_edited_and_unmanaged_only(self):
        edited = self.put(self.claude, managed(self.stale, USER).replace("Bossku Old", "Bossku Mine"))
        unmanaged = self.put(self.codex, self.stale + "\n" + USER)
        stale_ok = self.put(self.opencode, managed(self.stale))
        none = self.put(self.home / "x" / "n.md", "nothing")
        old_backup = edited.with_name("CLAUDE.md.bossku-bak")
        old_backup.write_text("older backup", encoding="utf-8")
        e_before, u_before = edited.read_bytes(), unmanaged.read_bytes()
        out = self.refresh(replace=True)
        self.assertEqual(out["refreshed"], [str(self.opencode)])
        by_path = {d["path"]: d["backup"] for d in out["replaced"]}
        self.assertEqual(set(by_path), {str(edited), str(unmanaged)})
        self.assertEqual(Path(by_path[str(edited)]).read_bytes(), e_before)
        self.assertEqual(Path(by_path[str(unmanaged)]).read_bytes(), u_before)
        self.assertNotEqual(Path(by_path[str(edited)]), old_backup)
        self.assertEqual(old_backup.read_bytes(), b"older backup")
        for path in (edited, unmanaged):
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith(self.render + "\n" + stamp(self.render) + "\n"))
            self.assertTrue(text.endswith(USER))
        self.assertEqual(none.read_text(encoding="utf-8"), "nothing")
        self.assertFalse(stale_ok.with_name("AGENTS.md.bossku-bak").exists())

    def test_replace_leaves_file_alone_when_backup_fails(self):
        edited = self.put(self.claude, managed(self.stale).replace("Bossku Old", "Bossku Mine"))
        (edited.parent / "CLAUDE.md.bossku-bak").mkdir()     # a folder where the backup file should go
        before = edited.read_bytes()
        out = self.refresh(replace=True)
        self.assertEqual(out["skipped"], [{"path": str(edited), "reason": "write failed"}])
        self.assertEqual(out["replaced"], [])
        self.assertEqual(edited.read_bytes(), before)

    def test_line_endings_and_bom_are_kept_and_state_is_the_same(self):
        results = {}
        for name, nl, bom in (("lf", "\n", False), ("crlf", "\r\n", False), ("bom", "\n", True), ("bomcrlf", "\r\n", True)):
            with self.subTest(name):
                path = self.put(self.tmp / name / ".claude" / "CLAUDE.md", managed(self.stale, USER + BLOCKS), nl, bom)
                out = rc.refresh_rules_copy(self.root, self.tmp / name)
                self.assertEqual(out["refreshed"], [str(path)])
                data = path.read_bytes()
                self.assertEqual(data.startswith(b"\xef\xbb\xbf"), bom)
                text = data.decode("utf-8-sig")
                if nl == "\r\n":
                    self.assertNotIn("\n", text.replace("\r\n", ""))
                else:
                    self.assertNotIn("\r", text)
                results[name] = text.replace("\r\n", "\n")
        self.assertEqual(len(set(results.values())), 1)
        self.assertIn(stamp(self.render), results["lf"])

    def test_bom_and_crlf_give_the_same_inspect_input(self):
        text = managed(self.render)
        path = self.put(self.claude, text, "\r\n", True)
        self.assertEqual(self.refresh()["current"], [str(path)])

    def test_source_guard(self):
        path = self.put(self.claude, managed(self.stale))
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        (self.root / "AGENTS.md").write_bytes(b"no marker here")
        for replace in (False, True):
            out = self.refresh(replace=replace)
            self.assertEqual(out, {"source_ok": False, "refreshed": [], "adopted": [], "current": [],
                                   "replaced": [], "skipped": []})
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_idempotent(self):
        self.put(self.claude, managed(self.stale))
        self.put(self.codex, self.render + "\n" + USER)
        edited = self.put(self.opencode, managed(self.stale).replace("Bossku Old", "Bossku Mine"))
        self.refresh()
        snap = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (self.claude, self.codex, self.opencode)}
        out = self.refresh()
        self.assertEqual(sorted(out["current"]), sorted([str(self.claude), str(self.codex)]))
        self.assertEqual(out["skipped"], [{"path": str(edited), "reason": "edited"}])
        self.assertEqual(out["refreshed"] + out["adopted"] + out["replaced"], [])
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in snap}, snap)
        self.refresh(replace=True)
        out = self.refresh(replace=True)
        self.assertEqual(out["replaced"] + out["refreshed"] + out["adopted"], [])
        self.assertEqual(len(out["current"]), 3)

    def test_invalid_stamp_line_is_replaced_once(self):
        path = self.put(self.claude, self.render + "\n<!-- bosskuai:rules-copy sha256=zzz -->\n" + USER)
        out = self.refresh()
        self.assertEqual(out["adopted"], [str(self.claude)])
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text, managed(self.render))
        self.assertEqual(text.count("bosskuai:rules-copy"), 1)

    def test_read_only_file_is_refreshed(self):
        path = self.put(self.claude, managed(self.stale))
        os.chmod(path, stat.S_IREAD)
        out = self.refresh()
        self.assertEqual(out["refreshed"], [str(path)])
        self.assertTrue(path.read_text(encoding="utf-8").startswith(self.render))

    def test_symlinked_file_stays_a_symlink(self):
        target = self.put(self.tmp / "dotfiles" / "claude.md", managed(self.stale))
        self.claude.parent.mkdir(parents=True)
        try:
            os.symlink(target, self.claude)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not allowed here")
        out = self.refresh()
        self.assertEqual(out["refreshed"], [str(self.claude)])
        self.assertTrue(self.claude.is_symlink())
        self.assertTrue(target.read_text(encoding="utf-8").startswith(self.render))
        self.assertEqual([p.name for p in target.parent.iterdir()], ["claude.md"])

    def test_symlink_rule_via_realpath(self):
        target = self.put(self.tmp / "dotfiles" / "claude.md", managed(self.stale))
        link = self.put(self.claude, "placeholder")
        with mock.patch("bossku.rules_copy.os.path.realpath", return_value=str(target)):
            rc._write(link, b"new text")
        self.assertEqual(target.read_bytes(), b"new text")
        self.assertEqual(link.read_text(encoding="utf-8"), "placeholder")

    def test_unreadable_file_is_skipped_and_others_continue(self):
        bad = self.codex            # handled first
        bad.parent.mkdir(parents=True)
        bad.write_bytes(b"\xff\xfe\xfa " + MARKER_END.encode())
        good = self.put(self.claude, managed(self.stale))
        out = self.refresh()
        self.assertEqual(out["skipped"], [{"path": str(bad), "reason": "unreadable"}])
        self.assertEqual(out["refreshed"], [str(good)])

    def test_write_failure_is_skipped_and_leaves_no_temp_file(self):
        first = self.put(self.codex, managed(self.stale))       # handled first
        second = self.put(self.claude, managed(self.stale))
        before = first.read_bytes()

        def flaky(src, dst, *a, **k):
            if ".codex" in str(dst):
                raise OSError("disk says no")
            return REAL_REPLACE(src, dst, *a, **k)

        with mock.patch("bossku.rules_copy.os.replace", side_effect=flaky):
            out = self.refresh()
        self.assertEqual(out["skipped"], [{"path": str(first), "reason": "write failed"}])
        self.assertEqual(out["refreshed"], [str(second)])
        self.assertEqual(first.read_bytes(), before)
        self.assertEqual([p.name for p in first.parent.iterdir()], ["AGENTS.md"])

    def test_failed_write_leaves_the_file_and_a_backup_of_it(self):
        edited = self.put(self.claude, managed(self.stale).replace("Bossku Old", "Bossku Mine"))
        backup = edited.with_name("CLAUDE.md.bossku-bak")
        backup.write_text("older backup", encoding="utf-8")
        before = edited.read_bytes()

        def flaky(src, dst, *a, **k):
            if str(dst) == str(edited):
                raise OSError("locked")
            return REAL_REPLACE(src, dst, *a, **k)

        with mock.patch("bossku.rules_copy.os.replace", side_effect=flaky):
            out = self.refresh(replace=True)
        self.assertEqual(out["skipped"], [{"path": str(edited), "reason": "write failed"}])
        self.assertEqual(out["replaced"], [])
        self.assertEqual(edited.read_bytes(), before)
        self.assertEqual(backup.read_bytes(), b"older backup")
        self.assertEqual(backup.with_name(backup.name + "-1").read_bytes(), before)

    def test_replace_leaves_file_alone_when_the_backup_cannot_be_put_in_place(self):
        edited = self.put(self.claude, managed(self.stale).replace("Bossku Old", "Bossku Mine"))
        backup = edited.with_name("CLAUDE.md.bossku-bak")
        backup.write_text("older backup", encoding="utf-8")
        before = edited.read_bytes()

        with mock.patch.object(rc, "_keep_backup", side_effect=PermissionError("backup unavailable")):
            out = self.refresh(replace=True)
        self.assertEqual(out["skipped"], [{"path": str(edited), "reason": "write failed"}])
        self.assertEqual(out["replaced"], [])
        self.assertEqual(edited.read_bytes(), before)        # no backup, so the file must not change
        self.assertEqual(backup.read_text(encoding="utf-8"), "older backup")
        self.assertEqual(sorted(p.name for p in edited.parent.iterdir()), ["CLAUDE.md", "CLAUDE.md.bossku-bak"])

    def test_backup_hardlinked_to_the_original_is_not_reused(self):
        path = self.put(self.claude, managed(self.stale))
        before = path.read_bytes()
        os.link(path, path.with_name(path.name + rc.BACKUP_SUFFIX))
        backup = rc._write(path, b"updated", backup=True)
        self.assertEqual(backup.read_bytes(), before)
        self.assertEqual(path.read_bytes(), b"updated")

    def test_readonly_mode_survives_failed_replacement(self):
        path = self.put(self.claude, managed(self.stale))
        path.chmod(0o400)
        self.addCleanup(path.chmod, 0o600)
        mode = stat.S_IMODE(path.stat().st_mode)

        def reject(src, dst):
            self.assertTrue(Path(src).stat().st_mode & stat.S_IWRITE)
            raise PermissionError("busy")
        with mock.patch.object(rc.os, "replace", side_effect=reject), mock.patch.object(rc, "WINDOWS", True), self.assertRaises(PermissionError):
            rc._write(path, b"updated", backup=True)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)

    def test_a_file_that_changed_since_it_was_read_is_not_overwritten(self):
        path = self.put(self.claude, managed(self.stale))
        on_disk = path.read_bytes()
        with self.assertRaises(OSError):
            rc._write(path, b"new text", expect=b"what refresh read a moment ago")
        self.assertEqual(path.read_bytes(), on_disk)
        self.assertEqual([p.name for p in path.parent.iterdir()], ["CLAUDE.md"])

    def test_temp_files_are_private_and_the_backup_takes_the_mode_of_the_file(self):
        edited = self.put(self.claude, managed(self.stale).replace("Bossku Old", "Bossku Mine"))
        backup = edited.with_name("CLAUDE.md.bossku-bak")
        if os.name != "nt":
            os.chmod(edited, 0o600)
        modes = []
        real_open = os.open

        def spy(path, flags, mode=0o777, **kw):
            modes.append(mode)
            return real_open(path, flags, mode, **kw)

        with mock.patch("bossku.rules_copy.os.open", side_effect=spy):
            out = self.refresh(replace=True)
        self.assertEqual(len(out["replaced"]), 1)
        self.assertEqual(modes, [0o600, 0o600])               # the backup, then the file
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(edited.stat().st_mode), 0o600)

    def test_a_failed_in_place_write_puts_the_old_bytes_back(self):
        path = self.put(self.claude, managed(self.stale))
        other = self.tmp / "dotfiles-claude.md"
        try:
            os.link(path, other)
        except (OSError, NotImplementedError):
            self.skipTest("hard links not allowed here")
        before = path.read_bytes()
        real_write = Path.write_bytes
        calls = []

        def dies_half_way(self_path, data):
            calls.append(len(data))
            if len(calls) == 1:
                real_write(self_path, data[:10])
                raise OSError(28, "No space left on device")
            return real_write(self_path, data)

        with mock.patch.object(Path, "write_bytes", dies_half_way):
            out = self.refresh()
        self.assertEqual(out["skipped"], [{"path": str(path), "reason": "write failed"}])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(other.read_bytes(), before)

    def test_backup_never_follows_a_planted_link(self):
        victim = self.put(self.tmp / "victim.txt", "precious")
        edited = self.put(self.claude, managed(self.stale).replace("Bossku Old", "Bossku Mine"))
        try:
            os.symlink(victim, edited.with_name("CLAUDE.md.bossku-bak"))
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not allowed here")
        self.refresh(replace=True)
        self.assertEqual(victim.read_text(encoding="utf-8"), "precious")

    def test_text_on_the_end_marker_line_is_kept_and_second_call_is_current(self):
        for name, extra in (("comment", " <!-- keep: my reminder -->"), ("words", " keep me")):
            with self.subTest(name):
                home = self.tmp / name
                path = self.put(home / ".claude" / "CLAUDE.md", self.render + extra + "\n" + USER)
                out = rc.refresh_rules_copy(self.root, home)
                self.assertEqual(out["adopted"], [str(path)])
                again = path.read_bytes()
                out = rc.refresh_rules_copy(self.root, home)
                self.assertEqual(out["current"], [str(path)])
                self.assertEqual(path.read_bytes(), again)
                text = again.decode("utf-8")
                self.assertIn(extra.strip(), text)
                self.assertEqual(text.count("bosskuai:rules-copy"), 1)

    def test_text_on_the_stamp_line_is_kept_by_a_plain_refresh(self):
        note = " <!-- keep: my note -->"
        path = self.put(self.claude, self.render + "\n" + stamp(self.render) + note + "\n" + USER)
        self.refresh()
        self.assertIn(note.strip(), path.read_text(encoding="utf-8"))
        self.assertEqual(self.refresh()["current"], [str(path)])

    def test_text_glued_to_the_end_marker_gets_its_own_line(self):
        path = self.put(self.claude, self.render + "## Mine\ntext\n")
        self.refresh()
        self.refresh()
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text, self.render + "\n" + stamp(self.render) + "\n## Mine\ntext\n")

    def test_mixed_line_ends_keep_the_tail_bytes(self):
        tail = b"\n\n## Mine\nline lf\nline crlf\r\nline lf again\n"
        head = (self.stale + "\n" + stamp(self.stale)).encode("utf-8")
        path = self.claude
        path.parent.mkdir(parents=True)
        path.write_bytes(head.replace(b"\n", b"\r\n") + tail)
        self.assertEqual(self.refresh()["refreshed"], [str(path)])
        new_head = (self.render + "\n" + stamp(self.render)).encode("utf-8").replace(b"\n", b"\r\n")
        self.assertEqual(path.read_bytes(), new_head + tail)
        # adoptable keeps every other byte too
        other = self.put(self.codex, "x\n")
        other.write_bytes(self.render.encode("utf-8") + tail)
        self.assertEqual(self.refresh()["adopted"], [str(other)])
        self.assertEqual(other.read_bytes(), self.render.encode("utf-8") + b"\r\n" + stamp(self.render).encode() + tail)

    def test_hard_linked_file_stays_linked(self):
        target = self.put(self.tmp / "dotfiles" / "claude.md", managed(self.stale))
        self.claude.parent.mkdir(parents=True)
        try:
            os.link(target, self.claude)
        except (OSError, NotImplementedError):
            self.skipTest("hard links not allowed here")
        self.assertEqual(self.refresh()["refreshed"], [str(self.claude)])
        self.assertTrue(target.read_text(encoding="utf-8").startswith(self.render))

    def test_file_that_is_the_source_is_never_rewritten(self):
        agents = self.root / "AGENTS.md"
        self.codex.parent.mkdir(parents=True)
        try:
            os.link(agents, self.codex)
        except (OSError, NotImplementedError):
            self.skipTest("hard links not allowed here")
        before = agents.read_bytes()
        for replace in (False, True):
            out = self.refresh(replace=replace)
            self.assertEqual(out["replaced"] + out["refreshed"] + out["adopted"], [])
            self.assertEqual(out["skipped"], [{"path": str(self.codex), "reason": "source"}])
            self.assertEqual(agents.read_bytes(), before)
        self.assertEqual(rc.render_rules_copy(self.root), self.render)


class WithMemoryBlocksTests(Base):
    def test_either_order_keeps_copy_user_text_and_blocks(self):
        for order in ("copy_first", "blocks_first"):
            with self.subTest(order):
                home = self.tmp / order
                path = self.put(home / ".claude" / "CLAUDE.md", managed(self.stale, USER + BLOCKS))

                def run():
                    steps = [lambda: rc.refresh_rules_copy(self.root, home), lambda: install_auto_memory_instructions(home)]
                    for step in (steps if order == "copy_first" else steps[::-1]):
                        step()

                run()
                first = path.read_bytes()
                text = first.decode("utf-8").replace("\r\n", "\n")
                self.assertTrue(text.startswith(self.render + "\n" + stamp(self.render) + "\n"))
                self.assertIn("My own words.", text)
                for marker in ("memory:start", "memory:end", "voice:start", "voice:end"):
                    self.assertEqual(text.count(f"<!-- bosskuai:{marker} -->"), 1)
                self.assertNotIn("old memory", text)
                run()
                run()
                self.assertEqual(path.read_bytes(), first)


class InstallWiringTests(Base):
    def test_install_user_refreshes_copy_and_never_saves_the_flag(self):
        path = self.put(self.claude, managed("# Bossku old\n" + MARKER_END, USER + BLOCKS))
        edited_text = managed("# Bossku old\n" + MARKER_END, USER).replace("Bossku old", "Bossku mine")
        edited = self.put(self.codex, edited_text)
        out = install_user(root=ROOT, home=self.home, profile="core")
        self.assertEqual(out["rules_copy"]["refreshed"], [str(path)])
        self.assertEqual(out["rules_copy"]["skipped"], [{"path": str(edited), "reason": "edited"}])
        expected = rc.render_rules_copy(ROOT)
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertTrue(text.startswith(expected + "\n" + stamp(expected)))
        self.assertIn("My own words.", text)
        # the rules copy already holds Memory and Voice, so the separate blocks are not repeated (2026-12-04)
        for marker in ("memory:start", "memory:end", "voice:start", "voice:end"):
            self.assertEqual(text.count(f"<!-- bosskuai:{marker} -->"), 0)
        self.assertEqual(edited.read_text(encoding="utf-8").count("Bossku mine"), 1)
        # the flag replaces the edited copy, keeps a backup and is never saved
        out = install_user(root=ROOT, home=self.home, profile="core", replace_rules_copy=True)
        self.assertEqual(out["rules_copy"]["current"], [str(path)])
        replaced = out["rules_copy"]["replaced"]
        self.assertEqual([d["path"] for d in replaced], [str(edited)])
        self.assertEqual(Path(replaced[0]["backup"]).read_bytes().decode("utf-8").count("Bossku mine"), 1)
        self.assertTrue(edited.read_text(encoding="utf-8").replace("\r\n", "\n").startswith(expected + "\n" + stamp(expected)))
        cfg = json.loads((self.home / ".bosskuai" / "config.json").read_text(encoding="utf-8"))
        self.assertFalse([k for k in cfg if "replace" in k or "rules" in k])

    def test_update_user_and_cli_pass_the_flag_through(self):
        with mock.patch("bossku.install.install_user", return_value={}) as m:
            update_user(root=ROOT, home=self.home, replace_rules_copy=True)
            self.assertIs(m.call_args.kwargs["replace_rules_copy"], True)
            update_user(root=ROOT, home=self.home)
            self.assertIs(m.call_args.kwargs.get("replace_rules_copy", False), False)
        result = {"hooks": {}, "rules_copy": {"source_ok": True}}
        for argv, target in ((["install"], "install_user"), (["update"], "update_user"),
                             (["update", "--no-agents"], "install_user")):
            for flag in (False, True):
                with self.subTest(argv=argv, flag=flag):
                    args = argv + ["--home", str(self.home), "--root", str(ROOT), "--json"] + (["--replace-rules-copy"] if flag else [])
                    with mock.patch(f"bossku.cli.{target}", return_value=result) as m, \
                            mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
                        self.assertEqual(cli.main(args), 0)
                    self.assertIs(m.call_args.kwargs.get("replace_rules_copy", False), flag)
                    self.assertIn("rules_copy", json.loads(out.getvalue()))

    def test_uninstall_leaves_the_rules_copy_alone(self):
        for purge in (False, True):
            with self.subTest(purge=purge):
                home = self.tmp / f"un{purge}"
                path = self.put(home / ".claude" / "CLAUDE.md", managed(self.render, USER + BLOCKS))
                uninstall_user(root=ROOT, home=home, purge=purge)
                text = path.read_text(encoding="utf-8")
                self.assertTrue(text.startswith(self.render + "\n" + stamp(self.render) + "\n"))
                self.assertIn("My own words.", text)
                self.assertEqual("bosskuai:memory:start" in text, not purge)


class SummaryTests(unittest.TestCase):
    BASE = {"installed_count": 3, "library_count": 0, "claude_count": 3, "pruned_skills": [], "agents_installed": [],
            "agents_kept": [], "agents_removed": [], "auto_memory_instructions": [], "hooks": {}}

    def summary(self, rules_copy=None, **extra):
        r = dict(self.BASE)
        if rules_copy is not None:
            r["rules_copy"] = rules_copy
        return cli._install_summary({**r, **extra}, "updated", "full")

    def empty(self, **kw):
        return {"source_ok": True, "refreshed": [], "adopted": [], "current": [], "replaced": [], "skipped": [], **kw}

    def test_no_key_or_nothing_to_say_adds_no_line(self):
        plain = self.summary()
        self.assertNotIn("Rules copy", plain)
        self.assertEqual(self.summary(self.empty()), plain)
        self.assertEqual(self.summary(self.empty(current=["/h/CLAUDE.md"])), plain)

    def test_lines(self):
        text = self.summary(self.empty(
            refreshed=["/a", "/b"], adopted=["/c"],
            replaced=[{"path": "/d", "backup": "/d.bossku-bak"}],
            skipped=[{"path": "/e", "reason": "edited"}, {"path": "/f", "reason": "unmanaged"},
                     {"path": "/g", "reason": "unreadable"}, {"path": "/h", "reason": "write failed"},
                     {"path": "/i", "reason": "source"}]))
        lines = text.splitlines()
        for want in ("  Rules copy refreshed in: /a, /b",
                     "  Rules copy is now kept current in: /c",
                     "  Rules copy replaced in /d (old file kept as /d.bossku-bak).",
                     "  Rules copy left alone in /e: it was edited by hand. `bossku update --replace-rules-copy` "
                     "replaces it and keeps the old file beside it."):
            self.assertIn(want, lines)
        for want in ("  Rules copy left alone in /f: Bossku did not write it. `bossku update --replace-rules-copy` "
                     "replaces it and keeps the old file beside it.",
                     "  Rules copy not checked in /g: the file could not be read.",
                     "  Rules copy not updated in /h: the file could not be written.",
                     "  Rules copy not touched in /i: it is the Bossku AGENTS.md itself."):
            self.assertIn(want, lines)

    def test_source_not_ok_says_nothing(self):
        self.assertNotIn("Rules copy", self.summary(self.empty(source_ok=False)))

    def test_the_flag_never_ends_in_silence(self):
        asked = self.summary(self.empty(replace_asked=True)).splitlines()
        self.assertIn("  Rules copy: nothing to replace.", asked)
        no_source = self.summary(self.empty(replace_asked=True, source_ok=False)).splitlines()
        self.assertIn("  Rules copy not replaced: the Bossku AGENTS.md could not be used as the source.", no_source)
        done = self.summary(self.empty(replace_asked=True, replaced=[{"path": "/d", "backup": "/d.bossku-bak"}]))
        self.assertNotIn("nothing to replace", done)
        skipped = self.summary(self.empty(replace_asked=True, skipped=[{"path": "/h", "reason": "write failed"}]))
        self.assertNotIn("nothing to replace", skipped)
        self.assertNotIn("Rules copy", self.summary(self.empty(replace_asked=False)))


if __name__ == "__main__":
    unittest.main()
