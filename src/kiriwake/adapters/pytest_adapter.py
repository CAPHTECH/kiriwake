"""pytest adapter: runs pytest once with per-test line coverage."""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile

from ..config import Config
from ..errors import AdapterUnavailable, CollectError
from ..model import Matrix
from ._proc import python, run, tail


def _omit(cfg: Config) -> list[str]:
    out = []
    for p in cfg.excludes:
        out.append(os.path.join(cfg.root, p))
    return out


def _overlaps_self(sources: list[str], pkg_dir: str) -> bool:
    pkg_real = os.path.realpath(pkg_dir)
    for s in sources:
        sr = os.path.realpath(s)
        if sr == pkg_real or sr.startswith(pkg_real + os.sep) or pkg_real.startswith(sr.rstrip(os.sep) + os.sep):
            return True
    return False


def _can_run_in_process(cfg: Config, source: list[str], pkg_dir: str) -> bool:
    return (
        "pytest" not in sys.modules
        and not os.environ.get("PYTEST_CURRENT_TEST")
        and not cfg.only
        and not _overlaps_self(source, pkg_dir)
    )


def _collect_in_process(cfg: Config, source: list[str], omit: list[str], verbose: bool) -> Matrix:
    import pytest

    from . import pytest_plugin

    keys = ("KIRIWAKE_OUT", "KIRIWAKE_SOURCE", "KIRIWAKE_OMIT", "KIRIWAKE_ROOT")
    saved_env = {k: os.environ.get(k) for k in keys}
    saved_cwd = os.getcwd()
    saved_path = list(sys.path)
    saved_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    os.environ["KIRIWAKE_OUT"] = "__memory__"
    os.environ["KIRIWAKE_SOURCE"] = ",".join(source)
    os.environ["KIRIWAKE_OMIT"] = ",".join(omit)
    os.environ["KIRIWAKE_ROOT"] = cfg.root
    args = ["-p", "no:cacheprovider", "-q", *cfg.test_args]
    buf = io.StringIO()
    try:
        os.chdir(cfg.root)
        if cfg.root not in sys.path:
            sys.path.insert(0, cfg.root)
        if verbose:
            rc = int(pytest.main(args, plugins=[pytest_plugin]))
        else:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = int(pytest.main(args, plugins=[pytest_plugin]))
    finally:
        sys.dont_write_bytecode = saved_dont_write
        os.chdir(saved_cwd)
        sys.path[:] = saved_path
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    m = pytest_plugin._last_matrix
    pytest_plugin._last_matrix = None
    if m is None:
        raise CollectError(
            f"pytest exited with code {rc} and wrote no data",
            hint=("no tests were collected" if rc == 5 else "see the pytest output above")
            + ("" if verbose else "\n" + tail(buf.getvalue())),
        )
    assert isinstance(m, Matrix)
    m.meta["runner_exit_code"] = rc
    return m


def collect(cfg: Config, verbose: bool = False, in_process: bool = False) -> Matrix:
    pkg_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    source = [os.path.join(cfg.root, s) for s in (cfg.source or ["."])]
    for s in source:
        if not os.path.exists(s):
            raise CollectError(f"source path does not exist: {s}", hint="fix `source` in the config or --source")
    omit = _omit(cfg)
    if in_process and _can_run_in_process(cfg, source, pkg_dir):
        try:
            return _collect_in_process(cfg, source, omit, verbose)
        except ImportError as e:
            raise AdapterUnavailable(
                f"the pytest adapter needs {e.name} in this Python ({python()})",
                hint="pip install 'kiriwake[python]' into the environment that runs your tests",
            ) from e
    try:
        import pytest  # noqa: F401
        if sys.version_info < (3, 12) or os.environ.get("KIRIWAKE_COV_BACKEND") == "coverage":
            import coverage  # noqa: F401
    except ImportError as e:
        raise AdapterUnavailable(
            f"the pytest adapter needs {e.name} in this Python ({python()})",
            hint="pip install 'kiriwake[python]' into the environment that runs your tests",
        ) from e
    fd, out = tempfile.mkstemp(prefix="kiriwake-", suffix=".json")
    os.close(fd)
    os.unlink(out)
    here = os.path.dirname(pkg_dir)
    env = {
        "KIRIWAKE_OUT": out,
        "KIRIWAKE_SOURCE": ",".join(source),
        "KIRIWAKE_OMIT": ",".join(omit),
        "KIRIWAKE_ROOT": cfg.root,
        "PYTHONPATH": os.pathsep.join(x for x in (here, os.environ.get("PYTHONPATH", "")) if x),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    cmd = [python(), "-m", "pytest", "-p", "kiriwake.adapters.pytest_plugin", "-p", "no:cacheprovider",
           "-q", *cfg.test_args, *(cfg.only or [])]
    r = run(cmd, cfg.root, env, cfg.timeout, verbose)
    if not os.path.exists(out):
        # 5 = no tests collected; 2/3/4 = interrupted, internal error, usage error
        raise CollectError(
            f"pytest exited with code {r.returncode} and wrote no data",
            hint=("no tests were collected" if r.returncode == 5 else "see the pytest output above")
            + ("" if verbose else "\n" + tail(r.stdout)),
        )
    try:
        m = Matrix.load(out)
    finally:
        os.unlink(out)
    m.meta["runner_exit_code"] = r.returncode
    return m
