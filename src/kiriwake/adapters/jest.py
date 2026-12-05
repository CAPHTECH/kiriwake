"""Jest adapter (JavaScript / TypeScript).

Runs Jest once with coverage on and a wrapping test environment that diffs istanbul's
statement counters around each test, so per-test coverage comes from a single run.
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import tempfile

from ..config import Config
from ..errors import BuildError, CollectError
from ..model import Matrix
from ._proc import require, run, tail

ENV_JS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "_data", "jest-environment.js")


# A test file that could not load a source because it does not parse / type-check: Jest
# prints "Test suite failed to run" followed by a SyntaxError, a ts-jest diagnostic
# (TS1005, TS2322, ...) or babel's "Jest encountered an unexpected token".
_LOAD_FAILED = re.compile(r"Test suite failed to run")
_COMPILE_ERROR = re.compile(r"SyntaxError|Jest encountered an unexpected token|\bTS\d{4}\b")


def _build_failed(out: str) -> bool:
    return bool(_LOAD_FAILED.search(out) and _COMPILE_ERROR.search(out))


def _jest_command(root: str) -> list[str]:
    local = os.path.join(root, "node_modules", ".bin", "jest")
    if os.path.exists(local):
        return [local]
    require("npx", "install Node.js and run `npm install --save-dev jest` in the project")
    return ["npx", "--no-install", "jest"]


def collect(cfg: Config, verbose: bool = False) -> Matrix:
    require("node", "install Node.js (https://nodejs.org)")
    out = tempfile.mkdtemp(prefix="kiriwake-jest-")
    covdir = tempfile.mkdtemp(prefix="kiriwake-jest-cov-")
    try:
        cmd = [*_jest_command(cfg.root), "--coverage", "--coverageProvider=babel",
               f"--coverageDirectory={covdir}", "--coverageReporters=none",
               f"--testEnvironment={ENV_JS}", "--ci", "--silent"]
        for s in cfg.source:
            cmd.append(f"--collectCoverageFrom={s.rstrip('/')}/**/*.{{js,jsx,ts,tsx,mjs,cjs}}" if
                       os.path.isdir(os.path.join(cfg.root, s)) else f"--collectCoverageFrom={s}")
        cmd += cfg.test_args
        if cfg.only:  # ids are "file::describe > test"; jest -t matches "describe test"
            parts = [t.partition("::") for t in cfg.only]
            names = sorted({" ".join(rest.split(" > ")) for _f, _s, rest in parts if rest})
            if names:
                cmd += ["-t", "^(" + "|".join(re.escape(n) for n in names) + ")$"]
            cmd += ["--runTestsByPath", *sorted({f for f, _s, _r in parts})]
        env = {"KIRIWAKE_JEST_OUT": out, "KIRIWAKE_ROOT": cfg.root,
               "KIRIWAKE_JEST_BASE_ENV": cfg.base_env or "node"}
        r = run(cmd, cfg.root, env, cfg.timeout, verbose)
        files = sorted(glob.glob(os.path.join(out, "*.json")))
        broken = _build_failed(r.stdout or "")
        if not files:
            raise (BuildError if broken else CollectError)(
                f"jest exited with code {r.returncode} and recorded no tests",
                hint="check that `npx jest` runs in this project; a custom testEnvironment must be set via "
                     "`base_env` (node, jsdom, or the module name)" + ("" if verbose else "\n" + tail(r.stdout)),
            )
        m = Matrix(cfg.root, adapter="jest")
        for f in files:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            for rec in data["records"]:
                m.add_test(rec["id"], rec["outcome"], {k: v for k, v in rec["lines"].items()},
                           rec.get("duration"))
            for src, lines in data.get("executable", {}).items():
                m.add_executable(src, lines)
        m.files = {k: v for k, v in m.files.items() if not k.startswith("..")}
        m.meta["runner_exit_code"] = r.returncode
        if broken:
            m.meta["build_failed"] = True
        return m
    finally:
        shutil.rmtree(out, ignore_errors=True)
        shutil.rmtree(covdir, ignore_errors=True)
