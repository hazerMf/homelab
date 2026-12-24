#!/usr/bin/env python3
"""Master test runner for the homelab repository.

Runs all zero-dependency homelab tests (`tests/test_*.py`), plus CrateDrop's
application tests (`services/cratedrop/tests/test_*.py`) whenever FastAPI,
mutagen, Pillow, and httpx are available in the active Python environment.

Usage:
    python3 tests/run_tests.py
"""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


def _cratedrop_deps_available() -> bool:
    return all(importlib.util.find_spec(mod) is not None for mod in ("fastapi", "mutagen", "PIL", "httpx"))


def main() -> int:
    tests_dir = Path(__file__).resolve().parent
    repo_dir = tests_dir.parent
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()

    suite.addTests(loader.discover(start_dir=str(tests_dir), pattern="test_*.py"))

    cratedrop_root = repo_dir / "services" / "cratedrop"
    cratedrop_tests = cratedrop_root / "tests"
    if cratedrop_tests.is_dir():
        if _cratedrop_deps_available():
            if str(cratedrop_root) not in sys.path:
                sys.path.insert(0, str(cratedrop_root))
            suite.addTests(
                loader.discover(
                    start_dir=str(cratedrop_tests),
                    top_level_dir=str(cratedrop_tests),
                    pattern="test_*.py",
                )
            )
        else:
            print(
                "[INFO] Skipping services/cratedrop/tests (install services/cratedrop/requirements.txt to run them).",
                file=sys.stderr,
            )

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
