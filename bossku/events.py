"""A small local log of what the hooks did, so a gate that blocks, a block the agent obeyed or a crashed hook can be seen.

The hooks are silent and fail open, so without a log nobody knows how often a gate fires or whether it works. Each hook
appends one line of JSON to `~/.bosskuai/events.jsonl` (or the file in `BOSSKU_EVENTS_FILE`). The Node hooks write the
same lines; this module is the writer for the Python hooks and the reader behind `bossku stats`.

An event holds metadata only: which hook, what it did, which rule. Never a prompt, a reply, a command line or a path.
A project is kept as a short hash of its folder, so two projects can be told apart and nothing else leaks.

Writing never raises: a logging problem must not break a hook. Set `BOSSKU_EVENTS=off` to write nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bossku.paths import user_config_dir

MAX_BYTES = 1_000_000   # past this the file is renamed to events.jsonl.1 and a new one is started
_OFF = {"off", "0", "false"}
_KINDS = ("verify", "security", "review")
_VERIFY_GATE_KINDS = _KINDS + ("paste", "rule")
_write_lock = threading.Lock()   # appends from threads of one process take turns (see log_event)


def events_path(home: Path | None = None) -> Path:
    env = os.environ.get("BOSSKU_EVENTS_FILE", "")
    return Path(env) if env else user_config_dir(home) / "events.jsonl"


def project_key(project: str | Path) -> str:
    """12 hex digits naming a folder. The Node hooks compute the same value from path.resolve, so no symlinks are
    resolved here: the same folder written with `\\` or `/`, with a trailing slash or in another case gives one key."""
    if not project:
        return ""
    norm = os.path.abspath(str(project)).replace("\\", "/").rstrip("/").lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def log_event(payload: dict, hook: str, event: str, *, home: Path | None = None, **extra) -> None:
    """Append one event. Does nothing without a session id in the payload (real hosts always send one; hand-made test
    payloads do not, which keeps test runs out of the real log) or when BOSSKU_EVENTS is off. Never raises."""
    try:
        if os.environ.get("BOSSKU_EVENTS", "").strip().lower() in _OFF:
            return
        session = payload.get("session_id") or payload.get("conversation_id")
        if not session:
            return
        now = datetime.now(timezone.utc)
        record = {"v": 1, "ts": now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z", "hook": hook,
                  "event": event, "session": str(session), "project": project_key(payload.get("cwd") or ""), **extra}
        line = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        path = events_path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        # ponytail: no bossku.filelock here. Its wait is up to 10 seconds, far over the 200 ms a hook can spare. Threads
        # take turns on _write_lock; two processes rely on one append call of one short line, and a rare clash on
        # Windows loses a line of a log, which costs less than a hook that waits.
        with _write_lock:
            try:
                if path.stat().st_size > MAX_BYTES:
                    os.replace(path, path.with_name(path.name + ".1"))
            except OSError:
                pass   # no file yet, or another hook rotated it first
            with open(path, "ab", buffering=0) as handle:
                handle.write(line)
    except Exception:   # noqa: BLE001 - the log must never break a hook
        return


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def read_events(home: Path | None = None, *, days: int = 7, project: str | Path | None = None,
                now: datetime | None = None) -> list[dict]:
    """Events of the last `days` days (all of them when days <= 0), oldest first, optionally for one project.
    Lines that are blank, not a JSON object or without a readable `ts` are skipped. A missing file gives []."""
    try:
        path = events_path(home)
        files = [path.with_name(path.name + ".1"), path]
        cutoff = None
        if days > 0:
            cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=timezone.utc)
        key = project_key(project) if project else None
        found: list[tuple[datetime, int, dict]] = []
        for file in files:
            try:
                text = file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for raw in text.splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    item = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(item, dict):
                    continue
                stamp = _parse_ts(item.get("ts"))
                if stamp is None or (cutoff is not None and stamp < cutoff):
                    continue
                if key is not None and item.get("project") != key:
                    continue
                found.append((stamp, len(found), item))
        found.sort(key=lambda row: (row[0], row[1]))   # the index keeps file order for equal timestamps
        return [row[2] for row in found]
    except Exception:   # noqa: BLE001
        return []


def _kinds(value: object, allowed: tuple[str, ...]) -> list[str] | None:
    """The known kinds in a list field, or None when the field is not a list."""
    return [k for k in value if k in allowed] if isinstance(value, list) else None


def summarize(events: list[dict]) -> dict:
    stop = {"turns_with_edits": 0, "passed": 0, "passed_on_statement": 0, "blocked": 0,
            "by_kind": dict.fromkeys(_KINDS, 0), "failed_check": 0, "empty_run": 0, "subagent_blocks": 0,
            "after_block": {"seen": 0, "met": 0, "still": dict.fromkeys(_KINDS, 0)}}
    verify = {"blocked": 0, "by_kind": dict.fromkeys(_VERIFY_GATE_KINDS, 0)}
    guard: dict = {"deny": 0, "ask": 0, "rules": {}}
    post = {"syntax": 0, "slop": 0, "warn": 0}
    learn = {"ask": 0}
    errors: dict[str, int] = {}
    error_rows: list[dict] = []
    stamps: list[str] = []
    for item in events:
        if not isinstance(item, dict):
            continue
        hook, name = item.get("hook"), item.get("event")
        if isinstance(item.get("ts"), str):
            stamps.append(item["ts"])
        if name == "error" and isinstance(hook, str):
            errors[hook] = errors.get(hook, 0) + 1
            message = item.get("message")
            error_rows.append({"ts": item.get("ts") if isinstance(item.get("ts"), str) else "", "hook": hook,
                               "message": message[:200] if isinstance(message, str) else ""})
        elif hook == "stop-gate":
            if name == "block":
                stop["blocked"] += 1
                for kind in _kinds(item.get("kinds"), _KINDS) or []:
                    stop["by_kind"][kind] += 1
                stop["failed_check"] += item.get("failed") is True
                stop["empty_run"] += item.get("empty") is True
                stop["subagent_blocks"] += item.get("subagent") is True
            elif name == "pass":
                stop["passed"] += 1
                stop["passed_on_statement"] += item.get("via") == "statement"
            elif name == "after-block":
                still = _kinds(item.get("still"), _KINDS)
                if still is not None:
                    stop["after_block"]["seen"] += 1
                    stop["after_block"]["met"] += not still
                    for kind in set(still):
                        stop["after_block"]["still"][kind] += 1
        elif hook == "verify-gate" and name == "block":
            verify["blocked"] += 1
            for kind in _kinds(item.get("kinds"), _VERIFY_GATE_KINDS) or []:
                verify["by_kind"][kind] += 1
        elif hook == "guard" and name in ("deny", "ask"):
            guard[name] += 1
            rule = item.get("rule")
            if isinstance(rule, str) and rule:
                guard["rules"][rule] = guard["rules"].get(rule, 0) + 1
        elif hook == "post-edit" and name in post:
            post[name] += 1
        elif hook == "learn-gate" and name == "ask":
            learn["ask"] += 1
    stop["turns_with_edits"] = stop["passed"] + stop["blocked"]
    guard["rules"] = dict(sorted(guard["rules"].items(), key=lambda row: -row[1]))
    error_rows.sort(key=lambda row: row["ts"], reverse=True)
    return {"events": len(events), "first": min(stamps) if stamps else None, "last": max(stamps) if stamps else None,
            "stop_gate": stop, "verify_gate": verify, "guard": guard, "post_edit": post, "learn_gate": learn,
            "errors": errors, "last_errors": error_rows[:5]}


def _pct(part: int, whole: int) -> str:
    """A percentage only when the whole is big enough (5 or more) to mean something."""
    return f" ({round(100 * part / whole)}%)" if whole >= 5 else ""


def _kind_list(counts: dict) -> str:
    return ", ".join(f"{k} {n}" for k, n in counts.items() if n) or "none"


def render(summary: dict, days: int = 7, home: Path | None = None) -> str:
    window = f"last {days} days" if days > 0 else "all time"
    if not summary.get("events"):
        return (f"No hook events in the {window}. Nothing is logged when BOSSKU_EVENTS=off. "
                f"The log file is {events_path(home)}.")
    lines = [f"Hook events, {window}: {summary['events']} ({summary['first']} to {summary['last']})."]
    stop = summary["stop_gate"]
    if stop["turns_with_edits"] or stop["after_block"]["seen"]:
        turns, blocked, ab = stop["turns_with_edits"], stop["blocked"], stop["after_block"]
        lines += ["", "Stop gate",
                  f"- Turns that changed code: {turns}.",
                  f"- Sent back: {blocked}{_pct(blocked, turns)}. For: {_kind_list(stop['by_kind'])}.",
                  f"- Did what was asked on the next stop: {ab['met']} of {ab['seen']} seen{_pct(ab['met'], ab['seen'])}."]
        if ab["seen"] - ab["met"]:
            lines.append(f"- Still unmet on the next stop: {_kind_list(ab['still'])}.")
        lines += [f"- Let through on a \"not verified\" statement: {stop['passed_on_statement']} "
                  f"of {stop['passed']} passed{_pct(stop['passed_on_statement'], stop['passed'])}.",
                  f"- Blocks for a failed check: {stop['failed_check']}. For a check that ran no tests: "
                  f"{stop['empty_run']}.",
                  f"- Blocks inside a subagent: {stop['subagent_blocks']}."]
    verify = summary["verify_gate"]
    if verify["blocked"]:
        lines += ["", "Verify gate", f"- Blocked: {verify['blocked']}. For: {_kind_list(verify['by_kind'])}."]
    guard = summary["guard"]
    if guard["deny"] or guard["ask"]:
        lines += ["", "Guard", f"- Denied: {guard['deny']}. Asked: {guard['ask']}."]
        lines += [f"- {rule}: {count}" for rule, count in list(guard["rules"].items())[:5]]
    post = summary["post_edit"]
    if any(post.values()):
        lines += ["", "After each edit",
                  f"- Syntax problems: {post['syntax']}. Slop: {post['slop']}. Warnings: {post['warn']}."]
    if summary["learn_gate"]["ask"]:
        lines += ["", "Learn gate", f"- Asked to save a lesson: {summary['learn_gate']['ask']}."]
    if summary["errors"]:
        lines += ["", "Hook errors (a hook crashed and let the work go on)"]
        lines += [f"- {hook}: {count}" for hook, count in summary["errors"].items()]
        lines += [f"- {row['ts']} {row['hook']}: {row['message']}" for row in summary["last_errors"]]
    return "\n".join(lines)


def recent_errors(home: Path | None = None, days: int = 7) -> int:
    return sum(1 for item in read_events(home, days=days) if item.get("event") == "error")
