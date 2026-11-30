"""Run a pytest cohort and require evidence for each requested marker."""

from __future__ import annotations

import argparse
import sys

import pytest


class _Evidence:
    def __init__(self, required: set[str]) -> None:
        self.required = required
        self.seen: set[str] = set()
        self.skipped: list[str] = []

    def pytest_runtest_logreport(self, report) -> None:
        if report.skipped:
            self.skipped.append(report.nodeid)
        if report.when == "call" and report.passed:
            self.seen.update(self.required.intersection(report.keywords))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--required", default="")
    parser.add_argument("--junitxml", required=True)
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    pytest_args = list(args.pytest_args)
    if pytest_args and pytest_args[0] == "--":
        pytest_args.pop(0)
    evidence = _Evidence(set(args.required.split()))
    result = pytest.main(
        [
            "-c",
            "backend/pyproject.toml",
            "backend/tests",
            *pytest_args,
            f"--junitxml={args.junitxml}",
        ],
        plugins=[evidence],
    )
    missing = evidence.required - evidence.seen
    if missing:
        print(f"Missing required markers: {sorted(missing)}")
    if evidence.skipped:
        print(f"Skipped mandatory tests: {evidence.skipped}")
    return int(result) or int(bool(missing or evidence.skipped))


if __name__ == "__main__":
    sys.exit(main())
