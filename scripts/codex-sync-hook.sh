#!/usr/bin/env bash
# Managed by BosskuAI (`bossku hooks install`). Codex Stop/SessionEnd wrapper.
# Curated one-way Obsidian export, then continue JSON required by Codex Stop.
set -u
# bossku reads the payload itself: it stops when the JSON is complete, where `cat` would wait for the host to close the pipe.
run_sync() {
  if command -v bossku >/dev/null 2>&1; then bossku sync-hook; else python3 -m bossku sync-hook; fi
}
run_sync >/dev/null 2>&1 || true
printf '%s\n' '{"continue": true}'
