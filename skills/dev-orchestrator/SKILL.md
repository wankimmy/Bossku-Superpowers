---
name: dev-orchestrator
description: Use when the user asks to orchestrate medium or large work with Orca workers. Assign Codex and Claude models, effort, implementation, and independent review.
---

# Dev orchestrator (Codex + Claude in Orca)

Load the `orchestration` skill first for the Orca commands. This skill only decides
**who does what, on which model, at which effort**.

## Plans this is tuned for

- Claude: **Max 5x**. Strong models, but 5-hour and weekly limits. Spend Opus on thinking, not typing.
- ChatGPT/Codex: **Pro Lite**. Good Codex quota. Codex carries the bulk of the code writing.

Rule of thumb: **Claude plans and judges, Codex builds, the other vendor reviews.**

## Roles

Use the BosskuAI contracts under `agents/` in the BosskuAI source checkout.
The coordinator follows `agents/orchestrator.md`, builders follow
`agents/executor.md`, and reviewers follow `agents/auditor.md`.

| Role | Agent | Model (`--model`) | Default effort |
|---|---|---|---|
| Coordinator (this chat): scope, split, brief, merge results | claude | claude-opus-5-5 | medium |
| Builder: normal implementation, tests, fixes | codex | gpt-6.2-sol | medium |
| Hard builder: tricky algorithms, big refactors, gnarly bugs | codex | gpt-6.2-astra | high |
| Quick jobs batched within an orchestrated run: renames, docs, formatting, small config | codex | gpt-6-luna | low |
| UI and screenshot work, visual checks, computer use | codex | gpt-6.1-terra | medium |
| Reviewer of Codex work (default) | claude | claude-sonnet-5-5 | high |
| Reviewer for risky work: auth, payments, tenant data, migrations, secrets | claude | claude-opus-5-5 | high |
| Second opinion on Claude-written code or a plan | codex | gpt-6.2-astra | medium |
| Read-only research in this workspace | own subagents (no Orca worker) | claude-haiku-5-5 or sonnet | n/a |

Always pass `--model` and `--effort` together on `worker-start`.

## Auto effort

Pick from the task, not from habit:

- **low**: one file, mechanical, obvious answer.
- **medium**: normal feature or fix, 1-3 files, clear spec. This is the default.
- **high**: multi-file new behaviour, unclear root cause, or any review.
- **xhigh**: auth, payments, tenant data, migrations, security, or the task already failed once.
- **max / ultra**: only when the user asks. They burn quota fast.

Bump one level after a failed attempt. Never retry the same task more than twice; stop and report instead.

## Flow

Trivial or small work stays inline in this chat. Medium work (new behaviour across 3+ files) and large work use orchestration. For two-file new behaviour, write a planner note and stay inline unless the work is large. Large work needs brief approval as described below.

1. Coordinator writes a brief with the goal, file scope, constraints, and pass signal. For large-tier work (auth, payments, tenant data, migrations, or secrets), get the user's approval of the one-page brief before starting a builder unless the user already supplied the exact change. Apply project Risk pauses. Medium-tier work can proceed with a written brief and stated assumptions.
2. Split into independent tasks. Budget up to four workers in a batch, subject to the running Orca version's capacity. Tasks touching the same files go to one worker, or run one after another.
3. Start builders (mostly Codex). Same repo and no conflict: `--worktree current`. Parallel edits that could clash: `--worktree new-child --name <short>`.
4. When a builder reports, start a reviewer from the **other vendor** with the diff and the brief. For Claude-only runs, start a separate Claude reviewer in a fresh context. Reviewer reports findings, and fixes go back to the builder with `send`.
5. Coordinator checks the evidence and reports each task's outcome, evidence, and open items. Only the coordinator runs `bossku remember`, using verified decisions reported by workers. Follow the project's approval rules for commits, pushes, merges, and PRs. When two or more reviews come back, follow "Comparing reviews" below.

## Comparing reviews

A coordinator tends to favour the reviewer from its own model family: that review reads like its own reasoning and shares its blind spots. These rules hold that bias in check.

- **Blind labels.** Before comparing, label the reviews "Reviewer A" and "Reviewer B" and remove model names and other signs of who wrote them. Real names return only in the final `Review:` line.
- **Proof to drop a finding.** Drop a finding from any reviewer only with evidence: a command or test run with its output, or the quoted `file:line` that rules it out. "Looks fine", "not an issue" or "out of scope" without evidence keeps the finding open. The report lists each dropped finding with its evidence.
- **Same plain format.** Whenever one reviewer's finding is shown to another model (the discussion round or a judge), the coordinator first rewrites each side into one plain format and sends only that, never the original text: the claim in one sentence, the `file:line`, the evidence (command and output, or quoted code) and the level (P0-P3). Keep every fact and piece of evidence exactly; change only wording and layout, so no model can spot its own family by writing style.
- **Discussion round first.** When one reviewer reports a P0, P1 or P2 and the other did not report it or calls it no issue, both reviewers look at that point again before anyone else rules. Each gets the other side in the plain format, labelled A and B, and answers "keep" or "drop" with evidence. If both now agree, that stands once the coordinator has checked the evidence; if not, the steps below apply.
- **Outside judge for disputes.** When reviewers still disagree after the discussion round and the coordinator's own check, or the coordinator shares a family with one side, send only the disputed findings (plain format, labelled A and B), the brief and the diff to a read-only judge from a third model family that did not build or review the change. No third family can run (usage limits, model errors): use the strongest available model from one side's family in a fresh context with only that input, never the model that wrote a side, and write "same-family judge" in the `Review:` line. Only when nothing can run does the coordinator rule alone and write "no outside judge". Never decide by majority.
- **How the judge rules.** Every level gets the same care, a nit as much as a P0: is it real, and is the level right? Decide from proof and logic only, never from who said it, how sure or long it is, or how many agree; do not split the difference. Try to prove each finding wrong first (read the code, run it, check the base version of the line). Measure it against a named best practice (the repo's rules, the framework's docs, or a standard such as OWASP or WCAG 2.2 AA); no real impact and no best practice behind it means dropped, with the reason. Each ruling gives: real or not, the correct level, the proof (command output or quoted `file:line`), the best practice, and the simplest fix that keeps how users work today. If neither side can be proven, the point goes to the user as an A/B question. The coordinator checks the judge's evidence before using it; a ruling without evidence leaves the point open.
- **Reviewer that cannot run.** When a reviewer cannot run (usage limit, model error), use another strong model in a fresh context with only the brief and the diff; when it shares a family with the builder, write "same-family review" in the report.
- **Keep score.** After each multi-reviewer review or judge ruling, the coordinator appends one row per reviewer to `reviewer-scores.md` in the folder `bossku memory-path --project <root>` names: `| date | PR or task | reviewer (model, effort) | findings | confirmed | dropped with proof | judge wins/losses |`, and note in the last column when a reviewer changed its answer in the discussion round and whether the change was right. A bug found later in code a reviewer passed adds a `missed:` row with the link. Every 20 reviews, or when asked, total the rows per model and tell the user if one reviewer is clearly behind; change routing only after the user agrees.

## Quota guard

Before a batch of 2+ workers, check Codex usage (read-only, local). Run
`python "<absolute directory of the SKILL.md you loaded>/codex_quota.py"`
using the directory this skill was loaded from. The script ships next to
`SKILL.md` in the source checkout and in installed copies.

- Codex weekly used under 70%: normal table above.
- Codex 70-90%: builders drop one tier (astra -> sol, sol -> luna for simple work); effort max medium.
- Codex over 90% or limit hit: builders move to claude-sonnet-5-5 (medium); Opus only coordinates and does risky reviews.
- Claude near its limit (Claude Code warns, or `/usage` shows it): reviewers move to codex gpt-6.2-astra (medium); coordinator replies stay short.
- Codex unavailable (CLI, model, or quota): continue with Claude-only workers. Use Sonnet for routine builds and a separate Sonnet or Opus reviewer, depending on risk. If Claude also cannot run, report the blocker.

## Token savers (most quota is lost here)

- Every worker starts a fresh context and reloads all rules. One worker per real task, not per file.
- No reviewer for low-effort changes; the coordinator glances at the diff.
- Reviewers get the diff and the brief, not the whole repo. Tell them which files to read.
- Never re-run checks a worker already proved; read its evidence.
- Do not keep workers open (`--keep-open`) unless the user will chat with them.
- Max 2 retries per task, then stop and report.

## Spec template for a worker

```
Goal: <one sentence>
Skill: <id>
Contract: agents/<role>.md from the BosskuAI source checkout (executor for a builder, auditor for a reviewer)
Repo/workspace: <path or selector>
You may edit: <files or folders>
Do not touch: <files>, no git push, no commits unless asked
Constraints: <stack, style, rules from the project's AGENTS.md>
Done when: <command> passes and <behaviour> works. Report the command output.
Memory: do not run bossku remember; put decisions in worker_done (coordinator is the only memory writer).
Gates: end with Security gate and Review lines.
Cleanup: remove your worktree/temp files before worker_done. Preserve and verify the handoff of any changes before removing a task-created worktree. Leave shared worktrees intact. If Orca still owns a live worktree, name it for coordinator cleanup after release.
```
