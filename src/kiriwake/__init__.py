"""kiriwake — find code your test suite cannot tell apart, and suggest the test that would.

The package is split into a language-independent core (``model``, ``analysis``,
``report``) and per-language adapters (``adapters``: how to run tests and record
per-test coverage; ``blocks``: how to cut source into control-equivalent blocks).
"""

__version__ = "0.2.0"

from .analysis import Analysis
from .errors import KiriwakeError
from .model import Matrix

__all__ = ["Analysis", "KiriwakeError", "Matrix", "__version__"]
