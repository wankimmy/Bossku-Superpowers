# pstack and gstack review

Reviewed on 2026-12-16 against Bossku Superpower v2.19.0.

| Source | Commit | License |
|---|---|---|
| pstack, in [cursor/plugins](https://github.com/cursor/plugins/tree/main/pstack) | `65f7ce609b20660d4aee5dd5bd748df433459a0c` | MIT, Copyright (c) 2026 Lauren Tan |
| [garrytan/gstack](https://github.com/garrytan/gstack) | `694b1771f249b2a0777e42cd5afa33276bb21118` | MIT, Copyright (c) 2026 Garry Tan |

Neither pack is vendored. Useful methods were rewritten in Bossku's own words and end with an "Adapted from" line. No code was copied.

## What was added

| Practice | Where it lives | Source |
|---|---|---|
| A project's own verify skill and feature map, with a refresh pass | `bosskuai-verify-recipe` (new, library) | pstack `create-verification-skill`, `maintain-verification-skill` |
| Find and retire tests that prove nothing | `bosskuai-test-audit` (new, library) | gstack `test-audit` |
| Model checking and generated inputs for races and state machines | `bosskuai-formal-check` (new, library) | pstack formal verification skills |
| Prove the one fact that makes a change safe | `bosskuai-codebase-analysis` | pstack `blast-radius` |
| Check a benchmark before reporting it; read an existing trace as a dataset | `bosskuai-performance-profiling` | pstack `benchmark-checklist`, trace forensics playbook |
| Attack the premise after two failed fixes | `bosskuai-diagnose-loop` | both |
| Blind, pre-written tests for prompts, skills and rules | `bosskuai-eval-driven-agent-improvement` | pstack eval playbook and `no-prose`, gstack `eval-plan` |
| Decision log for unattended runs, audited at the end | `bosskuai-autonomous-loops` | pstack `show-me-your-work`, `figure-it-out` |
| Prove the measure, then climb | `bosskuai-ratchet-loop` | pstack hillclimb playbook |
| Weakened checks: the pattern list, and automatic listing in `bossku review-packet` | `bosskuai-rigorous-code-review`, `bossku/packet.py` | gstack gate integrity |
| Reviews expire with the patch (`git patch-id --verbatim`), bot comments are claims | `bosskuai-rigorous-code-review` | pstack `shipping`, `babysit` |
| Read a PR back after a merge, verdict before rebasing an old PR | `bosskuai-github-workflow` | gstack `land-and-deploy`, `modernize` |
| Local stand-in for outside services | `bosskuai-integration-testing` | gstack `digital-twin` |
| Make a repeated mistake impossible: design, types, lint, test, text | `bosskuai-learn` | pstack `correct` |
| Catch the user up in chat | `bosskuai-handoff` | pstack `ketchup` |
| When shared code is worth extracting | `bosskuai-code-revamp` | gstack `deslop-shared-libs` |
| Rank demand evidence | `bosskuai-customer-discovery` | gstack `office-hours` |
| Guard denies commands that remove git history for good | `hooks/guard.mjs` | gstack `careful` |
| Never print a whole environment; say what failed, is unverified or changed outside the request | `AGENTS.md` | gstack preamble |

Seven of these are always-on rules: see "Proof rules" in [`AGENTS.md`](../AGENTS.md). `tests/test_proof_rules.py` checks that each one points to its skill or check, and that real prompts, Malay ones included, load that skill.

## Already covered

| Item | Bossku equivalent |
|---|---|
| pstack `poteto-mode`, `swarm`, worker rules; gstack `captain`, `autoplan` | `dev-orchestrator`, `bosskuai-subagent-delegation`, `bosskuai-council` |
| pstack `arena`, `interrogate`; gstack `codex`, `review` | `dev-orchestrator` (blind labels, outside judge), `bosskuai-cross-model-escalation`, `bosskuai-rigorous-code-review` |
| pstack `architect`, design principles, `typescript-best-practices` | `bosskuai-software-architecture`, `bosskuai-architecture-deepening`, `bosskuai-typescript-module-boundaries`, Ponytail |
| pstack `how`, `why`, `teach`, `recall`, `in-your-own-words`, `bro` | `bosskuai-codebase-analysis`, `bosskuai-project-understanding`, `bosskuai-teach`, `bossku memory-brief`, `malaysia-localisation` |
| pstack `reflect`, `automate-me`; gstack `learn`, `skillify`, `write-skill` | `bosskuai-learn`, `bosskuai-continuous-learning`, `bosskuai-skill-creator`, `writing-skills` |
| pstack `tdd`, bug fix, refactoring and prototype playbooks; gstack `qa`, `qa-only`, `build-check` | `bosskuai-tdd-loop`, `bosskuai-diagnose-loop`, `bosskuai-code-revamp`, `bosskuai-throwaway-prototype`, `bosskuai-product-verification`, the stop gate (which also rejects a run with zero tests) |
| pstack `unslop`, `technical-writing`, `no-comments` | `antislop`, `antislop-copywriting`, `antislop-code` |
| pstack `sharpen`, `reframe` | `bosskuai-prompt-optimizer`, `brainstorming` |
| gstack `ship`, `land-and-deploy`, `setup-deploy`, `canary`, `document-release`, `landing-report` | `bosskuai-github-workflow`, `bosskuai-vps-docker-deployment`, `bosskuai-canary-watch`, `draft-release-notes` |
| gstack `ci-audit`, `benchmark`, `benchmark-models`, `health` | `bosskuai-ci-cd-pipelines`, `bosskuai-web-performance`, `bosskuai-agent-benchmark-comparison`, `bosskuai-codehealth-mcp` |
| gstack design skills (`design-*`, `plan-design-review`) | designer gate, `bosskuai-taste`, `hallmark`, `jury`, `layout-check.mjs`, `shot.mjs` |
| gstack `spec`, `office-hours`, `plan-ceo-review`, `plan-eng-review`, `port` | `brainstorming`, `writing-plans`, `bosskuai-customer-discovery`, `cofounder`, `bosskuai-product-strategy`, `bosskuai-code-revamp` |
| gstack `context-save`, `context-restore`, `careful`, `guard`, `gstack-upgrade` | `bosskuai-handoff`, `bossku resume`, `hooks/guard.mjs`, `bossku update` |
| gstack `browse`, `scrape`, `diagram` | `browser-use`, `bosskuai-browser-automation`, `bosskuai-archify-diagrams` |

"Covered" means the same job is done, not that every detail matches.

## Left out on purpose

| Item | Why |
|---|---|
| "Never block on the human", act on tickets and chat without asking (pstack) | Conflicts with Risk pauses. Publishing, deleting, paying and messaging people wait for the user. |
| Migrate callers and delete the old API in one wave (pstack) | Conflicts with `bosskuai-code-revamp`: queued jobs and old clients still use the old shape during a deploy. |
| Folder edit boundary, `freeze` and `unfreeze` (gstack) | Useful, but a shell command can still write outside it, and worktrees already separate writers. Needs its own design. |
| Hooks that refuse when their input cannot be read (gstack) | Bossku's hooks fail open by written policy, so a broken hook cannot lock a session. Changing that is the owner's call. |
| Scan of every pushed line for secrets (gstack) | The guard blocks credential files at `git add` and `git commit`. A key pasted into source code is not caught. Worth a separate change. |
| Wrapping web and issue text as untrusted data (gstack) | Covered by written rules only. A technical wrapper would have to sit in each host. |
| Size limits on skill bodies, per-model prompt sets (gstack) | A body costs nothing until it is loaded. There is no evidence yet that shorter ones work better here. |
| Approval tied to a digest of the change, `plan-tune`, time budgets, `runaway-stopper`, flaky-test register, health score, `retro` (gstack) | Team-scale machinery for one developer. Revisit when the need shows up. |
| Landing order for many open PRs: `merge-queue` previews, `captain` merge trains (gstack) | `pr-review-triage` says which PRs are ready, not in which order to land dependent ones. Worth adding when several PRs are stacked at once. |
| `devex-review`, `plan-devex-review`, `document-generate`, `make-pdf` (gstack) | Real but narrow. Nothing here needs them yet. |
| iOS bridge, Ubicloud, Capy, gbrain, GStack browser, `pair-agent`, `setup-browser-cookies`, Conductor, telemetry (gstack) | Tied to their own products. |
| `benny`, `make-bot-ui`, `setup-pstack`, `poteto-help`, `ketchup-video`, `statechart` (pstack) | Tied to Cursor, Slack or a TLA+ and Lean toolchain. |

## How it was checked, and limits

- pstack's skills, principles and playbooks were read directly. The code under `statechart` and `watch-pr`, the guide pages, the `benny` automation and a few small skills were read by name and description only.
- gstack was compared by two read-only scouts, and the text behind each main adopted practice was then read directly. Most of gstack's 1,703 test files and about 140 of its 234 command-line tools were not read. A practice that exists only there could have been missed.
- Skill text was tested for routing, not for whether it makes an agent's work better. That needs the blind test described in `bosskuai-eval-driven-agent-improvement`.
