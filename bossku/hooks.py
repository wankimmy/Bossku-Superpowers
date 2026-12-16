from __future__ import annotations

import codecs
import contextlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from bossku.filelock import locked
from bossku.memory import sync_project
from bossku.paths import atomic_write_bytes, user_config_dir

HOOK_MARKER = "sync-hook"
ALL_TOOLS = ("claude_code", "cursor", "codex", "opencode")

# Denser defaults (additive). Marker-checked per event so upgrades fill gaps.
CURSOR_EVENTS = ("stop", "sessionEnd", "afterAgentResponse")
CLAUDE_EVENTS = ("Stop", "SessionEnd")
HINT_MARKER = "skill-hint"
HINT_EVENT = "UserPromptSubmit"
GATE_MARKER = "verify-gate"
GATE_EVENT = "Stop"
BRIEF_MARKER = "session-brief"
BRIEF_EVENT = "SessionStart"
LEARN_MARKER = "learn-gate"
LEARN_EVENT = "Stop"
# Every (event, marker) the Claude Code installer writes: the pairs whose exact repeats an install folds into one.
CLAUDE_OWNED = (
    *((event, HOOK_MARKER) for event in CLAUDE_EVENTS),
    (HINT_EVENT, HINT_MARKER), (GATE_EVENT, GATE_MARKER), (BRIEF_EVENT, BRIEF_MARKER), (LEARN_EVENT, LEARN_MARKER),
)
CODEX_EVENTS = ("Stop", "SessionEnd")
# Kept out of CODEX_EVENTS on purpose: every event in that tuple gets the Stop sync wrapper.
CODEX_HINT_EVENT = "UserPromptSubmit"
CODEX_HINT_TIMEOUT = 10
CURSOR_OWNED = tuple((event, HOOK_MARKER) for event in CURSOR_EVENTS)
CODEX_OWNED = (
    *((event, HOOK_MARKER) for event in CODEX_EVENTS),
    (CODEX_HINT_EVENT, HINT_MARKER), (BRIEF_EVENT, BRIEF_MARKER),
)

# The Node harness in hooks/hooks.json, wired into ~/.claude/settings.json: (event, matcher, script, timeout).
# tests/test_harness_extra.py fails when this drifts from hooks.json.
HARNESS_MARKER = "--bossku-harness"
HARNESS_EVENTS = (
    ("SessionStart", "startup|resume|clear|compact", "session-start.mjs", 10),
    ("PreToolUse", "Bash|PowerShell", "guard.mjs", 10),
    ("PostToolUse", "Write|Edit|MultiEdit|NotebookEdit", "post-edit.mjs", 30),
    ("Stop", None, "stop-gate.mjs", 15),
    # The same script on a subagent's own transcript: the run-your-code check only (it reads hook_event_name).
    ("SubagentStop", None, "stop-gate.mjs", 15),
)
# The unambiguous destructive commands, kept even when the hooks are off. Each one is a `perm` of a rule in
# hooks/guard.mjs, and tests/hooks.test.mjs fails when an entry has no matching guard rule.
DENY_RULES = (
    "Bash(git reset --hard:*)",
    "Bash(git clean -f:*)",
    "Bash(git push -f:*)",
    "Bash(php artisan migrate:fresh:*)",
    "Bash(php artisan db:wipe:*)",
    "Bash(docker compose down:*)",
    "Bash(docker-compose down:*)",
    "Bash(docker system prune:*)",
)
# A push to main, a tag push and a branch delete show the user a confirm card. In bypass mode Claude Code promises a prompt only for these settings
# rules, so the guard's own "ask" is backed by them (tests/hooks.test.mjs checks that they agree).
ASK_RULES = (
    "Bash(git push * main)",
    "Bash(git push * master)",
    "Bash(git push *:main)",
    "Bash(git push *:master)",
    "Bash(git push * refs/tags/*)",
    "Bash(git push * --delete *)",
)
PLUGIN_NAMES = ("bossku-superpower", "bossku-ai")   # the current plugin name and the one it had before


def resolve_bossku_argv() -> list[str]:
    exe = shutil.which("bossku")
    return [exe] if exe else [sys.executable, "-m", "bossku"]


def resolve_bossku_command() -> str:
    return " ".join(resolve_bossku_argv())


def _spawnable_argv() -> list[str]:
    """The launcher as a program a host can start without a shell. Node refuses to spawn a .cmd or .bat file directly
    (EINVAL), so a shim is swapped for the Python that runs this installer: it has bossku, or this would not run."""
    argv = resolve_bossku_argv()
    if argv[0].lower().endswith((".cmd", ".bat")) and sys.executable:
        return [sys.executable, "-m", "bossku"]
    return argv


def _backup(path: Path) -> None:
    if not path.is_file():
        return
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    if backup.exists():   # never replace an earlier snapshot: it may be the only copy of the original
        return
    backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")


def _read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _remove_scratch(scratch: Path) -> None:
    """Delete the .tmp sibling, never raising: a failed cleanup must not hide the error that came first. Windows will
    not delete a read-only file (the .tmp inherits a read-only settings.json's mode), so make it writable first."""
    with contextlib.suppress(OSError):
        if not scratch.is_symlink():      # chmod would follow a link and change the file it points at
            os.chmod(scratch, stat.S_IWRITE)
    with contextlib.suppress(OSError):
        scratch.unlink(missing_ok=True)


def _write_json_atomic(path: Path, data: dict) -> None:
    """Like _write_json, but a crash mid-write never leaves half a settings.json (write a sibling, then swap it in).
    A symlinked file is written through, so a dotfile-managed settings.json stays a link; its mode is kept."""
    target = path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    scratch = target.with_name(target.name + ".tmp")
    _remove_scratch(scratch)              # one leftover from a crash or an earlier failed run must not block this run
    try:
        scratch.write_text(json.dumps(data, indent=2), encoding="utf-8")
        if target.exists():
            shutil.copymode(target, scratch)
        os.replace(scratch, target)
    except OSError:
        _remove_scratch(scratch)          # a failed swap (a locked or read-only file on Windows) leaves no .tmp behind
        raise


def _commands(node) -> list[str]:
    """Every `command` string inside one hook entry, however deeply it is nested."""
    if isinstance(node, dict):
        own = [node["command"]] if isinstance(node.get("command"), str) else []
        return own + [c for v in node.values() for c in _commands(v)]
    if isinstance(node, list):
        return [c for v in node for c in _commands(v)]
    return []


# The file names `shutil.which("bossku")` can return: pip's launcher, or a hand-written shim where that .exe is blocked
# (`bossku.CMD`). Same list as SAVES_A_NOTE in bossku/gate.py and the `bossku validate` pattern in hooks/stop-gate.mjs.
LAUNCHER = r"bossku(?:\.(?:exe|cmd|bat|com|ps1))?"


def _owner_pattern(marker: str) -> re.Pattern:
    """A command bossku wrote for this marker: `bossku <marker>` under any launcher name, `python -m bossku <marker>`,
    the Codex wrapper script, or the old `... # <marker>` tail. A user's own `my-sync-hook-notes.sh` is none of these."""
    m = re.escape(marker)
    lead = r"""(?:^|[\s"'/\\])"""
    return re.compile(
        rf"""{lead}{LAUNCHER}["']?\s+{m}(?![\w.-])|-m\s+bossku\s+{m}(?![\w.-])"""
        rf"""|{lead}codex-{m}\.(?:sh|ps1)\b|#\s*{m}\s*$""", re.IGNORECASE)


def _owned(entry, marker: str) -> bool:
    pattern = _owner_pattern(marker)
    return any(pattern.search(command) for command in _commands(entry))


def _has_marker(entries: list, marker: str) -> bool:
    return any(_owned(entry, marker) for entry in entries)


def _strip_marker(entries: list, marker: str) -> list:
    return [entry for entry in entries if not _owned(entry, marker)]


def _drop_copies(entries: list, marker: str) -> list:
    """The entries without the repeats of one this marker owns. Versions up to 2.15.1 did not know a `.cmd`
    launcher as their own and added one more copy on every install. An entry that holds only our command is a repeat
    whatever its label (`statusMessage`) says: the same command would run twice for one event. One with another
    timeout, or a second command beside ours, stays, so nothing a user wrote is lost."""
    def key(entry):
        inner = entry.get("hooks") if isinstance(entry, dict) else None
        if isinstance(inner, list) and len(inner) == 1 and isinstance(inner[0], dict):
            return {**entry, "hooks": [{k: v for k, v in inner[0].items() if k != "statusMessage"}]}
        return entry

    seen, out = [], []
    for entry in entries:
        if _owned(entry, marker):
            if key(entry) in seen:
                continue
            seen.append(key(entry))
        out.append(entry)
    return out


def extra_copies(entries, marker: str) -> int:
    """How many exact repeats of this marker's entries a bucket holds: what the next install folds away."""
    return len(entries) - len(_drop_copies(entries, marker)) if isinstance(entries, list) else 0


def _fold_copies(hooks: dict, owned) -> int:
    """Fold the exact repeats of our entries into one, in place, for each (event, marker). Returns how many went."""
    gone = 0
    for event, marker in owned:
        bucket = hooks.get(event)
        if isinstance(bucket, list):
            unique = _drop_copies(bucket, marker)
            gone += len(bucket) - len(unique)
            bucket[:] = unique
    return gone


def _ensure_event(hooks: dict, event: str, entry: dict) -> bool:
    """Add marked entry for event if missing. Returns True when something was added."""
    bucket = hooks.get(event)
    if not isinstance(bucket, list):
        bucket = []
        hooks[event] = bucket
    if _has_marker(bucket, HOOK_MARKER):
        return False
    bucket.append(entry)
    return True


def _repoint(node, pattern: re.Pattern, command: str) -> bool:
    """Rewrite each command bossku owns inside `node`, in place, so the user's hooks beside it stay. True on a change."""
    if isinstance(node, list):
        return any([_repoint(v, pattern, command) for v in node])
    if not isinstance(node, dict):
        return False
    changed = any([_repoint(v, pattern, command) for v in node.values()])
    old = node.get("command")
    if isinstance(old, str) and old != command and pattern.search(old):
        node["command"] = command
        return True
    return changed


def _strip_events(hooks: dict, events: tuple[str, ...], marker: str = HOOK_MARKER) -> bool:
    changed = False
    for event in events:
        entries = hooks.get(event)
        if not isinstance(entries, list):
            continue
        remaining = _strip_marker(entries, marker)
        if len(remaining) == len(entries):
            continue
        changed = True
        if remaining:
            hooks[event] = remaining
        else:
            del hooks[event]
    return changed


def _events_complete(hooks: dict, events: tuple[str, ...]) -> bool:
    return all(
        isinstance(hooks.get(ev), list) and _has_marker(hooks[ev], HOOK_MARKER) for ev in events
    )


def _sync_cmd() -> str:
    return f"{resolve_bossku_command()} sync-hook"


def _claude_sync_cmd() -> str:
    """Quoted forward-slash path: Claude Code runs hooks through Git Bash on Windows,
    where an unquoted `C:\\Users\\...\\bossku.EXE` loses its backslashes."""
    exe = shutil.which("bossku")
    if exe:
        return f'"{Path(exe).as_posix()}" sync-hook'
    return f'"{Path(sys.executable).as_posix()}" -m bossku sync-hook'


def _claude_cmd(subcommand: str) -> str:
    exe = shutil.which("bossku")
    if exe:
        return f'"{Path(exe).as_posix()}" {subcommand}'
    return f'"{Path(sys.executable).as_posix()}" -m bossku {subcommand}'


def _codex_cmd(*args: str) -> str:
    """Use the installed launcher, with the Python module as a fallback."""
    exe = shutil.which("bossku")
    argv = [Path(exe).as_posix()] if exe else [Path(sys.executable).as_posix(), "-m", "bossku"]
    if re.search(r"[^\w./:-]", argv[0]):
        if os.name == "nt":
            quoted = argv[0].replace("'", "''")
            argv[0] = f"& '{quoted}'"
        else:
            import shlex

            argv[0] = shlex.quote(argv[0])
    return " ".join([*argv, *args])


def apply_marked_hook(hooks: dict, event: str, marker: str, command: str, timeout: int = 10) -> bool:
    """Add one marked command hook to a hooks dict in memory. Returns True when it changed."""
    bucket = hooks.get(event)
    if isinstance(bucket, list) and _has_marker(bucket, marker):
        if _has_command(bucket, command):
            return False
        hooks[event] = _strip_marker(bucket, marker)   # an older command this shell cannot run
    hooks.setdefault(event, []).append({"hooks": [{"type": "command", "command": command, "timeout": timeout}]})
    return True


def ensure_marked_hook(settings: Path, event: str, marker: str, command: str, timeout: int = 10) -> bool:
    """Add one marked command hook to a Claude Code settings.json. Returns True when the file changed."""
    data = _read_json(settings)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = data["hooks"] = {}
    if not apply_marked_hook(hooks, event, marker, command, timeout):
        return False
    if settings.is_file():
        _backup(settings)
    _write_json(settings, data)
    return True


def remove_marked_hook(settings: Path, event: str, marker: str) -> bool:
    data = _read_json(settings)
    hooks = data.get("hooks", {})
    bucket = hooks.get(event) if isinstance(hooks, dict) else None
    if not isinstance(bucket, list) or not _has_marker(bucket, marker):
        return False
    remaining = _strip_marker(bucket, marker)
    if remaining:
        hooks[event] = remaining
    else:
        del hooks[event]
    _backup(settings)
    _write_json(settings, data)
    return True


def ensure_skill_hint_hook(settings: Path, command: str | None = None) -> bool:
    return ensure_marked_hook(settings, HINT_EVENT, HINT_MARKER, command or _claude_cmd("skill-hint"))


def ensure_verify_gate_hook(settings: Path, command: str | None = None) -> bool:
    return ensure_marked_hook(settings, GATE_EVENT, GATE_MARKER, command or _claude_cmd("verify-gate"), timeout=15)


def ensure_session_brief_hook(settings: Path, command: str | None = None) -> bool:
    return ensure_marked_hook(settings, BRIEF_EVENT, BRIEF_MARKER, command or _claude_cmd("session-brief"))


def remove_session_brief_hook(settings: Path) -> bool:
    return remove_marked_hook(settings, BRIEF_EVENT, BRIEF_MARKER)


def remove_skill_hint_hook(settings: Path) -> bool:
    return remove_marked_hook(settings, HINT_EVENT, HINT_MARKER)


def remove_verify_gate_hook(settings: Path) -> bool:
    return remove_marked_hook(settings, GATE_EVENT, GATE_MARKER)


def _has_command(entries: list, command: str) -> bool:
    return any(
        isinstance(hook, dict) and hook.get("command") == command
        for entry in entries
        if isinstance(entry, dict)
        for hook in entry.get("hooks", [])
    )


# --- the Node harness (hooks/hooks.json) -----------------------------------

def _harness_entry(root: Path, matcher: str | None, script: str, timeout: int) -> dict:
    command = f'node "{root.resolve().as_posix()}/hooks/{script}" {HARNESS_MARKER}'
    entry = {"matcher": matcher} if matcher else {}
    entry["hooks"] = [{"type": "command", "command": command, "timeout": timeout}]
    return entry


def _is_harness(entry) -> bool:
    return any(HARNESS_MARKER in command for command in _commands(entry))


def _harness_problem(root: Path) -> dict | None:
    """Why the harness cannot be wired from this checkout, or None when it can."""
    if shutil.which("node") is None:
        return {"status": "skipped_no_node", "message": "node is not on PATH, and the harness hooks run with Node"}
    for rel in ("hooks/hooks.json", *(f"hooks/{script}" for _e, _m, script, _t in HARNESS_EVENTS)):
        if not (root / rel).is_file():
            return {"status": "error", "message": f"{rel} not found under {root}"}
    return None


_DENY_MARKER = "BOSSKU_INSTALLED_DENY_RULES"  # migrate settings from the first ownership-aware installer


def _deny_ownership(home: Path, data: dict, hooks: dict) -> tuple[Path, set[str], bool]:
    path = user_config_dir(home) / "claude-deny-rules.json"
    # If settings were replaced, an old state file cannot claim their rules.
    if not _has_harness_gate(hooks):
        path.unlink(missing_ok=True)
    try:
        record = _read_json(path)
    except (ValueError, UnicodeError):
        record = {}
    saved = record.get("rules", []) if isinstance(record, dict) else []
    owned = {r for r in DENY_RULES + ASK_RULES if isinstance(saved, list) and r in saved}
    env = data.get("env")
    if not isinstance(env, dict) or _DENY_MARKER not in env:
        return path, owned, False
    try:
        legacy = json.loads(env.pop(_DENY_MARKER))
        if isinstance(legacy, list):
            owned.update(r for r in DENY_RULES if r in legacy)
    except (ValueError, TypeError):
        pass  # ambiguous rules stay in settings
    if not env:
        del data["env"]
    # Record the proven legacy ownership before settings lose their marker.
    _save_deny_ownership(path, owned)
    return path, owned, True


def _save_deny_ownership(path: Path, owned: set[str]) -> None:
    if owned:
        _write_json_atomic(path, {"rules": sorted(owned)})
    else:
        path.unlink(missing_ok=True)


def _apply_harness(data: dict, hooks: dict, root: Path, owned: set[str]) -> bool:
    """Add the harness commands and the deny rules to a settings dict in memory, next to whatever is there.
    Returns True when something changed."""
    changed = False
    for event, matcher, script, timeout in HARNESS_EVENTS:
        want = _harness_entry(root, matcher, script, timeout)
        bucket = hooks.get(event)
        bucket = bucket if isinstance(bucket, list) else []
        if [e for e in bucket if _is_harness(e)] == [want]:
            continue
        hooks[event] = [e for e in bucket if not _is_harness(e)] + [want]   # an older path or matcher is replaced
        changed = True
    perms = data.get("permissions")
    perms = data["permissions"] = perms if isinstance(perms, dict) else {}
    deny = perms.get("deny")
    deny = perms["deny"] = deny if isinstance(deny, list) else []
    missing = [rule for rule in DENY_RULES if rule not in deny]
    owned.update(missing)
    deny.extend(missing)
    ask = perms.get("ask")
    ask = perms["ask"] = ask if isinstance(ask, list) else []
    missing_ask = [rule for rule in ASK_RULES if rule not in ask]
    owned.update(missing_ask)
    ask.extend(missing_ask)
    return changed or bool(missing or missing_ask)


def _strip_harness(data: dict, hooks: dict, owned: set[str]) -> bool:
    """Remove harness commands and only the deny entries recorded at install."""
    changed = False
    for event in list(hooks):
        entries = hooks[event]
        if not isinstance(entries, list) or not any(_is_harness(e) for e in entries):
            continue
        changed = True
        remaining = [e for e in entries if not _is_harness(e)]
        if remaining:
            hooks[event] = remaining
        else:
            del hooks[event]
    perms = data.get("permissions")
    for key, ours in (("deny", DENY_RULES), ("ask", ASK_RULES)):     # a rule is ours only in the list we put it in
        rules = perms.get(key) if isinstance(perms, dict) else None
        mine = [rule for rule in ours if rule in owned and isinstance(rules, list) and rule in rules]
        if mine:
            changed = True
            for rule in mine:
                rules.remove(rule)
            if not rules:
                del perms[key]
            if not perms:
                del data["permissions"]
    return changed


def harness_status(home: Path | None = None) -> dict:
    """What `bossku hooks install` wired into ~/.claude/settings.json: `hooks` (all gates), `deny_rules`, `events`. Read-only."""
    h = home if home is not None else Path.home()
    status: dict = {"hooks": False, "deny_rules": False, "events": []}
    try:
        data = _read_json(h / ".claude" / "settings.json")
        hooks, perms = data.get("hooks"), data.get("permissions")
    except (OSError, ValueError, AttributeError):
        return status
    hooks = hooks if isinstance(hooks, dict) else {}
    status["events"] = [event for event, *_ in HARNESS_EVENTS
                        if isinstance(hooks.get(event), list) and any(_is_harness(e) for e in hooks[event])]
    status["hooks"] = len(status["events"]) == len(HARNESS_EVENTS)
    deny = perms.get("deny") if isinstance(perms, dict) else None
    ask = perms.get("ask") if isinstance(perms, dict) else None
    status["deny_rules"] = (isinstance(deny, list) and all(rule in deny for rule in DENY_RULES)
                            and isinstance(ask, list) and all(rule in ask for rule in ASK_RULES))
    return status


def plugin_double_load(home: Path | None = None) -> dict:
    """Is a BosskuAI plugin enabled in Claude Code, and does its cached copy ship hooks? Read-only.
    Next to a local install, an enabled plugin loads every skill and every hook a second time."""
    h = home if home is not None else Path.home()
    out: dict = {"plugin_enabled": False, "plugin": None, "plugin_has_hooks": False, "version": None}
    try:
        enabled = _read_json(h / ".claude" / "settings.json").get("enabledPlugins")
        installed = _read_json(h / ".claude" / "plugins" / "installed_plugins.json").get("plugins")
    except (OSError, ValueError, AttributeError):
        return out
    ours = [key for key, on in (enabled.items() if isinstance(enabled, dict) else ())
            if on and str(key).split("@")[0] in PLUGIN_NAMES]
    if not ours:
        return out
    out["plugin_enabled"] = True
    out["plugin"] = ours[0]
    copies = installed.get(ours[0]) if isinstance(installed, dict) else None
    copy = copies[0] if isinstance(copies, list) and copies and isinstance(copies[0], dict) else {}
    out["version"] = copy.get("version")
    where = copy.get("installPath")
    out["plugin_has_hooks"] = isinstance(where, str) and (Path(where) / "hooks" / "hooks.json").is_file()
    return out


# --- Codex continue-safe wrappers ----------------------------------------

_CODEX_SH = """#!/usr/bin/env bash
# Managed by BosskuAI (`bossku hooks install`). Codex Stop/SessionEnd wrapper.
# Curated one-way Obsidian export, then continue JSON required by Codex Stop.
set -u
# bossku reads the payload itself: it stops when the JSON is complete, where `cat` would wait for the host to close the pipe.
run_sync() {
  if command -v bossku >/dev/null 2>&1; then bossku sync-hook; else python3 -m bossku sync-hook; fi
}
run_sync >/dev/null 2>&1 || true
printf '%s\n' '{"continue": true}'
"""

_CODEX_PS1 = """# Managed by BosskuAI (`bossku hooks install`). Codex Stop/SessionEnd wrapper.
# Curated one-way Obsidian export, then continue JSON required by Codex Stop.
$ErrorActionPreference = 'Continue'
# Read and pass the payload as UTF-8: the console code page would turn a non-ASCII project path into '?'.
$utf8 = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = $utf8
$inputJson = ''
# Stop reading when the JSON is complete, after 1 s of silence, or after 2 s in all (Codex allows SessionEnd 3 s): a host that keeps the pipe open would hold us forever.
try {
  $buffer = New-Object System.IO.MemoryStream
  $stdin = [Console]::OpenStandardInput()
  $chunk = New-Object byte[] 65536
  $clock = [Diagnostics.Stopwatch]::StartNew()
  while ($clock.ElapsedMilliseconds -lt 2000) {
    $read = $stdin.ReadAsync($chunk, 0, $chunk.Length)
    if (-not $read.Wait(1000) -or $read.Result -le 0) { break }
    $buffer.Write($chunk, 0, $read.Result)
    $inputJson = $utf8.GetString($buffer.ToArray()).TrimStart([char]0xFEFF)
    if ($inputJson.TrimEnd().EndsWith('}')) { try { $null = $inputJson | ConvertFrom-Json; break } catch {} }
  }
} catch {}
# Always pipe something: without it bossku would inherit the open pipe and wait on it a second time.
if (-not $inputJson.Trim()) { $inputJson = '{}' }
function Invoke-BosskuSyncHook {
  if (Get-Command bossku -ErrorAction SilentlyContinue) {
    $inputJson | & bossku sync-hook | Out-Null
    return
  }
  $py = Get-Command python -ErrorAction SilentlyContinue
  if (-not $py) { $py = Get-Command python3 -ErrorAction SilentlyContinue }
  if ($py) {
    $inputJson | & $py.Source -m bossku sync-hook | Out-Null
  }
}
try { Invoke-BosskuSyncHook } catch {}
[Console]::Out.WriteLine('{"continue": true}')
[Console]::Out.Flush()
# A read that is still waiting would keep this process alive. Only then: this exit costs PowerShell 5.1 two seconds.
if ($read -and -not $read.IsCompleted) { [Environment]::Exit(0) }
"""


def _scripts_dir() -> Path | None:
    candidate = Path(__file__).resolve().parent.parent / "scripts"
    return candidate if candidate.is_dir() else None


def ensure_codex_wrapper(home: Path, *, windows: bool | None = None) -> Path:
    """Materialize ~/.bosskuai/codex-sync-hook.(sh|ps1) from scripts/ templates when present."""
    cfg = user_config_dir(home)
    cfg.mkdir(parents=True, exist_ok=True)
    use_win = os.name == "nt" if windows is None else windows
    scripts = _scripts_dir()
    if use_win:
        dest = cfg / "codex-sync-hook.ps1"
        shipped = scripts / "codex-sync-hook.ps1" if scripts else None
        body = shipped.read_text(encoding="utf-8") if shipped and shipped.is_file() else _CODEX_PS1
    else:
        dest = cfg / "codex-sync-hook.sh"
        shipped = scripts / "codex-sync-hook.sh" if scripts else None
        body = shipped.read_text(encoding="utf-8") if shipped and shipped.is_file() else _CODEX_SH
    dest.write_text(body, encoding="utf-8")
    if not use_win:
        dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return dest


def codex_wrapper_command(wrapper: Path) -> str:
    if wrapper.suffix.lower() == ".ps1":
        quoted = str(wrapper).replace("'", "''")
        return f"powershell -NoProfile -ExecutionPolicy Bypass -File '{quoted}'"
    return str(wrapper)


def enable_codex_hooks_feature(home: Path) -> dict:
    """Set [features] hooks = true in ~/.codex/config.toml without wiping other keys.

    An explicit `hooks = false` is the user's choice and stays; so does a file that is not valid TOML."""
    base = home / ".codex"
    if not base.is_dir():
        return {"status": "skipped_not_found", "path": str(base / "config.toml"), "changed": False}
    path = base / "config.toml"
    if not path.is_file():
        atomic_write_bytes(path, b"[features]\nhooks = true\n")
        return {"status": "installed", "path": str(path), "changed": True}

    raw = path.read_bytes()   # bytes keep CRLF as it was
    bom = codecs.BOM_UTF8 if raw.startswith(codecs.BOM_UTF8) else b""   # PowerShell 5.1 writes one; tomllib rejects it
    updated, status = _enable_hooks_in_toml(raw[len(bom):].decode("utf-8"))
    result = {"status": status, "path": str(path), "changed": status == "installed"}
    if status == "disabled_by_user":
        result["warning"] = "[features] hooks = false in config.toml: left as it is, so Codex will not run the sync hook"
    elif status == "skipped_invalid_toml":
        result["warning"] = "config.toml is not valid TOML or cannot be edited safely: set [features] hooks = true by hand"
    if status == "installed":
        _backup(path)
        atomic_write_bytes(path, bom + updated.encode("utf-8"))
    return result


_FEATURES_HEADER = re.compile(r"^\s*\[\s*features\s*\]\s*(?:#.*)?$")


def _enable_hooks_in_toml(text: str) -> tuple[str, str]:
    """(new text, state): installed, already_installed, disabled_by_user or skipped_invalid_toml."""
    import tomllib   # only the Codex installer needs it: keep it off every hook process
    try:
        features = tomllib.loads(text).get("features")
    except tomllib.TOMLDecodeError:
        return text, "skipped_invalid_toml"
    current = features.get("hooks") if isinstance(features, dict) else None
    if current is True:
        return text, "already_installed"
    if current is False:
        return text, "disabled_by_user"
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if _FEATURES_HEADER.match(line.rstrip("\r")):
            lines.insert(i + 1, "hooks = true" + ("\r" if line.endswith("\r") else ""))
            new = "\n".join(lines)
            break
    else:
        gap = "" if not text else (nl if text.endswith("\n") else nl + nl)
        new = f"{text}{gap}[features]{nl}hooks = true{nl}"
    try:   # never write a file Codex could not read back
        ok = tomllib.loads(new).get("features", {}).get("hooks") is True
    except tomllib.TOMLDecodeError:
        ok = False
    return (new, "installed") if ok else (text, "skipped_invalid_toml")


# --- install -----------------------------------------------------------

def install_claude_code_hook(home: Path) -> dict:
    return _install_claude(home)[0]


def _has_harness_gate(hooks: dict) -> bool:
    entries = hooks.get(GATE_EVENT)
    return isinstance(entries, list) and any(_is_harness(e) for e in entries)


def _install_claude(
    home: Path, harness_root: Path | None = None, *, harness_off: bool = False
) -> tuple[dict, dict | None]:
    """The Claude Code hooks, plus the Node harness when `harness_root` (a checkout with hooks/) is given.
    One read, one backup and one write. Returns (claude_code result, claude_harness result or None).

    The harness has its own Stop gate, so a user never gets two: the Python verify-gate is left out, and an old
    one removed, whenever the Node gate is wired by this call or is already in settings.json (no root, no node or a
    broken checkout leave the Node gate that is there alone). `harness_off` is the explicit opt-out: it takes
    our Node gates and deny rules out, and the verify-gate takes over."""
    base = home / ".claude"
    if not base.is_dir():
        gone = {"status": "skipped_not_found", "path": str(base)}
        return gone, (dict(gone) if harness_root is not None else None)
    path = base / "settings.json"
    data = _read_json(path)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks
    state, owned, migrated = _deny_ownership(home, data, hooks)
    folded = _fold_copies(hooks, CLAUDE_OWNED)
    command = _claude_sync_cmd()
    entry = {"hooks": [{"type": "command", "command": command}]}
    for ev in CLAUDE_EVENTS:
        bucket = hooks.get(ev)
        # Our own entry from an older install may hold a command this shell cannot run.
        if isinstance(bucket, list) and _has_marker(bucket, HOOK_MARKER) and not _has_command(bucket, command):
            hooks[ev] = _strip_marker(bucket, HOOK_MARKER)
    added = [ev for ev in CLAUDE_EVENTS if _ensure_event(hooks, ev, json.loads(json.dumps(entry)))]
    if apply_marked_hook(hooks, HINT_EVENT, HINT_MARKER, _claude_cmd("skill-hint")):
        added.append("skill-hint")
    stripped = _strip_harness(data, hooks, owned) if harness_off else False
    blocked = _harness_problem(harness_root) if harness_root is not None else None
    wire_harness = harness_root is not None and blocked is None
    dropped_gate = False
    if wire_harness or _has_harness_gate(hooks):
        dropped_gate = _strip_events(hooks, (GATE_EVENT,), GATE_MARKER)
    elif apply_marked_hook(hooks, GATE_EVENT, GATE_MARKER, _claude_cmd("verify-gate"), timeout=15):
        added.append("verify-gate")
    if apply_marked_hook(hooks, BRIEF_EVENT, BRIEF_MARKER, _claude_cmd("session-brief")):
        added.append("session-brief")
    # Auto-learn runs beside whichever stop gate is wired (Node or Python): it has its own job and its own switch.
    if apply_marked_hook(hooks, LEARN_EVENT, LEARN_MARKER, _claude_cmd("learn-gate"), timeout=15):
        added.append("learn-gate")
    harness = None
    if wire_harness:
        wired = _apply_harness(data, hooks, harness_root, owned) or dropped_gate
        harness = {"status": "installed" if wired else "already_installed", "path": str(path),
                   "events": [event for event, *_ in HARNESS_EVENTS], "deny_rules": len(DENY_RULES)}
        if dropped_gate:
            harness["removed"] = ["verify-gate"]
    elif blocked is not None:
        harness = {**blocked, "path": str(path)}
    elif stripped:
        harness = {"status": "removed", "path": str(path)}
    events = [*CLAUDE_EVENTS, HINT_EVENT, BRIEF_EVENT]
    if migrated or added or folded or stripped or (wire_harness and harness["status"] == "installed") or (dropped_gate and not wire_harness):
        _backup(path)
        _write_json_atomic(path, data)
        # Claim new rules only after settings were successfully updated.
        _save_deny_ownership(state, set() if harness_off else owned)
    result = {"status": "installed" if added else "already_installed", "path": str(path), "events": events}
    if added:
        result["added"] = added
    if folded:
        result["copies_removed"] = folded
    if dropped_gate and not wire_harness:
        result["removed"] = ["verify-gate"]
    return result, harness


def install_cursor_hook(home: Path) -> dict:
    base = home / ".cursor"
    if not base.is_dir():
        return {"status": "skipped_not_found", "path": str(base)}
    path = base / "hooks.json"
    data = _read_json(path)
    data.setdefault("version", 1)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks
    folded = _fold_copies(hooks, CURSOR_OWNED)
    entry = {"command": _sync_cmd()}
    added = [ev for ev in CURSOR_EVENTS if _ensure_event(hooks, ev, dict(entry))]
    if added or folded:
        _backup(path)
        _write_json(path, data)
    result = {"status": "installed" if added else "already_installed", "path": str(path), "events": list(CURSOR_EVENTS)}
    if added:
        result["added"] = added
    if folded:
        result["copies_removed"] = folded
    return result


CODEX_SESSION_END_TIMEOUT = 3   # Codex clamps a SessionEnd hook to 3 s and warns on every run when asked for more


def _codex_timeout(event: str) -> int:
    return CODEX_SESSION_END_TIMEOUT if event == "SessionEnd" else 20


def _clamp_timeout(node, pattern: re.Pattern, limit: int) -> bool:
    """Lower the timeout of each hook bossku owns inside `node` to `limit`, in place. True on a change."""
    if isinstance(node, list):
        return any([_clamp_timeout(v, pattern, limit) for v in node])
    if not isinstance(node, dict):
        return False
    changed = any([_clamp_timeout(v, pattern, limit) for v in node.values()])
    command, timeout = node.get("command"), node.get("timeout")
    if isinstance(command, str) and pattern.search(command) and isinstance(timeout, (int, float)) and timeout > limit:
        node["timeout"] = limit
        return True
    return changed


def install_codex_hook(home: Path) -> dict:
    base = home / ".codex"
    if not base.is_dir():
        return {"status": "skipped_not_found", "path": str(base)}
    path = base / "hooks.json"
    data = _read_json(path)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks

    wrapper = ensure_codex_wrapper(home)
    command = codex_wrapper_command(wrapper)
    added = [ev for ev in CODEX_EVENTS if _ensure_event(
        hooks, ev, {"hooks": [{"type": "command", "command": command, "timeout": _codex_timeout(ev)}]})]
    # An older install may name a Python that has no bossku. Codex asks the user to approve a changed command again.
    owned = _owner_pattern(HOOK_MARKER)
    added += [ev for ev in CODEX_EVENTS if _repoint(hooks[ev], owned, command)]
    added += [ev for ev in CODEX_EVENTS if _clamp_timeout(hooks[ev], owned, _codex_timeout(ev))]
    folded = _fold_copies(hooks, CODEX_OWNED)   # after the repoint: an old entry it rewrote can now be an exact copy
    if apply_marked_hook(hooks, CODEX_HINT_EVENT, HINT_MARKER, _codex_cmd("skill-hint", "--host", "codex"), CODEX_HINT_TIMEOUT):
        added.append("skill-hint")
    if apply_marked_hook(hooks, BRIEF_EVENT, BRIEF_MARKER, _codex_cmd("session-brief")):
        added.append("session-brief")
    feature = enable_codex_hooks_feature(home)
    blocked = feature["status"] if feature.get("warning") else None   # the user's hooks = false, or a config we cannot edit
    events = [*CODEX_EVENTS, CODEX_HINT_EVENT, BRIEF_EVENT]

    if added or folded:
        _backup(path)
        _write_json(path, data)
    copies = {"copies_removed": folded} if folded else {}
    if not added and not feature.get("changed"):
        return {
            "status": blocked or "already_installed",
            "path": str(path),
            "events": events,
            "wrapper": str(wrapper),
            "features": feature,
            **copies,
        }
    return {
        "status": blocked or "installed",
        "path": str(path),
        "events": events,
        "added": added,
        "wrapper": str(wrapper),
        "features": feature,
        **copies,
    }


_OPENCODE_PLUGIN_TEMPLATE = """// Managed by BosskuAI (`bossku hooks install`). Safe to delete; re-run to restore.
// Pushes .bossku/memory to the configured Obsidian vault when an OpenCode session goes idle: OpenCode 1 (server,
// session.idle) and OpenCode 2 (setup; it has no session.idle, so the end of a run is the same moment).
import {{ spawn }} from "node:child_process";

const BOSSKU_ARGV = {argv};
const RUN_ENDED = new Set(["session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"]);

function sync(cwd) {{
  try {{
    const [bin, ...rest] = BOSSKU_ARGV;
    const child = spawn(bin, [...rest, "sync-hook", "--project", cwd], {{
      detached: true,
      stdio: "ignore",
    }});
    // A missing binary is reported on the child, not thrown: unhandled, it ends the host process.
    child.on("error", (e) => console.warn(`[bossku-sync] failed to run sync-hook: ${{e.message}}`));
    child.unref();
  }} catch (e) {{
    console.warn(`[bossku-sync] failed to spawn sync-hook: ${{e instanceof Error ? e.message : String(e)}}`);
  }}
}}

export default {{
  id: "bossku-sync",
  server: async (input) => ({{
    event: (arg) => {{
      const ev = arg && arg.event;
      if (!ev || ev.type !== "session.idle") return;
      sync(input.directory || (input.project && input.project.worktree) || process.cwd());
    }},
  }}),
  // The stream closes when the plugin unloads; a shutdown interrupt is not an idle session (OpenCode's own rule).
  setup: (ctx) => {{
    const stop = new AbortController();
    const home = (ctx.location && ctx.location.directory) || process.cwd();
    (async () => {{
      for await (const ev of ctx.event.subscribe({{ signal: stop.signal }})) {{
        if (!ev || !RUN_ENDED.has(ev.type) || (ev.data && ev.data.reason === "shutdown")) continue;
        sync((ev.location && ev.location.directory) || home);
      }}
    }})().catch((e) => console.warn(`[bossku-sync] event stream stopped: ${{e instanceof Error ? e.message : String(e)}}`));
    return () => stop.abort();
  }},
}};
"""


def install_opencode_plugin(home: Path) -> dict:
    base = home / ".config" / "opencode"
    if not base.is_dir():
        return {"status": "skipped_not_found", "path": str(base)}
    path = base / "plugins" / "bossku-sync.js"
    was_present = path.is_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_OPENCODE_PLUGIN_TEMPLATE.format(argv=json.dumps(_spawnable_argv())), encoding="utf-8")
    return {"status": "already_installed" if was_present else "installed", "path": str(path)}


# --- the destructive-command guard on Codex, Cursor and OpenCode ---------
# hooks/guard.mjs, the same rules as Claude Code's PreToolUse gate, in each tool's own hook format: Codex PreToolUse
# (an ask becomes a refusal: Codex cannot ask from a hook), Cursor beforeShellExecution (deny, ask, allow), and an
# OpenCode plugin that imports the guard (OpenCode 1 and 2). They follow the harness switch: `--no-harness` takes
# them out. Commands carry HARNESS_MARKER, so uninstall finds only ours.

GUARD_TIMEOUT = 10
OPENCODE_GUARD_FILE = "bossku-guard.js"
_OPENCODE_GUARD_HEADER = "// Managed by BosskuAI (`bossku hooks install`): the destructive-command guard."

_OPENCODE_GUARD_TEMPLATE = _OPENCODE_GUARD_HEADER + """ Safe to delete; re-run to restore.
// Runs hooks/guard.mjs from the BosskuAI checkout before every shell command, on OpenCode 1 (server) and 2 (setup).
// The guard fails open: if the checkout is gone, commands run and one warning is printed.
import {{ pathToFileURL }} from "node:url";

const GUARD = {guard};
let loaded;   // undefined: not tried yet; null: unavailable

async function decide(command, cwd) {{
  if (typeof command !== "string" || !command) return null;
  if (loaded === undefined) {{
    try {{
      const mod = await import(pathToFileURL(GUARD).href);
      loaded = typeof mod.decide === "function" ? mod : null;
    }} catch (e) {{
      loaded = null;
      console.warn(`[bossku-guard] guard not loaded, commands run unchecked: ${{e instanceof Error ? e.message : String(e)}}`);
    }}
  }}
  try {{
    return loaded ? loaded.decide(command, cwd) : null;
  }} catch {{
    return null;
  }}
}}

// OpenCode 1 cannot ask from a plugin, so an ask is refused with the reason that says why and how to go ahead.
const refusal = (verdict) => (loaded && typeof loaded.refusal === "function" ? loaded.refusal(verdict) : verdict.reason);

export default {{
  id: "bossku-guard",
  // OpenCode 1: the `bash` tool. A plugin cannot ask there, so an ask refuses and says how to go ahead.
  server: async (input) => ({{
    "tool.execute.before": async (info, output) => {{
      if (!info || info.tool !== "bash") return;
      const args = (output && output.args) || {{}};
      const verdict = await decide(args.command, args.workdir || (input && input.directory) || process.cwd());
      if (verdict) throw new Error(refusal(verdict));
    }},
  }}),
  // OpenCode 2: the `shell` tool. Deny before it runs; ask through the permission evaluation.
  setup: async (ctx) => {{
    await ctx.tool.hook("execute.before", async (event) => {{
      if (!event || !/(^|\\.)(shell|bash)$/.test(String(event.tool))) return;
      const args = event.input || {{}};
      const verdict = await decide(args.command, args.workdir || process.cwd());
      if (verdict && verdict.decision === "deny") throw new Error(verdict.reason);
    }});
    await ctx.permission.hook("evaluate", async (request) => {{
      if (!request || request.action !== "shell" || request.effect === "deny") return;
      for (const resource of request.resources || []) {{
        const verdict = await decide(resource, process.cwd());
        if (verdict && verdict.decision === "ask") {{
          request.effect = "ask";
          request.message = verdict.reason;
          return;
        }}
      }}
    }});
  }},
}};
"""


def _guard_command(root: Path, host: str) -> str:
    return f'node "{root.resolve().as_posix()}/hooks/guard.mjs" --host {host} {HARNESS_MARKER}'


def _guard_problem(root: Path | None, *, needs_node: bool) -> dict | None:
    if root is None:
        return {"status": "skipped_no_checkout", "message": "no checkout with hooks/guard.mjs to point the guard at"}
    if not (root / "hooks" / "guard.mjs").is_file():
        return {"status": "error", "message": f"hooks/guard.mjs not found under {root}"}
    if needs_node and shutil.which("node") is None:
        return {"status": "skipped_no_node", "message": "node is not on PATH, and the guard runs with Node"}
    return None


def _set_guard_entry(hooks: dict, event: str, want: dict) -> bool:
    """Put exactly one guard entry under `event`, next to the user's own entries. True when something changed."""
    bucket = hooks.get(event) if isinstance(hooks.get(event), list) else []
    if [e for e in bucket if _is_harness(e)] == [want]:
        return False
    hooks[event] = [e for e in bucket if not _is_harness(e)] + [want]
    return True


def _drop_guard_entries(hooks: dict, event: str) -> bool:
    bucket = hooks.get(event)
    if not isinstance(bucket, list) or not any(_is_harness(e) for e in bucket):
        return False
    remaining = [e for e in bucket if not _is_harness(e)]
    if remaining:
        hooks[event] = remaining
    else:
        hooks.pop(event, None)
    return True


def _json_guard(home: Path, folder: str, event: str, want: dict | None, *, version: bool = False) -> dict:
    """Install (`want`) or remove (None) the guard entry in <home>/<folder>/hooks.json."""
    base = home / folder
    if not base.is_dir():
        return {"status": "skipped_not_found", "path": str(base)}
    path = base / "hooks.json"
    if want is None and not path.is_file():
        return {"status": "not_installed", "path": str(path)}
    data = _read_json(path)
    if version:
        data.setdefault("version", 1)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks
    changed = _set_guard_entry(hooks, event, want) if want is not None else _drop_guard_entries(hooks, event)
    if not changed:
        return {"status": "already_installed" if want is not None else "not_installed", "path": str(path),
                "events": [event]}
    _backup(path)
    _write_json(path, data)
    return {"status": "installed" if want is not None else "removed", "path": str(path), "events": [event]}


def install_codex_guard(home: Path, root: Path | None) -> dict:
    if not (home / ".codex").is_dir():
        return {"status": "skipped_not_found", "path": str(home / ".codex")}
    blocked = _guard_problem(root, needs_node=True)
    if blocked:
        return blocked
    want = {"matcher": "Bash", "hooks": [{"type": "command", "command": _guard_command(root, "codex"),
                                          "timeout": GUARD_TIMEOUT, "statusMessage": "BosskuAI guard"}]}
    result = _json_guard(home, ".codex", "PreToolUse", want)
    config = home / ".codex" / "config.toml"
    if result.get("status") in ("installed", "already_installed") and config.is_file():
        raw = config.read_bytes()
        try:
            text = raw[len(codecs.BOM_UTF8) if raw.startswith(codecs.BOM_UTF8) else 0:].decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is not None and _enable_hooks_in_toml(text)[1] == "disabled_by_user":   # a check only: nothing is written
            result = {**result, "status": "disabled_by_user",
                      "warning": "[features] hooks = false in config.toml: Codex will not run the guard"}
    return result


def install_cursor_guard(home: Path, root: Path | None) -> dict:
    if not (home / ".cursor").is_dir():
        return {"status": "skipped_not_found", "path": str(home / ".cursor")}
    blocked = _guard_problem(root, needs_node=True)
    if blocked:
        return blocked
    want = {"command": _guard_command(root, "cursor"), "timeout": GUARD_TIMEOUT}
    return _json_guard(home, ".cursor", "beforeShellExecution", want, version=True)


def install_opencode_guard(home: Path, root: Path | None) -> dict:
    base = home / ".config" / "opencode"
    if not base.is_dir():
        return {"status": "skipped_not_found", "path": str(base)}
    blocked = _guard_problem(root, needs_node=False)   # OpenCode imports the guard into its own runtime
    if blocked:
        return blocked
    path = base / "plugins" / OPENCODE_GUARD_FILE
    text = _OPENCODE_GUARD_TEMPLATE.format(guard=json.dumps((root / "hooks" / "guard.mjs").resolve().as_posix()))
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return {"status": "already_installed", "path": str(path)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return {"status": "installed", "path": str(path)}


def remove_opencode_guard(home: Path) -> dict:
    path = home / ".config" / "opencode" / "plugins" / OPENCODE_GUARD_FILE
    if not path.is_file():
        return {"status": "not_installed", "path": str(path)}
    if not path.read_text(encoding="utf-8").startswith(_OPENCODE_GUARD_HEADER):
        return {"status": "skipped_not_ours", "path": str(path)}
    path.unlink()
    return {"status": "removed", "path": str(path)}


_GUARD_INSTALLERS = {"codex": install_codex_guard, "cursor": install_cursor_guard, "opencode": install_opencode_guard}
_GUARD_REMOVERS = {
    "codex": lambda home: _json_guard(home, ".codex", "PreToolUse", None),
    "cursor": lambda home: _json_guard(home, ".cursor", "beforeShellExecution", None),
    "opencode": remove_opencode_guard,
}


_INSTALLERS = {
    "claude_code": install_claude_code_hook,
    "cursor": install_cursor_hook,
    "codex": install_codex_hook,
    "opencode": install_opencode_plugin,
}


def install_hooks(
    *,
    home: Path | None = None,
    tools: tuple[str, ...] | None = None,
    harness: bool = True,
    root: Path | None = None,
) -> dict:
    """Install the sync hooks. For claude_code the Node harness (gates and deny rules) comes with them, under
    the `claude_harness` key, when `harness` is true and `root` names the checkout whose hooks/ folder the
    commands point at. Without a root nothing is guessed: no harness is added, and a harness already in
    settings.json stays (with no Python verify-gate beside its Stop gate). `harness=False` is the opt-out: it also
    takes our Node gates and deny rules out of settings.json."""
    h = home if home is not None else Path.home()
    result: dict = {}
    for tool in tools or ALL_TOOLS:
        installer = _INSTALLERS.get(tool)
        if installer is None:
            result[tool] = {"status": "error", "message": f"unknown tool {tool!r}"}
            continue
        try:
            if tool == "claude_code":
                result[tool], gates = _install_claude(h, root if harness else None, harness_off=not harness)
                if gates is not None:
                    result["claude_harness"] = gates
            else:
                result[tool] = installer(h)
        except Exception as exc:  # noqa: BLE001 - one tool's failure must not abort the rest
            result[tool] = {"status": "error", "message": str(exc)}
        if tool in _GUARD_INSTALLERS and (root is not None or not harness):
            try:   # the guard follows the harness switch, like Claude Code's gates
                result[f"{tool}_guard"] = _GUARD_INSTALLERS[tool](h, root) if harness else _GUARD_REMOVERS[tool](h)
            except Exception as exc:  # noqa: BLE001
                result[f"{tool}_guard"] = {"status": "error", "message": str(exc)}
    return result


# --- uninstall -----------------------------------------------------------

def uninstall_claude_code_hook(home: Path) -> dict:
    return _uninstall_claude(home)[0]


def _uninstall_claude(home: Path) -> tuple[dict, dict]:
    """(claude_code result, claude_harness result). Every piece is stripped in memory and written once,
    so one backup holds the state from before this run."""
    path = home / ".claude" / "settings.json"
    if not path.is_file():
        (user_config_dir(home) / "claude-deny-rules.json").unlink(missing_ok=True)
        gone = {"status": "skipped_not_found", "path": str(path)}
        return gone, dict(gone)
    data = _read_json(path)
    hooks = data.get("hooks", {})
    hooks = hooks if isinstance(hooks, dict) else {}
    state, owned, migrated = _deny_ownership(home, data, hooks)
    changed = _strip_events(hooks, (HINT_EVENT,), HINT_MARKER)
    changed |= _strip_events(hooks, (GATE_EVENT,), GATE_MARKER)
    changed |= _strip_events(hooks, (BRIEF_EVENT,), BRIEF_MARKER)
    changed |= _strip_events(hooks, (LEARN_EVENT,), LEARN_MARKER)
    changed |= _strip_events(hooks, CLAUDE_EVENTS)
    harness_changed = _strip_harness(data, hooks, owned)
    if migrated or changed or harness_changed:
        _backup(path)
        _write_json_atomic(path, data)
    state.unlink(missing_ok=True)
    return ({"status": "removed" if changed else "not_installed", "path": str(path)},
            {"status": "removed" if harness_changed else "not_installed", "path": str(path)})


def uninstall_cursor_hook(home: Path) -> dict:
    path = home / ".cursor" / "hooks.json"
    if not path.is_file():
        return {"status": "skipped_not_found", "path": str(path)}
    data = _read_json(path)
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict) or not _strip_events(hooks, CURSOR_EVENTS):
        return {"status": "not_installed", "path": str(path)}
    _backup(path)
    data["hooks"] = hooks
    _write_json(path, data)
    return {"status": "removed", "path": str(path)}


def uninstall_codex_hook(home: Path) -> dict:
    path = home / ".codex" / "hooks.json"
    changed = False
    if path.is_file():
        data = _read_json(path)
        hooks = data.get("hooks", {})
        stripped = isinstance(hooks, dict) and _strip_events(hooks, CODEX_EVENTS)
        if isinstance(hooks, dict):
            for event, marker in ((CODEX_HINT_EVENT, HINT_MARKER), (BRIEF_EVENT, BRIEF_MARKER)):
                stripped = _strip_events(hooks, (event,), marker) or stripped
        if stripped:
            _backup(path)
            data["hooks"] = hooks
            _write_json(path, data)
            changed = True

    removed_wrappers: list[str] = []
    cfg = user_config_dir(home)
    for name in ("codex-sync-hook.sh", "codex-sync-hook.ps1"):
        wrapper = cfg / name
        if wrapper.is_file():
            wrapper.unlink()
            removed_wrappers.append(str(wrapper))
            changed = True

    if not changed:
        return {"status": "not_installed" if path.is_file() else "skipped_not_found", "path": str(path)}
    result: dict = {"status": "removed", "path": str(path)}
    if removed_wrappers:
        result["wrappers_removed"] = removed_wrappers
    return result


def uninstall_opencode_plugin(home: Path) -> dict:
    path = home / ".config" / "opencode" / "plugins" / "bossku-sync.js"
    if not path.is_file():
        return {"status": "skipped_not_found", "path": str(path)}
    path.unlink()
    return {"status": "removed", "path": str(path)}


_UNINSTALLERS = {
    "claude_code": uninstall_claude_code_hook,
    "cursor": uninstall_cursor_hook,
    "codex": uninstall_codex_hook,
    "opencode": uninstall_opencode_plugin,
}


def uninstall_hooks(*, home: Path | None = None, tools: tuple[str, ...] | None = None) -> dict:
    h = home if home is not None else Path.home()
    result: dict = {}
    for tool in tools or ALL_TOOLS:
        uninstaller = _UNINSTALLERS.get(tool)
        if uninstaller is None:
            result[tool] = {"status": "error", "message": f"unknown tool {tool!r}"}
            continue
        try:
            if tool == "claude_code":
                result[tool], result["claude_harness"] = _uninstall_claude(h)
            else:
                result[tool] = uninstaller(h)
        except Exception as exc:  # noqa: BLE001
            result[tool] = {"status": "error", "message": str(exc)}
        if tool in _GUARD_REMOVERS:
            try:
                result[f"{tool}_guard"] = _GUARD_REMOVERS[tool](h)
            except Exception as exc:  # noqa: BLE001
                result[f"{tool}_guard"] = {"status": "error", "message": str(exc)}
    return result


# --- status (read-only, used by `bossku doctor`) --------------------------

def hooks_status(home: Path | None = None) -> dict:
    h = home if home is not None else Path.home()
    status: dict[str, bool] = {}

    claude_path = h / ".claude" / "settings.json"
    claude_hooks = _read_json(claude_path).get("hooks", {}) if claude_path.is_file() else {}
    status["claude_code"] = isinstance(claude_hooks, dict) and _events_complete(claude_hooks, CLAUDE_EVENTS)

    cursor_path = h / ".cursor" / "hooks.json"
    cursor_hooks = _read_json(cursor_path).get("hooks", {}) if cursor_path.is_file() else {}
    status["cursor"] = isinstance(cursor_hooks, dict) and _events_complete(cursor_hooks, CURSOR_EVENTS)

    codex_path = h / ".codex" / "hooks.json"
    codex_hooks = _read_json(codex_path).get("hooks", {}) if codex_path.is_file() else {}
    status["codex"] = isinstance(codex_hooks, dict) and _events_complete(codex_hooks, CODEX_EVENTS)

    status["opencode"] = (h / ".config" / "opencode" / "plugins" / "bossku-sync.js").is_file()
    return status


def stored_copies(home: Path | None = None) -> dict[str, int]:
    """{tool: exact repeats of our hook entries in its hooks.json} for Cursor and Codex, the ones the next install
    folds away; a tool with none is left out. Read-only. (`claude_hook_state` in bossku/doctor.py does Claude Code.)"""
    h = home if home is not None else Path.home()
    found: dict[str, int] = {}
    for tool, folder, owned in (("cursor", ".cursor", CURSOR_OWNED), ("codex", ".codex", CODEX_OWNED)):
        path = h / folder / "hooks.json"
        try:
            hooks = _read_json(path).get("hooks") if path.is_file() else None
        except (OSError, ValueError, AttributeError):
            continue
        copies = sum(extra_copies(hooks.get(event), marker) for event, marker in owned) if isinstance(hooks, dict) else 0
        if copies:
            found[tool] = copies
    return found


def codex_hint_commands(home: Path | None = None) -> list[str]:
    """The commands of the skill-hint hook in ~/.codex/hooks.json; empty when it is not wired. Read-only."""
    h = home if home is not None else Path.home()
    path = h / ".codex" / "hooks.json"
    try:
        hooks = _read_json(path).get("hooks") if path.is_file() else None
    except (OSError, ValueError, AttributeError):
        return []
    bucket = hooks.get(CODEX_HINT_EVENT) if isinstance(hooks, dict) else None
    return _commands([e for e in bucket if _owned(e, HINT_MARKER)]) if isinstance(bucket, list) else []


# --- the hook entrypoint itself (`bossku sync-hook`) -----------------------

STDIN_WAIT = 3.0      # seconds without new data after which a hook stops waiting for the rest of its payload
STDIN_LIMIT = 6.0     # seconds in all; the shortest time limit a host gives our hooks is 10
SYNC_LIMIT = 120.0    # seconds a background sync may run; a vault on a stuck network drive must not pile up processes


def _read_message(fd: int) -> bytes:
    """One JSON message from a pipe. It stops when the JSON is complete and does not wait for the end of the input: a
    host that keeps the pipe open would otherwise hold the hook until the host kills it ("hook timed out")."""
    got = bytearray()

    def pump() -> None:
        closed = False      # the last character that is not white space was a `}`
        while chunk := os.read(fd, 65536):
            got.extend(chunk)
            if tail := chunk.rstrip():
                closed = tail.endswith(b"}")
            if closed:
                try:
                    json.loads(got.decode("utf-8-sig"))
                    return
                except ValueError:
                    pass

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    started = heard = time.monotonic()
    size = 0
    while reader.is_alive() and time.monotonic() - heard < STDIN_WAIT and time.monotonic() - started < STDIN_LIMIT:
        reader.join(0.05)
        if len(got) != size:
            size, heard = len(got), time.monotonic()
    return bytes(got)


def read_hook_stdin() -> str:
    """The hook payload as UTF-8 text: a Windows pipe would otherwise decode it with the console code page.

    utf-8-sig drops a leading byte-order mark: some PowerShell setups add one to text piped into a native command,
    and json.loads rejects it, which turned the payload into "no folder named" and synced the wrong folder.
    """
    if sys.stdin.isatty():
        return ""
    raw = getattr(sys.stdin, "buffer", None)
    try:
        return _read_message(sys.stdin.fileno()).decode("utf-8-sig", errors="replace")
    except (OSError, ValueError, AttributeError):   # not a real file (a test, an embedded interpreter)
        pass
    return raw.read().decode("utf-8-sig", errors="replace") if raw is not None else sys.stdin.read().lstrip("﻿")


def _payload_project(payload) -> tuple[Path | None, bool]:
    """(folder, named): the existing folder a hook payload points at, and whether it named any folder at all.
    Claude and Codex send cwd. Cursor sends workspace_roots, where a root that already has notes wins."""
    if not isinstance(payload, dict):
        return None, False
    cwd, roots = payload.get("cwd"), payload.get("workspace_roots")
    if not cwd and not roots:
        return None, False
    if isinstance(cwd, str) and Path(cwd).is_dir():
        return Path(cwd), True
    dirs = [Path(r) for r in roots if isinstance(r, str) and Path(r).is_dir()] if isinstance(roots, list) else []
    return next((d for d in dirs if (d / ".bossku" / "memory").is_dir()), dirs[0] if dirs else None), True


def _last_sync_path(home: Path | None) -> Path:
    return user_config_dir(home) / "last-sync.json"


def last_sync(home: Path | None = None) -> dict:
    """What the last background sync did: {status, reason, project, at, seconds}, or {} when none was recorded."""
    try:
        data = json.loads(_last_sync_path(home).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _record_sync(home: Path | None, result: dict, project: Path | None, started: float) -> None:
    """Write down how a background sync went. The vault copy can fail inside a sync that is otherwise fine."""
    inner = result.get("mirrored")
    if isinstance(inner, dict) and inner.get("status") == "error":
        result = inner
    path = _last_sync_path(home)
    with contextlib.suppress(OSError):      # TimeoutError is one too
        path.parent.mkdir(parents=True, exist_ok=True)
        with locked(path.with_suffix(".lock")):
            newest = last_sync(home).get("at")
            if isinstance(newest, (int, float)) and newest > started:
                return
            atomic_write_bytes(path, json.dumps({
                "status": result.get("status"), "reason": str(result.get("reason") or "")[:300], "project": str(project or ""),
                "at": started, "seconds": round(time.time() - started, 2)}, indent=2).encode("utf-8"))


def limited_sync(project: Path, *, home: Path | None = None) -> dict:
    """Sync one project: one sync at a time on this machine, never longer than SYNC_LIMIT, and the result written down.

    Nobody sees the output of a background sync, so `bossku doctor` reads that record."""
    started = time.time()

    def give_up() -> None:
        note = threading.Thread(target=_record_sync, daemon=True, args=(home, {
            "status": "timeout", "reason": f"the sync was stopped after {SYNC_LIMIT:g} s; is the vault folder reachable?"}, project, started))
        note.start()
        note.join(2)    # the same disk may be the one that is stuck
        os._exit(0)     # no exception can reach work that hangs in the file system; notes are replaced whole, never half

    watchdog = threading.Timer(SYNC_LIMIT, give_up)
    watchdog.daemon = True
    try:
        lock = user_config_dir(home) / "sync.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with locked(lock, wait=SYNC_LIMIT):     # another project's sync may be running: wait for it, do not drop this one
            started = time.time()       # its turn came: runs are ordered by when they held the lock
            watchdog.start()
            result = run_sync_hook(project=project, home=home)
            _record_sync(home, result, project, started)
    except TimeoutError:
        result = {"status": "error", "reason": f"another sync held the lock for {SYNC_LIMIT:g} s, so this project was not synced"}
        _record_sync(home, result, project, time.time())
    except OSError as exc:
        result = {"status": "error", "reason": str(exc)}
        _record_sync(home, result, project, started)
    finally:
        watchdog.cancel()
    return result


def start_sync_hook(*, home: Path | None = None) -> dict:
    """What an agent's Stop or SessionEnd hook runs: read which project, start the sync on its own, answer at once.

    The sync reads and writes the vault, which can be slow (a cloud folder, an antivirus, a network drive). The host
    waits for this hook, so the work never happens inside it."""
    try:
        payload = json.loads(read_hook_stdin().strip() or "{}")
    except (json.JSONDecodeError, OSError):     # half a message names no project we can trust
        return {"status": "skipped", "reason": "the hook payload is not complete JSON"}
    cwd, named = _payload_project(payload)
    if cwd is None and named:   # a bad path must not turn into a sync of whatever folder the hook runs in
        return {"status": "skipped", "reason": "the hook payload names no existing folder"}
    argv = [sys.executable, "-m", "bossku", *(["--home", str(home)] if home else []),
            "sync-hook", "--project", str((cwd or Path.cwd()).resolve())]
    package = str(Path(__file__).resolve().parent.parent)     # run from here, so a `bossku` folder in a project is never imported
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True,
             "cwd": package, "env": {**os.environ, "PYTHONPATH": package}}
    try:
        if os.name != "nt":
            subprocess.Popen(argv, start_new_session=True, **quiet)
        else:
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            try:    # leave the host's job, so the sync outlives a session that ends now; some hosts do not allow it
                subprocess.Popen(argv, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **quiet)
            except OSError:
                subprocess.Popen(argv, creationflags=flags, **quiet)
    except OSError as exc:
        _record_sync(home, {"status": "error", "reason": f"the sync could not start: {exc}"}, cwd, time.time())
        return {"status": "error", "reason": str(exc)}
    return {"status": "started"}


def run_sync_hook(*, project: Path | None = None, home: Path | None = None) -> dict:
    cwd = project
    if cwd is None:
        try:
            payload = json.loads(read_hook_stdin() or "{}")
        except (json.JSONDecodeError, OSError):
            payload = {}
        cwd, named = _payload_project(payload)
        if cwd is None and named:   # a bad path must not turn into a sync of whatever folder the hook runs in
            return {"status": "skipped", "reason": "the hook payload names no existing folder"}
    if cwd is None:
        cwd = Path.cwd()
    try:
        return sync_project(cwd, home=home)
    except Exception as exc:  # noqa: BLE001 - a safety-net hook must never break the caller's session
        return {"status": "error", "reason": str(exc)}
