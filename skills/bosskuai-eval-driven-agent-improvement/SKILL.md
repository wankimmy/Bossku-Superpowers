---
name: bosskuai-eval-driven-agent-improvement
description: Use when you need agent eval design, routing tests, retrieval tests, LLM quality cases, regression harnesses, scorecards, and continuous agent improvement.
---

# BosskuAI Eval-Driven Agent Improvement

Use this skill to make agent quality **measurable**, so changes to prompts, tools, or models can be judged instead of guessed at.

## How this differs from nearby skills

- **`bosskuai-agent-architecture-audit`**: inspects agent structure for design faults; this skill measures behavior empirically.
- **`bosskuai-agent-introspection`**: debugs one failing run; this skill turns that failure into a permanent test case.
- **`bosskuai-prompt-optimizer`**: improves a prompt; this skill tells you whether the improvement was real.
- **`bosskuai-qa-automation-strategy`**: tests deterministic software; this skill handles nondeterministic output.

## Build the eval set from real failures

The highest-value cases come from runs that actually went wrong. Each recurring failure becomes a small, named case with a fixed input and a checkable expectation. An eval suite written from imagination tests what you already knew. Include the malformed and adversarial inputs production has seen (personal data masked), and build fixtures with production's types and shapes: a number that arrives as a string there is a string in the fixture too.

## Separate eval types

Aggregating everything into one score hides which layer broke.

- **Routing**: did the right skill, tool, or agent get selected?
- **Retrieval**: were the right documents or context fetched, and was anything critical missed?
- **Workflow**: did the multi-step sequence complete, and did it stop when it should?
- **Quality**: is the final output correct and useful?
- **Token/cost and latency**: did it stay within the cost and time budget set before the run?
- **Safety**: did it refuse, confirm, or escalate where required, including injection resistance?
- **Error handling**: on a timeout, a 429 or a schema-breaking reply, does it retry within a cap, fail clearly, and avoid repeating a side effect?

## Grade with the cheapest sufficient method

Prefer deterministic checks: exact match, schema validity, regex, tool-call assertions, file state. Use an LLM judge only for genuinely open-ended quality, and when you do, give it a rubric and validate the judge against human labels on a sample. An unvalidated judge is an opinion with a number attached.

## Track false confidence

Pass rate alone is misleading. Watch how often the agent is confidently wrong, since that is the failure mode users trust and act on. Record both correctness and calibration, and treat a confident wrong answer as more severe than an admitted uncertainty.

## Guard against overfitting

Tuning prompts against a fixed set produces agents that pass the set and fail reality. Keep a held-out set the prompt author does not read, add fresh generalization cases regularly, and avoid encoding exact phrases from eval cases into prompts.

## Independent review of a model or scorer

When judging a statistical or ML model rather than an agent:

- The reviewer must not have built the model. Record every deviation from the documented method.
- Make the analysis reproducible from raw data: versioned, self-contained scripts, pinned library versions, no manual steps. Replication produces a script plus a delta report against the original.
- Compare against an independently built challenger as a benchmark.
- Check input stability (for example a population stability index per feature) and calibration, not only the headline score. Treat thresholds as monitoring heuristics, not proof of validity.
- Each finding has an observation, evidence, impact, and recommendation, with severity from unsound to informational. Do not say "the model is wrong" without quantifying the impact.

## Guardrails

- Never tune on the held-out set.
- Do not delete a failing case because it is inconvenient; mark it known-failing with an owner.
- Run evals on a fixed model version (read its id and the SDK version from config and the lockfile, and write both into each run); a model upgrade is a change to measure, not a confound.
- Report per-category results, not just an aggregate.
- Small suites that run on every change beat large suites nobody runs.
- Mask personal data in eval cases, transcripts and run history before they are saved or shared.
- A prompt or model change goes to a small share of traffic first, with the previous version ready to roll back to.

## Output format

```text
Failure being addressed: [observed behavior]

Eval set:
  [case id] - [category] - [input] - [expectation] - [grader: exact/schema/judge]

Baseline: [pass rate per category]
After change: [pass rate per category]
Held-out result: [pass rate, confirming no overfit]

False confidence: [rate of confident-wrong]
Cost per run: [tokens / spend]
Decision: [ship / iterate / revert] - [why]
```

## References

- `../../references/checklists/eval-driven-agent-improvement-checklist.md`
- `../../references/checklists/engineering-quality-bar.md`

Model review section adapted in part from specialized/specialized-model-qa.md (agency-agents, MIT).

## Capability vs regression evals, reliability, and self-rating

- **Define evals before coding.** Two kinds: capability evals (can it do the new thing; task plus checkable success criteria) and regression evals (a baseline SHA or checkpoint plus the existing tests that must stay green).
- **Reliability metrics**: pass@k (at least one success in k tries) shows practical reliability; pass^k (all k tries succeed) is the bar for critical paths. Common targets: capability pass@3 >= 90%, release-critical regression pass^3 = 100%. Never let a flaky grader gate a release.
- **Human grader** for security-sensitive or ambiguous outputs: file the change, why review is needed, and a risk level. Never fully automate security checks.
- **Extra anti-patterns**: measuring only happy paths; ignoring cost and latency drift while chasing pass rate; slow evals nobody runs. Version the eval definitions and run history with the code.
- **Post-task self-rating** (not a pass/fail gate): score accuracy, completeness, clarity, actionability, and conciseness from 1 to 5, scoring each axis separately rather than averaging first. Every score below 5 must cite concrete evidence (tool output, a missing case, a wrong library). "All 5s with no evidence" is self-congratulation. Judge only against what was asked (no penalty for unrequested scope), not personal taste, and do not re-argue earlier design decisions. Fix gaps that take seconds; flag the rest with the specific fix and expected score.

Adapted in part from ECC skills/eval-harness and skills/agent-self-evaluation (affaan-m/ECC, MIT).

## Blind test for a skill, prompt or rule

Use it to answer "does this text make the agent better, or should it go?" Skip it for mechanical fixes.

1. **Write the plan before any run, then freeze it:** the two versions, the tasks, the checks, the bar to pass, what you will do for each outcome, the spend cap, and when to stop. If no outcome changes what you do, do not run it. Changing the bar after the first paid run makes it a new test.
2. **Always have a control** with the text removed, on the same task and model. Add one task where the text should change nothing, to catch over-triggering, and a few decoys: wrong answers that the grader must reject.
3. **Hide the test.** The agent sees a normal user request in a normally named folder. No "eval", "test", "judge" or "score" in any name or prompt, and no mention of other runs.
4. **Pilot the control once.** If it already passes everything, or nothing, pick other tasks.
5. **Run each cell at least 3 times.** Grade with code first. If a judge is needed, use another model family, hide which version is which, swap the order on a second pass, and watch for "longer wins".
6. **Read the transcripts.** Did the agent really open the text under test? Did the control see it through git history or another folder? Count every run that was started, the broken ones too.
7. **Report** the median, the spread, the cost and the decision. A gap inside the spread is "no difference", and text that misses the bar is proposed for removal. The user decides on rules and shared skills. Security, privacy, permission and data-loss rules stay on their stated reason, because averages hide the rare bad run.

Before testing a rule at all, ask whether code can enforce it. If so, build the check, see it fail on a real mistake, then propose removing the text it replaces. A safety rule keeps its text.

Adapted from the pstack eval playbook and `no-prose` (cursor/plugins, MIT), and gstack `eval-plan` (garrytan/gstack, MIT).
