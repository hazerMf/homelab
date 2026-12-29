#!/usr/bin/env python3
"""Master test runner for the homelab repository.

Runs all zero-dependency homelab tests (`tests/test_*.py`), plus CrateDrop's
and MAGI-OS's application test suites in isolated subprocesses (to avoid
`app.*` package collisions) whenever their dependencies are installed in the
active Python environment.

Usage:
    python3 tests/run_tests.py
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path


def _deps_available(modules: tuple[str, ...]) -> bool:
    return all(importlib.util.find_spec(mod) is not None for mod in modules)


def _run_service_suite(service_root: Path, label: str, req_file: str) -> bool:
    tests_dir = service_root / "tests"
    if not tests_dir.is_dir():
        return True
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{service_root}{os.pathsep}{existing_pp}" if existing_pp else str(service_root)
    print(f"\n=== Running {label} tests ({tests_dir.relative_to(service_root.parent.parent)}) ===", flush=True)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "unittest",
            "discover",
            "-s",
            str(tests_dir),
            "-t",
            str(tests_dir),
            "-p",
            "test_*.py",
            "-v",
        ],
        cwd=str(service_root),
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        print(f"[FAIL] {label} tests failed (see {req_file} / output above).", file=sys.stderr, flush=True)
        return False
    return True


def main() -> int:
    tests_dir = Path(__file__).resolve().parent
    repo_dir = tests_dir.parent
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(tests_dir), pattern="test_*.py")

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    overall_ok = result.wasSuccessful()

    service_suites = [
        (
            repo_dir / "services" / "cratedrop",
            "CrateDrop",
            ("fastapi", "mutagen", "PIL", "httpx"),
            "services/cratedrop/requirements.txt",
        ),
        (
            repo_dir / "services" / "magi-ui",
            "MAGI-OS",
            ("fastapi", "httpx", "psutil"),
            "services/magi-ui/requirements.txt",
        ),
    ]

    for service_root, label, required_mods, req_file in service_suites:
        if not (service_root / "tests").is_dir():
            continue
        if _deps_available(required_mods):
            if not _run_service_suite(service_root, label, req_file):
                overall_ok = False
        else:
            print(
                f"[INFO] Skipping {service_root.relative_to(repo_dir)}/tests (install {req_file} to run them).",
                file=sys.stderr,
            )

    return 0 if overall_ok else 1


if __name__ == "__main__":
    sys.exit(main())
