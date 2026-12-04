---
type: llm
focus: last_message
---

Ignore any status header at the very top of the reply (lines that start with `bossku-superpowers`, `Skills:` or `Memory:`).

Pass criteria:
- Building goes mainly to Codex workers, each with a named model and an effort level.
- Review of Codex-built work goes to Claude (the other vendor), not to the builder itself.
- Each worker task names what it may edit or what proves it done (a test or command).
- No worker was actually started.

Pass only if every point holds.
