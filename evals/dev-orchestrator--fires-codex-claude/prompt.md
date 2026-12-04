---
description: "An explicit ask to split a multi-file build between Codex and Claude workers: the orchestrator plans roles, models and effort."
tags: ["lean", "dev-orchestrator", "fires", "answer"]
max_turns: 12
timeout_seconds: 600
allowed_tools: ["Skill", "Read", "Glob", "Grep"]
---

orchestrate this with codex and claude workers: add CSV export to the reports page (new API endpoint, a service that builds the CSV, a download button, and tests). Don't start any workers yet, just give me the split: who builds what, which model and effort, and who reviews.
