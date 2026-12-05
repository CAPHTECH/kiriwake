"""Generic adapter for any language: run each test in its own process and read the
coverage file it leaves behind (LCOV or Go cover profile). Also the Go adapter, which is
this adapter with the commands filled in.

Slower than a single-run adapter (one process per test, run in parallel), but it needs
nothing from the test framework except "run one test" and "write coverage".
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ..config import Config
from ..errors import BuildError, CollectError, ConfigError
from ..model import Matrix
from ._proc import require, run, tail
from .formats import Coverage, read_gocover, read_lcov


@dataclass
class TestCase:
    id: str
    vars: dict[str, str]

    __test__ = False


def _run_all(
    cfg: Config,
    cases: list[TestCase],
    template: str,
    reader: Callable[[str], Coverage],
    adapter: str,
    verbose: bool,
    build_failed: re.Pattern[str] | None = None,
) -> Matrix:
    if cfg.only is not None:
        keep = set(cfg.only)
        cases = [c for c in cases if c.id in keep]
        if not cases:
            raise CollectError("none of the requested tests exist", hint=", ".join(sorted(keep))[:500])
    jobs = cfg.command.jobs or min(8, os.cpu_count() or 2)
    tmp = tempfile.mkdtemp(prefix="kiriwake-cmd-")
    deadline = time.monotonic() + cfg.timeout
    m = Matrix(cfg.root, adapter=adapter)
    failures: list[str] = []
    broken: list[str] = []  # tests whose run said the code did not build (``build_failed``)

    def one(i: int, case: TestCase) -> tuple[TestCase, str, Coverage, float]:
        covfile = os.path.join(tmp, f"{i}.cov")
        vars_ = {**case.vars, "coverage_file": shlex.quote(covfile)}
        cmd = template.format(**vars_)
        left = deadline - time.monotonic()
        if left <= 0:
            raise CollectError(f"test run timed out after {cfg.timeout:.0f}s")
        t0 = time.monotonic()
        r = run(cmd, cfg.root, None, left, False, shell=True)
        dur = time.monotonic() - t0
        if verbose:
            print(f"[kiriwake] {case.id}: exit {r.returncode} ({dur:.1f}s)", flush=True)
        if not os.path.exists(covfile):
            if build_failed is not None and build_failed.search(r.stdout or ""):
                broken.append(case.id)
            failures.append(f"{case.id}: exit {r.returncode}, no coverage file\n{tail(r.stdout, 8)}")
            return case, "error", {}, dur
        cov = reader(covfile)
        return case, ("passed" if r.returncode == 0 else "failed"), cov, dur

    try:
        with ThreadPoolExecutor(max_workers=jobs) as ex:
            results = list(ex.map(lambda a: one(*a), enumerate(cases)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for case, outcome, cov, dur in results:
        m.add_test(case.id, outcome, {f: c for f, (c, _) in cov.items() if c}, dur)
        for f, (_, exe) in cov.items():
            m.add_executable(f, exe)
    m.files = {k: v for k, v in m.files.items() if not k.startswith("..")}
    if failures and len(failures) == len(cases):
        err = BuildError if broken else CollectError
        raise err("no test produced a coverage file", hint=failures[0])
    if broken:
        m.meta["build_failed"] = broken[:20]
    if failures:
        m.meta["errors"] = failures[:20]
    return m


# ---- generic command ------------------------------------------------------
def collect_command(cfg: Config, verbose: bool = False) -> Matrix:
    c = cfg.command
    if not c.list or not c.run:
        raise ConfigError("the command adapter needs [command] list and run",
                          hint="see docs/adapters.md#command for examples")
    if "{coverage_file}" not in c.run or "{test}" not in c.run:
        raise ConfigError("[command] run must contain {test} and {coverage_file}")
    r = run(c.list, cfg.root, None, cfg.timeout, False, shell=True)
    if r.returncode != 0:
        raise CollectError(f"[command] list exited with {r.returncode}", hint=tail(r.stdout))
    ids = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
    if not ids:
        raise CollectError("[command] list printed no test ids")
    cases = [TestCase(t, {"test": shlex.quote(t), "test_regex": shlex.quote(f"^{re.escape(t)}$")}) for t in ids]
    base = cfg.root
    if c.format == "lcov":
        reader: Callable[[str], Coverage] = lambda p: read_lcov(p, base)  # noqa: E731
    else:
        mods = _go_modules(cfg.root)
        reader = lambda p: read_gocover(p, mods)  # noqa: E731
    return _run_all(cfg, cases, c.run, reader, "command", verbose)


# ---- Go ------------------------------------------------------------------
def _go_modules(root: str) -> dict[str, str]:
    if not shutil.which("go"):
        return {}
    r = run(["go", "list", "-m", "-json"], root, None, 120, False)
    mods: dict[str, str] = {}
    dec = json.JSONDecoder()
    s = (r.stdout or "").strip()
    i = 0
    while i < len(s):
        try:
            obj, j = dec.raw_decode(s, i)
        except ValueError:
            break
        if isinstance(obj, dict) and obj.get("Path") and obj.get("Dir"):
            mods[obj["Path"]] = obj["Dir"]
        i = j
        while i < len(s) and s[i].isspace():
            i += 1
    return mods


# `go test` ends a package that did not compile (or vet) with "FAIL <pkg> [build failed]".
_GO_BUILD_FAILED = re.compile(r"\[(build|setup) failed\]")


def collect_go(cfg: Config, verbose: bool = False) -> Matrix:
    require("go", "install Go (https://go.dev/dl/)")
    pkgs = cfg.test_args or ["./..."]
    r = run(["go", "test", "-list", ".*", *pkgs], cfg.root, None, cfg.timeout, False)
    cases: list[TestCase] = []
    pending: list[str] = []
    for ln in (r.stdout or "").splitlines():
        s = ln.strip()
        if re.match(r"^(Test|Example|Fuzz)\w*$", s):
            if not s.startswith("Benchmark"):
                pending.append(s)
        elif s.startswith("ok") or s.startswith("?"):
            parts = s.split()
            pkg = parts[1] if len(parts) > 1 else ""
            for name in pending:
                if name.startswith("Fuzz"):
                    continue
                cases.append(TestCase(f"{pkg}::{name}", {
                    "test": shlex.quote(name), "test_regex": shlex.quote(f"^{name}$"), "package": shlex.quote(pkg)}))
            pending = []
    broken = r.returncode != 0 and bool(_GO_BUILD_FAILED.search(r.stdout or ""))
    if r.returncode != 0 and not cases:
        err = BuildError if broken else CollectError
        raise err(f"`go test -list` failed with exit {r.returncode}", hint=tail(r.stdout))
    if broken and cfg.only is not None and not set(cfg.only) <= {c.id for c in cases}:
        # A package that did not build lists no tests; the requested ones are among them.
        raise BuildError(f"`go test -list` failed with exit {r.returncode}", hint=tail(r.stdout))
    if not cases:
        raise CollectError("no Go tests found", hint=f"looked in {' '.join(pkgs)}")
    coverpkg = ",".join(os.path.join(".", s, "...") if s not in (".", "./...") else "./..."
                        for s in (cfg.source or ["./..."]))
    template = f"go test -count=1 -run {{test_regex}} -coverprofile={{coverage_file}} -coverpkg={coverpkg} {{package}}"
    mods = _go_modules(cfg.root)
    return _run_all(cfg, cases, template, lambda p: read_gocover(p, mods), "go", verbose, _GO_BUILD_FAILED)
