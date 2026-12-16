---
name: bosskuai-test-audit
description: "Use when the test suite is slow, noisy or bloated and you need to know which tests are useless, duplicated or prove nothing. Reports first, and removes a test only in batches the user approved."
---

# Test audit

Find tests that cost more than they protect, prove it, and remove them only with approval. A short list with evidence beats a long guess, and "nothing to remove" is a valid result.

Related: `bosskuai-qa-automation-strategy` decides what to test. `bosskuai-tdd-loop` writes a new test. This skill judges tests that already exist.

## The value bar

A test, old or new, earns its place when you can answer all four:

1. What behaviour, rule or contract does it protect?
2. What believable mistake makes it fail?
3. Why do the other tests not catch that already?
4. Does it need an export, flag or hook that only tests use? If yes, test at the real boundary.

Two thought edits settle most cases. Break the behaviour: if the test still passes, it proves nothing. Change only the internals: if the test fails, it is tied to the implementation, so rewrite it at the boundary.

## Audit

1. **Scope.** Take the folders the user named, else the whole suite. Above about 300 test files, start with the ones changed most recently and say so. Get a green baseline run first, with the number of tests that ran.
2. **Shortlist by search, not by reading everything:** files with no assertion, tests that read source text and look for strings, tests that list exports, near-identical files, tests that mock the thing they claim to check, tests that compare a value with itself.
3. **Read each candidate with its production code, its callers and the overlapping tests.** A search hit is a lead, not a verdict.
4. **Knock it out when unsure.** In a scratch copy, never the working tree, break the function the test covers and run the test. Still green means it protects nothing.
5. **Fill one card for each candidate:** test, what it really detects, the stronger test that covers the same thing (`file:line`), why it was added (`git log --follow`), what removing it frees, and the command that validates the removal. An incomplete card is not ready.
6. **Verdict:** `remove`, `rewrite` at the boundary, `merge` into an existing table or fixture, or `keep` with the contract it guards.

## Always keep

A test that is the only guard for a public API, protocol, config format, migration, stored data, security or permission rule, money calculation, platform difference or past incident. Slow is not a reason to delete. Neither is age.

## Removing

- Ask once for each batch, with the count and the cards. Wait for the answer.
- One owner area in each commit. Record the test count before and after. The drop must equal the approved batch.
- Remove production code that only tests used in the same batch, and only when type check and build pass without it.
- Never remove a failing test because it fails. That is a bug report.

## Output

Baseline (tests, time), candidates with verdicts and cards, tests kept and why, lines and seconds each batch would save, and what was not read.

Adapted from gstack `test-audit` (garrytan/gstack, MIT) and the pstack principle on testing behaviour (cursor/plugins, MIT).
