from __future__ import annotations

import glob
import os
import re
import shutil
import stat
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from unicodedata import category


MANAGED_SKILL_PREFIX = "bosskuai-"
COFOUNDER_SKILL = "cofounder"
MARKER_START = "<!-- bosskuai:start -->"
MARKER_END = "<!-- bosskuai:end -->"


def repo_root(explicit: Path | None = None) -> Path:
    if explicit is not None:
        return explicit.resolve()
    env = os.environ.get("BOSSKU_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve().parent.parent
    if (here / "skills").is_dir() or (here / "AGENTS.md").is_file():
        return here
    raise FileNotFoundError("BosskuAI repo root not found; set BOSSKU_ROOT")


def user_config_dir(home: Path | None = None) -> Path:
    base = home if home is not None else Path.home()
    return base / ".bosskuai"


def user_config_path(home: Path | None = None) -> Path:
    return user_config_dir(home) / "config.json"


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Replace a config via a unique sibling, preserving dotfile symlinks and existing permissions."""
    target = path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False)
    scratch = Path(file.name)
    try:
        with file:
            file.write(data)
        if target.exists():
            shutil.copymode(target, scratch)
        os.replace(scratch, target)
    except OSError:
        with suppress(OSError):
            scratch.chmod(stat.S_IWRITE | stat.S_IREAD)
            scratch.unlink()
        raise


def atomic_write_text(path: Path, text: str) -> None:
    """`write_text`, but a reader or a process that is stopped halfway sees the old file or the new one, never a part.

    On Windows another program can hold the file for a moment, so the swap is tried for a second. Then it fails: the old
    note stays whole, and the next sync tries again."""
    for scratch in path.parent.glob(f".{glob.escape(path.name)}.*.tmp"):    # left by a process that was stopped halfway
        with suppress(OSError):
            if time.time() - scratch.stat().st_mtime > 600:
                scratch.unlink()
    data = text.replace("\n", os.linesep).encode("utf-8")
    for left in range(10, -1, -1):
        try:
            return atomic_write_bytes(path, data)
        except PermissionError:
            if not left:
                raise
            time.sleep(0.1)


def library_dir(home: Path | None = None) -> Path:
    """Where the `lean` profile keeps skills a host should not list; read on demand via `bossku skills show`."""
    return user_config_dir(home) / "library"


def routing_index_copy(home: Path | None = None) -> Path:
    """The copy of skills/skill-index.json that `bossku install` keeps for the prompt hook."""
    return user_config_dir(home) / "skill-index.json"


def routing_signature_path(home: Path | None = None) -> Path:
    """Signature (see bossku.index.skill_index_signature) of the skills the copy was made from."""
    return user_config_dir(home) / "skill-index.sig"


def agents_skills_dir(home: Path | None = None) -> Path:
    base = home if home is not None else Path.home()
    return base / ".agents" / "skills"


def claude_skills_dir(home: Path | None = None) -> Path:
    base = home if home is not None else Path.home()
    return base / ".claude" / "skills"


def project_meta_dir(project: Path) -> Path:
    return project.resolve() / ".bossku"


def project_memory_dir(project: Path) -> Path:
    return project_meta_dir(project) / "memory"


def vault_folder_name(cfg: dict) -> str:
    """Read the configured folder name, keeping the legacy default for older configs."""
    name = cfg.get("vault_folder", "BosskuAI")
    if not _valid_segment(name) or name.startswith("."):
        raise ValueError("vault_folder must be a single valid folder name without a leading dot")
    return name


def vault_base_dir(vault: Path, cfg: dict) -> Path:
    root = vault.resolve()
    base = root / vault_folder_name(cfg)
    if ensure_inside(base, root) == root:
        raise ValueError("vault_folder must resolve to a folder inside the Obsidian vault")
    return base


def vault_export_dir(vault: Path, project_name: str, cfg: dict) -> Path:
    safe = _safe_segment(project_name)
    base = vault_base_dir(vault, cfg)
    target = base / safe
    if "vault_folder" not in cfg and not target.exists():
        # Keep existing folders that were created before spaces and punctuation were preserved.
        legacy = base / _project_segment(project_name.strip(), "-_")
        if legacy != target and legacy.is_dir():
            target = legacy
    if ensure_inside(target, base) == base.resolve():
        raise ValueError("project folder name must resolve to a folder inside the vault memory folder")
    return target


def _valid_segment(name: object) -> bool:
    if not isinstance(name, str) or not name or name.endswith((".", " ")) or ".." in name:
        return False
    if any(c in '/\\<>:"|?*' or category(c) == "Cc" for c in name):
        return False
    return not _reserved_device_name(name)


def _reserved_device_name(name: str) -> bool:
    stem = name.partition(".")[0].rstrip(" ").upper()
    return bool(re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", stem))


def auto_project_segment(name: str) -> str:
    """Preserve valid checkout names and sanitize names from less restrictive filesystems."""
    if _valid_segment(name):
        return name
    cleaned = name.rstrip(". ").strip()
    safe = _project_segment(cleaned, "-_") or "project"
    return safe + "-" if _reserved_device_name(cleaned) or _reserved_device_name(safe) else safe


def _safe_segment(name: str) -> str:
    if not _valid_segment(name):
        raise ValueError("project folder name must be a single valid folder name")
    return _project_segment(name, "-_ &()'")


def _project_segment(name: str, punctuation: str) -> str:
    return "".join(c if c.isalnum() or c in punctuation else "-" for c in name)


def ensure_inside(child: Path, parent: Path) -> Path:
    child_r = child.resolve()
    parent_r = parent.resolve()
    if parent_r not in child_r.parents and child_r != parent_r:
        raise ValueError(f"path escapes allowed directory: {child}")
    return child_r
