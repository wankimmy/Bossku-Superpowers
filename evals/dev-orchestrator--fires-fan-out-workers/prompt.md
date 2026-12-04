---
description: "A fan-out request for Orca workers on a refactor: the orchestrator picks models, effort and a cross-vendor reviewer."
tags: ["lean", "dev-orchestrator", "fires", "answer"]
max_turns: 12
timeout_seconds: 600
allowed_tools: ["Skill", "Read", "Glob", "Grep"]
---

fan out orca workers for this: rename our `UserAccount` model to `Member` across the backend, the frontend types and the tests, and fix one tricky race in the session refresh code. Plan the workers only (models, effort, review), don't run anything.
