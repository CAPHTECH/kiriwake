"""Command-line interface.

    kiriwake init                         write kiriwake.toml for this project
    kiriwake collect [-- runner args]     run the tests, record per-test coverage
    kiriwake suggest                      groups to split and how (Markdown / JSON / SARIF)
    kiriwake check BEFORE AFTER           did the new tests split the groups?
    kiriwake localize                     most suspicious code for the failing tests
    kiriwake next                         after a failure: the next test to run or write
    kiriwake metrics                      diagnosability metrics (DDU, groups)
    kiriwake rank FILE:LINE               where a known fault ranks (for evaluation)
    kiriwake ci                           collect + report + quality gate, for CI
    kiriwake skill                        install the AI-agent skill into .claude/skills/kiriwake
    kiriwake mcp                          MCP server on stdio, for AI coding agents
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from typing import Any

from . import __version__
from .config import ADAPTERS, Config, detect_adapter, load_config
from .errors import EXIT_GATE, EXIT_INTERNAL, EXIT_OK, EXIT_USAGE, ConfigError, KiriwakeError
from .report import check_markdown, github_annotations, localize_markdown, next_markdown, sarif, suggestions_markdown
from .service import (
    analysis_for,
    analysis_from_matrix,
    changed_files,
    collect_matrix,
    compare,
    gate,
    next_plan,
)


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--root", default=None, help="project root (default: current directory)")
    p.add_argument("--lang", choices=["ja", "en"], default=None, help="language of messages")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kiriwake",
        description="Find code your tests cannot tell apart when they fail, and suggest the tests that would.",
    )
    p.add_argument("--version", action="version", version=f"kiriwake {__version__}")
    sp = p.add_subparsers(dest="cmd", metavar="COMMAND")

    i = sp.add_parser("init", help="write kiriwake.toml for this project")
    _common(i)
    i.add_argument("--adapter", choices=ADAPTERS)
    i.add_argument("--force", action="store_true", help="overwrite an existing kiriwake.toml")

    c = sp.add_parser("collect", help="run the tests and record per-test coverage")
    _common(c)
    c.add_argument("--adapter", choices=ADAPTERS)
    c.add_argument("--source", action="append", help="what to measure (repeatable)")
    c.add_argument("--out", "-o", help="matrix file to write (default: .kiriwake/matrix.json)")
    c.add_argument("--merge", metavar="MATRIX",
                   help="add this run to MATRIX instead of replacing it (run only new tests: -- tests/test_new.py); "
                        "written to --out, or back to MATRIX")
    c.add_argument("--timeout", type=float)
    c.add_argument("--jobs", "-j", type=int, help="parallel processes (command/go adapters)")
    c.add_argument("--verbose", "-v", action="store_true", help="show the test runner's output")
    c.add_argument("test_args", nargs=argparse.REMAINDER, help="after --: arguments for the test runner")

    for name, help_ in (("suggest", "groups to split, and how"), ("metrics", "diagnosability metrics"),
                        ("localize", "rank code by suspicion for the failing tests")):
        s = sp.add_parser(name, help=help_)
        _common(s)
        s.add_argument("matrix", nargs="?", help="matrix file (default: from config)")
        s.add_argument("--format", "-f", default="md" if name != "metrics" else "json",
                       choices=["md", "json"] + (["sarif", "github"] if name == "suggest" else []))
        s.add_argument("--output", "-o", help="write to this file instead of stdout")
        if name in ("suggest", "localize"):
            s.add_argument("--top", type=int, default=5 if name == "suggest" else 10)
        if name == "localize":
            s.add_argument("--changed-since", metavar="REF",
                           help="among equal scores, put blocks in files changed since REF first")
        if name == "suggest":
            s.add_argument("--changed-since", metavar="REF", help="only groups touching files changed since REF")
            s.add_argument("--file", action="append", dest="files", help="only groups touching this file")
            s.add_argument("--failing", action="store_true",
                           help="only groups run by failing tests, most suspicious first (before a fix)")
            s.add_argument("--min-size", type=int, default=2)

    k = sp.add_parser("check", help="compare two matrices: did the groups split?")
    _common(k)
    k.add_argument("before")
    k.add_argument("after")
    k.add_argument("--format", "-f", default="md", choices=["md", "json"])
    k.add_argument("--require-split", type=int, metavar="N",
                   help="exit 1 unless at least N groups split (use in an agent loop)")
    k.add_argument("--forbid-new-groups", action="store_true", help="exit 1 if the after-matrix has new groups")

    n = sp.add_parser("next", help="after a failure: which test to run or write next (information gain)")
    _common(n)
    n.add_argument("matrix", nargs="?", help="matrix with the failing run (default: from config)")
    n.add_argument("--baseline", "-b", help="matrix of a fuller run (e.g. main/nightly): its unrun tests are "
                   "the candidates to run")
    n.add_argument("--run", type=int, default=0, metavar="K",
                   help="run the best existing test K times (re-planning each time) and add it to the matrix")
    n.add_argument("--top", type=int, default=5)
    n.add_argument("--q", type=float, default=0.5, help="P(test fails | it runs the faulty block) (default 0.5)")
    n.add_argument("--eps", type=float, default=0.002, help="P(test fails | it does not) (default 0.002)")
    n.add_argument("--format", "-f", default="md", choices=["md", "json"])
    n.add_argument("--output", "-o")
    n.add_argument("--verbose", "-v", action="store_true")

    pr = sp.add_parser("probe", help="change code the tests run and see if any test notices "
                                            "(Python, Rust, Go, JavaScript, TypeScript)")
    _common(pr)
    pr.add_argument("matrix", nargs="?", help="matrix file (default: from config)")
    pr.add_argument("--changed-since", metavar="REF", help="only blocks in files changed since REF")
    pr.add_argument("--file", action="append", dest="files", help="only blocks in this file (repeatable)")
    pr.add_argument("--top", type=int, default=0, help="how many blocks to probe (default 0 = all)")
    pr.add_argument("--max-per-block", type=int, default=2,
                    help="mutations to try per block, including ones that do not build (default 2)")
    pr.add_argument("--jobs", "-j", type=int, default=0, help="parallel workers")
    pr.add_argument("--format", "-f", default="md", choices=["md", "json"])
    pr.add_argument("--output", "-o")
    pr.add_argument("--fail-on-unchecked", action="store_true", help="exit 1 if a change went unnoticed")
    pr.add_argument("--verbose", "-v", action="store_true")

    r = sp.add_parser("rank", help="where the block holding FILE:LINE ranks (evaluation)")
    _common(r)
    r.add_argument("where", metavar="FILE:LINE")
    r.add_argument("matrix", nargs="?")

    ci = sp.add_parser("ci", help="collect, report and apply the quality gate (for CI)")
    _common(ci)
    ci.add_argument("--matrix", help="use this matrix instead of running the tests")
    ci.add_argument("--changed-since", metavar="REF", help="scope suggestions and the gate to a change")
    ci.add_argument("--top", type=int, default=10)
    ci.add_argument("--report", help="write the Markdown report here (e.g. for a PR comment)")
    ci.add_argument("--sarif", help="write SARIF here (for code scanning)")
    ci.add_argument("--no-annotations", action="store_true", help="do not print GitHub annotations")
    ci.add_argument("--no-gate", action="store_true", help="report only; never fail")
    ci.add_argument("test_args", nargs=argparse.REMAINDER)

    sk = sp.add_parser("skill", help="install the AI-agent skill (SKILL.md) into a project")
    sk.add_argument("--root", default=None, help="project root (default: current directory)")
    sk.add_argument("--dest", default=".claude/skills/kiriwake",
                    help="folder to write, relative to the root (default: .claude/skills/kiriwake)")
    sk.add_argument("--force", action="store_true", help="overwrite an existing skill folder")
    sk.add_argument("--print", action="store_true", dest="show", help="print SKILL.md instead of installing")

    m = sp.add_parser("mcp", help="serve kiriwake to AI agents over MCP (stdio)")
    _common(m)
    return p


def _out(text: str, path: str | None) -> None:
    if path:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")


def _cfg(a: argparse.Namespace) -> Config:
    cfg = load_config(a.root or os.getcwd())
    if getattr(a, "lang", None):
        cfg.lang = a.lang
    if getattr(a, "adapter", None):
        cfg.adapter = a.adapter
    return cfg


def _runner_args(raw: list[str] | None) -> list[str]:
    args = list(raw or [])
    if args and args[0] == "--":
        args = args[1:]
    return args


def cmd_init(a: argparse.Namespace) -> int:
    root = os.path.abspath(a.root or os.getcwd())
    path = os.path.join(root, "kiriwake.toml")
    if os.path.exists(path) and not a.force:
        raise ConfigError(f"{path} already exists", hint="use --force to overwrite")
    adapter = a.adapter or detect_adapter(root)
    if adapter is None:
        raise ConfigError("could not detect the test framework", hint="pass --adapter")
    source = {"pytest": _guess_py_source(root), "jest": _first_dir(root, ["src", "lib"]) or ".",
              "go": "./...", "cargo": _first_dir(root, ["src"]) or ".", "command": "."}[adapter]
    lines = [
        "# kiriwake configuration. See docs/configuration.md for every key.",
        f'adapter = "{adapter}"',
        f'source = ["{source}"]',
        'matrix = ".kiriwake/matrix.json"',
        "",
        "# [gate]  # used by `kiriwake ci`",
        "# max_groups_in_changed_files = 0",
        "# max_largest_group = 8",
        "# min_ddu = 0.4",
    ]
    if adapter == "command":
        lines += ["", "[command]", '# list = "my-runner --list"',
                  '# run = "my-runner --only {test} --lcov {coverage_file}"', '# format = "lcov"']
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"wrote {path} (adapter: {adapter}, source: {source})")
    print("next: kiriwake collect && kiriwake suggest")
    return EXIT_OK


def _first_dir(root: str, names: list[str]) -> str | None:
    return next((n for n in names if os.path.isdir(os.path.join(root, n))), None)


def _guess_py_source(root: str) -> str:
    if os.path.isdir(os.path.join(root, "src")):
        return "src"
    for n in sorted(os.listdir(root)):
        if os.path.isfile(os.path.join(root, n, "__init__.py")) and n not in ("tests", "test"):
            return n
    return "."


def cmd_collect(a: argparse.Namespace) -> int:
    cfg = _cfg(a)
    if a.source:
        cfg.source = a.source
    if a.timeout:
        cfg.timeout = a.timeout
    if a.jobs:
        cfg.command.jobs = a.jobs
    extra = _runner_args(a.test_args)
    if extra:
        cfg.test_args = extra
    path, m = collect_matrix(cfg, a.out, a.verbose, merge=a.merge, in_process=True)
    an = analysis_from_matrix(cfg, m, cfg.lang)
    met = an.metrics()
    counts = m.counts()
    merged: dict[str, Any] = {"merged_tests": m.meta.get("merged_tests"),
                              "stale_sources": m.meta.get("stale_sources")} if a.merge else {}
    print(json.dumps({"matrix": path, "adapter": m.adapter, "outcomes": counts,
                      "seconds": m.meta.get("collect_seconds"), **{k: met[k] for k in (
                          "files", "blocks", "groups", "ambiguous_groups", "largest_group", "DDU")}, **merged},
                     ensure_ascii=False))
    for w in an.warnings:
        print(f"warning: {w}", file=sys.stderr)
    if a.merge and m.meta.get("stale_sources"):
        print("warning: source changed since the merged matrix was taken; coverage of the kept tests may be "
              f"stale: {', '.join(m.meta['stale_sources'])} (run a full `kiriwake collect`)", file=sys.stderr)
    return EXIT_OK


def cmd_suggest(a: argparse.Namespace) -> int:
    cfg = _cfg(a)
    an = analysis_for(cfg, a.matrix, cfg.lang)
    files = list(a.files or [])
    if a.changed_since:
        files += changed_files(cfg.root, a.changed_since)
    s = an.suggest(top=a.top, min_size=a.min_size, files=files if (a.files or a.changed_since) else None,
                   failing_only=a.failing)
    if a.format == "json":
        text = json.dumps(s, ensure_ascii=False, indent=1)
    elif a.format == "sarif":
        text = json.dumps(sarif(s), ensure_ascii=False, indent=1)
    elif a.format == "github":
        text = github_annotations(s)
    else:
        text = suggestions_markdown(s, an.msg)
    _out(text, a.output)
    return EXIT_OK


def cmd_metrics(a: argparse.Namespace) -> int:
    cfg = _cfg(a)
    an = analysis_for(cfg, a.matrix, cfg.lang)
    met = an.metrics()
    if a.format == "md":
        text = "| metric | value |\n|---|---|\n" + "\n".join(f"| {k} | {v} |" for k, v in met.items())
    else:
        text = json.dumps(met, ensure_ascii=False, indent=1)
    _out(text, a.output)
    return EXIT_OK


def cmd_localize(a: argparse.Namespace) -> int:
    cfg = _cfg(a)
    an = analysis_for(cfg, a.matrix, cfg.lang)
    if a.changed_since:
        an.changed = set(changed_files(cfg.root, a.changed_since))
    r = an.localize(a.top)
    _out(json.dumps(r, ensure_ascii=False, indent=1) if a.format == "json" else localize_markdown(r, an.msg),
         a.output)
    return EXIT_OK


def cmd_check(a: argparse.Namespace) -> int:
    cfg = _cfg(a)
    b, af = analysis_for(cfg, a.before, cfg.lang), analysis_for(cfg, a.after, cfg.lang)
    c = compare(b, af)
    _out(json.dumps(c, ensure_ascii=False, indent=1) if a.format == "json" else check_markdown(c, b.msg), None)
    if a.require_split is not None and c["split"] < a.require_split:
        print(f"kiriwake: only {c['split']} group(s) split, {a.require_split} required", file=sys.stderr)
        return EXIT_GATE
    if a.forbid_new_groups and c["new_groups"]:
        print(f"kiriwake: {len(c['new_groups'])} new group(s)", file=sys.stderr)
        return EXIT_GATE
    return EXIT_OK


def cmd_probe(a: argparse.Namespace) -> int:
    from .probe import choose_blocks, probe
    from .report import probe_markdown

    cfg = _cfg(a)
    an = analysis_for(cfg, a.matrix, cfg.lang)
    files: set[str] | None = None
    if a.files or a.changed_since:
        files = set(a.files or []) | (set(changed_files(cfg.root, a.changed_since)) if a.changed_since else set())
    r = probe(cfg, an, choose_blocks(an, files, a.top), a.verbose,
              max_per_block=a.max_per_block, jobs=a.jobs)
    _out(json.dumps(r, ensure_ascii=False, indent=1) if a.format == "json" else probe_markdown(r, an.msg), a.output)
    return EXIT_GATE if a.fail_on_unchecked and r["unchecked"] else EXIT_OK


def cmd_rank(a: argparse.Namespace) -> int:
    cfg = _cfg(a)
    an = analysis_for(cfg, a.matrix, cfg.lang)
    f, _, ln = a.where.rpartition(":")
    if not f or not ln.isdigit():
        raise ConfigError("expected FILE:LINE, e.g. src/app.py:42")
    print(json.dumps(an.rank(f, int(ln)), ensure_ascii=False))
    return EXIT_OK


def cmd_ci(a: argparse.Namespace) -> int:
    cfg = _cfg(a)
    extra = _runner_args(a.test_args)
    if extra:
        cfg.test_args = extra
    path = a.matrix
    if not path:
        path, _ = collect_matrix(cfg)
    an = analysis_for(cfg, path, cfg.lang)
    changed = changed_files(cfg.root, a.changed_since) if a.changed_since else None
    s = an.suggest(top=a.top, files=changed)
    groups_in_changed = None
    if changed is not None:
        groups_in_changed = len(an.suggest(top=10**6, files=changed)["groups"])
    md = suggestions_markdown(s, an.msg)
    violations = [] if a.no_gate else gate(cfg, s["metrics"], groups_in_changed)
    head = "## kiriwake: " + ("gate failed" if violations else "ok") + "\n\n"
    if violations:
        head += "".join(f"- {v}\n" for v in violations) + "\n"
    report = head + md
    if a.report:
        _out(report, a.report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(report + "\n")
    if a.sarif:
        _out(json.dumps(sarif(s), ensure_ascii=False, indent=1), a.sarif)
    if os.environ.get("GITHUB_ACTIONS") == "true" and not a.no_annotations:
        print(github_annotations(s, "warning" if violations else "notice"))
    met = s["metrics"]
    print(json.dumps({"matrix": path, "ambiguous_groups": met["ambiguous_groups"],
                      "largest_group": met["largest_group"], "DDU": met["DDU"],
                      "groups_in_changed_files": groups_in_changed, "violations": violations},
                     ensure_ascii=False))
    for w in an.warnings:
        print(f"warning: {w}", file=sys.stderr)
    return EXIT_GATE if violations else EXIT_OK


def cmd_next(a: argparse.Namespace) -> int:
    cfg = _cfg(a)
    if not (0 < a.eps < a.q < 1):
        raise ConfigError("need 0 < --eps < --q < 1")
    r = next_plan(cfg, a.matrix, a.baseline, a.q, a.eps, a.top, a.run, a.verbose)
    from .i18n import Messages

    _out(json.dumps(r, ensure_ascii=False, indent=1) if a.format == "json" else next_markdown(r, Messages(cfg.lang)),
         a.output)
    return EXIT_OK


def skill_dir() -> str:
    """The bundled skill: inside the wheel, or ``skills/kiriwake`` in a source checkout."""
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (os.path.join(here, "_data", "skill"),
              os.path.join(os.path.dirname(os.path.dirname(here)), "skills", "kiriwake")):
        if os.path.isfile(os.path.join(d, "SKILL.md")):
            return d
    raise ConfigError("the bundled skill was not found", hint="reinstall kiriwake")


def cmd_skill(a: argparse.Namespace) -> int:
    import shutil

    src = skill_dir()
    if a.show:
        with open(os.path.join(src, "SKILL.md"), encoding="utf-8") as fh:
            _out(fh.read(), None)
        return EXIT_OK
    root = os.path.abspath(a.root or os.getcwd())
    dest = a.dest if os.path.isabs(a.dest) else os.path.join(root, a.dest)
    if os.path.exists(dest) and not a.force:
        raise ConfigError(f"{dest} already exists", hint="pass --force to overwrite")
    shutil.copytree(src, dest, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    print(f"wrote {os.path.relpath(dest, root)}/SKILL.md")
    return EXIT_OK


def cmd_mcp(a: argparse.Namespace) -> int:
    from .mcp_server import serve

    return serve(root=a.root, lang=a.lang)


COMMANDS: dict[str, Any] = {
    "init": cmd_init, "collect": cmd_collect, "suggest": cmd_suggest, "metrics": cmd_metrics,
    "localize": cmd_localize, "check": cmd_check, "next": cmd_next, "rank": cmd_rank, "probe": cmd_probe, "ci": cmd_ci,
    "skill": cmd_skill, "mcp": cmd_mcp,
}


def main(argv: list[str] | None = None) -> int:
    p = _parser()
    a = p.parse_args(argv)
    if not a.cmd:
        p.print_help()
        return EXIT_USAGE
    try:
        rc: int = COMMANDS[a.cmd](a)
        return rc
    except KiriwakeError as e:
        print(f"kiriwake: error: {e}", file=sys.stderr)
        return e.exit_code
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return EXIT_OK
    except Exception:
        traceback.print_exc()
        print(f"kiriwake {__version__}: internal error. Please report it with the traceback above.",
              file=sys.stderr)
        return EXIT_INTERNAL



if __name__ == "__main__":
    sys.exit(main())
