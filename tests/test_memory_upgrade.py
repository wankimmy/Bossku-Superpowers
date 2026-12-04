import contextlib
import errno
import json
import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from bossku import memory_upgrade as migration
from bossku.install import install_user, update_user
from bossku.memory import init_memory_templates, remember, save_user_config

ROOT = Path(__file__).resolve().parents[1]
NOTES = set("README.md stack.md features.md architecture.md sop.md decisions.md learnings.md plans.md handoff.md".split())


class MemoryUpgradeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.repo = self.home / "example"
        self.repo.mkdir()
        self.vault = self.home / "vault"
        self.vault.mkdir()

    def test_new_project_scaffold_and_legacy_summary(self):
        folder = init_memory_templates(self.repo, home=self.home)
        self.assertEqual({p.name for p in folder.iterdir()}, NOTES)
        (folder / "README.md").unlink()
        (folder / "project.md").write_bytes(b"old project\r\n")
        init_memory_templates(self.repo, home=self.home)
        self.assertEqual((folder / "README.md").read_bytes(), (folder / "project.md").read_bytes())

    def config(self):
        return json.loads((self.home / ".bosskuai/config.json").read_bytes())

    def setup_upgrade(self):
        save_user_config({"profile": "core", "obsidian_vault": str(self.vault),
                          "memory_project_roots": [str(self.repo)]}, self.home)
        folder = self.repo / ".bossku/memory"
        folder.mkdir(parents=True)
        (folder / "decisions.md").write_bytes(b"from repo\n")
        return folder

    def test_upgrade_accepts_linked_home_vault_and_project_parents(self):
        self.setup_upgrade()
        linked = self.home / "shortcut"
        try:
            linked.symlink_to(self.home, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        save_user_config({**self.config(), "obsidian_vault": str(linked / "vault"),
                          "memory_project_roots": [str(linked / "example"), str(self.repo)]}, self.home)
        result = update_user(root=ROOT, home=linked)
        self.assertFalse(any("Warning" in line for line in result["memory_upgrade"]))
        self.assertEqual((self.vault / "Projects/example/decisions.md").read_bytes(), b"from repo\n")

    def test_unplugged_vault_warns_updates_hooks_and_retries(self):
        folder = self.setup_upgrade()
        self.vault.rmdir()
        (self.home / ".codex").mkdir()
        result = update_user(root=ROOT, home=self.home)
        self.assertIn("unavailable", str(result["memory_upgrade"]))
        self.assertTrue(self.config()["memory_upgrade_pending"])
        self.assertTrue((self.home / ".codex/hooks.json").is_file())
        self.assertTrue(folder.exists())
        self.vault.mkdir()
        update_user(root=ROOT, home=self.home)
        self.assertNotIn("memory_upgrade_pending", self.config())
        self.assertFalse(folder.exists())

    def test_conflicting_json_defers_without_switching_storage(self):
        folder = self.setup_upgrade()
        (folder / "settings.json").write_bytes(b'{"mine":1}')
        target = self.vault / "Projects/example/settings.json"
        target.parent.mkdir(parents=True)
        target.write_bytes(b'{"theirs":1}')
        result = update_user(root=ROOT, home=self.home)
        self.assertIn("Warning", str(result["memory_upgrade"]))
        self.assertTrue(self.config()["memory_upgrade_pending"])
        self.assertEqual(self.config().get("memory_storage", "repo"), "repo")
        self.assertEqual(target.read_bytes(), b'{"theirs":1}')
        self.assertTrue(folder.is_dir())

    def test_tracked_memory_is_imported_without_deleting_worktree_files(self):
        folder = self.setup_upgrade()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "add", ".bossku/memory/decisions.md"], cwd=self.repo, check=True)
        result = update_user(root=ROOT, home=self.home)
        self.assertIn("tracked", str(result["memory_upgrade"]).lower())
        self.assertTrue((folder / "decisions.md").is_file())
        self.assertEqual((self.vault / "Projects/example/decisions.md").read_bytes(), b"from repo\n")
        self.assertFalse((self.vault / "Projects/_archive/repo-memory").exists())

    def test_reappeared_legacy_folder_is_recovered_on_next_update(self):
        self.setup_upgrade()
        legacy = self.vault / "BosskuAI/example"
        legacy.mkdir(parents=True)
        (legacy / "plans.md").write_text("first\n")
        update_user(root=ROOT, home=self.home)
        legacy.mkdir(parents=True)
        (legacy / "plans.md").write_text("late writer\n")
        update_user(root=ROOT, home=self.home)
        self.assertFalse(legacy.exists())
        self.assertEqual((self.vault / "Projects/example/plans.md").read_text(), "first\nlate writer\n")

    def test_failed_later_move_still_points_at_the_new_folder(self):
        folder = self.setup_upgrade()
        legacy = self.vault / "BosskuAI/example"
        legacy.mkdir(parents=True)
        (legacy / "plans.md").write_text("legacy\n")
        real_rename = Path.rename

        def rename(src, dst):
            if Path(src) == folder:
                raise PermissionError(errno.EACCES, "note open in an editor", str(src))
            return real_rename(src, dst)

        with mock.patch.object(migration.Path, "rename", rename):
            result = update_user(root=ROOT, home=self.home)
        self.assertIn("Warning", str(result["memory_upgrade"]))
        cfg = self.config()
        self.assertTrue(cfg["memory_upgrade_pending"])
        self.assertTrue(folder.is_dir())                       # the repo copy stays until the next update
        self.assertEqual((self.vault / "Projects/example/decisions.md").read_bytes(), b"from repo\n")
        if not legacy.exists():                                # the legacy folder was archived first
            self.assertEqual(cfg.get("vault_folder"), "Projects")
        self.assertEqual(cfg.get("memory_storage", "repo"), "repo")
        update_user(root=ROOT, home=self.home)
        self.assertNotIn("memory_upgrade_pending", self.config())
        self.assertFalse(folder.exists())
        self.assertFalse(legacy.exists())

    def test_merge_preserves_repeated_markdown_structure_and_retries(self):
        initial = b"## Status\nold\n---\n"
        source = b"## Status\nfirst\n---\n## Status\nsecond\n| --- | --- |\nrow one\n| --- | --- |\nrow two\n"
        merged = migration.merged(initial, source, Path("test.md"))
        self.assertEqual(merged, initial + source)
        self.assertEqual(migration.merged(merged, source, Path("test.md")), merged)

    def test_note_merge_uses_the_writer_lock_and_rechecks_after_acquiring(self):
        self.setup_upgrade()
        target = self.vault / "Projects/example/decisions.md"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"existing\n")
        from bossku.filelock import locked
        entered = []
        @contextlib.contextmanager
        def writer_first(path):
            if path == target:
                entered.append(path)
                with locked(path), path.open("ab") as stream:
                    stream.write(b"session entry\n")
            with locked(path):
                yield
        with mock.patch.object(migration, "locked", writer_first, create=True):
            result = update_user(root=ROOT, home=self.home)
        self.assertEqual(entered, [target])
        self.assertIn(b"session entry\n", target.read_bytes())
        self.assertNotIn("Warning", str(result["memory_upgrade"]))
        self.assertIn(b"from repo\n", target.read_bytes())

    def test_case_insensitive_target_uses_first_spelling_for_legacy_readme(self):
        source = self.setup_upgrade()
        (source / "readme.md").write_text("Project overview\n")
        folder = self.vault / "Projects/example"
        upper, lower = folder / "README.md", folder / "readme.md"
        open_file = os.open
        def case_insensitive(path, flags, *args, **kwargs):
            if path == upper and flags & os.O_EXCL and lower.is_file() and not upper.exists():
                os.link(lower, upper)  # Same inode as on a case-insensitive volume.
            return open_file(path, flags, *args, **kwargs)
        with mock.patch.object(os, "open", case_insensitive):
            result = update_user(root=ROOT, home=self.home)
        self.assertNotIn("Warning", str(result["memory_upgrade"]))
        self.assertFalse(source.exists())
        self.assertEqual(upper.read_text(), "Project overview\n")

    def test_unavailable_backup_storage_keeps_sources_and_finishes_host_update(self):
        source = self.setup_upgrade()
        target = self.vault / "Projects/example/decisions.md"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"mine\n")
        (self.home / ".codex").mkdir()
        (self.home / ".bosskuai/memory-upgrade-backups").write_bytes(b"unrelated file")
        result = update_user(root=ROOT, home=self.home)
        self.assertIn("Warning", str(result["memory_upgrade"]))
        self.assertTrue(source.exists())
        self.assertTrue((self.home / ".codex/hooks.json").is_file())
        self.assertEqual(target.read_bytes(), b"mine\n")
        self.assertNotIn("memory_storage", self.config())

    def test_merge_refuses_a_note_with_unrelated_hardlinks(self):
        source = self.setup_upgrade()
        private = self.home / "private.md"
        private.write_text("separate\n")
        target = self.vault / "Projects/example/decisions.md"
        target.parent.mkdir(parents=True)
        os.link(private, target)
        result = update_user(root=ROOT, home=self.home)
        self.assertIn("Warning", str(result["memory_upgrade"]))
        self.assertTrue(source.exists())
        self.assertEqual(private.read_text(), "separate\n")

    def test_case_aliases_do_not_mix_two_projects_with_different_owners(self):
        first_source = self.setup_upgrade()
        second_repo = self.home / "second"
        second_source = second_repo / ".bossku/memory"
        second_source.mkdir(parents=True)
        (second_source / "decisions.md").write_text("second project")
        save_user_config({**self.config(), "memory_project_roots": [str(self.repo), str(second_repo)],
                          "memory_project_namespaces": {str(self.repo): "App", str(second_repo): "app"}}, self.home)
        samefile = Path.samefile
        def case_insensitive(left, right):
            if left.parent == self.vault / "Projects" and left.name.casefold() == Path(right).name.casefold():
                return True
            return samefile(left, right)
        with mock.patch.object(Path, "samefile", case_insensitive):
            result = update_user(root=ROOT, home=self.home)
        self.assertIn("Conflicting project owners", str(result["memory_upgrade"]))
        self.assertTrue(first_source.is_dir())
        self.assertTrue(second_source.is_dir())

    def test_shared_source_for_unrelated_projects_defers_without_copying(self):
        source = self.setup_upgrade()
        second = self.home / "second"
        second.mkdir()
        try:
            (second / ".bossku").symlink_to(source.parent, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        save_user_config({**self.config(), "memory_project_roots": [str(self.repo), str(second)]}, self.home)
        result = update_user(root=ROOT, home=self.home)
        self.assertIn("Warning", str(result["memory_upgrade"]))
        self.assertTrue(source.is_dir())
        self.assertFalse((self.vault / "Projects/second/decisions.md").exists())

    def test_old_case_sensitive_backup_hash_is_retired_after_verification(self):
        target = self.repo / "Overview.md"
        target.write_bytes(b"current")
        old = (self.home / ".bosskuai/memory-upgrade-backups" /
               migration.digest(os.fsencode(target)) / target.name)
        old.parent.mkdir(parents=True)
        old.write_bytes(b"earlier")
        with mock.patch.object(os.path, "normcase", side_effect=lambda p: str(p).lower()):
            fresh = migration.keep_backup(target, b"current", self.home)
        self.assertEqual(fresh.read_bytes(), b"current")
        self.assertFalse(old.exists())

    def test_backup_rotation_publishes_unique_private_verified_files(self):
        target = self.repo / "note.md"
        target.write_bytes(b"first\n")
        migration.replace_verified(target, b"first\n", b"first\nsecond\n", self.home)
        root = self.home / ".bosskuai/memory-upgrade-backups"
        first = next(p for p in root.rglob("*") if p.is_file() and p.read_bytes() == b"first\n")
        migration.replace_verified(target, b"first\nsecond\n", b"first\nsecond\nthird\n", self.home)
        current = [p for p in first.parent.iterdir() if p.is_file()]
        self.assertEqual(len(current), 1)
        self.assertNotEqual(current[0], first)
        self.assertEqual(current[0].read_bytes(), b"first\nsecond\n")
        if os.name != "nt":
            self.assertEqual(current[0].stat().st_mode & 0o777, 0o600)
            self.assertEqual(first.parent.stat().st_mode & 0o777, 0o700)

    def test_first_remember_creates_full_project_and_keeps_old_summary(self):
        folder = self.repo / ".bossku/memory"
        folder.mkdir(parents=True)
        (folder / "project.md").write_bytes(b"Legacy overview\n")
        remember(self.repo, "project", "Second fact", home=self.home)
        self.assertLessEqual(NOTES, {p.name for p in folder.iterdir()})
        self.assertIn("Legacy overview", (folder / "README.md").read_text())
        self.assertIn("Second fact", (folder / "README.md").read_text())

    def test_upgrade_merges_both_sources_and_preview_is_read_only(self):
        cfg = {"obsidian_vault": str(self.vault), "memory_storage": "repo",
               "memory_project_roots": [str(self.repo)]}
        save_user_config(cfg, self.home)
        base = self.vault / "Projects"
        dest = base / "example"
        old = self.vault / "BosskuAI" / "example"
        source = self.repo / ".bossku/memory"
        for folder in (dest, old, source):
            folder.mkdir(parents=True)
        (old / "project.md").write_bytes(b"legacy facts\n")
        (old / "decisions.md").write_bytes(b"A\nB\n")
        (dest / "decisions.md").write_bytes(b"A\r\n")
        (source / "decisions.md").write_bytes(b"B\n\n\nC\n")
        unrelated = base / "personal"
        unrelated.mkdir()
        (unrelated / "plans.md").write_text("Family plans")
        def snapshot():
            return {p: p.read_bytes() if p.is_file() else None for p in self.home.rglob("*")}
        before = snapshot()
        preview = update_user(root=ROOT, home=self.home, dry_run=True)
        # Join the lines: str() of a list doubles Windows backslashes, so a path would never match.
        self.assertIn(str(source), "\n".join(preview["memory_upgrade"]))
        self.assertEqual(snapshot(), before)
        result = install_user(root=ROOT, home=self.home, profile="core")
        self.assertIn(str(source), "\n".join(result["memory_upgrade"]))
        backups = list(migration.backup_folder(dest / "decisions.md", self.home).glob("*.bak"))
        self.assertEqual([p.read_bytes() for p in backups], [b"A\r\n"])
        self.assertFalse(source.exists())
        self.assertFalse(old.exists())
        self.assertEqual((dest / "decisions.md").read_text().splitlines(), ["A", "B", "", "C"])
        self.assertEqual((dest / "README.md").read_bytes(), b"legacy facts\n")
        self.assertLessEqual(NOTES, {p.name for p in dest.iterdir()})
        self.assertEqual((base / "_archive/repo-memory/example/decisions.md").read_bytes(), b"B\n\n\nC\n")
        self.assertEqual(next((base / "_archive").glob("BosskuAI-*/example/project.md")).read_bytes(), b"legacy facts\n")
        self.assertEqual(list(unrelated.iterdir()), [unrelated / "plans.md"])
        self.assertFalse(update_user(root=ROOT, home=self.home, dry_run=True)["memory_upgrade"])

    def test_update_applies_hooks_and_retries_an_unavailable_recorded_project(self):
        codex = self.home / ".codex"
        codex.mkdir()
        (codex / "config.toml").write_text("[features]\nmemories = true\n")
        absent = self.home / "later"
        state_key = f"_last_run:{self.vault / 'BosskuAI/later'}:{absent}"
        save_user_config({"obsidian_vault": str(self.vault), "profile": "core"}, self.home)
        state = self.home / ".bosskuai/vault-sync-state.json"
        state.write_text(json.dumps({state_key: 1}))
        result = update_user(root=ROOT, home=self.home)
        self.assertIn(f"Skip unresolved project {absent}", result["memory_upgrade"])
        self.assertFalse(tomllib.loads((codex / "config.toml").read_text())["features"]["memories"])
        self.assertIn("session-brief", str(json.loads((codex / "hooks.json").read_bytes())["hooks"]["SessionStart"]))
        absent.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=absent, check=True)
        memory = absent / ".bossku/memory"
        memory.mkdir(parents=True)
        (memory / "project.md").write_text("Later project")
        update_user(root=ROOT, home=self.home)
        self.assertEqual((self.vault / "Projects/later/README.md").read_text(), "Later project")
        self.assertEqual(update_user(root=ROOT, home=self.home)["memory_upgrade"], [])

    def test_cross_volume_archive_preserves_binary_assets_and_empty_folders(self):
        source = self.repo / ".bossku/memory"
        (source / "empty").mkdir(parents=True)
        (source / "asset.bin").write_bytes(bytes(range(256)))
        save_user_config({"obsidian_vault": str(self.vault), "profile": "core",
                          "memory_project_roots": [str(self.repo)]}, self.home)
        rename = Path.rename
        def move(path, target):
            if path == source:
                raise OSError(errno.EXDEV, "separate volumes")
            return rename(path, target)
        with mock.patch.object(Path, "rename", move):
            update_user(root=ROOT, home=self.home)
        for folder in ("example", "_archive/repo-memory/example"):
            dest = self.vault / "Projects" / folder
            self.assertEqual((dest / "asset.bin").read_bytes(), bytes(range(256)))
            self.assertTrue((dest / "empty").is_dir())
        self.assertFalse(source.exists())

    def test_inside_repo_requires_exact_ignore_and_no_vault_uses_repo_scaffold(self):
        save_user_config({"memory_project_roots": [str(self.repo)], "profile": "core"}, self.home)
        update_user(root=ROOT, home=self.home)
        local = self.repo / ".bossku/memory"
        self.assertEqual(NOTES, {p.name for p in local.iterdir()})
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        inner = self.repo / "PrivateVault"
        inner.mkdir()
        save_user_config({"obsidian_vault": str(inner), "memory_project_roots": [str(self.repo)]}, self.home)
        self.assertIn("gitignore", str(update_user(root=ROOT, home=self.home)["memory_upgrade"]))
        self.assertTrue(self.config()["memory_upgrade_pending"])
        self.assertTrue(local.is_dir())
        (self.repo / ".gitignore").write_text("/PrivateVault/\n")
        update_user(root=ROOT, home=self.home)
        self.assertLessEqual(NOTES, {p.name for p in (inner / "Projects/example").iterdir()})
        self.assertFalse(local.exists())

    def test_git_backed_vault_can_hold_a_project_with_a_leading_underscore(self):
        (self.vault / ".git").mkdir()
        save_user_config({"obsidian_vault": str(self.vault), "profile": "core",
                          "memory_project_namespaces": {str(self.repo): "_service"}}, self.home)
        update_user(root=ROOT, home=self.home)
        self.assertEqual(NOTES, {p.name for p in (self.vault / "Projects/_service").iterdir()})

    def test_directory_in_place_of_scaffold_is_refused_during_preflight(self):
        (self.vault / "BosskuAI/example/README.md").mkdir(parents=True)
        save_user_config({"obsidian_vault": str(self.vault)}, self.home)
        self.assertIn("Conflicting memory file and directory", str(update_user(root=ROOT, home=self.home)["memory_upgrade"]))
        self.assertFalse((self.vault / "Projects").exists())

    def test_upgrade_conflict_stops_before_any_changes(self):
        for conflict in ("symlink", "unreadable"):
            with self.subTest(conflict=conflict):
                old = self.vault / "BosskuAI" / "example"
                old.mkdir(parents=True, exist_ok=True)
                bad = old / "bad"
                if conflict == "symlink":
                    try:
                        bad.symlink_to(self.repo, target_is_directory=True)
                    except OSError as exc:
                        self.skipTest(f"Directory symlinks are unavailable: {exc}")
                else:
                    bad.write_text("private")
                    bad.chmod(0)
                cfg = {"obsidian_vault": str(self.vault)}
                save_user_config(cfg, self.home)
                try:
                    check = contextlib.nullcontext()
                    if conflict == "unreadable" and bad.is_file():
                        try:
                            bad.read_bytes()
                        except PermissionError:
                            pass
                        else:  # Windows and privileged runners can still read a chmod(0) file.
                            read_bytes = Path.read_bytes
                            def denied(path):
                                if path == bad:
                                    raise PermissionError(str(path))
                                return read_bytes(path)
                            check = mock.patch.object(Path, "read_bytes", denied)
                    with check:
                        result = update_user(root=ROOT, home=self.home)
                    self.assertIn("Warning", str(result["memory_upgrade"]))
                    self.assertTrue(old.is_dir())
                    self.assertFalse((self.vault / "Projects").exists())
                    self.assertTrue(self.config()["memory_upgrade_pending"])
                    self.assertNotIn("vault_folder", self.config())
                finally:
                    if not bad.is_symlink():
                        bad.chmod(0o600)
                    bad.unlink()
