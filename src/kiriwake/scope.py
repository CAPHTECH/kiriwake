"""Which files a change touched (for PR-scoped suggestions and gates)."""

from __future__ import annotations

import os
import subprocess

from .errors import ConfigError


def changed_files(root: str, ref: str) -> list[str]:
    """Files changed between ``ref`` and the working tree, relative to ``root``."""
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=root, capture_output=True,
                             text=True, check=True).stdout.strip()
        base = subprocess.run(["git", "merge-base", ref, "HEAD"], cwd=root, capture_output=True, text=True)
        rev = base.stdout.strip() if base.returncode == 0 and base.stdout.strip() else ref
        out = subprocess.run(["git", "diff", "--name-only", rev], cwd=root, capture_output=True, text=True,
                             check=True).stdout
        untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=root,
                                   capture_output=True, text=True).stdout
    except FileNotFoundError as e:
        raise ConfigError("--changed-since needs git on PATH") from e
    except subprocess.CalledProcessError as e:
        raise ConfigError(f"git could not diff against {ref!r}: {(e.stderr or '').strip()}",
                          hint="in CI, fetch enough history (actions/checkout with fetch-depth: 0)") from e
    files = []
    for f in (out + untracked).splitlines():
        if not f.strip():
            continue
        rel = os.path.relpath(os.path.join(top, f.strip()), root).replace(os.sep, "/")
        if not rel.startswith(".."):
            files.append(rel)
    return sorted(set(files))
