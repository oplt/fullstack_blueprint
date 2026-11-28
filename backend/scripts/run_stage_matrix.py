"""Run independent quality stages and record a machine-readable summary.

Each stage is a make target. Stages run even when an earlier stage fails. A
stage can declare dependencies with ``target@dep1,dep2``; if a dependency did
not pass, the stage is recorded as ``blocked`` instead of being run. The process
returns nonzero when any stage failed or was blocked.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

PASSED = "passed"
FAILED = "failed"
BLOCKED = "blocked"
MAKE_NOT_FOUND = 127


@dataclass(frozen=True, slots=True)
class StageResult:
    target: str
    dependencies: list[str]
    status: str
    exit_code: int | None
    duration_seconds: float


def _parse_stage(spec: str) -> tuple[str, list[str]]:
    target, _, raw_dependencies = spec.partition("@")
    dependencies = [dependency for dependency in raw_dependencies.split(",") if dependency]
    return target, dependencies


def _run_stage(make: str, target: str) -> tuple[int, float]:
    started = time.monotonic()
    try:
        completed = subprocess.run([make, "--no-print-directory", target], check=False)
        exit_code = completed.returncode
    except FileNotFoundError:
        print(f"ERROR: cannot execute {make!r}", file=sys.stderr)
        exit_code = MAKE_NOT_FOUND
    return exit_code, round(time.monotonic() - started, 3)


def _execute_stage(
    make: str, target: str, dependencies: list[str], statuses: dict[str, str]
) -> StageResult:
    blocked_by = [name for name in dependencies if statuses.get(name) != PASSED]
    if blocked_by:
        print(f"=== {target}: BLOCKED (depends on {', '.join(blocked_by)}) ===")
        return StageResult(target, dependencies, BLOCKED, None, 0.0)
    exit_code, duration = _run_stage(make, target)
    status = PASSED if exit_code == 0 else FAILED
    result = StageResult(target, dependencies, status, exit_code, duration)
    print(f"=== {target}: {status.upper()} ({duration:.3f}s, exit {exit_code}) ===")
    return result


def _summary(name: str, results: list[StageResult]) -> dict[str, object]:
    return {
        "name": name,
        "generated_at": datetime.now(UTC).isoformat(),
        "stages": [asdict(result) for result in results],
        "passed": all(result.status == PASSED for result in results),
    }


def _print_summary(results: list[StageResult], destination: Path) -> None:
    print("\n=== Stage summary ===")
    for result in results:
        code = "-" if result.exit_code is None else str(result.exit_code)
        label = f"{result.status.upper():8} {result.target:32} exit={code:>4}"
        print(f"{label} {result.duration_seconds:7.3f}s")
    print(f"Summary written to {destination}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True, help="summary name, e.g. check")
    parser.add_argument("--artifact", required=True, help="artifact directory")
    parser.add_argument("--make", required=True, help="make executable")
    parser.add_argument("stages", nargs="+", help="stage targets, optionally target@dependency")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    artifact_dir = Path(args.artifact)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    statuses: dict[str, str] = {}
    results: list[StageResult] = []
    for spec in args.stages:
        target, dependencies = _parse_stage(spec)
        result = _execute_stage(args.make, target, dependencies, statuses)
        statuses[target] = result.status
        results.append(result)

    summary = _summary(args.name, results)
    destination = artifact_dir / f"{args.name}-summary.json"
    destination.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    _print_summary(results, destination)
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
