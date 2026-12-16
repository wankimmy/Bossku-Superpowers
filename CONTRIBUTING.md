# Contributing

Bossku Superpower is a toolkit-only repo: skills, agents, CLI, and docs.

## Changes

1. Keep `AGENTS.md` tool-neutral and concise. It loads in every session, and `validate` fails above 16,000 bytes (UTF-8), which keeps it inside the 16,384 bytes Devin loads automatically.
2. Add or edit skills under `skills/<id>/SKILL.md` with YAML frontmatter; `name` must equal the folder name. A niche skill that no profile should list goes under `library/<id>/` and into `skills/library-only.json` (plugins list every folder in `skills/`). `allowed-tools` may pre-approve read-only commands only: `bossku validate` rejects a bare `Bash`, a catch-all such as `Bash(git:*)`, raw API access (`Bash(gh api:*)`), and a push, merge, publish or deploy command such as `Bash(git push:*)`.
3. Register deprecated names in `skills/aliases.json` instead of duplicating folders.
4. The 27 skills in `skills/lean.json` each have three `claude plugin eval` cases in [`evals/`](evals/README.md). Keep them in step when you rename or replace one; `tests/test_plugin_evals.py` checks it.
5. Rebuild the index only when a skill or routing input changed. From the repository root, run the checks in Docker before opening a PR.

```bash
python -m bossku skills index --root .
docker run --rm --mount "type=bind,source=${PWD},target=/repo,readonly" -w /repo \
  -e PYTHONDONTWRITEBYTECODE=1 node:24-bookworm sh -ec \
  'python3 -m bossku validate --root . && python3 -m unittest discover -s tests -v'
```

On Windows the whole suite is slow over a bind mount. Export the working tree the way git would commit it (LF line endings) to a tar file with `git archive`, unpack it inside the container and run it there: about five minutes.

A hook must answer its host at once: see [Hooks answer at once](hooks/README.md#hooks-answer-at-once).

## Packs and hooks

See [vendored packs](skills/vendored.json), [credits](docs/third-party.md) and the [task routing table](docs/routing.md). The CLI and prompt hint already apply routing.

`bossku skills stocktake` checks vendored and adapted sources against a 180-day window. Re-vendoring overwrites local text edits. Adjust routing in `CURATED_TRIGGERS` in [bossku/index.py](bossku/index.py), and record local fixes as deviations in [docs/third-party.md](docs/third-party.md).

`bossku install` refreshes curated sync hooks. Use `bossku hooks install` to manage hooks separately. They check vault availability in Obsidian mode or re-export legacy repo memory. They never capture prompts or transcripts. Hindsight is optional and configured separately.

## Archive

Product MVP code lives on `archive/product-mvp-2026-07`. Do not reintroduce Laravel/Nuxt/Docker surfaces on `main` without an explicit decision.

## GitHub repository (About)

Use this on **Settings → General → Description** (max 350 characters). It describes toolkit `main`, not the archived Ollama/dashboard product.

**Description (recommended):**

```text
Skills and tools that make your AI coding agent do better work: it finds the right skill, runs its own code, remembers your project's rules and keeps notes in Obsidian. 670+ skills and optional tools for Claude Code, Cursor, Codex, OpenCode and OMP. MIT.
```

**Shorter alternative:**

```text
Skills and tools for AI coding agents: right skill, tested code, remembered rules, Obsidian notes. 670+ skills. MIT.
```

**Topics:** `ai-agents`, `agent-skills`, `claude-code`, `cursor`, `codex`, `opencode`, `obsidian`, `developer-tools`, `mit-license`

Do not use “approval gates”, “run dashboard”, or “Local-first (Ollama)” on `main` unless the About text targets `archive/product-mvp-2026-07` instead.
