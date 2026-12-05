"""Rust adapter: ``cargo test`` with LLVM source-based coverage, one process per test.

The test binaries are built once with ``-C instrument-coverage`` into a separate target
directory (so the project's normal build cache is left alone). Each test then runs on
its own (``--exact``), and its raw profile is turned into LCOV with ``llvm-profdata`` and
``llvm-cov`` from rustup's ``llvm-tools-preview`` component.

No cargo plugin is needed. Arguments in ``test_args`` go to ``cargo test`` (for
example ``["--workspace"]`` or ``["-p", "mycrate"]``).
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ..config import Config
from ..errors import AdapterUnavailable, BuildError, CollectError
from ..model import Matrix
from ._proc import require, run, tail
from .formats import Coverage, read_lcov

_HINT_TOOLS = "rustup component add llvm-tools-preview  (or put llvm-profdata and llvm-cov on PATH)"


@dataclass
class _Bin:
    target: str      # cargo target name: crate name for unit tests, file stem for tests/*.rs
    exe: str
    cwd: str         # the package directory; cargo runs tests from there


@dataclass
class _Case:
    id: str
    name: str
    bin: _Bin


def llvm_tool(name: str) -> str:
    """Find an LLVM tool that matches rustc's LLVM (rustup's llvm-tools first, then PATH)."""
    rustc = shutil.which("rustc")
    if rustc:
        r = run([rustc, "--print", "sysroot"], os.getcwd(), None, 60, False)
        sysroot = (r.stdout or "").strip()
        hits = sorted(glob.glob(os.path.join(sysroot, "lib", "rustlib", "*", "bin", name)))
        if hits:
            return hits[0]
    path = shutil.which(name)
    if path:
        return path
    raise AdapterUnavailable(f"`{name}` was not found", hint=_HINT_TOOLS)


def _build(cfg: Config, target_dir: str, prof_dir: str, verbose: bool) -> list[_Bin]:
    cargo = require("cargo", "install Rust (https://rustup.rs)")
    flags = (os.environ.get("RUSTFLAGS", "") + " -C instrument-coverage").strip()
    env = {"RUSTFLAGS": flags, "CARGO_TARGET_DIR": target_dir, "CARGO_INCREMENTAL": "0",
           "LLVM_PROFILE_FILE": os.path.join(prof_dir, "build-%p-%m.profraw")}
    cmd = [cargo, "test", "--no-run", "--message-format=json", *cfg.test_args]
    r = run(cmd, cfg.root, env, cfg.timeout, False)
    bins: list[_Bin] = []
    for ln in (r.stdout or "").splitlines():
        if not ln.startswith("{"):
            continue
        try:
            msg = json.loads(ln)
        except ValueError:
            continue
        if msg.get("reason") != "compiler-artifact" or not msg.get("executable"):
            continue
        if not (msg.get("profile") or {}).get("test"):
            continue
        tgt = msg.get("target") or {}
        manifest = msg.get("manifest_path") or os.path.join(cfg.root, "Cargo.toml")
        bins.append(_Bin(str(tgt.get("name", "?")), msg["executable"], os.path.dirname(manifest)))
    if r.returncode != 0:
        errors = [json.loads(x).get("message", {}).get("rendered", "") for x in (r.stdout or "").splitlines()
                  if x.startswith("{") and '"compiler-message"' in x and '"level":"error"' in x]
        raise BuildError(f"`cargo test --no-run` failed with exit {r.returncode}",
                           hint=("\n".join(e for e in errors if e)[-3000:] or tail(r.stdout)))
    if verbose:
        for b in bins:
            print(f"[kiriwake] test binary {b.target}: {b.exe}", flush=True)
    return bins


def _list(b: _Bin, cfg: Config, prof_dir: str) -> list[_Case]:
    # The binary is instrumented: send its profile to prof_dir, not default_*.profraw in the package.
    r = run([b.exe, "--list", "--format", "terse"], b.cwd,
            {"LLVM_PROFILE_FILE": os.path.join(prof_dir, "list-%p-%m.profraw")}, 120, False)
    cases = []
    for ln in (r.stdout or "").splitlines():
        m = re.match(r"^(.*): test$", ln.strip())
        if m:
            cases.append(_Case(f"{b.target}::{m.group(1)}", m.group(1), b))
    return cases


def _outcome(returncode: int, out: str) -> str:
    m = re.search(r"test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored", out)
    if m and int(m.group(3)) > 0 and int(m.group(1)) == 0 and int(m.group(2)) == 0:
        return "skipped"
    if returncode == 0:
        return "passed"
    return "failed" if m and int(m.group(2)) > 0 else "error"


def collect(cfg: Config, verbose: bool = False) -> Matrix:
    profdata = llvm_tool("llvm-profdata")
    llvm_cov = llvm_tool("llvm-cov")
    target_dir = os.path.join(cfg.root, "target", "kiriwake")
    tmp = tempfile.mkdtemp(prefix="kiriwake-cargo-")
    deadline = time.monotonic() + cfg.timeout
    m = Matrix(cfg.root, adapter="cargo")
    problems: list[str] = []
    try:
        bins = _build(cfg, target_dir, tmp, verbose)
        cases = [c for b in bins for c in _list(b, cfg, tmp)]
        if cfg.only is not None:
            keep = set(cfg.only)
            cases = [c for c in cases if c.id in keep]
        if not cases:
            raise CollectError("no Rust tests found", hint="`cargo test -- --list` lists none")
        limit = cfg.timeout
        if cfg.test_timeout is not None and time.monotonic() + cfg.test_timeout < deadline:
            limit = cfg.test_timeout  # a changed line that hangs a test must not wait out `timeout`
            deadline = time.monotonic() + limit
        ignore = r"(\.cargo/registry|\.cargo/git|/rustc/|/target/|/lib/rustlib/)"

        def one(i: int, c: _Case) -> tuple[_Case, str, Coverage, float]:
            d = os.path.join(tmp, str(i))
            os.makedirs(d)
            left = deadline - time.monotonic()
            if left <= 0:
                raise CollectError(f"test run timed out after {limit:.0f}s")
            t0 = time.monotonic()
            r = run([c.bin.exe, "--exact", c.name, "--test-threads=1"], c.bin.cwd,
                    {"LLVM_PROFILE_FILE": os.path.join(d, "%p-%m.profraw")}, left, False)
            dur = time.monotonic() - t0
            outcome = _outcome(r.returncode, r.stdout or "")
            if verbose:
                sys.stdout.write(f"[kiriwake] {c.id}: {outcome} ({dur:.1f}s)\n")
                sys.stdout.flush()
            raws = glob.glob(os.path.join(d, "*.profraw"))
            if not raws:
                problems.append(f"{c.id}: no profile written\n{tail(r.stdout, 8)}")
                return c, "error", {}, dur
            pd = os.path.join(d, "t.profdata")
            rm = run([profdata, "merge", "-sparse", *raws, "-o", pd], d, None, 120, False)
            lcov = os.path.join(d, "t.lcov")
            with open(lcov, "w", encoding="utf-8") as fh:  # stdout only: warnings must not leak into LCOV
                re_ = subprocess.run([llvm_cov, "export", "-format=lcov", f"-instr-profile={pd}",
                                      f"-ignore-filename-regex={ignore}", c.bin.exe],
                                     cwd=d, stdout=fh, stderr=subprocess.PIPE, text=True, timeout=300)
            if rm.returncode != 0 or re_.returncode != 0:
                problems.append(f"{c.id}: llvm tools failed\n{tail(rm.stdout, 4)}{tail(re_.stderr, 4)}")
                return c, outcome, {}, dur
            return c, outcome, read_lcov(lcov, c.bin.cwd), dur

        jobs = cfg.command.jobs or min(8, os.cpu_count() or 2)
        with ThreadPoolExecutor(max_workers=jobs) as ex:
            results = list(ex.map(lambda a: one(*a), enumerate(cases)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    src_roots = [os.path.join(cfg.root, s) for s in (cfg.source or ["."])]
    real_roots = [os.path.realpath(s) for s in src_roots]

    def wanted(path: str) -> bool:
        rp = os.path.realpath(path)
        return any(rp == r or rp.startswith(r.rstrip(os.sep) + os.sep) for r in real_roots)

    for c, outcome, cov, dur in results:
        m.add_test(c.id, outcome, {f: hit for f, (hit, _) in cov.items() if hit and wanted(f)}, dur)
        for f, (_, exe) in cov.items():
            if wanted(f):
                m.add_executable(f, exe)
    m.files = {k: v for k, v in m.files.items() if not k.startswith("..")}
    if problems:
        m.meta["errors"] = problems[:20]
        if len(problems) == len(results):
            raise CollectError("no test produced coverage", hint=problems[0])
    return m


def run_tests_hint() -> str:
    return "cargo test"
