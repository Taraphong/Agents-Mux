"""Local evaluation engine for prompt and model regression checks.

The package is deliberately small and file-backed: suites are JSON fixtures
under ``evals/suites/`` and run results stay in ``logs/evals/`` on this machine.
Importing this package has no side effects and does not read settings or
connect to a provider.
"""

from __future__ import annotations

__all__ = []
