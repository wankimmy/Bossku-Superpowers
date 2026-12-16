from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from bossku.filelock import locked
from bossku.paths import (
    atomic_write_bytes, atomic_write_text, auto_project_segment, ensure_inside, project_memory_dir, user_config_path,
    vault_export_dir, vault_folder_name,
)
from bossku.redact import redact_note

ALLOWED_KINDS = frozenset({"decision", "plan", "learning", "project"})
KIND_TO_FILE = {
    "decision": "decisions.md",
    "plan": "plans.md",
    "learning": "learnings.md",
    "project": "README.md",
}
NOTE_TEMPLATES = {
    "README.md": "# Project\n\nOne-paragraph summary of what this repo is and who it serves.\n",
    "stack.md": "# Stack\n\nList tools and exact versions.\n",
    "features.md": "# Features\n\nDescribe the supported features.\n",
    "architecture.md": "# Architecture\n\nDescribe components and their connections.\n",
    "sop.md": "# SOP\n\nRecord repeatable operating procedures.\n",
    "decisions.md": "# Decisions\n\nDurable decisions only.\n",
    "plans.md": "# Plans\n\nActive and recent plans.\n",
    "learnings.md": "# Learnings\n\nVerified lessons worth repeating.\n",
    "handoff.md": "# Handoff\n\nEphemeral continuation state. Clear when done.\n",
}

TEMP_SKIP = "the project is in the OS temp folder, so it is not copied to a vault outside it"
# Notes from a folder that is not a project (a Codex chat folder, a scratch folder) all go to this one vault folder,
# so throwaway folder names never become top-level vault folders.
INBOX = "_other-notes"
HOST_DATA_DIRS = (".codex", ".claude", ".cursor", ".bosskuai")


def load_user_config(home: Path | None = None) -> dict:
    path = user_config_path(home)
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_user_config(data: dict, home: Path | None = None) -> None:
    atomic_write_bytes(user_config_path(home), json.dumps(data, indent=2).encode("utf-8"))


def memory_project_root(project: Path, *, home: Path | None = None) -> Path:
    return _memory_project_root(project, load_user_config(home))


def _memory_project_root(project: Path, cfg: dict) -> Path:
    resolved = project.resolve()
    roots = cfg.get("memory_project_roots", [])
    if not isinstance(roots, list) or any(not isinstance(root, str) for root in roots):
        raise ValueError("memory_project_roots must be a list of project paths")
    matches = [Path(root).resolve() for root in roots
               if resolved == Path(root).resolve() or Path(root).resolve() in resolved.parents]
    if matches:
        return max(matches, key=lambda root: len(root.parts))
    return git_top(resolved) or resolved


def _vault_ignored(root: Path, vault: Path) -> bool:
    """True when `vault` is a direct child of `root` and root's .gitignore lists it exactly (a workspace that holds
    its own vault). Read, not `git check-ignore`: no subprocess on the hook path, and only an exact entry counts."""
    if vault.parent != root:
        return False
    try:
        lines = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    name = vault.name
    return any(line.strip() in (name, name + "/", "/" + name, "/" + name + "/") for line in lines)


def git_top(path: Path) -> Path | None:
    """The top folder of the git checkout (or worktree) that holds `path`, or None."""
    for folder in (path, *path.parents):
        if (folder / ".git").exists():
            return folder
    return None


def git_identity(top: Path) -> str | None:
    """`owner/repo` of the checkout's origin remote, lower-cased, so clones and worktrees of one repo match."""
    git = top / ".git"
    try:
        if git.is_file():                                    # a worktree: .git says where its git folder is
            line = git.read_text(encoding="utf-8").strip()
            git = (top / line.split(":", 1)[1].strip()).resolve() if line.startswith("gitdir:") else git
            common = git / "commondir"
            if common.is_file():
                git = (git / common.read_text(encoding="utf-8").strip()).resolve()
        text = (git / "config").read_text(encoding="utf-8", errors="replace")
    except (OSError, IndexError):
        return None
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            section = line
        elif section == '[remote "origin"]' and line.replace(" ", "").startswith("url="):
            url = line.split("=", 1)[1].strip().replace("\\", "/").rstrip("/")
            url = url[:-4] if url.endswith(".git") else url
            parts = [p for p in url.replace(":", "/").split("/") if p]
            return "/".join(parts[-2:]).lower() if len(parts) >= 2 else None
    return None


def memory_directory(project: Path, *, home: Path | None = None) -> Path:
    return _memory_location(project, home=home)[2]


def _memory_location(project: Path, *, home: Path | None = None) -> tuple[str, Path, Path]:
    cfg = load_user_config(home)
    storage = cfg.get("memory_storage", "repo")
    if storage == "repo":
        vault_folder_name(cfg)
        return storage, project.resolve(), project_memory_dir(project)
    if storage != "obsidian":
        raise ValueError(f"unknown memory_storage: {storage!r}")
    vault_path = cfg.get("obsidian_vault")
    if not vault_path:
        raise ValueError("Obsidian memory requires a configured obsidian_vault")
    vault = Path(vault_path).resolve()
    if _in_os_temp(project) and not _in_os_temp(vault):
        # Same rule as sync_project: a scratch folder or test run must not leave a junk folder in the real vault, so
        # its notes stay in the folder, as in repo mode. A vault that is itself in the temp folder is a test sandbox.
        return "repo", project.resolve(), project_memory_dir(project)
    if not vault.is_dir():
        raise ValueError("Obsidian vault unavailable; memory was not saved")
    project_root = _memory_project_root(project, cfg)
    namespace = project_namespace(project_root, cfg, vault, home=home)
    target = vault_export_dir(vault, namespace, cfg).resolve()
    project_roots = (project.resolve(), project_root)
    if any((target == root or root in target.parents) and not _vault_ignored(root, vault) for root in project_roots):
        raise ValueError("Obsidian memory must be outside the code repository "
                         "(or list the vault folder in that repo's top-level .gitignore)")
    if namespace != INBOX:          # the inbox is shared by every non-project folder, so nobody owns it
        _check_memory_owner(project_root, target, home=home)
    return storage, project_root, target


def project_namespace(project_root: Path, cfg: dict, vault: Path, *, home: Path | None = None) -> str:
    """Use an explicit project name when configured, or derive one from the checkout."""
    namespaces = cfg.get("memory_project_namespaces", {})
    if not isinstance(namespaces, dict) or any(
        not isinstance(root, str) or not root.strip()
        or not isinstance(name, str) or not name.strip()
        for root, name in namespaces.items()
    ):
        raise ValueError("memory_project_namespaces must map project paths to nonempty names")
    names = {name for root, name in namespaces.items()
             if Path(root).resolve() == project_root}
    if len(names) > 1:
        raise ValueError("memory_project_namespaces has conflicting names for this project")
    return next(iter(names), None) or auto_namespace(project_root, cfg, vault, home=home)


def auto_namespace(project_root: Path, cfg: dict, vault: Path, *, home: Path | None = None) -> str:
    """The vault folder for a project with no configured name.

    A configured root keeps its folder name. A git checkout uses the folder its repo already has (found through the
    origin remote, so a clone or worktree named `bw2` joins it), else its own folder name. Any other folder is not a
    project: its notes go to the shared inbox (`bossku vault tidy` moves folders older versions made for one).
    """
    roots = cfg.get("memory_project_roots") or []
    if any(Path(r).resolve() == project_root for r in roots if isinstance(r, str)):
        return auto_project_segment(project_root.name)
    hosts = [(home or Path.home()).resolve() / d for d in HOST_DATA_DIRS]
    if any(project_root.is_relative_to(h) for h in hosts):
        return INBOX     # an agent's own data folder (Codex keeps memories in git) is not a user project
    if git_top(project_root) == project_root:
        identity = git_identity(project_root)
        if identity:
            for claim in _claims(home):
                if claim["identity"] == identity and Path(claim["memory_dir"]).is_dir():
                    return auto_project_segment(Path(claim["memory_dir"]).name)
        return auto_project_segment(project_root.name)
    return INBOX


def _claims(home: Path | None) -> list[dict]:
    """Every memory ownership claim, with the git identity of its root (stored, or read now when the root exists)."""
    folder = user_config_path(home).parent / "memory-project-registry"
    found = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            root, mem = Path(data["project_root"]).resolve(), Path(data["memory_dir"]).resolve()
        except (OSError, ValueError, KeyError, TypeError):
            continue
        identity = data.get("identity") or (git_identity(root) if git_top(root) == root else None)
        found.append({"project_root": str(root), "memory_dir": str(mem), "identity": identity})
    return found


def _memory_claim_path(memory_dir: Path, *, home: Path | None = None) -> Path:
    identity = os.path.normcase(str(memory_dir.resolve()))
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return user_config_path(home).parent / "memory-project-registry" / f"{digest}.json"


def _check_memory_owner(project_root: Path, memory_dir: Path, *, home: Path | None = None) -> bool:
    claim = _memory_claim_path(memory_dir, home=home)
    try:
        data = json.loads(claim.read_text(encoding="utf-8"))
        if (not isinstance(data, dict)
                or not isinstance(data.get("project_root"), str)
                or not data["project_root"].strip()
                or not Path(data["project_root"]).is_absolute()
                or not isinstance(data.get("memory_dir"), str)
                or not Path(data["memory_dir"]).is_absolute()
                or Path(data["memory_dir"]).resolve() != memory_dir):
            raise ValueError("invalid claim fields")
        owner = Path(data["project_root"]).resolve()
    except FileNotFoundError as exc:
        if claim.is_symlink():
            raise ValueError(f"Invalid memory ownership claim: {claim}") from exc
        return False
    except (OSError, ValueError) as exc:
        raise ValueError(f"Invalid memory ownership claim: {claim}") from exc
    if owner != project_root and not _same_repo(owner, project_root, data.get("identity")):
        raise ValueError(
            f"Memory directory already belongs to another project: {memory_dir}. "
            "Configure a distinct memory_project_namespaces entry; existing notes were not moved."
        )
    return True


def _same_repo(owner: Path, project_root: Path, owner_identity: str | None) -> bool:
    """True when both roots are checkouts of one git repo (a clone or worktree shares the original's notes)."""
    if git_top(project_root) != project_root:
        return False
    mine = git_identity(project_root)
    theirs = owner_identity or (git_identity(owner) if git_top(owner) == owner else None)
    return bool(mine) and mine == theirs


def _claim_memory_owner(project_root: Path, memory_dir: Path, *, home: Path | None = None) -> None:
    if memory_dir.name == INBOX:
        return
    claim = _memory_claim_path(memory_dir, home=home)
    claim.parent.mkdir(parents=True, exist_ok=True)
    data = {"project_root": str(project_root), "memory_dir": str(memory_dir)}
    if git_top(project_root) == project_root and (identity := git_identity(project_root)):
        data["identity"] = identity
    try:
        with claim.open("x", encoding="utf-8") as stream:
            json.dump(data, stream)
    except FileExistsError:
        if not _check_memory_owner(project_root, memory_dir, home=home):
            raise ValueError(f"Memory ownership claim disappeared: {claim}")


def remember(
    project: Path,
    kind: str,
    note: str,
    *,
    home: Path | None = None,
) -> dict:
    if kind not in ALLOWED_KINDS:
        raise ValueError(f"kind must be one of {sorted(ALLOWED_KINDS)}")
    cleaned = redact_note(note.strip())
    if not cleaned:
        raise ValueError("note cannot be empty after redaction")
    storage, project_root, mem_dir = _memory_location(project, home=home)
    if storage == "obsidian":
        _claim_memory_owner(project_root, mem_dir, home=home)
    target = mem_dir / KIND_TO_FILE[kind]
    _scaffold(mem_dir, skip=target.name)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if storage == "obsidian" and mem_dir.name == INBOX:     # say where an inbox note came from
        cleaned = f"From: {project_root}\n\n{cleaned}"
    entry = f"\n## {stamp}\n\n{cleaned}\n"
    # Two saves of one kind at the same moment take turns: without the lock one note could overwrite the other.
    if os.path.islink(target):
        raise ValueError(f"Symlink in memory scaffold: {target}")
    with locked(target), target.open("ab") as stream:
        if target.stat().st_size == 0:
            stream.write(_template_bytes(mem_dir, target.name))
        stream.write(entry.replace("\n", os.linesep).encode())
    if storage == "obsidian":
        vault_result = {"status": "ok", "storage": "obsidian", "vault_dir": str(mem_dir)}
        return _saved(kind, target, vault_result)
    kept = None
    try:
        with _sync_state(project) as (state, kept):
            state.setdefault("pending", []).append(kind)
        vault = sync_project(project, home=home)
    except TimeoutError as exc:   # the note is in the file: an error now would make an agent save it a second time
        vault = {"status": "busy", "reason": str(exc)}
    return _saved(kind, target, vault, kept)


def _saved(kind: str, target: Path, vault: dict, state_kept_as: str | None = None) -> dict:
    """The result of a successful save. The first two keys say so plainly: agents that only saw a vault status of
    "skipped" took a saved note for a failure and retried, wrote test notes, and edited the memory files by hand."""
    status = vault.get("status")
    if status == "ok" and vault.get("storage") == "obsidian" and target.parent.name == INBOX:
        where = (f"in the vault folder for other notes: {target} (this folder is not a git repo or a memory_project_roots entry; "
                 "add it there to give it its own vault folder)")
    elif status == "ok" and vault.get("storage") == "obsidian":
        where = f"in the vault: {target}"
    elif status == "ok":
        where = f"to {target} and copied it to the vault"
    elif status == "pending":
        where = f"to {target}; the vault is unavailable, so the copy waits for the next sync"
    elif status == "busy":
        where = f"to {target}; sync-state.json was busy, so any vault copy waits for the next sync"
    elif vault.get("reason") == TEMP_SKIP:
        where = f"to {target}; this project is in the temp folder, so it is not copied to the vault"
    else:
        where = f"to {target}; no vault is configured, so there is no second copy"
    reset = (f" sync-state.json could not be read, so a new one was started; the old one is kept as {state_kept_as}."
             if state_kept_as else "")
    message = f"Saved the {kind} note {where}.{reset} Nothing more to do."
    return {"saved": True, "message": message, "kind": kind, "file": str(target), "vault": vault}


def _in_os_temp(path: Path) -> bool:
    """True when `path` is inside the OS temp folder (links resolved; case ignored on Windows)."""
    import tempfile   # not at module scope: bossku.cli imports this module on every hook run
    temp = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    here = os.path.normcase(os.path.realpath(path))
    return here == temp or here.startswith(temp.rstrip(os.sep) + os.sep)


def sync_project(project: Path, *, home: Path | None = None) -> dict:
    cfg = load_user_config(home)
    storage = cfg.get("memory_storage", "repo")
    if storage not in {"repo", "obsidian"}:
        raise ValueError(f"unknown memory_storage: {storage!r}")
    vault_path = cfg.get("obsidian_vault")
    if not vault_path:
        return {"status": "skipped", "reason": "no vault configured"}
    vault = Path(vault_path)
    if _in_os_temp(project) and not _in_os_temp(vault):
        # Test runs and scratch folders left one junk folder each in the real vault. A vault that is itself in the
        # temp folder is a test sandbox and still syncs.
        return {"status": "skipped", "reason": TEMP_SKIP}
    if not vault.is_dir():
        return {"status": "pending", "reason": "vault unavailable"}
    if cfg.get("memory_storage", "repo") == "obsidian":
        mem_dir = memory_directory(project, home=home)
        try:   # also mirror Claude's auto-memory and the rules files; a hook must never fail because of it
            from bossku.vault import sync as vault_sync
            mirrored = vault_sync(project, home=home)
        except Exception as exc:  # noqa: BLE001
            mirrored = {"status": "error", "reason": str(exc)[:200]}
        return {"status": "ok", "storage": "obsidian", "exported": [],
                "conflicts": [], "vault_dir": str(mem_dir), "mirrored": mirrored}
    mem_dir = project_memory_dir(project)
    if not any((mem_dir / filename).is_file() for filename in (*KIND_TO_FILE.values(), "project.md")):
        # The hook runs in whatever folder a session opens in; a folder with no notes gets no vault folder or state file.
        return {"status": "skipped", "reason": "no memory notes in this project"}
    project_name = auto_project_segment(project.resolve().name)
    export_base = vault_export_dir(vault, project_name, cfg)
    export_base.mkdir(parents=True, exist_ok=True)
    exported: list[str] = []
    conflicts: list[str] = []
    with _sync_state(project) as (state, _):
        file_hashes: dict[str, str] = state.get("file_hashes", {})
        # After a state file that could not be read, the copies bossku wrote are not known. A copy that differs may
        # hold your edit, so it is kept as a conflict copy too.
        copies_unknown = state.pop("reset_from", None)
        for filename in (*KIND_TO_FILE.values(), "project.md"):
            src = mem_dir / filename
            if not src.is_file():
                continue
            content = src.read_text(encoding="utf-8")
            if content == NOTE_TEMPLATES.get(filename):
                continue
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            dest = export_base / filename
            ensure_inside(dest, export_base)
            if dest.is_file():
                # Text mode reads CRLF as LF, so the Windows line endings write_text produces are not mistaken for an edit.
                current = dest.read_text(encoding="utf-8", errors="replace")
                if current == content:
                    file_hashes[filename] = digest
                    exported.append(filename)
                    continue
                prev = file_hashes.get(filename)
                if (prev or copies_unknown) and hashlib.sha256(current.encode("utf-8")).hexdigest() != prev:
                    from bossku.vault import _free
                    conflict = _free(export_base / f"{filename}.conflict.md")
                    atomic_write_bytes(conflict, dest.read_bytes())   # the edit as it was, even when it is not valid UTF-8
                    conflicts.append(str(conflict))
            atomic_write_text(dest, content)
            file_hashes[filename] = digest
            exported.append(filename)
        state["file_hashes"] = file_hashes
        state["pending"] = []
        state["last_sync"] = datetime.now(timezone.utc).isoformat()
    return {"status": "ok", "exported": exported, "conflicts": conflicts, "vault_dir": str(export_base)}


def _sync_state_path(project: Path) -> Path:
    return project_memory_dir(project) / "sync-state.json"


@contextmanager
def _sync_state(project: Path):
    """Read, change and rewrite sync-state.json as one step. Two saves at the same moment take turns.

    Yields the state, and where the old file was kept when it could not be read. Such a file (cut short, or broken
    by two saves before this lock) is kept as sync-state.json.broken and a new state starts, marked "reset_from"
    until the next copy to the vault. The file is rewritten in place: on Windows the lock keeps it open, and Windows
    refuses to rename another file over an open one.
    """
    path = _sync_state_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked(path):
        raw, kept = path.read_bytes(), None
        try:
            state = json.loads(raw) if raw.strip() else {}      # empty: the lock has just made the file
            if (not isinstance(state, dict) or not isinstance(state.get("pending", []), list)
                    or not isinstance(state.get("file_hashes", {}), dict)):
                raise ValueError("not a sync state")
        except ValueError:
            if path.is_symlink():       # a link can lead out of the project: fail as before, and write nothing
                raise
            from bossku.vault import _free
            kept = str(_free(path.with_name(path.name + ".broken")))
            # _free sees a link to a missing file as a free name. On Linux "x" then refuses the link, but on Windows
            # it follows the link and creates the file it points to, outside the project. So refuse a link here.
            if os.path.islink(kept):
                raise FileExistsError(f"{kept} is a link; nothing was written")
            with open(kept, "xb") as copy:      # "x": never over another file
                copy.write(raw)
            state = {"reset_from": kept}
            path.write_text(json.dumps(state, indent=2), encoding="utf-8")   # a save that fails later keeps one copy
        yield state, kept
        path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def init_memory_templates(project: Path, *, home: Path | None = None) -> Path:
    storage, project_root, mem = _memory_location(project, home=home)
    if storage == "obsidian":
        _claim_memory_owner(project_root, mem, home=home)
    _scaffold(mem)
    return mem


def _template_bytes(folder: Path, name: str) -> bytes:
    if name == "README.md":
        legacy = folder / "project.md"
        if legacy.is_symlink():
            raise ValueError(f"Symlink in memory scaffold: {legacy}")
        if legacy.is_file():
            return legacy.read_bytes()
    return NOTE_TEMPLATES[name].replace("\n", os.linesep).encode()


def _scaffold(mem: Path, *, skip: str | None = None) -> None:
    mem.mkdir(parents=True, exist_ok=True)
    for name in NOTE_TEMPLATES:
        if name == skip:
            continue
        path = mem / name
        if path.is_symlink():
            raise ValueError(f"Symlink in memory scaffold: {path}")
        if path.exists():
            continue
        data = _template_bytes(mem, name)
        with locked(path):
            if path.stat().st_size == 0:
                path.write_bytes(data)
