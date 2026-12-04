"""Plan a memory upgrade completely before touching files. Archive the sources after merging."""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import subprocess
import shutil
import stat
from datetime import date
from pathlib import Path

from bossku.filelock import locked
from bossku.memory import (
    INBOX, NOTE_TEMPLATES, _check_memory_owner, _in_os_temp, _memory_claim_path, _memory_project_root,
    _same_repo, _vault_ignored, git_identity, git_top, project_namespace,
)
from bossku.paths import atomic_write_bytes, user_config_dir, vault_export_dir, vault_folder_name


def trusted_parent(path: Path) -> Path:
    """Resolve the configured parent before enforcing link checks on managed entries."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Unsafe memory upgrade path: {path}")
    return path.resolve()


def checked(path: Path) -> Path:
    """Reject links (including Windows junctions), special files and ambiguous relative paths."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Unsafe memory upgrade path: {path}")
    for component in (*reversed(path.parents), path):
        try:
            info = component.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"Memory upgrade refused a symlink or junction: {component}")
        if not (stat.S_ISDIR(info.st_mode) or (component == path and stat.S_ISREG(info.st_mode))):
            raise ValueError(f"Unexpected file type during memory upgrade: {component}")
    return path


def read(path: Path) -> bytes | None:
    try:
        return checked(path).read_bytes()
    except FileNotFoundError:
        return None


MARKUP = re.compile(r"^(?:#{1,6}(?:\s|$)|```|~~~|(?:[-*_]\s*){3,}$|[|:\s-]*-{3}[|:\s-]*$)")


def merged(current: bytes, incoming: bytes, path: Path) -> bytes:
    if current == incoming:
        return current
    try:
        text = current.decode("utf-8-sig")
        source = incoming.decode("utf-8-sig")
        if "\0" in text or "\0" in source or path.suffix.lower() in {".json", ".toml", ".yaml", ".yml", ".xml"}:
            raise ValueError
    except ValueError:
        raise ValueError(f"Conflicting files cannot be line-merged safely: {path}") from None
    lines = source.splitlines()
    # A Markdown section is one unit: repeated headings, rules and table markup carry meaning.
    if any(MARKUP.match(line.lstrip()) for line in lines):
        existing = "\n" + "\n".join(text.splitlines()) + "\n"
        blocks, block = [], []
        for line in lines:
            if block and re.match(r"^#{1,6}(?:\s|$)", line):
                blocks.append(block)
                block = []
            if line.strip() or (block and block[-1]):
                block.append(line if line.strip() else "")
        blocks.append(block)
        result = []
        for block in blocks:
            while block and not block[-1]:
                block.pop()
            if block and "\n" + "\n".join(block) + "\n" not in existing:
                result.extend(block)
    else:
        seen = set(text.splitlines())
        result = []
        blank = False
        for line in lines:
            if not line.strip():
                blank = True
            elif line not in seen:
                if blank and (result or (text and not text.endswith(("\n\n", "\r\n\r\n")))):
                    result.append("")
                result.append(line)
                seen.add(line)
                blank = False
            else:
                blank = False
    if not result:
        return current
    nl = b"\r\n" if b"\r\n" in current else b"\n"
    prefix = nl if current and not current.endswith((b"\n", b"\r")) else b""
    return current + prefix + nl.join(line.encode() for line in result) + nl


def tree(folder: Path):
    for path in sorted(checked(folder).iterdir()):
        checked(path)
        yield path
        if path.is_dir():
            yield from tree(path)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def keep_backup(path: Path, data: bytes, home: Path) -> Path:
    folder = backup_folder(path, home)
    folder.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder.parent.chmod(0o700)
    folder.mkdir(exist_ok=True, mode=0o700)
    folder.chmod(0o700)
    # Only prune our own files, including the previous format's fixed basename.
    previous = [checked(p) for p in folder.iterdir()
                if p.name == path.name or re.fullmatch(r"backup-[0-9a-f]{32}\.bak", p.name)]
    # Older releases hashed the original path spelling, including Windows drive-letter case.
    legacy = checked(folder.parent / digest(os.fsencode(path)) / path.name)
    if legacy.parent != folder and legacy.is_file():
        previous.append(legacy)
    dest = folder / f"backup-{secrets.token_hex(16)}.bak"
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if read(dest) != data:
            raise ValueError(f"Backup verification failed: {dest}")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    for old in previous:
        old.unlink()
    if legacy in previous and legacy.parent != folder and not any(legacy.parent.iterdir()):
        legacy.parent.rmdir()
    return dest


def backup_folder(path: Path, home: Path) -> Path:
    key = os.fsencode(os.path.normcase(str(path.resolve())))
    return checked(trusted_parent(user_config_dir(home)) / "memory-upgrade-backups" / digest(key))


def replace_verified(path: Path, before: bytes, after: bytes, home: Path, *, append: bool = False,
                     prepared_backup: Path | None = None):
    """Back up the checked bytes. Cooperating note writers share the lock on the original inode."""
    def verify():
        if read(path) != before:
            raise ValueError(f"Concurrent edit stopped the upgrade: {path}")

    if append:
        if not after.startswith(before):
            raise ValueError(f"Expected an append-only memory merge: {path}")
        checked(path)
        with locked(path):
            if checked(path).stat().st_nlink != 1:
                raise ValueError(f"Cannot append to a multiply linked memory file: {path}")
            live = read(path)
            if live is not None and live != before and live.startswith(before):
                after = merged(live, after[len(before):], path)
                before = live
            verify()
            if after == before:
                return
            keep_backup(path, before, home)
            verify()
            with path.open("ab") as stream:
                stream.write(after[len(before):])
                stream.flush()
                os.fsync(stream.fileno())
            if read(path) != after:
                raise ValueError(f"Memory write verification failed: {path}")
    else:
        verify()
        if prepared_backup is None:
            keep_backup(path, before, home)
        elif read(prepared_backup) != before:
            raise ValueError(f"Configuration backup changed during upgrade: {prepared_backup}")
        verify()
        atomic_write_bytes(path, after)


def tracked_memory(source: Path) -> bool:
    if git_top(source) is None:
        return False
    # Inherited GIT_DIR / GIT_INDEX_FILE can refer to a different checkout.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        result = subprocess.run(["git", "-c", "core.fsmonitor=false", "ls-files", "-z", "--", "."],
                                cwd=source, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=10, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"Cannot check tracked memory; keeping {source}") from exc
    return bool(result.stdout)


class Upgrade:
    def __init__(self, home: Path):
        self.home = home
        self.original = {}
        self.writes = {}
        self.moves = {}
        self.repo_sources = set()
        self.scaffolds = set()
        self.archived = []
        self.owners = {}
        self.sources = {}
        self.folders = set()
        self.messages = []

    def content(self, path):
        if path in self.folders or any(parent in self.writes for parent in path.parents):
            raise ValueError(f"Conflicting memory file and directory: {path}")
        if path not in self.original:
            self.original[path] = read(path)
        return self.writes.get(path, self.original[path])

    def write(self, path, data):
        before = self.content(path)
        if before != data:
            if self.original[path] is not None:
                if checked(path).stat().st_nlink != 1:
                    raise ValueError(f"Cannot append to a multiply linked memory file: {path}")
                backup_folder(path, self.home)
            self.writes[path] = data

    def scaffold(self, folder):
        for name, template in NOTE_TEMPLATES.items():
            target = folder / name
            if self.content(target) is None:
                data = self.content(folder / "project.md") if name == "README.md" else None
                self.write(target, data if data is not None else template.encode())
                self.scaffolds.add(target)

    def archive(self, source, archive, dest, *, legacy_names=None):
        first = archive
        suffix = 0
        reserved = {str(p).casefold() for p in self.moves.values()}
        while checked(archive).exists() or str(archive).casefold() in reserved:
            suffix += 1
            archive = first.with_name(f"{first.name}-{suffix}")
        if legacy_names is None:
            self.repo_sources.add(source)
        if legacy_names is None and tracked_memory(source):
            self.messages.append(f"Merge {source} and keep the Git-tracked repo copy in place")
        else:
            self.moves[source] = archive
        snapshot = {}
        for path in tree(source):
            rel = path.relative_to(source)
            data = None if path.is_dir() else path.read_bytes()
            snapshot[rel] = None if data is None else digest(data)
            if legacy_names is not None:
                name, *rest = rel.parts
                if (not rest and data is not None) or name == "_archive" or name.startswith("."):
                    continue  # root index and historical archives stay intact in the archived original
                rel = Path(legacy_names.get(name, name), *rest)
            elif rel.as_posix() == "sync-state.json":
                continue  # bookkeeping belongs only in the archived repo copy
            target = checked(dest / rel)
            if data is None:
                if target.is_file() or target in self.writes:
                    raise ValueError(f"Directory conflicts with a memory file: {target}")
                self.folders.add(target)
            else:
                if target in self.folders:
                    raise ValueError(f"File conflicts with a memory directory: {target}")
                current = self.content(target)
                self.write(target, data if current is None else merged(current, data, target))
        self.sources[source] = snapshot

    def summary(self):
        return [*self.messages, *(f"{'Merge' if self.original[p] is not None else 'Create'} {p}" for p in self.writes),
                *(f"Move {src} to {dst}" for src, dst in self.moves.items())]

    def verify_source(self, source):
        now = {p.relative_to(source): None if p.is_dir() else digest(p.read_bytes()) for p in tree(source)}
        if now != self.sources[source]:
            raise ValueError(f"Memory changed during upgrade: {source}. Run the preview again.")

    def apply(self):
        for source in self.sources:
            self.verify_source(source)
        for path, data in self.original.items():
            live = read(path)
            if path in self.writes and data is not None and live is not None and live.startswith(data):
                continue  # Reconcile appends under the note writer lock.
            if live != data:
                raise ValueError(f"Memory changed during upgrade: {path}")
        # Distinct spellings can name one new directory on a case-insensitive filesystem.
        # Establish its identity before merging any notes or publishing ownership claims.
        by_spelling = {}
        for folder, owner in self.owners.items():
            aliases = by_spelling.setdefault(str(folder).casefold(), [])
            for other, previous in aliases:
                if owner == previous or _same_repo(previous, owner, None):
                    continue
                for candidate in (folder, other):
                    checked(candidate).mkdir(parents=True, exist_ok=True)
                if folder.samefile(other):
                    raise ValueError(f"Conflicting project owners for {folder}")
            aliases.append((folder, owner))
        for folder in self.folders:
            checked(folder).mkdir(parents=True, exist_ok=True)
        created = {}
        for path, data in self.writes.items():
            before = self.original[path]
            checked(path).parent.mkdir(parents=True, exist_ok=True)
            if before is None:
                try:
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                except FileExistsError:
                    # macOS can resolve two spellings to one inode even when normcase differs.
                    aliases = created.get(str(path).casefold(), [])
                    if not any(checked(path).samefile(p) for p in aliases):
                        raise
                    if path not in self.scaffolds:
                        current = read(path)
                        combined = merged(current, data, path)
                        if combined != current:
                            replace_verified(path, current, combined, self.home, append=True)
                    continue
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(data)
                except BaseException:
                    path.unlink(missing_ok=True)
                    raise
                created.setdefault(str(path).casefold(), []).append(path)
                if read(path) != data:
                    raise ValueError(f"Memory write verification failed: {path}")
            else:
                replace_verified(path, before, data, self.home, append=True)
        for src, dst in self.moves.items():
            self.verify_source(src)
            if src in self.repo_sources and tracked_memory(src):
                raise ValueError(f"Memory became Git-tracked; keeping {src}")
            checked(dst).parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                raise ValueError(f"Archive destination is now occupied: {dst}")
            try:
                src.rename(dst)
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise
                shutil.copytree(src, dst, symlinks=True)
                snapshot = self.sources[src]
                copied = {p.relative_to(dst): None if p.is_dir() else digest(p.read_bytes()) for p in tree(dst)}
                if copied != snapshot:
                    raise ValueError(f"Archive verification failed: {dst}; original kept at {src}")
                self.verify_source(src)
                # Only remove verified entries. A concurrent new file makes rmdir stop.
                for rel, h in reversed(list(snapshot.items())):
                    path = checked(src / rel)
                    if h is None:
                        path.rmdir()
                    elif digest(path.read_bytes()) == h:
                        path.unlink()
                    else:
                        raise ValueError(f"Source changed while archiving: {path}")
                src.rmdir()
            self.archived.append(f"Moved {src} to {dst}")


def _has_memory_template(folder):
    # Projects is shared with personal notes. A common filename alone does not identify a Bossku project.
    for name, body in NOTE_TEMPLATES.items():
        path = folder / ("project.md" if name == "README.md" else name)
        if path.is_file() and not path.is_symlink():
            with checked(path).open("rb") as stream:
                header = stream.read(256).replace(b"\r\n", b"\n")
            if header.startswith(body.encode()):
                return True
    return False


def plan_upgrade(cfg, home, storage_choice=None):
    plan = Upgrade(home)
    roots = cfg.get("memory_project_roots", [])
    names = cfg.get("memory_project_namespaces", {})
    if not isinstance(roots, list) or not isinstance(names, dict):
        raise ValueError("Invalid memory project roots or namespaces")
    pending = cfg.get("memory_upgrade_pending", [])
    if pending is True:  # the entire upgrade was deferred before project discovery finished
        pending = []
    if not isinstance(pending, list) or not all(isinstance(p, str) for p in [*roots, *names, *pending]):
        raise ValueError("Expected project paths in memory configuration")
    known = set(roots) | set(names) | set(pending)
    unresolved = []
    vault = trusted_parent(Path(cfg["obsidian_vault"])) if cfg.get("obsidian_vault") else None
    stored = cfg.get("memory_storage", "repo")
    if stored not in {"repo", "obsidian"}:
        raise ValueError(f"Unknown memory_storage: {stored}")
    use_vault = vault is not None and storage_choice != "repo"
    if not vault and stored == "obsidian":
        raise ValueError("Obsidian memory requires a configured vault")
    projects = set()
    claims = {}
    old = None
    legacy_names = {}
    repo_imports = {}
    if vault:
        if not vault.is_dir():
            raise ValueError(f"Obsidian vault unavailable: {vault}")
        if "vault_folder" not in cfg or (cfg.get("vault_folder") == "Projects"
                                             and cfg.get("memory_upgrade_legacy_vault") == str(vault)):
            old = checked(vault / "BosskuAI")
        if "vault_folder" not in cfg:
            if old.is_dir():
                cfg["memory_upgrade_legacy_vault"] = str(vault)
            cfg["vault_folder"] = "Projects"
            plan.messages.append("Set vault_folder to Projects")
        base = checked(vault / vault_folder_name(cfg))
        top = git_top(vault.parent)  # the vault may itself have a Git backup
        if top and not _vault_ignored(top, vault):
            raise ValueError(f"Vault must be outside the repository or listed in its top-level .gitignore: {vault}")
        if old and old.exists() and not old.is_dir():
            raise ValueError(f"Expected legacy vault folder: {old}")
        registry = checked(trusted_parent(user_config_dir(home)) / "memory-project-registry")
        for f in sorted(registry.iterdir()) if registry.exists() else ():
            if f.suffix != ".json":
                continue
            record = json.loads(read(f))
            owner = trusted_parent(Path(record["project_root"]))
            memory = Path(record["memory_dir"])
            if not memory.is_absolute() or ".." in memory.parts or len(memory.parts) < 3:
                raise ValueError(f"Invalid memory directory in {f}")
            memory = trusted_parent(memory.parent.parent) / memory.parent.name / memory.name
            if memory.parent not in {base, old}:
                continue
            checked(memory)
            if f.name != _memory_claim_path(memory, home=home).name:
                raise ValueError(f"Invalid memory ownership record: {f}")
            known.add(str(owner))
            target = base / memory.name
            projects.add(target)
            if memory.parent == old:
                claims[target] = {**record, "memory_dir": str(target)}
        if base.exists():
            for folder in base.iterdir():
                if folder.name.startswith(("_", ".")):
                    continue
                checked(folder)
                if folder.is_dir() and _has_memory_template(folder):
                    projects.add(folder)
    state = read(trusted_parent(user_config_dir(home)) / "vault-sync-state.json")
    state = {} if state is None else json.loads(state)
    if not isinstance(state, dict):
        raise ValueError("Invalid vault sync state; expected an object")
    for key in state:
        if not key.startswith("_last_run:"):
            continue
        pair = key.removeprefix("_last_run:")
        # The key is <absolute vault project>:<absolute repo>, including drive letters on Windows.
        matches = [(Path(pair[:i]), pair[i+1:]) for i, char in enumerate(pair) if char == ":"
                   and Path(pair[:i]).is_absolute() and Path(pair[i+1:]).is_absolute()]
        if len(matches) != 1:
            plan.messages.append(f"Skip unresolved project in sync state {key}")
        elif not vault or matches[0][0].parent.resolve() in {base, vault / "BosskuAI"}:
            known.add(matches[0][1])
    visited = set()
    for value in sorted(known, key=lambda item: (item not in pending, item)):
        root = Path(value)
        if not root.is_absolute() or not trusted_parent(root).is_dir():
            plan.messages.append(f"Skip unresolved project {value}")
            if use_vault and (stored == "repo" or value in pending):
                unresolved.append(value)
            continue
        root = trusted_parent(root)
        info = root.stat()
        identity = (info.st_dev, info.st_ino) if info.st_ino else os.path.normcase(str(root))
        if identity in visited:
            continue
        visited.add(identity)
        source = checked(trusted_parent(root / ".bossku") / "memory")
        if not use_vault or (_in_os_temp(root) and not _in_os_temp(vault)):
            plan.scaffold(source)
            continue
        project = _memory_project_root(root, cfg)
        for parent in {root, project}:
            if vault.is_relative_to(parent):
                if not _vault_ignored(parent, vault):
                    raise ValueError(f"Vault inside project requires a top-level .gitignore entry: {vault}")
        ns = project_namespace(project, cfg, vault, home=home)
        target = checked(vault_export_dir(vault, ns, cfg))
        if old and old.is_dir():
            old_cfg = {k: v for k, v in cfg.items() if k != "vault_folder"}
            previous = checked(vault_export_dir(vault, ns, old_cfg))
            if previous.is_dir() and previous.name != target.name:
                if legacy_names.setdefault(previous.name, target.name) != target.name:
                    raise ValueError(f"Conflicting project names for {previous}")
                former = base / previous.name
                projects.discard(former)
                if former in claims:
                    record = claims.pop(former)
                    record["memory_dir"] = str(target)
                    claims[target] = record
        if target.name == INBOX:
            plan.messages.append(f"Skip project without a resolvable vault folder: {root}")
            if stored == "repo" or value in pending:
                unresolved.append(value)
            continue
        if target.name.casefold() in {"_archive", "_global-rules", "_global", "_inbox", "_unsorted"}:
            raise ValueError(f"Reserved project folder: {target}")
        owner = plan.owners.setdefault(target, project)
        if owner != project and not _same_repo(owner, project, None):
            raise ValueError(f"Conflicting project owners for {target}")
        _check_memory_owner(project, target, home=home)
        record = claims.setdefault(target, {"project_root": str(project), "memory_dir": str(target)})
        if Path(record["project_root"]) != project and not _same_repo(Path(record["project_root"]), project, record.get("identity")):
            raise ValueError(f"Conflicting legacy ownership for {target}")
        if identity := git_identity(project):
            record["identity"] = identity
        projects.add(target)
        if (stored == "repo" or value in pending) and source.exists():
            if source.is_relative_to(vault) or vault.is_relative_to(source):
                raise ValueError(f"Archive would be inside source: {source}")
            _, previous_target = repo_imports.setdefault(source, (base / "_archive/repo-memory" / root.name, target))
            if previous_target != target:
                raise ValueError(f"One repo memory folder maps to conflicting projects: {source}")
    if old and old.is_dir():
        archive = base / "_archive" / f"BosskuAI-{date.today():%Y%m%d}"
        plan.archive(old, archive, base, legacy_names=legacy_names)
        projects.update(base / legacy_names.get(p.name, p.name) for p in old.iterdir()
                        if p.is_dir() and not p.name.startswith(("_", ".")))
    for source, (archive, target) in repo_imports.items():
        plan.archive(source, archive, target)
    if unresolved:
        cfg["memory_upgrade_pending"] = unresolved
    else:
        cfg.pop("memory_upgrade_pending", None)
    for target, record in claims.items():
        claim = trusted_parent(user_config_dir(home)) / "memory-project-registry" / _memory_claim_path(target, home=home).name
        if plan.content(claim) is None:
            plan.write(claim, json.dumps(record).encode())
        else:
            _check_memory_owner(Path(record["project_root"]), target, home=home)
    for folder in sorted(projects):
        plan.scaffold(folder)
    if use_vault and stored != "obsidian":
        cfg["memory_storage"] = "obsidian"
        plan.messages.append("Set memory_storage to obsidian after merging")
    return plan
