"""Keep a global copy of AGENTS.md current, but only text Bossku can prove it wrote.

Some users paste the repo AGENTS.md at the top of ~/.claude/CLAUDE.md (or the Codex and OpenCode files), with every
relative link made absolute. The copy ends at the first end marker. Right after it Bossku keeps one stamp line with the
sha256 of the copy; while the copy still matches its stamp it is Bossku's text and `bossku update` refreshes it. A copy
is never created, and a copy that was edited by hand is left alone unless the user asks to replace it.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import stat
from pathlib import Path

from bossku.paths import MARKER_END
from bossku.skills import make_path_writable

BACKUP_SUFFIX = ".bossku-bak"
BOM = "﻿"
# The stamp comment ends at its first `-->`; any other text on that line means it is not a stamp line.
_STAMP_LINE = re.compile(r"\s*(<!-- bosskuai:rules-copy(?=[ \t])(?:(?!-->)[^\n])*-->)[ \t]*(?=\r?\n|\Z)")
_STAMP_OK = re.compile(r"<!-- bosskuai:rules-copy sha256=([0-9a-f]{64}) -->")
_LINK = re.compile(r"\]\(([^)\s\]]+)\)")   # no `]` inside: keeps the scan linear on hostile input
_DRIVE = re.compile(r"[A-Za-z]:[\\/]")


def _digest(region: str) -> str:
    return hashlib.sha256(region.encode("utf-8")).hexdigest()


def _stamp(region: str) -> str:
    return f"<!-- bosskuai:rules-copy sha256={_digest(region)} -->"


def _base_ok(base: str) -> bool:
    """A root path that is safe to write into a link: no control characters, no < or >, encodable as UTF-8."""
    if re.search(r"[\x00-\x1f\x7f<>]", base):
        return False
    try:
        base.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def render_rules_copy(root: Path) -> str | None:
    """AGENTS.md as a global copy: LF line ends, relative link targets made absolute. None when it cannot be trusted."""
    try:
        text = (Path(root) / "AGENTS.md").read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    text = text.removeprefix(BOM).replace("\r\n", "\n").rstrip()
    if not text.endswith(MARKER_END) or text.count(MARKER_END) != 1:
        return None
    base = Path(root).resolve().as_posix()
    if not _base_ok(base):
        return None
    angle = re.search(r"[\s()]", base) is not None

    def absolute(match: re.Match) -> str:
        target = match.group(1)
        if (target.lower().startswith(("http://", "https://", "mailto:")) or target[0] in "#/<"
                or _DRIVE.match(target)):
            return match.group(0)
        return f"](<{base}/{target}>)" if angle else f"]({base}/{target})"

    return _LINK.sub(absolute, text)


def _region(text: str) -> str | None:
    end = text.find(MARKER_END)
    return None if end < 0 else text[:end + len(MARKER_END)]


def inspect_rules_copy(text: str, render: str) -> str:
    """none | current | stale | adoptable | edited | unmanaged. `text` has LF line ends and no BOM."""
    region = _region(text)
    if region is None:
        return "none"
    found = _STAMP_LINE.match(text, len(region))
    valid = _STAMP_OK.fullmatch(found.group(1)) if found else None
    if valid:
        if valid.group(1) != _digest(region):
            return "edited"
        return "current" if region == render else "stale"
    if region == render:
        return "adoptable"
    first = next((line for line in region.splitlines() if line.strip()), "")
    return "unmanaged" if first.lower().startswith("# bossku") else "none"


def _stamped(raw: str, render: str, nl: str, keep_region: bool = False) -> str:
    """`raw` (BOM removed, line ends as found) with its copy region replaced by `render` and a stamp line after it.

    Everything after the old stamp line is kept byte for byte. `keep_region` keeps the old region's own bytes
    (used when it already equals the render) so only the stamp line is inserted.
    """
    end = raw.find(MARKER_END) + len(MARKER_END)
    region = raw[:end]
    found = _STAMP_LINE.match(raw, end)
    tail = raw[found.end():] if found else raw[end:]
    if tail and not tail.startswith(("\n", "\r\n")):
        tail = nl + tail                      # the stamp keeps its own line
    if keep_region:
        return region + nl + _stamp(region.replace("\r\n", "\n")) + tail
    return (render + "\n" + _stamp(render)).replace("\n", nl) + tail


def _stage(real: Path, data: bytes) -> Path:
    """Write `data` to a private temp file beside `real` (same folder, so os.replace stays on one volume)."""
    tmp = real.with_name(f".{real.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


class _RestoreFailed(OSError):
    def __init__(self, recovery: Path):
        super().__init__("could not restore the instruction file")
        self.recovery = recovery


WINDOWS = os.name == "nt"


def _keep_backup(path: Path, data: bytes) -> Path:
    """Never replace another edit's backup, including one published by another process."""
    seq = 0
    while True:
        candidate = path if not seq else path.with_name(f"{path.name}-{seq}")
        try:
            fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if candidate.is_symlink() or not candidate.is_file():
                raise OSError(f"Unsafe backup path: {candidate}")
            if candidate.stat().st_nlink == 1 and candidate.read_bytes() == data:
                return candidate
            seq += 1
            continue
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if candidate.read_bytes() != data:
                raise OSError(f"Backup verification failed: {candidate}")
        except BaseException:
            candidate.unlink(missing_ok=True)
            raise
        return candidate


def _write(path: Path, data: bytes, backup: bool = False, *, expect: bytes | None = None,
           expect_stat: os.stat_result | None = None) -> Path | None:
    """Replace through symlinks, preserve hard links, and publish any requested backup before the write."""
    real = Path(os.path.realpath(path))
    original_stat = real.stat()
    original = real.read_bytes()
    if ((expect is not None and original != expect)
            or (expect_stat is not None and not os.path.samestat(expect_stat, original_stat))):
        raise OSError("instruction file changed since it was read")
    mode = stat.S_IMODE(original_stat.st_mode)
    bak = path.with_name(path.name + BACKUP_SUFFIX) if backup else None
    staged: list[Path] = []
    try:
        in_place = original_stat.st_nlink > 1
        recovery = bak
        if bak is not None and bak.parent.resolve() / bak.name == real:
            raise OSError("backup path is the instruction file")
        if bak is None and in_place:
            recovery = _stage(real, original)
            staged.append(recovery)
        if not in_place:
            replacement = _stage(real, data)
            staged.append(replacement)

        current_stat = (path if expect_stat is not None else real).stat()
        if (not os.path.samestat(original_stat, current_stat)
                or original_stat.st_nlink != current_stat.st_nlink
                or real.read_bytes() != original):
            raise OSError("instruction file changed since it was read")
        if bak is not None:
            recovery = bak = _keep_backup(bak, original)
        if in_place or WINDOWS:
            make_path_writable(real)
        if in_place:
            assert recovery is not None
            try:
                real.write_bytes(data)
            except BaseException:
                try:
                    real.write_bytes(original)
                except BaseException as exc:
                    if bak is None:
                        staged.remove(recovery)
                    raise _RestoreFailed(recovery) from exc
                raise
            finally:
                real.chmod(mode)
        else:
            try:
                os.replace(replacement, real)
            finally:
                real.chmod(mode)
            staged.remove(replacement)
        return bak
    finally:
        for tmp in staged:
            if os.name == "nt":
                make_path_writable(tmp)  # A staged copy may have inherited the read-only flag.
            tmp.unlink(missing_ok=True)


def refresh_rules_copy(root: Path, home: Path, *, replace: bool = False) -> dict:
    from bossku.install import instruction_files   # install imports this module
    out: dict = {"source_ok": False, "refreshed": [], "adopted": [], "current": [], "replaced": [], "skipped": []}
    render = render_rules_copy(root)
    if render is None:
        return out
    out["source_ok"] = True
    source = Path(root) / "AGENTS.md"
    for path in instruction_files(home):
        if not path.is_file():
            continue
        name = str(path)
        try:
            with path.open("rb") as handle:
                original_stat = os.fstat(handle.fileno())
                original = handle.read()
            raw = original.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            out["skipped"].append({"path": name, "reason": "unreadable"})
            continue
        bom = raw.startswith(BOM)
        body = raw.removeprefix(BOM)
        state = inspect_rules_copy(body.replace("\r\n", "\n"), render)
        if state == "none":
            continue
        if state == "current":
            out["current"].append(name)
            continue
        try:
            if os.path.samefile(path, source):      # a link to the rule source: never rewrite the source itself
                out["skipped"].append({"path": name, "reason": "source"})
                continue
        except OSError:
            pass
        if state in ("edited", "unmanaged") and not replace:
            out["skipped"].append({"path": name, "reason": state})
            continue
        nl = "\r\n" if "\r\n" in body else "\n"
        text = _stamped(body, render, nl, keep_region=state == "adoptable")
        try:
            backup = _write(path, (BOM if bom else "").encode("utf-8") + text.encode("utf-8"),
                            backup=state in ("edited", "unmanaged"), expect=original, expect_stat=original_stat)
        except _RestoreFailed as exc:
            out["skipped"].append({"path": name, "reason": "write failed", "recovery": str(exc.recovery)})
            continue
        except OSError:
            out["skipped"].append({"path": name, "reason": "write failed"})
            continue
        if backup:
            out["replaced"].append({"path": name, "backup": str(backup)})
        else:
            out["refreshed" if state == "stale" else "adopted"].append(name)
    return out
