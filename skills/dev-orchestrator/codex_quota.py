"""Print Codex usage from recent local session logs. Read-only, no network."""

import json
import math
import re
import time
from pathlib import Path


def window_summary(name, window):
    if not isinstance(window, dict):
        return None
    values = [window.get(key) for key in ("used_percent", "window_minutes", "resets_at")]
    if any(type(value) not in (int, float) for value in values):
        return None
    try:
        used, minutes, reset = map(float, values)
    except OverflowError:
        return None
    if not all(map(math.isfinite, (used, minutes, reset))):
        return None
    hours = max(0, (reset - time.time()) / 3600)
    return f"codex {name}: {used:.0f}% used of {minutes // 60:g}h window, resets in {hours:.0f}h"


def short_label(value):
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value):
        return value
    return None


def usage_summary(line):
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        return []
    payload = record.get("payload") if isinstance(record, dict) else None
    limits = payload.get("rate_limits") if isinstance(payload, dict) else None
    if not isinstance(limits, dict):
        return []

    lines = []
    for name in ("primary", "secondary"):
        if summary := window_summary(name, limits.get(name)):
            lines.append(summary)
    limit = short_label(limits.get("rate_limit_reached_type"))
    if lines or limit:
        plan = short_label(limits.get("plan_type"))
        lines.append(f"plan: {plan} | limit hit: {limit}")
    return lines


def latest_usage(sessions):
    files = []
    for path in sessions.rglob("*.jsonl"):
        try:
            files.append((path.stat().st_mtime, path))
        except OSError:
            continue

    for _, path in sorted(files, reverse=True)[:5]:
        latest = []
        try:
            with path.open(encoding="utf-8", errors="ignore") as log:
                for line in log:
                    if '"rate_limits"' in line and (summary := usage_summary(line)):
                        latest = summary
        except OSError:
            continue
        if latest:
            return latest
    return []


if __name__ == "__main__":
    usage = latest_usage(Path.home() / ".codex" / "sessions")
    print("\n".join(usage) if usage else "codex: no usage data yet")
