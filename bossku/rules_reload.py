"""Tell a running session when one of its instruction files changed after it loaded them.

Claude Code and Codex read CLAUDE.md, AGENTS.md and the files those import (`@path` lines) once, at session start. A
rule edited mid-day never reaches the sessions already open, so the per-prompt hook (`bossku skill-hint`) compares
each instruction file's mtime with what this session has already seen and names the files that changed. The check
costs a few `os.stat` calls plus reading the few small instruction files to find their imports.

State is one small JSON file per session under ~/.bosskuai/rule-reload/; files older than 14 days are removed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from bossku.paths import atomic_write_bytes, user_config_dir

STATE_DIR = "rule-reload"
KEEP_SECONDS = 14 * 24 * 3600
MAX_READ_BYTES = 256 * 1024     # only the first 256 KB of an instruction file is scanned for imports
NOTICE = ("Rule file changed since this session loaded it: {path} (changed {when} UTC). Read it again now with the "
          "Read tool and follow the new version; it replaces the copy loaded at session start.")
_TIMESTAMP = re.compile(r'"timestamp"\s*:\s*"(\d{4}-\d{2}-\d{2}T[^"]{5,30})"')    # on the lines of both hosts' transcripts
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
_IMPORT = re.compile(r" {0,3}@(\S+)[ \t]*")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def lines_outside_fences(text: str):
    """Yield the Markdown lines that are not fenced code and not a fence line themselves."""
    fence_char = ""
    fence_length = 0
    for line in text.splitlines():
        fence = _FENCE.match(line)
        if fence_char:
            if (
                fence
                and fence.group(1)[0] == fence_char
                and len(fence.group(1)) >= fence_length
                and not fence.group(2).strip()
            ):
                fence_char = ""
            continue
        if fence:
            # Backtick fences cannot have backticks in their info string.
            if fence.group(1)[0] == "~" or "`" not in fence.group(2):
                fence_char = fence.group(1)[0]
                fence_length = len(fence.group(1))
            continue
        yield line


def _home(home: Path | None) -> Path:
    return home if home is not None else Path.home()


def _imports(path: Path, home: Path) -> list[Path]:
    """The files `path` imports with a bare `@path` line (not inside code); empty when it cannot be read."""
    try:
        with path.open("rb") as handle:
            text = handle.read(MAX_READ_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return []
    found = []
    for line in lines_outside_fences(text):
        match = _IMPORT.fullmatch(line)
        if not match:
            continue
        target = match.group(1)
        if target.startswith("~/") or target.startswith("~\\"):
            found.append(home / target[2:])
        elif target != "~":
            found.append(path.parent / target)
    return found


def watched_files(host: str, project: str, *, home: Path | None = None) -> list[Path]:
    """The instruction files this host loads at session start, plus one level of their `@` imports."""
    base = _home(home)
    roots = [base / ".codex" / "AGENTS.md"] if host == "codex" else [base / ".claude" / "CLAUDE.md"]
    if project:
        folder = Path(project)
        if host == "codex":
            roots.append(folder / "AGENTS.md")
        else:
            roots += [folder / "CLAUDE.md", folder / "AGENTS.md", folder / ".claude" / "CLAUDE.md"]
    files, seen = [], set()
    for path in roots + [child for root in roots for child in _imports(root, base)]:
        key = os.path.normcase(os.path.abspath(path))
        if key not in seen:
            seen.add(key)
            files.append(Path(os.path.abspath(path)))
    return files


def _key(path: Path) -> str:
    """One state key per file, whatever case or slashes the project path arrived in."""
    return os.path.normcase(os.path.abspath(path)).replace("\\", "/")


def _mtimes(files: list[Path]) -> dict[str, tuple[str, float]]:
    """key -> (path shown in the notice, mtime)."""
    found = {}
    for path in files:
        try:
            found[_key(path)] = (path.as_posix(), os.stat(path).st_mtime)
        except (OSError, ValueError):
            continue   # a missing file (or a path the OS rejects) is skipped silently
    return found


def _session_start(transcript: object) -> float | None:
    """When the session began: the transcript's creation time, or the first time written in it. Python on Linux does
    not report when a file was created."""
    if not isinstance(transcript, str) or not transcript:
        return None
    try:
        info = os.stat(transcript)
    except OSError:
        return None
    born = getattr(info, "st_birthtime", None)
    if born is None and os.name == "nt":
        born = info.st_ctime   # creation time on Windows; on POSIX st_ctime is the last metadata change
    if born:
        return float(born)
    try:
        with open(transcript, "rb") as handle:
            first = _TIMESTAMP.search(handle.read(64 * 1024).decode("utf-8", errors="replace"))
        return datetime.fromisoformat(first.group(1).replace("Z", "+00:00")).timestamp() if first else None
    except (OSError, ValueError):
        return None


def state_path(session_id: str, *, home: Path | None = None) -> Path:
    name = session_id if _SAFE_ID.fullmatch(session_id) else hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    return user_config_dir(home) / STATE_DIR / f"{name}.json"


def _prune(folder: Path, now: float) -> None:
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return
    for entry in entries:
        try:
            if entry.name.endswith(".json") and entry.is_file() and now - entry.stat().st_mtime > KEEP_SECONDS:
                os.unlink(entry.path)
        except OSError:
            continue


def _seen(current: dict[str, tuple[str, float]]) -> dict[str, float]:
    return {key: mtime for key, (_, mtime) in current.items()}


def _save(path: Path, state: dict) -> None:
    atomic_write_bytes(path, json.dumps(state, indent=1, sort_keys=True).encode("utf-8"))


def changed_rule_notices(payload: dict, project: str, *, home: Path | None = None, host: str = "claude",
                         now: float | None = None) -> list[str]:
    """One notice per instruction file changed since this session last saw it; empty on any doubt."""
    session = payload.get("session_id")
    if not isinstance(session, str) or not session:
        return []
    now = time.time() if now is None else now
    current = _mtimes(watched_files(host, project, home=home))
    path = state_path(session, home=home)
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        state = None
    except ValueError:
        # A damaged file: start over from what is on disk now, with no notice.
        _save(path, {"baseline": now, "seen": _seen(current)})
        return []
    if state is None:
        _prune(path.parent, now)
        baseline = _session_start(payload.get("transcript_path"))
        if baseline is None:
            _save(path, {"baseline": now, "seen": _seen(current)})
            return []
        state = {"baseline": baseline, "seen": {}}
    if not isinstance(state, dict) or not isinstance(state.get("seen"), dict) \
            or not isinstance(state.get("baseline"), (int, float)):
        _save(path, {"baseline": now, "seen": _seen(current)})
        return []
    seen, baseline = state["seen"], float(state["baseline"])
    notices, dirty = [], not path.exists()
    for key, (shown, mtime) in current.items():
        before = seen.get(key)
        # A file seen before: any other mtime is a change (a clock ahead or a sync can move it back). A file not seen
        # yet: only an edit after the session started counts.
        changed = mtime != float(before) if isinstance(before, (int, float)) else mtime > baseline
        if changed:
            when = datetime.fromtimestamp(mtime, timezone.utc).strftime("%Y-%m-%d %H:%M")
            notices.append(NOTICE.format(path=shown, when=when))
        if seen.get(key) != mtime:
            seen[key] = mtime
            dirty = True
    if dirty:
        _save(path, state)
    return notices
