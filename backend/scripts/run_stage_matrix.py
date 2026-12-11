"""Run ordered Make stages with durable summaries and per-stage logs."""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

PASSED = "passed"
FAILED = "failed"
BLOCKED = "blocked"
PENDING = "pending"
RUNNING = "running"
INTERRUPTED = "interrupted"
TARGET_PATTERN = re.compile(r"[A-Za-z0-9_.-]+\Z")


@dataclass(slots=True)
class StageResult:
    target: str
    dependencies: list[str]
    status: str = PENDING
    exit_code: int | None = None
    duration_seconds: float = 0.0
    blocked_by: list[str] | None = None
    log: str | None = None


def _validate(stages: list[str]) -> list[StageResult]:
    results = [_parse_stage(spec) for spec in stages]
    names = [result.target for result in results]
    if len(set(names)) != len(names):
        raise ValueError("duplicate stage targets")
    positions = {name: index for index, name in enumerate(names)}
    for result in results:
        unknown = set(result.dependencies) - positions.keys()
        if unknown:
            raise ValueError(f"{result.target}: unknown dependencies: {', '.join(sorted(unknown))}")

    _check_cycles(results)
    for result in results:
        if any(
            positions[dependency] >= positions[result.target] for dependency in result.dependencies
        ):
            raise ValueError(f"{result.target}: dependencies must precede their stage")
    return results


def _parse_stage(spec: str) -> StageResult:
    target, separator, raw_dependencies = spec.partition("@")
    dependencies = raw_dependencies.split(",") if separator else []
    if not TARGET_PATTERN.fullmatch(target) or any(
        not TARGET_PATTERN.fullmatch(dependency) for dependency in dependencies
    ):
        raise ValueError(f"invalid stage specification: {spec!r}")
    if len(set(dependencies)) != len(dependencies):
        raise ValueError(f"duplicate dependency in {spec!r}")
    return StageResult(target, dependencies)


def _check_cycles(results: list[StageResult]) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()
    graph = {result.target: result.dependencies for result in results}

    def visit(name: str) -> None:
        if name in visiting:
            raise ValueError(f"dependency cycle at {name}")
        if name in visited:
            return
        visiting.add(name)
        for dependency in graph[name]:
            visit(dependency)
        visiting.remove(name)
        visited.add(name)

    for name in graph:
        visit(name)


def _persist(destination: Path, name: str, results: list[StageResult], complete: bool) -> None:
    summary = {
        "name": name,
        "generated_at": datetime.now(UTC).isoformat(),
        "complete": complete,
        "passed": complete and all(result.status == PASSED for result in results),
        "stages": [asdict(result) for result in results],
    }
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=destination.parent, prefix=".stage-summary-", delete=False
    ) as handle:
        temporary = Path(handle.name)
        json.dump(summary, handle, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, destination)


def _run_stage(make: str, result: StageResult, log: Path, live: bool) -> None:
    started = time.monotonic()
    result.status = RUNNING
    process: subprocess.Popen[bytes] | None = None
    try:
        with log.open("wb") as output:
            process = subprocess.Popen(
                [make, "--no-print-directory", result.target],
                stdout=subprocess.PIPE if live else output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            if live:
                if process.stdout is None:
                    raise RuntimeError("live output pipe unavailable")
                for chunk in iter(lambda: process.stdout.read1(8192), b""):
                    output.write(chunk)
                    output.flush()
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()
            result.exit_code = process.wait()
    except KeyboardInterrupt:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        result.status = INTERRUPTED
        result.exit_code = 130
        raise
    except OSError as error:
        result.exit_code = 127 if isinstance(error, FileNotFoundError) else 1
        with log.open("a", encoding="utf-8") as output:
            output.write(f"Cannot launch {make!r}: {error}\n")
    finally:
        result.duration_seconds = round(time.monotonic() - started, 3)
    if result.status != INTERRUPTED:
        result.status = PASSED if result.exit_code == 0 else FAILED


def _print_summary(results: list[StageResult], destination: Path) -> None:
    print("\n=== Stage summary ===", flush=True)
    for result in results:
        details = f"exit={result.exit_code} {result.duration_seconds:.3f}s"
        if result.blocked_by:
            details = f"blocked by {', '.join(result.blocked_by)}"
        print(f"{result.status.upper():11} {result.target:32} {details} log={result.log or '-'}")
    print(f"Summary: {destination}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--make", required=True)
    parser.add_argument("--live", action="store_true", help="also stream detailed output")
    parser.add_argument("stages", nargs="+")
    args = parser.parse_args(argv)
    try:
        results = _validate(args.stages)
    except ValueError as error:
        parser.error(str(error))
    artifact_dir = Path(args.artifact)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    destination = artifact_dir / f"{args.name}-summary.json"
    _persist(destination, args.name, results, complete=False)
    statuses: dict[str, str] = {}
    interrupted = False
    for index, result in enumerate(results):
        result.blocked_by = [name for name in result.dependencies if statuses[name] != PASSED]
        if result.blocked_by:
            result.status = BLOCKED
        else:
            result.log = str(artifact_dir / f"{args.name}-{index:02d}-{result.target}.log")
            result.status = RUNNING
            _persist(destination, args.name, results, complete=False)
            try:
                _run_stage(args.make, result, Path(result.log), args.live)
            except KeyboardInterrupt:
                interrupted = True
        statuses[result.target] = result.status
        _persist(destination, args.name, results, complete=False)
        print(
            f"{result.target}: {result.status.upper()} ({result.duration_seconds:.3f}s)", flush=True
        )
        if interrupted:
            break
    if not interrupted:
        _persist(destination, args.name, results, complete=True)
    _print_summary(results, destination)
    return 130 if interrupted else (0 if all(r.status == PASSED for r in results) else 1)


def _interrupt(_signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _interrupt)
    raise SystemExit(main())
