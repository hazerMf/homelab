#!/usr/bin/env python3
"""Master test runner for the homelab repository.

Zero external Python dependencies required. Works on Linux, macOS, WSL, and Windows.
Usage:
    python3 tests/run_tests.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path


def main() -> int:
    tests_dir = Path(__file__).resolve().parent
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(tests_dir), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
