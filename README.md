# kiriwake

kiriwake finds **code your tests cannot tell apart when they fail**, and suggests the tests that would.

It records which lines each test runs and splits the code into blocks along its control flow. Blocks that are **always run by exactly the same set of tests** form a *group*: if one of them has a bug, the test results cannot say which one. For each group, kiriwake shows input conditions that reach one block but not another (the other side of a branch, a condition at a caller, and so on). Whether a person or an AI agent writes the test, adding one that meets such a condition splits the group.

After a test fails, `kiriwake next` picks the test to run or write next that **narrows the suspects the most**, by information gain (expected entropy reduction). For code whose correct output is unknown, it proposes **metamorphic relations** from the code's branches: relations between the results of two runs, such as "reordering the cart does not change the total" or "adding a non-food item does not change the bulk discount".

```
$ kiriwake collect && kiriwake suggest --top 1
9 tests / 33 blocks / 15 groups (5 with 2+ blocks, largest 8) / DDU 0.413

## Group 1: 8 blocks always run by the same 1 tests
Tests: `tests/test_checkout.py::test_coupons`
- `shop/checkout.py:59` coupon_discount()  path: L58 `if code == "WELCOME500"` -> true
- `shop/checkout.py:63` coupon_discount()  path: L62 `if code.startswith("PCT")` -> true
...
```

## Supported languages

| Language | Test run | Blocks | Status |
|---|---|---|---|
| Python | pytest (`sys.monitoring` on 3.12+, coverage.py below) | ast | Verified |
| JavaScript | Jest (istanbul statement counters, diffed per test) | tree-sitter | Verified |
| TypeScript / TSX | Jest | tree-sitter | Block splitting tested; collection with ts-jest etc. not verified |
| Go | `go test` (one process per test, cover profile) | tree-sitter | Verified |
| Rust | `cargo test` (`-C instrument-coverage`, one process per test; no cargo plugin needed) | tree-sitter | Verified |
| Other | `command` adapter (you give the command that lists tests and the one that runs a test; LCOV or Go format) | Runs of lines (approximate) | LCOV path verified |

The matrix (which test ran which lines) is a public JSON format, so matrices made by other tools can be read too ([docs/matrix-format.md](docs/matrix-format.md)).

## Install

Python 3.10 or later (checked on 3.11, 3.12 and 3.13). Install it in the environment that runs your tests.

```bash
pip install "kiriwake[all]"          # pytest support + JS/TS/Go/Rust parsing
pip install "kiriwake[python]"       # Python only
pip install "kiriwake[treesitter]"   # JS/TS/Go/Rust parsing only (for Jest, Go and Rust projects)
```

Rust also needs `rustup component add llvm-tools-preview`.

kiriwake is not on PyPI yet. Install a tagged version from GitHub (you need access to the repository):

```bash
pip install "kiriwake[all] @ git+https://github.com/CAPHTECH/kiriwake@v0.2.0"
```

## Usage

```bash
kiriwake init        # detect the kind of tests and write kiriwake.toml
kiriwake collect     # run the tests once and record per-test coverage
kiriwake suggest     # groups to split and the input conditions that split them (--format json / sarif / github)
kiriwake collect --merge .kiriwake/matrix.json -- tests/test_new.py   # run only the added tests and merge them into the matrix
kiriwake localize    # with failing tests: suspicious code, ranked (ties broken by traceback lines and --changed-since)
kiriwake next        # after a failure: existing tests to run and tests to write, by information gain (--baseline full matrix, --run K)
kiriwake check before.json after.json --require-split 1   # did the added tests split the groups?
kiriwake probe       # code the tests run but do not check (Python: parallel in-memory AST mutation; also Rust / Go / JS / TS)
kiriwake metrics     # diagnosability metrics (JSON)
kiriwake rank FILE:LINE   # where that line's block ranks by suspicion (for evaluation)
kiriwake ci          # for CI: collect -> report -> quality gate
kiriwake skill       # write the AI agent skill to .claude/skills/kiriwake/
kiriwake mcp         # MCP server for AI agents (stdio)
```

`--lang ja` switches the output to Japanese (automatic when `LANG=ja_*`).

Exit codes: 0 OK / 1 gate failed or not enough splits / 2 usage or configuration error / 3 running or collecting the tests failed / 4 internal error.

## Using it in your development process

- **CI on every PR**: a GitHub Action is included. It annotates only the groups that touch the changed files on the PR's lines, and writes a step summary and SARIF. It can fail the build when the `[gate]` limits are exceeded. → [docs/ci.md](docs/ci.md)
- **AI agents**: `claude mcp add kiriwake -- kiriwake mcp` makes it available to Claude Code and similar tools. The agent can run the loop "record → suggest → add tests → record again → check the split" on its own. → [docs/agents.md](docs/agents.md)
- **Skill for AI agents**: `kiriwake skill` writes [skills/kiriwake/SKILL.md](skills/kiriwake/SKILL.md) to the project's `.claude/skills/kiriwake/` (`--dest` for another place, `--print` to only print it). With it in place, an agent reads how to use kiriwake when it writes tests and when tests fail. It includes examples of metamorphic tests in four languages.
- **Before fixing a bug**: when a test fails, `kiriwake next` shows how many suspects remain and lets you run or write first the test that narrows them most. Pass a nightly full-suite matrix as `--baseline` and the existing tests you have not run yet become candidates.

## Documentation

These documents are in Japanese.

- [docs/configuration.md](docs/configuration.md) Configuration
- [docs/adapters.md](docs/adapters.md) Per language and test framework, and how to connect an unsupported language
- [docs/ci.md](docs/ci.md) Using it in CI such as GitHub Actions
- [docs/agents.md](docs/agents.md) Using it from AI agents (MCP / CLI)
- [docs/matrix-format.md](docs/matrix-format.md) The matrix JSON format
- [bench/README.md](bench/README.md) Fault-injection benchmark that measures how useful it is (for development)

## Limitations

- It works from line coverage, so branches within one line (`a if c else b`, the right side of `&&`, etc.) are not told apart.
- The `go` and `command` adapters run each test in its own process, which is slow with many tests (parallelize with `jobs`).
- Splitting a group says nothing about whether the added test's expected values are right. Take them from the specification.
- The information gain in `next` is a guide based on a simple model: one faulty block, and a test that runs it fails with probability q (0.5 by default). The coverage of tests to write, and how a "test that splits a large group in two" divides it, are static estimates.
- `probe` supports Python, Rust, Go, JavaScript and TypeScript. For Python + pytest it uses fast workers that swap code in memory; otherwise it rewrites the file, has the adapter run only the tests that run that block, and restores the file right away (one change at a time, so it is slow; an interrupted run is restored the next time it starts). Changes for Rust / Go / JS / TS are mechanical substitutions: flipping comparisons, `&&`/`||`, `true`/`false`, `+ 1`/`- 1`, and removing a leading `!` from an `if` condition. With tree-sitter (the `treesitter` extra) only the operator is changed on the syntax tree and only changes that parse are used (without it, plain text substitution outside comments and strings, with no syntax check). For Rust with tree-sitter it also tries `Some(..)` → `None`, swapping `.min(`/`.max(`, and deleting a one-line statement (except `sleep(..)` calls). Blocks where only a deleted statement went unnoticed are listed last as weak evidence (`weak: true` in JSON, counted in `unchecked_weak`), because the deleted statement may only repeat what is already done.
- Changes that do not build (`cargo test --no-run` fails, `[build failed]` from `go test`, Jest cannot load the source because of a syntax error or a ts-jest type error) are not counted as noticed: they are recorded as invalid and the block's next change is tried (`--max-per-block` includes them). The `command` adapter cannot tell a build failure from a test failure, so a change that does not build counts as noticed there.
- Each check is one mechanical change, so a noticed change does not mean the block is well checked.
- Metamorphic relations are candidates derived mechanically from the shape of the code's branches. Use only those that hold under the specification.
- Flaky or order-dependent tests make the groups unstable.
- Usefulness has only been measured by fault injection (artificial one-line changes), on kiriwake itself, `examples/python-shop` and one in-house Rust project. How it does on real bugs and on other projects is not known yet (method and results in [bench/README.md](bench/README.md)).

## Development

```bash
pip install -e ".[dev]"
pytest              # unit tests + end-to-end runs on the example projects (Go and Rust too when go and cargo are available)
ruff check src tests && mypy
```

The Jest end-to-end run works by copying `examples/js-shop` somewhere else, running `npm install` there, and running `KIRIWAKE_JEST_EXAMPLE=<that path> pytest`.

## License

Apache License 2.0 ([LICENSE](LICENSE)).
