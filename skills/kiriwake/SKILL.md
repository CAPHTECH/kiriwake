---
name: kiriwake
description: Use kiriwake to make a test suite able to tell code apart when a test fails, and to narrow down a failure before editing code. Use it when asked to add or improve tests, review test coverage quality, or debug a failing test, in Python (pytest), JavaScript/TypeScript (Jest), Go, Rust (cargo) or any runner that writes LCOV. It finds blocks of code that always run under the same tests, says what input would separate them, picks the next test to run or write by information gain, and proposes metamorphic relations for tests whose expected value is unknown.
---

# kiriwake

kiriwake records which lines each test executes and finds **groups of blocks that are always
run by exactly the same tests**. When a test fails, the tests cannot say which block of such a
group is at fault. kiriwake tells you which groups those are, what input would run one block but
not another, and, after a failure, which test to run or write next.

Install once: `pip install 'kiriwake[all]'` (Rust also needs `rustup component add llvm-tools-preview`).
Every command takes `--root DIR` and `--lang ja|en`. Exit codes: 0 ok, 1 quality gate failed,
2 usage or config error, 3 the tests could not be run, 4 internal error.

If an MCP server named `kiriwake` is connected, prefer its tools (same names with a `kiriwake_`
prefix: `kiriwake_collect`, `kiriwake_suggest`, `kiriwake_check`, `kiriwake_next`,
`kiriwake_localize`, `kiriwake_metrics`). Otherwise use the CLI below.

## Workflow A: writing or improving tests

1. `kiriwake init` if there is no `kiriwake.toml` (it detects pytest, Jest, Go, cargo).
2. `kiriwake collect -o .kiriwake/before.json`
3. `kiriwake suggest .kiriwake/before.json` (add `--changed-since origin/main` to stay within a change).
4. For each group, write **one test per hint**. A hint names the condition, for example
   "`coupon_discount()` with input where L75 `code == "WELCOME500"` is false".
   - Take the expected value from the specification, docs or the user, **never from what the
     current code returns**: that would freeze a bug into the test.
   - If you cannot know the expected value, write the test as a metamorphic relation from the
     group's "relations" list (see below) instead of guessing a number.
5. `kiriwake collect -o .kiriwake/after.json` on the **same source code** (do not edit product code in between).
   Faster: `kiriwake collect --merge .kiriwake/before.json -o .kiriwake/after.json -- path/to/new_tests`
   runs only the new tests; if its output lists `stale_sources`, the code changed, so collect everything.
6. `kiriwake check .kiriwake/before.json .kiriwake/after.json --require-split 1`.
   Groups marked `[ ]` did not split: read their hints again and try a different input.
   For a large group, start with its "cuts": one test that splits it roughly in two.
7. Optional (Python, Rust, Go, JavaScript, TypeScript): `kiriwake probe --changed-since origin/main`
   changes each block once and runs only its tests. A block whose change no test noticed is run but not
   checked: add assertions. A change that did not build is reported as invalid, not as noticed.

## Workflow B: a test is failing

Do not start editing code from the stack trace alone. Narrow the cause first.

1. `kiriwake collect` (the matrix records which tests failed).
2. `kiriwake next` shows:
   - the uncertainty left, in bits and as an effective number of candidate blocks;
   - the suspects, most probable first (blocks in the same group cannot be told apart yet);
   - **existing tests to run next**, ranked by expected information gain. This needs
     `--baseline FILE`, a matrix of a fuller run (nightly, or `main`), whose tests have not
     run here. `--run K` runs the best one K times, re-planning each time, and adds the
     results to the matrix. When it says existing tests would hardly help, write a test instead;
   - **tests to write**: "a test that runs X but not Y", with the input hint and metamorphic relations.
3. Run or write the top item, `kiriwake collect` again (for written tests), and repeat `kiriwake next`
   until about one or two candidate blocks remain or the top suspect is clearly ahead.
4. `kiriwake localize` lists the final ranking with code. Read those blocks, then fix.
5. Keep the tests you wrote: they are the regression tests for this bug.

Stop and ask the user when the expected behaviour itself is unclear and no metamorphic relation fits.

## Metamorphic relations: tests without a known expected value

A metamorphic test runs the code twice, on an input and on a transformed input, and asserts a
relation between the two results. A broken relation is an ordinary failing test, so kiriwake
uses it like any other. kiriwake proposes relations from the code (`relations` in `suggest` and
`next`; each says which blocks it `separates`):

| kind | transform | relation |
|---|---|---|
| permute | reorder a collection | result unchanged |
| irrelevant | add an element that skips the inner branch | that branch's effect unchanged |
| boundary | value just below / above a threshold | results differ only by the branch's effect |
| cap | raise a capped value further | result unchanged |
| swap | change an equality-tested value to two other values | the two others agree |
| flag | toggle one flag on two different inputs | the change is the same for both |
| scale | double an amount fed into a rate | that term doubles (up to rounding) |

Examples in a shop domain: "adding a non-food item does not change the bulk food discount",
"reordering the cart does not change the total", "a 30% coupon gives the same discount as a 20%
coupon (capped at 20%)". Code for each language is in `references/metamorphic-tests.md`.

Prefer a relation that `separates` some but not all blocks of the group: it splits the group
as well as checking the code.

## Rules

- One test per hint; give it a name that says the condition.
- Do not change product code between the before and after matrices.
- Do not weaken or delete an existing test to make a group split.
- In CI use `kiriwake ci` (or the GitHub action) with a `[gate]` in `kiriwake.toml`; see docs/ci.md.
- Generated files live in `.kiriwake/` (add it to `.gitignore`).

## Output formats

`suggest`: `-f md|json|github|sarif`. `next`, `check`, `localize`: `-f md|json`.
JSON schemas: `kiriwake.matrix/1`, `kiriwake.suggestions/1`, `kiriwake.next/1` (docs/agents.md).
