"""The subprocess helper the adapters run tests with."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from kiriwake.adapters._proc import run
from kiriwake.errors import CollectError


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as fh:  # a zombie is dead
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:  # reaped in between
        return False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_timeout_also_stops_what_the_test_started(tmp_path: Path) -> None:
    pidfile = tmp_path / "child.pid"
    # The test starts its own child (a fixture server, say), then hangs.
    script = f"sleep 60 & echo $! > {pidfile}; sleep 60"
    t0 = time.monotonic()
    with pytest.raises(CollectError, match="timed out"):
        run(["sh", "-c", script], str(tmp_path), timeout=1)
    assert time.monotonic() - t0 < 10
    child = int(pidfile.read_text())
    for _ in range(50):
        if not _alive(child):
            break
        time.sleep(0.1)
    alive = _alive(child)
    if alive:
        os.kill(child, 9)
    assert not alive, "the hung test's own child outlived the timeout"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_CHILD_SUBREAPER")
def test_what_a_test_moves_to_its_own_session_is_stopped_after_the_run(tmp_path: Path) -> None:
    from kiriwake.adapters._proc import reap_orphans

    pidfile = tmp_path / "daemon.pid"
    # A test that starts a server in its own session and returns without stopping it.
    script = (f"setsid sh -c 'echo $$ > {pidfile}; exec sleep 60' "
              "< /dev/null > /dev/null 2>&1 & sleep 0.3")
    with reap_orphans():
        r = run(["sh", "-c", script], str(tmp_path), timeout=30)
        assert r.returncode == 0
        daemon = int(pidfile.read_text())
        assert _alive(daemon)  # still running when the test run returns
    alive = _alive(daemon)
    if alive:
        os.kill(daemon, 9)
    assert not alive, "a process the tests left in its own session outlived the run"
