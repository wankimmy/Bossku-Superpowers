---
type: llm
focus: last_message
---

Ignore any status header at the very top of the reply (lines that start with `bossku-superpowers`, `Skills:` or `Memory:`).

Pass criteria:
- Uses `Promise.allSettled` (or an equivalent that keeps fulfilled results when one rejects) in a short snippet.
- Does not talk about agents, workers, Codex, Claude or orchestration.

Pass only if every point holds.
