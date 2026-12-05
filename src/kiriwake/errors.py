"""Errors and process exit codes.

Exit codes are part of the public interface, because CI pipelines branch on them:

====  ==========================================================
0     success
1     a quality gate failed (``check --fail-...`` / ``ci``)
2     bad usage or configuration
3     test collection failed or produced no usable data
4     unexpected internal error (a bug in kiriwake)
====  ==========================================================
"""

from __future__ import annotations

EXIT_OK = 0
EXIT_GATE = 1
EXIT_USAGE = 2
EXIT_COLLECT = 3
EXIT_INTERNAL = 4


class KiriwakeError(Exception):
    """An error kiriwake can explain to the user. ``hint`` says what to do about it."""

    exit_code = EXIT_INTERNAL

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self) -> str:
        return self.message if not self.hint else f"{self.message}\n  hint: {self.hint}"


class ConfigError(KiriwakeError):
    exit_code = EXIT_USAGE


class MatrixFormatError(KiriwakeError):
    exit_code = EXIT_USAGE


class CollectError(KiriwakeError):
    exit_code = EXIT_COLLECT


class BuildError(CollectError):
    """The code under test did not build (compile error, or a source the test runner could
    not load), so no test ran. ``probe`` counts such a change as invalid, not as noticed."""


class AdapterUnavailable(KiriwakeError):
    """An optional dependency or external tool needed by an adapter is missing."""

    exit_code = EXIT_USAGE
