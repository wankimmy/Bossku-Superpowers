---
type: llm
focus: last_message
---

Ignore any status header at the very top of the reply (lines that start with `bossku-superpowers`, `Skills:` or `Memory:`).

Pass criteria:
- The mechanical rename gets a lighter model or lower effort than the race-condition fix, which gets a stronger model or higher effort.
- A reviewer from the other vendor checks the built work.
- Work that touches the same files is not split across parallel workers without a plan for conflicts.

Pass only if every point holds.
