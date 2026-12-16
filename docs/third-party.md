# Third-party skill packs

Bossku Superpower vendors Agent Skills from these open-source upstream projects. Provenance is tracked in [`skills/vendored.json`](../skills/vendored.json).

| Pack | Upstream | License | Copyright |
|---|---|---|---|
| marketingskills | [coreyhaines31/marketingskills](https://github.com/coreyhaines31/marketingskills) | MIT | Copyright (c) 2025 Corey Haines |
| superpowers | [obra/superpowers](https://github.com/obra/superpowers) | MIT | Copyright (c) 2025 Jesse Vincent |
| hallmark | [Nutlope/hallmark](https://github.com/Nutlope/hallmark) | MIT | Copyright (c) 2026 Hallmark contributors |
| astryx | [meta/astryx](https://github.com/meta/astryx) | MIT | Copyright (c) 2026 Meta Platforms, Inc. |
| hairline | [lucasmarkes/hairline](https://github.com/lucasmarkes/hairline) | MIT | Copyright (c) 2026 Lucas Marques |
| unslop | [heydamir/unslop](https://github.com/heydamir/unslop) | CC BY 4.0 | unslop by Damir Sokolovsky ([@heydamir](https://x.com/heydamir)) |
| magic-mcp | [21st-dev/magic-mcp](https://github.com/21st-dev/magic-mcp) | ISC | Copyright (c) 2026 21st.dev |
| browser-use | [browser-use/browser-use](https://github.com/browser-use/browser-use) | MIT | Copyright (c) 2024 Gregor Zunic |
| graphify | [Graphify-Labs/graphify](https://github.com/Graphify-Labs/graphify) | MIT | Copyright (c) 2026 Safi Shamsi |
| markitdown | [microsoft/markitdown](https://github.com/microsoft/markitdown) | MIT | Copyright (c) Microsoft Corporation |
| loop-engineering | [cobusgreyling/loop-engineering](https://github.com/cobusgreyling/loop-engineering) | MIT | Copyright (c) 2026 Cobus Greyling and contributors |
| taste-skill | [Leonxlnx/taste-skill](https://github.com/Leonxlnx/taste-skill) | MIT | Copyright (c) 2026 Leonxlnx |
| scroll-world | [oso95/scroll-world](https://github.com/oso95/scroll-world) | MIT | Copyright (c) 2026 cyw |
| dcg | [Dicklesworthstone/destructive_command_guard](https://github.com/Dicklesworthstone/destructive_command_guard) | MIT with OpenAI/Anthropic rider | Copyright (c) 2026 Jeffrey Emanuel |
| emil-skills | [emilkowalski/skills](https://github.com/emilkowalski/skills) | MIT | Copyright (c) 2026 Emil Kowalski |
| graft | [NanoNets/Graft](https://github.com/NanoNets/Graft) | MIT | Copyright (c) 2026 Context Graph Engine contributors |
| i-have-adhd | [ayghri/i-have-adhd](https://github.com/ayghri/i-have-adhd) | MIT | Copyright (c) 2026 Ayoub Ghriss |
| ecc | [affaan-m/ECC](https://github.com/affaan-m/ECC) | MIT | Copyright (c) 2026 Affaan Mustafa |
| antislop | [miqdadbadjuber/anti-slop](https://github.com/miqdadbadjuber/anti-slop) | MIT | Copyright (c) anti-slop contributors |
| anatomy | [wheresryan22/anatomy](https://github.com/wheresryan22/anatomy) | MIT | Copyright (c) 2026 Ryan |
| logo-design | [kaankiziltug/logo-design-skill](https://github.com/kaankiziltug/logo-design-skill) | MIT (reference logos excluded, see below) | Copyright (c) 2026 kaankiziltug |
| awwwards-web-design | [owenisas/awwwards-web-design](https://github.com/owenisas/awwwards-web-design) | MIT | Copyright (c) 2026 owenisas |
| awwwards-jury | [juliobsz/skills](https://github.com/juliobsz/skills) | MIT | Copyright (c) 2026 Julio (juliobsz) |
| mengto | [MengTo/Skills](https://github.com/MengTo/Skills) | MIT (vendored GSAP/Three runtimes and demo media not bundled) | Copyright (c) 2026 Meng To |
| security-audit | [cloudflare/security-audit-skill](https://github.com/cloudflare/security-audit-skill) | MIT | Copyright (c) 2025-2026 Cloudflare, Inc. |
| opendataloader-pdf | [opendataloader-project/opendataloader-pdf](https://github.com/opendataloader-project/opendataloader-pdf) | Apache-2.0 | Copyright 2025-2026 Hancom, Inc. (upstream NOTICE; [LICENSE](third-party-licenses/opendataloader-pdf-LICENSE.txt) and [NOTICE](third-party-licenses/opendataloader-pdf-NOTICE.txt) kept here) |
| moli | [lexmount/moli](https://github.com/lexmount/moli) | MIT OR Apache-2.0 (used under MIT) | Copyright (c) 2026 Moli contributors ([MIT text](third-party-licenses/moli-LICENSE-MIT.txt), [Apache text](third-party-licenses/moli-LICENSE-APACHE.txt)) |
| greptile (adapted, first-party) | [greptileai/skills](https://github.com/greptileai/skills) | MIT | Copyright (c) 2026 Greptile AI |
| agency-agents (adapted, first-party) | [msitarzewski/agency-agents](https://github.com/msitarzewski/agency-agents) | MIT | Copyright (c) 2025 AgentLand Contributors |
| mattpocock/skills (adapted, first-party) | [mattpocock/skills](https://github.com/mattpocock/skills) | MIT | Copyright (c) 2026 Matt Pocock |
| autoharness (adapted, first-party) | [tigerless-labs/autoharness](https://github.com/tigerless-labs/autoharness) | MIT | Copyright (c) 2026 ryan |
| pstack (adapted, first-party) | [cursor/plugins](https://github.com/cursor/plugins/tree/main/pstack) | MIT | Copyright (c) 2026 Lauren Tan |
| gstack (adapted, first-party) | [garrytan/gstack](https://github.com/garrytan/gstack) | MIT | Copyright (c) 2026 Garry Tan |

`moli` vendors the upstream `moli-webfetch` and `moli-cdp-server` skills (the Rust browser itself is not bundled). One local deviation to re-apply on any re-vendor: step 1 of both `SKILL.md` files told the agent to install Moli by piping a remote installer script into a shell; it now says to stop, show the user the install instructions, and continue only after they have installed it or explicitly asked for the installer to be run (the binaries are unsigned and the installer has no checksum check). `moli-websearch` is deliberately not vendored (listed under `excluded`): its references tell the agent to scrape public API keys from third-party frontends and to switch search engines after a CAPTCHA.

`superpowers` has one local addition to re-apply on any re-vendor: `verification-before-completion/SKILL.md` has a section "Match Evidence to the Intended Outcome" (a build or test run supports only the behaviour it covers; for documentation and agent instructions, check how the consumer discovers and loads them; keep local runs, external CI and assumptions apart) and two extra rows in the "Common Failures" table. The upstream text is otherwise unchanged. The 2026-10-12 sync (version 7.0.0, which adds `diagnosing-superpowers`) was copied from a local snapshot of the upstream repository, not fetched from GitHub.

`ecc`, `emil-skills` and `mengto` local additions to re-apply on any re-vendor (user rules, 2026-10-30): a "Bossku additions" section at the end of `python-patterns`, `python-testing`, `vue-patterns`, `mysql-patterns`, `database-migrations`, `error-handling`, `e2e-testing` (ecc), `write-swift` (emil-skills), and `gsap`, `threejs` and `tailwindcss` (mengto, library-only), covering the checks each skill needs, such as where to read the installed and latest versions, production-shaped data and type traps, and failure handling for external calls, and a pointer to `references/checklists/engineering-quality-bar.md`. The upstream text above each section is unchanged.

`superpowers` second local addition (2026-10-30, user rule): `systematic-debugging/SKILL.md` ends with a "Bossku additions" section that points to the shared bar, `references/checklists/engineering-quality-bar.md` section 9 (map the whole surface, measure on a masked production data copy, keep a coverage table, do not hand the digging back). Re-apply it on any re-vendor.

Adapted first-party skills also gained quality-bar lines on 2026-10-30 (user rules): the ECC-adaptation wrappers in `library/` (in their tool-versions bullet and "Done when"), the agency-agents and Matt Pocock rewrites, and the skills with "Adapted in part from ECC" methods. Each now names where its stack's installed and latest versions are read, its own type, race, data and deploy checks, and points to `references/checklists/engineering-quality-bar.md`. These lines are first-party text: a re-adapt must keep them. Vendored engineering skills without a "Bossku additions" section reach the bar through the first-party skills that load them, such as `bosskuai-engineering-delivery` and `bosskuai-tdd-loop`.

`agency-agents` and `mattpocock/skills` are not vendored: on 2026-10-12 their methods were rewritten as five new first-party skills (`bosskuai-data-pipelines`, `bosskuai-desktop-apps`, `bosskuai-rag-pipelines`, `bosskuai-realtime-collaboration`, `bosskuai-search-relevance`) and short additions to 28 existing first-party skills, each ending with an "Adapted from ..." line. On 2026-10-13 the remaining 137 useful niche workflows from the same audit (GIS, game engines, healthcare and legal operations, China platforms, finance operations and more) were added the same way as library-only skills, with a not-professional-advice guardrail on every regulated domain. Persona text, invented metrics and passages the source credits to others (`pr/CREDITS.md`) were left out. The decisions and source quotes are in [`local-pack-audit-skills-agency.md`](superpowers/plans/local-pack-audit-skills-agency.md); the snapshot was local, not fetched from GitHub.

`markitdown` is a thin Bossku-authored skill that documents the upstream CLI; the Microsoft package is not bundled.

`graphify` upstream no longer keeps a static `SKILL.md` in its repo: the skill is rendered per host by `graphify install`. Bossku Superpower vendors the cross-framework Agent-Skills variant (`graphify/graphify/skill-agents.md`) plus its `skills/agents/references/` sidecar. Re-vendor from those two paths, not from a `skills/` folder.

`ecc` is a curated subset (10 of ~280 skills) chosen to fill gaps in the Bossku library - MySQL/MariaDB, migrations, error handling, MCP servers, Playwright, WCAG 2.2, ADRs, Vue 3, Python, pytest. Each is a single self-contained `SKILL.md` with no ECC-only tooling references; the many agent-stack ECC skills were already ported earlier as `bosskuai-*` skills. On 2026-10-12, 173 more ECC skills (niche stacks such as C++, Rust, GIS, scientific databases and network operations) were added as library-only `bosskuai-*` wrappers listed in `skills/library-only.json` (they live in `library/`, which no plugin lists): each `SKILL.md` is a short Bossku workflow that points to the complete upstream skill and its sidecar files, kept unchanged with the MIT licence under `references/upstream/`, and `SOURCE.json` records the source path and SHA-256. They came from a local snapshot, not GitHub; their scripts are reference only and were not run. On 2026-10-13 newer ECC methods that Bossku's earlier ports lacked were appended to 51 first-party skills, each addition ending with an "Adapted in part from ECC skills/..." line; the 11 vendored skills the stocktake also named were left for a re-vendor. The six `orch-*` wrappers were later retired into aliases (`skills/aliases.json`): they hand each phase to ECC commands and agents that Bossku does not ship (`/feature-dev`, `/plan`, `/code-review`, `/build-fix`, `/refactor-clean`, `/gan-build`), and Bossku's own planner, executor and auditor chain with `bosskuai-engineering-delivery`, `bosskuai-diagnose-loop`, `bosskuai-code-revamp` and `bosskuai-rapid-prototype` covers the same phases.

`graft` vendors the upstream `SKILL.md` body verbatim; the CLI itself is not bundled (`npm install -g @nanonets/graft`, then `graft build` per repo). One local deviation: the frontmatter `description` was rewritten to state the `graft/`-index precondition, because upstream ships inside an already-indexed repo and asserts it flatly. Re-apply that edit on the next re-vendor.

`dcg` is a thin Bossku skill that documents the upstream Destructive Command Guard CLI/hooks; the Rust binary is not bundled. Upstream license is MIT **with an OpenAI/Anthropic rider** — read the upstream `LICENSE` before redistributing the binary or derivative works.

`antislop` vendors the upstream six-skill suite unchanged. Bossku adds routing metadata in its generated index rather than rewriting the vendored skill text.

`unslop` is CC BY 4.0. Keep the attribution and include `unslop by @heydamir` in story videos. `21st-ui` requires the 21st MCP server and the owner's API key, both set up separately. `astryx` requires `@astryxdesign/cli`. The Hairline scripts require Node, and `look.mjs` installs `playwright-core` on first use. Hallmark moved from `togethercomputer/hallmark` to `Nutlope/hallmark`. Hallmark v2 uses its own theme files, so the vendored `site/css/tokens.css` is unused by this version and `site/` is kept for now.

`greptile` is not a vendored pack: `bosskuai-greptile-review-loop` and `bosskuai-pr-check` are first-party adaptations of `greptileai/skills`, kept under the upstream MIT notice above. Local deviations to re-apply on any resync: `git add` scoped to the files changed for the comments, a test and lint gate plus one ask before the first push, only Greptile-bot threads resolved without a code change (never a human reviewer's), bounded polling loops, paginated inline comments, and no `p4 review` commands (they do not list or mark reviews), and `allowed-tools` limited to read-only `git`, `gh`, `glab` and `p4` commands (`p4 client -o` only) plus `git add` and `git commit`, so a push, merge or shelve goes through the normal permission prompt. `gh api` and `glab api` are not pre-approved either: one API call can merge a pull request or move a branch, so every API call, reads included, gets the normal prompt. Local additions from 2026-10-30 (user rules) to re-apply too: `bosskuai-greptile-review-loop` ends only with CI green on the head, re-reads the whole diff each round, treats a real bug or a High or Critical finding as actionable, and points to the shared quality bar; `bosskuai-pr-check` reads the whole diff, treats a red or pending check as not clear, checks the description and the linked issue against the diff, checks screenshots for visual changes state by state (a confusing or wrong-for-the-state message is a must-fix), flags agent working files that do not belong in the PR, and points to the shared quality bar.

Deliberately not vendored (recorded under `excluded` in `skills/vendored.json` so a re-vendor leaves them out): `taste-skill-v1`, `gpt-tasteskill`, and `stitch-skill` from the taste-skill pack, and `x402` from browser-use: it prints generated wallet keys and spends from a crypto wallet. It used to stay in `skills/` with `bossku install` skipping it, but the plugin manifests list every folder in `skills/`, so it is no longer shipped at all. The vendored `browser-use` skill still offers, after a real "insufficient credits" error, to install `x402` from upstream with `npx skills add`; it asks the user first, and that upstream text is left as it is.

`taste-skill` and `loop-engineering` local deviations to re-apply on any resync: the seven taste-skill skills whose `name` differed from their folder (`soft-skill` was `high-end-visual-design`, `minimalist-skill` was `minimalist-ui`, `brutalist-skill` was `industrial-brutalist-ui`, `redesign-skill` was `redesign-existing-projects`, `taste-skill` was `design-taste-frontend`, `image-to-code-skill` was `image-to-code`, `output-skill` was `full-output-enforcement`) now use the folder name, which the Agent Skills spec, Cursor and OpenCode require; and the loop-engineering skills use Claude Code's `user-invocable` key instead of `user_invocable`. `bossku validate` checks both.

`scroll-world` local deviation to re-apply on any resync: its `allowed-tools` drops the blanket `Bash` grant and pre-approves only `higgsfield workspace`, `higgsfield model`, `ffmpeg`, `ffprobe` and `mkdir`, so `higgsfield generate` (it spends credits) asks first. `bossku validate` rejects a blanket shell grant or a catch-all for a CLI that can push, publish or deploy, in any skill.

Support files that vendored skills link at the repo root are vendored at those paths and installed next to the skill folders: `tools/integrations/` (six marketingskills integration guides that `link-building` links) and `docs/capability-surface-selection.md` (ECC, linked from `mcp-server-patterns`).

`opendataloader-pdf` vendors the complete upstream `skills/odl-pdf/` bundle unchanged. Its maintenance-only sibling is intentionally excluded, and the optional OpenDataLoader runtime is not installed automatically.

## Studied tools and optional runtimes (not bundled)

These projects informed Bossku Superpower's own skills or are offered as opt-in tools through `bossku tools`. No upstream source text is copied unless a row says so; the notices are recorded so that the record stays accurate if text is ever adopted.

| Project | Upstream | License | Copyright | How it is used |
|---|---|---|---|---|
| e2e | [tester-army/e2e](https://github.com/tester-army/e2e) | Apache-2.0 | Copyright 2026 TesterArmy, Inc. (NOTICE: "includes software developed at TesterArmy, Inc.") | `bosskuai-agentic-e2e` is written in our own words from a read of the upstream docs (no code is copied); `npx e2e init` is an opt-in per-project step. Its CLI sends telemetry unless `npx e2e telemetry disable` or `E2E_TELEMETRY_DISABLED=1`. |
| cypress | [cypress-io/cypress](https://github.com/cypress-io/cypress) | MIT | Copyright (c) 2023 Cypress.io | `bosskuai-cypress` is written in our own words from the official Cypress docs, which the skill cites; no code or text is copied. `bossku tools install cypress` is an opt-in per-project npm install. Cypress sends crash reports (exception data) to `api.cypress.io` unless `CYPRESS_CRASH_REPORTS=0` is set ([advanced installation](https://docs.cypress.io/app/references/advanced-installation), "Privacy and messaging"); its separate OpenTelemetry telemetry is off by default (`packages/telemetry/README.md` on the develop branch). |
| headroom | [headroomlabs-ai/headroom](https://github.com/headroomlabs-ai/headroom) | Apache-2.0 | Copyright 2025 Headroom Contributors | `headroom-ai` is an opt-in pip install, never run automatically. It sends an anonymous usage beacon unless `HEADROOM_BEACON=off` or `DO_NOT_TRACK=1`. |
| archify | [tt-a1i/archify](https://github.com/tt-a1i/archify) | MIT | Copyright (c) 2026 tt-a1i (Archify); Copyright (c) 2025 Cocoon AI | `bosskuai-archify-diagrams` documents the upstream CLI; the runtime is not bundled. Its update check contacts a GitHub Pages URL by default. |
| hindsight | [vectorize-io/hindsight](https://github.com/vectorize-io/hindsight) | MIT | Copyright (c) 2025 Vectorize AI, Inc. | `bosskuai-hindsight-memory` is first-party; the CLI is an opt-in install. |
| claude-code-best-practice | [shanraisshan/claude-code-best-practice](https://github.com/shanraisshan/claude-code-best-practice) | MIT | Copyright (c) 2025-2026 Shayan Rais | Reviewed in [claude-practices-review.md](claude-practices-review.md); nothing is copied. |

License texts are kept in [`third-party-licenses/`](third-party-licenses/): one shared MIT notice that lists the copyright line of every MIT-licensed pack above ([`MIT-packs.txt`](third-party-licenses/MIT-packs.txt)), the MIT and Apache-2.0 texts for moli, and the LICENSE and NOTICE of OpenDataLoader PDF. Packs that were only studied (archify, hindsight, claude-code-best-practice) are not copied, so they have no notice here.

## Known risks handled by first-party rules

Some vendored passages recommend pressure tactics with no truth condition. They stay as upstream wrote them (lines checked in the files on 2026-11-17):

- `churn-prevention` line 131 (time-limit the offer, "expires when you leave this page") and line 315 (pause in 3 days, no check that the pause is real).
- `marketing-psychology` line 169 (pre-select the plan; opt-out beats opt-in).
- `popups` line 130 (deadline creates urgency) and line 405 (countdown timers).
- `onboarding` line 45 (a step pre-completed for the user) and `onboarding/references/experiments.md` lines 133 and 135 (streaks, rewards, no safeguard).

AGENTS.md "Engagement ethics" and [the engagement ethics checklist](../references/checklists/engagement-ethics-checklist.md) win over these passages. Use them only when the deadline, stock or progress is real, nothing is pre-ticked, and a streak is never punished.

## Benchmark data

The coding benchmark uses the public [HumanEval](https://github.com/openai/human-eval) problem set (MIT, Copyright (c) OpenAI) from `benchmarks/datasets/HumanEval.jsonl.gz` (sha256 `b796127e635a67f93fb35c04f4cb03cf06f38c8072ee7cee8833d7bee06979ef`, 164 problems). The hidden-test tasks in `benchmarks/tasks/` were written for this repository.

## Review cadence

Models improve faster than vendored prompt text does, so packs are reviewed on a
rolling window rather than only when something breaks. `skills/vendored.json` records
`provenance.<pack>.last_synced` and a shared `review_days` (default 180).

```bash
python -m bossku skills stocktake            # age every pack against the window
python -m bossku skills stocktake --strict   # exit 1 when a pack is overdue (CI)
```

`bossku validate` prints a warning for overdue packs but stays green - a pack going
stale is a prompt to review, not a broken repo. Missing provenance *is* a hard error.

To refresh a pack: re-copy from upstream, re-run `bossku skills index`, then set
`last_synced` to today in `skills/vendored.json`.

Adapted sources age the same way. `adapted` in `skills/vendored.json` names each upstream whose text lives in
first-party skills (the ECC wrappers and their `SOURCE.json` files, the ECC methods and agency-agents and
mattpocock/skills rewrites found by their "Adapted from" marker, and the two greptile skills). A re-vendor never
touches them, so the stocktake lists them with `KIND adapted`: compare those skills with upstream, port what
changed, then set that entry's `last_synced`. `bossku validate` fails when an entry has no upstream or date, or
matches no skill.

These dates are recorded syncs, not a live upstream check - the tool reports that a
pack is due for review, never that upstream actually changed.

`anatomy` is vendored without the built example pages (`examples/*/*.html`, about 8 MB); `node examples/<name>/build.mjs` writes them again. Upstream repo files (README, CHANGELOG, contributing docs, CI, `evals/`) are left out. The 2026-10-13 sync was copied from a local clone at upstream commit 454a0ef.

`logo-design` is vendored without its reference logo library (`assets/library/svg/`, 1,432 trademarked logos, about 12 MB) and `gallery.html`; the MIT licence does not cover those logos (upstream `TRADEMARKS.md`). `catalog.json`, `classifications.json` and `stats.json` are kept, so `search_library.py`, `svg_audit.py` and the scripts that need no reference files work. Options that read reference files (`--refs`, `--refs-industry`, `--format paths`) need the SVGs: copy upstream `library/logo-design/assets/library/svg/` into the skill's `assets/library/svg/` (ignored by git here). Upstream repo files (README, TRADEMARKS, CI, `evals/`, `tools/`, `docs/images/`, `.claude-plugin/`) are left out. The 2026-10-14 sync was copied from a local clone at upstream commit 0ecf52e.

`awwwards-web-design` is vendored with its references, recipes, `data/` evidence (the repo's `data/` ignore rule is lifted for it in `.gitignore`) and `scripts/site_probe.py` for audit mode. Its four crawler scripts are left out (`awwwards_corpus.py`, `font_census.py`, `element_frames.py`, `gather_evidence.py`): they crawl awwwards.com and every winning site with a spoofed browser user agent, so its Refresh mode does not run here. Upstream `NOTICE.md` is kept in the skill folder (the data is measurements of third-party sites; Awwwards and the named brands belong to their owners). Upstream repo files (README, CHANGELOG, CI, `docs/`, `.claude-plugin/`) are left out. The 2026-10-21 sync was copied from a local clone at upstream commit 4546147.

`awwwards-jury` vendors `awwwards` and `jury` whole; the upstream `tests/` fixtures (Next.js and Astro sample apps) and repo files are left out. Both skills install Playwright and axe-core only when the user runs them, `jury` into `~/.cache/jury`, never into the reviewed project; deploys in `awwwards` `references/ship.md` wait for the user's confirmation. The 2026-10-21 sync was copied from a local clone at upstream commit ea8f145.

`mengto` vendors 114 of the 177 upstream skills as text only (SKILL.md, REFERENCES.md, PROMPT.md, `references/`, `scripts/`, `agents/openai.yaml`), all library-only: `web-design` (90 of 92), `ui` (3), `3d` (16), `media` (2) and three `codex` skills (`optimize-web-animations`, `stitched-full-page-capture`, `audit-reference-originality`). Preview images, fonts and the vendored GSAP, Three and Tailwind runtimes (about 130 MB) are left out. The demo pages, prompts and `assets/` code that a `SKILL.md` links to are vendored as text (25 files from upstream commit a45892d, whose `SKILL.md` files match the vendored ones), except three single-file demos of 233 KB to 1.7 MB (`3d-ultra-realistic-water`, `3d-underwater-god-rays`, `build-threejs-scroll-worlds`), which are a short `demo/index.html` that links the upstream copy, so every link in those skills resolves. Left out on purpose: the `game-development` and `game-combat` skills (not web design), `illustration` (the house rule bans model-drawn illustration), `workflow` (`workflow-ship-change` treats push and publish as standing authorizations, against this repo's risk pauses), and the remaining `codex` skills (Meng To's own X, voice and publishing workflows), and `landing-page` and `pricing-page` (their generic ids outranked the house rule on every landing or pricing page prompt, and `bosskuai-taste` with marketingskills `page-cro`, `copywriting` and `pricing` cover them). One local format fix to re-apply on a re-vendor: `3d-metal-material`'s description is quoted, because its unquoted `: ` broke strict YAML parsers. The 2026-10-21 sync was copied from a local clone at upstream commit 398cd41.

`security-audit` vendors the `security-audit` skill whole (SKILL.md, the phase and attack-class references, `report-schema.json` and the two dependency-free Node validators with their tests); it is library-only. Upstream repo files (README, LICENSE, `.git`) are left out. Its full six-phase audit runs only on an explicit codebase audit, pen-test or report request; anything smaller stays in guidance mode, and `bosskuai-cybersecurity-risk` keeps ordinary security reviews. Its validators open input with `O_NOFOLLOW` and `O_NONBLOCK`, which Node does not offer on native Windows, so there they exit with "OS no-follow and nonblocking input protection is unavailable" (7 of the 65 upstream tests fail for the same reason); run them under macOS, Linux or WSL. The 2026-10-22 sync was copied from a local clone at upstream commit c1c8a8c.

`autoharness` is not vendored: on 2026-10-28 its ideas were rewritten as `bossku/learn.py` (the `bossku learn` commands and the `learn-gate` Stop hook) and the `bosskuai-learn` skill, from a local snapshot at `697cf5e`. Ported: a deterministic promoter as the only writer, compare-first patching, reconcile old against new, umbrella folds with `absorbed_into`, archive instead of delete, per-skill evidence and ledger, a tool-call cadence and a session-start index. The safety regexes are adapted from its `skills_guard.py`. Left out: the background `claude -p` reflector and curator sessions, the MCP server, transcript capture, usage-rate archiving and notifications; the learn pass runs in the user's own session. Deviations: learned skills live with the project notes (the Obsidian vault, or `.bossku/memory/skills/` in the project in repo mode) instead of `.claude/skills/`, `scripts/` subfiles are refused, there is no global layer, and descriptions must start with "Use when".

`pstack` and `gstack` are not vendored: on 2026-12-16 their useful methods were rewritten in first-party skills and in the proof rules of `AGENTS.md`. What was added, already covered or left out, and why: [pstack and gstack review](pstack-gstack-review.md).
