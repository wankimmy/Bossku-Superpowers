"""Checks the `path:line` citations in a text: does the file exist in the project, and does it have that line?

Agents must back every claim about code with a citation. Nothing else checks them, so this does, mechanically.
Read-only: it never writes, never decodes a file and never opens a path outside the project.
"""

from __future__ import annotations

import re
from pathlib import Path

MAX_BYTES = 5 * 1024 * 1024   # a bigger file is not read: counting its lines is not worth the memory, so it passes
MAX_VISITED = 2000            # the basename hint is a courtesy; it must stay cheap on a huge tree
SKIP_DIRS = {".git", "node_modules", "vendor", ".venv", "venv", "dist", "build", "__pycache__"}

_LINES = r"(?P<s>\d+)(?:-(?P<e>\d+))?(?!\w)"
_CITATION = re.compile(
    # inside backticks a path may hold spaces, so the whole span is read as one citation
    r"`(?P<bt>[^`\n]+?):(?P<bs>\d+)(?:-(?P<be>\d+))?`"
    # outside backticks a path stops at a space or a wrapper character; the lookbehind stops a match mid-word
    r"|(?<![\w.\-/\\~])(?P<path>(?:[A-Za-z]:)?[^\s`'\"()\[\]<>,;:|*?]+):" + _LINES
)
_LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)\)")        # [text](target): only the target counts, once
_URL = re.compile(r"\b[A-Za-z][A-Za-z0-9+.\-]*://\S+")  # http://localhost:3000 is a host and a port, not a file
_EXT = re.compile(r"\.([A-Za-z0-9]{1,8})$")


def _looks_like_file(path: str) -> bool:
    if "/" in path or "\\" in path:
        return True
    ext = _EXT.search(path)
    # a letter is required so a version such as v2.15 is not read as a file with the extension "15"
    return bool(ext and re.search(r"[A-Za-z]", ext.group(1)))


def find_citations(text: str) -> list[dict]:
    """One {cite, path, start, end} per distinct citation, in order of first appearance."""
    text = _LINK.sub(lambda m: f" {m.group(1)} ", text)
    text = _URL.sub(lambda m: " " * len(m.group(0)), text)
    found, seen = [], set()
    for m in _CITATION.finditer(text):
        if m.group("bt") is not None:
            path, s, e = m.group("bt").strip(), m.group("bs"), m.group("be")
        else:
            path, s, e = m.group("path"), m.group("s"), m.group("e")
        start = int(s)
        end = int(e) if e is not None else start
        if start < 1 or end < start or not _looks_like_file(path):
            continue
        cite = f"{path}:{s}" + (f"-{e}" if e is not None else "")
        if cite in seen:
            continue
        seen.add(cite)
        entry = {"cite": cite, "path": path, "start": start, "end": end}
        # A backtick span with a space is either a path with a space or prose that ends in a citation
        # (`error raised at src/app.py:12`): keep the last word too, and let the check see which one exists.
        last = path.split()[-1]
        if m.group("bt") is not None and last != path and _looks_like_file(last):
            entry["alt"] = last
        found.append(entry)
    return found


def _line_count(file: Path) -> int | None:
    """Lines by counting newlines in the raw bytes; None when the file is too big to count."""
    if file.stat().st_size > MAX_BYTES:
        return None
    data = file.read_bytes()
    return data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)


def _hint(project: Path, name: str) -> str:
    """The first project file with this basename, as a relative path, or "" when none is found soon enough."""
    try:
        for visited, found in enumerate(project.rglob("*")):
            if visited >= MAX_VISITED:
                break
            rel = found.relative_to(project)
            if SKIP_DIRS.intersection(rel.parts) or found.name != name:
                continue
            if found.is_file():
                return rel.as_posix()
    except OSError:
        pass
    return ""


# Extensions that make `name.ext:12` a file citation for sure. Anything else is weak and counts only when that file
# really exists: `api.internal:8080` is a host and a port, `ghcr.io/acme/app:2` an image and a tag, while
# `tools/Makefile:3` is a real citation when the Makefile is there.
_KNOWN_EXT = frozenset(
    "py pyi js jsx ts tsx mjs cjs json jsonc md mdx txt rst yml yaml toml ini cfg conf lock xml html htm css scss sass "
    "less vue svelte astro php rb go rs java kt kts swift c h cc cpp hpp cs fs sql sh bash zsh ps1 bat cmd gradle "
    "properties tf tfvars proto graphql gql dart lua pl pm r scala clj ex exs erl hs ml nim zig sol ipynb csv tsv mk "
    "cmake".split())


def _weak(path: str) -> bool:
    ext = _EXT.search(re.split(r"[\\/]", path)[-1])
    return not (ext and ext.group(1).lower() in _KNOWN_EXT)


def _resolve(raw: str, root: Path) -> tuple[Path | None, str]:
    """(the file, "") when it exists inside the project, else (None, "outside" or "missing"). Nothing is opened."""
    target = Path(raw)
    if not target.is_absolute():
        target = root / raw.replace("\\", "/")
    try:
        resolved = target.resolve()
    except (OSError, RuntimeError, ValueError):
        return None, "missing"
    if not resolved.is_relative_to(root):
        return None, "outside"
    try:
        return (resolved, "") if resolved.is_file() else (None, "missing")
    except OSError:
        return None, "missing"


def _check_one(cite: dict, root: Path) -> tuple[str, str, str] | None | bool:
    """None for a good citation, (cite, status, detail) for a bad one, False for text that is no citation after all
    (a weak one whose file does not exist)."""
    lines = cite["cite"].rsplit(":", 1)[1]
    names = [cite["path"]] + ([cite["alt"]] if cite.get("alt") else [])
    for raw in names:   # the whole backtick span first (a path may hold spaces), then its last word
        file, _why = _resolve(raw, root)
        if file is None:
            continue
        try:
            count = _line_count(file)
        except OSError:
            return f"{raw}:{lines}", "missing file", "cannot be read"
        if count is not None and cite["end"] > count:
            return f"{raw}:{lines}", "line out of range", f"the file has {count} line{'' if count == 1 else 's'}"
        return None
    # Nothing exists. A span such as `error raised at src/app.py:12` is prose around a citation: judge its last word.
    # A span with a folder before the space (`docs/my file.md:3`) is a path with a space in it: judge it whole.
    raw = names[0]
    if len(names) > 1 and not re.search(r"[\\/]", names[0].rsplit(None, 1)[0]):
        raw = names[1]
    if _weak(raw):
        return False
    if _resolve(raw, root)[1] == "outside":
        return f"{raw}:{lines}", "outside project", "the path is outside the project and was not opened"
    hint = _hint(root, re.split(r"[\\/]", raw)[-1])
    return f"{raw}:{lines}", "missing file", f"did you mean {hint}?" if hint else "no such file in the project"


def check_citations(text: str, project: Path) -> dict:
    """{checked, ok, bad: [{cite, status, detail}]} for every citation found in the text."""
    root = Path(project).resolve()
    bad, checked = [], 0
    for cite in find_citations(text):
        verdict = _check_one(cite, root)
        if verdict is False:
            continue
        checked += 1
        if verdict:
            bad.append({"cite": verdict[0], "status": verdict[1], "detail": verdict[2]})
    return {"checked": checked, "ok": checked - len(bad), "bad": bad}


def render(result: dict) -> str:
    """Plain text: a totals line, then one line per bad citation."""
    checked = result["checked"]
    if not checked:
        return "No file:line citations found."
    word = "citation" if checked == 1 else "citations"
    lines = [f"{checked} {word} checked: {result['ok']} ok, {len(result['bad'])} not found"]
    lines += [f"{b['cite']}: {b['status']} ({b['detail']})" for b in result["bad"]]
    return "\n".join(lines)
