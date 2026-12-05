"""Subprocess helpers shared by adapters."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from ..errors import AdapterUnavailable, CollectError


def require(tool: str, hint: str) -> str:
    path = shutil.which(tool)
    if not path:
        raise AdapterUnavailable(f"`{tool}` was not found on PATH", hint=hint)
    return path


def run(
    cmd: Sequence[str] | str,
    cwd: str,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
    verbose: bool = False,
    shell: bool = False,
) -> subprocess.CompletedProcess[str]:
    full_env = dict(os.environ)
    full_env.update(env or {})
    # Own process group (POSIX), so a timeout or Ctrl+C also stops what the tests started
    # themselves (a fixture server, a child the hung test spawned), not just the runner.
    group = os.name == "posix"
    try:
        proc = subprocess.Popen(
            cmd, cwd=cwd, env=full_env, shell=shell, text=True, start_new_session=group,
            stdout=None if verbose else subprocess.PIPE, stderr=None if verbose else subprocess.STDOUT,
        )
    except FileNotFoundError as e:
        raise CollectError(f"could not start {cmd if isinstance(cmd, str) else cmd[0]}: {e}") from e
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as e:
        _kill(proc, group)
        raise CollectError(f"test run timed out after {timeout:.0f}s",
                           hint="raise `timeout` in the config or narrow the tests with test_args") from e
    except BaseException:
        _kill(proc, group)
        raise
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, None)


def _kill(proc: subprocess.Popen[str], group: bool) -> None:
    if group:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.communicate(timeout=5)  # reap; a child outside the group may still hold the pipe


def tail(text: str | None, n: int = 30) -> str:
    if not text:
        return ""
    lines = text.rstrip().splitlines()
    return "\n".join(lines[-n:])


def python() -> str:
    return sys.executable


_PR_SET_CHILD_SUBREAPER = 36
_PR_GET_CHILD_SUBREAPER = 37


def _prctl() -> Any:
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    return libc.prctl


def _our_children() -> set[int]:
    me = os.getpid()
    kids: set[int] = set()
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat", encoding="ascii", errors="replace") as fh:
                ppid = int(fh.read().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            continue
        if ppid == me:
            kids.add(int(d))
    return kids


@contextlib.contextmanager
def reap_orphans() -> Iterator[None]:
    """While a test run is in progress, adopt what its tests leave behind; stop it at the end.

    Linux only (``PR_SET_CHILD_SUBREAPER``): a process a test started and then left running
    (a server it never shut down, one moved to its own session with ``setsid``) is re-parented
    to kiriwake instead of init, and is killed and reaped when the run ends, so it can neither
    outlive kiriwake nor hold a port the next run needs. Children kiriwake already had before
    the run are left alone. Elsewhere, or if ``prctl`` is unavailable, this does nothing.
    """
    if not sys.platform.startswith("linux"):
        yield
        return
    try:
        import ctypes

        prctl = _prctl()
        flag = ctypes.c_int(0)
        already = prctl(_PR_GET_CHILD_SUBREAPER, ctypes.byref(flag), 0, 0, 0) == 0 and flag.value != 0
        if not already and prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
            yield
            return
        before = _our_children()
    except (OSError, AttributeError):
        yield
        return
    try:
        yield
    finally:
        for _ in range(20):  # a killed orphan's own children are adopted in turn
            left = _our_children() - before
            if not left:
                break
            for pid in left:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, signal.SIGKILL)
            for pid in left:
                with contextlib.suppress(ChildProcessError):
                    os.waitpid(pid, 0)
        if not already:
            prctl(_PR_SET_CHILD_SUBREAPER, 0, 0, 0, 0)
