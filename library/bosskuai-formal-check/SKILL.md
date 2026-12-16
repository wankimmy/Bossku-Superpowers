---
name: bosskuai-formal-check
description: "Use when tests cannot cover every order of events: prove a race condition, retry, lock, queue or state machine is safe with a model checker, or an input rule with generated inputs."
---

# Formal check

A test tries the cases someone thought of. A formal check tries every case inside a stated limit: every order of steps, or a very large set of inputs. Use it for one promise whose failure hurts and that tests rarely reach, such as "a retried payment is charged once".

Start smaller when you can. A database constraint, a unique key or one owner for the state can make the bug impossible. `bosskuai-business-logic-review` covers the rules themselves.

## Steps

1. **Pick one promise.** Read the code and choose the one whose break costs money, data or access. Write it in one plain sentence, with the harm in a second one.
2. **Let the question choose the tool.**
   - Can events happen in a bad order (two workers, a retry, a crash halfway)? Use a model checker on a small model. TLA+ with TLC is the usual choice and works for any language.
   - Does the function hold for every input? Use property-based tests on the real code (Hypothesis, fast-check, or the ecosystem's own).
   - Must it hold at any size? That needs a proof, which is rarely worth it here. Say so.
   Run the tool in Docker. Ask before adding a dependency to the project.
3. **Stay true to the code.** Each step in the model points to a `file:line`. What the model treats as one step must be one step in the code: two SQL statements without a transaction are two steps. Include the crash, the retry and the second worker.
4. **Make it fail first.** Remove the lock or swap two steps in the model and check that it reports the break. A check that you never saw fail proves nothing.
5. **Run it on the real design.** If it breaks, tell the counterexample as a short story in the code's own words ("worker A reads pending, worker B reads pending, both charge"). Then reproduce it against the real code with two callers before you call it a bug.
6. **Never bend the promise or the model to get a pass.** Report the finding. Fix product code only when asked.
7. **Keep it alive when it is worth it.** Save the model beside the tests with one command to run it, the files it covers, and the commit it was last matched to. When those files change, the pass is stale until someone compares again.

## Output

The promise and the harm, the tool and why, the limits (how many workers, steps, sizes), the result in plain words, how it was seen failing, the command, and what is not covered. A pass covers the model within its limits, never the whole system.

Adapted from pstack `create-formal-verification-skill` and `maintain-formal-verification-skill` (cursor/plugins, MIT).
