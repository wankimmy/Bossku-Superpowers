---
name: bosskuai-verify-recipe
description: "Use when a project needs its own verify skill or feature map, or an existing one no longer matches."
---

# Verify recipe

Write one project skill, `verify-<app>`, that lets an agent who has never seen the app start it, use it like a user, and prove a change works. Then keep it true as the app changes.

## How this differs from nearby skills

- `bosskuai-product-verification` checks one change now. This skill writes down the way to do it, so the next check starts in minutes.
- `e2e-testing` writes automated browser tests. The recipe may call them, but it also covers what they skip.
- `features.md` in the project notes lists what users can do. The feature map here says how to drive and prove each one. Link the two, do not copy.

## When to make one

- The user asks for it.
- You are about to work out how to launch and check the same app for the second time. Offer it, do not start it unasked.
- First look for one: a `verify-*` folder under the project's skill folders, or a line in its `AGENTS.md`. Update that one instead.

## Create

1. **Ask the repo, not the user.** Find out from code, scripts, compose files and docs:
   - Surface: web page, API, CLI, mobile app, job. Pick the main one and note the rest.
   - Run: the documented start command, ports, env names (never values), seed data, sign-in.
   - Drive: existing Playwright or Cypress specs first, then plain HTTP or the CLI itself.
   - Observe: screenshots, response bodies, exit codes, rows written, mail caught.
   - Isolate: can two copies run side by side? If not, say so in the recipe and refuse a second run.
   If the app does not start from a clean checkout, fix or report that first.
2. **Write `.claude/skills/verify-<app>/SKILL.md`** with frontmatter (`name`, and a `description` that names the app and when to use it). Add one line to the project's `AGENTS.md` that points to the file, because not every host reads that folder. Sections, all with real commands from this repo and no placeholders:
   - **Launch:** the exact command, from an empty data folder, including migrations and seed. State the signal that means usable, not only "the port answers". Reuse the project's own start command or its shared `<project>-check` container when it has one. Let Playwright start and stop the web server only when the recipe drives a browser and nothing else owns that server.
   - **Doctor:** one read-only check that this copy is worth driving: running, right commit, port is ours, sign-in works. Run it first, and again after anything odd.
   - **Drive:** steps with stable handles (role, label, route, prompt text), never coordinates. When a browser is needed, use Microsoft Edge (`channel: 'msedge'`).
   - **Evidence:** what to capture and where it is kept. Show the action and the resulting state, and check the side effect (row, file, message), not only the screen.
   - **Off switches:** how email, SMS, payment and webhooks are turned off. Observe that they are off, do not trust a flag's name.
   - **Clean-up:** stop only what this run started. Evidence survives the clean-up.
3. **Add the feature map:** `features/README.md` as an index and one file for each of the top 3 to 5 features. Each file has four parts: what the user can do, every way to reach it, how to drive it, and gotchas. List each entry point (menu, deep link, API), because a proof through one door does not cover the others.
4. **Prove the recipe.** Follow it cold, once: launch, doctor, drive one mapped feature, capture, clean up, then check that the evidence is still there. A recipe that was never run is a draft, and you must call it that. List any step that your machine did for you and a fresh machine would not.

## Refresh

Do this when a release changed screens or commands, or a recipe step failed.

1. Compare the index with the files on disk. Fix missing, dead and duplicate entries.
2. Read the source for each feature (read-only helpers may do this side by side). Note likely drift with `file:line`. Look through recent commits for new screens that the map lacks.
3. Drive every mapped feature at least once, even when the source looks unchanged. One coordinator drives. Helpers only read.
4. Sort each mismatch:
   - the text is wrong: fix the map;
   - the app works but the recipe cannot drive it: fix the recipe and drive it again;
   - the app is broken: report a bug. Never reword the map to make a broken feature look right.
5. Finish with one word: `clean` (all covered, nothing to change), `changed` (proven corrections), or `blocked` (what stopped you). A feature you could not reach is listed with what it needs, never counted as checked.

Edit only the recipe folder during a refresh, never product code.

## Guardrails

- No secrets, real customer data or production URLs in the recipe. Name the env variable and where the owner keeps it.
- Do not add test-only endpoints to the product to make driving easier.
- Keep `SKILL.md` under about 120 lines. Feature detail goes in `features/`.

## Output

Files written, the feature you proved and where its evidence is, features not yet mapped, and steps not checked on a clean machine.

Adapted from pstack `create-verification-skill` and `maintain-verification-skill` (cursor/plugins, MIT).
