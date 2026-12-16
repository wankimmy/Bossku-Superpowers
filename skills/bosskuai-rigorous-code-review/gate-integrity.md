# Gate integrity

A change can turn red into green by weakening the check instead of fixing the code. Read this on every Full review, and whenever `bossku review-packet` lists gate edits. The packet only lists facts for uncommitted changes. For a PR, search the diff for the same patterns yourself.

For each item ask one question: **does this silence the failure the check was added for, or does something visible in this change justify it?** A test removed together with the feature it tested is fine. An unexplained one is a finding, P1 at least, and P0 when it guarded money, auth, tenant data or data loss.

| Pattern | What it looks like |
|---|---|
| Test removed, skipped or focused | deleted test, `.skip`, `.only`, `xit`, `@Disabled` |
| Test that cannot fail | asserts its own setup, repeats the code under test, has no case it rejects |
| Snapshot accepted, not tested | a snapshot changed and its test or source did not |
| Limit relaxed | timeout, retry or tolerance up; threshold, coverage or expected count down; exact value turned into "more than 0" |
| Checker silenced | new `eslint-disable`, `@ts-ignore`, `# noqa`, `# type: ignore`, `@phpstan-ignore` |
| CI weakened | `continue-on-error`, `--no-verify`, `[skip ci]`, a command made to always succeed, a job or path removed |
| Failure swallowed | empty `catch`, `except: pass`, an error logged and then ignored |
| Test-only branch in product code | behaviour that changes on `CI` or `NODE_ENV === 'test'` |
| Placeholder shipped | `not implemented`, `TODO` in a path reported as done |
| Goal moved | acceptance criteria edited so the result matches them |
| Wrong kind of proof | a mock, fixture or code reading reported as "works in production" |
| Zero-run green | exit 0 with 0 tests run, or a filter that selected nothing |

The author restores the check, or the user accepts the change by name with the reason written in the PR. An agent never makes that call alone, and a comment such as "flaky, skip for now" is not a reason.

Adapted from the gstack gate-integrity catalog (garrytan/gstack, MIT).
