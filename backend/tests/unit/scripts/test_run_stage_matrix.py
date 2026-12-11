"""Focused regression coverage for quality-stage orchestration."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from backend.scripts import run_stage_matrix


def _makefile(tmp_path: Path, recipes: dict[str, str]) -> None:
    lines = [f"{target}:\n\t@{recipe}" for target, recipe in recipes.items()]
    (tmp_path / "Makefile").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_failed_stage_does_not_suppress_independent_stage(tmp_path, monkeypatch):
    _makefile(
        tmp_path,
        {"fail": "exit 4", "independent": "echo reached", "dependent": "echo forbidden"},
    )
    monkeypatch.chdir(tmp_path)
    result = run_stage_matrix.main(
        [
            "--name",
            "check",
            "--artifact",
            str(tmp_path / "out"),
            "--make",
            "make",
            "fail",
            "independent",
            "dependent@fail",
        ]
    )
    summary = json.loads((tmp_path / "out/check-summary.json").read_text())
    assert result == 1
    assert summary["complete"] is True
    assert summary["passed"] is False
    assert [stage["status"] for stage in summary["stages"]] == ["failed", "passed", "blocked"]
    assert summary["stages"][2]["blocked_by"] == ["fail"]
    assert "reached" in Path(summary["stages"][1]["log"]).read_text()


def test_make_keep_going_reports_independent_and_blocked_stages(tmp_path):
    runner = Path(run_stage_matrix.__file__).resolve()
    make = shutil.which("make")
    assert make is not None
    command = " ".join(
        shlex.quote(part)
        for part in (
            sys.executable,
            str(runner),
            "--name",
            "check",
            "--artifact",
            str(tmp_path / "out"),
            "--make",
            make,
            "fail",
            "independent",
            "dependent@fail",
        )
    )
    (tmp_path / "Makefile").write_text(
        "check:\n"
        f"\t@{command}\n"
        "fail:\n\t@exit 4\n"
        "independent:\n\t@echo reached\n"
        "dependent:\n\t@echo forbidden\n",
        encoding="utf-8",
    )
    result = subprocess.run(  # noqa: S603 - fixed make executable and temporary Makefile
        [make, "-k", "check"], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    summary = json.loads((tmp_path / "out/check-summary.json").read_text())
    assert result.returncode != 0
    assert summary["complete"] is True
    assert [stage["status"] for stage in summary["stages"]] == ["failed", "passed", "blocked"]
    assert "reached" in Path(summary["stages"][1]["log"]).read_text()
    assert "forbidden" not in result.stdout


@pytest.mark.parametrize(
    "stages",
    [
        ["one", "one"],
        ["one@missing"],
        ["one@two", "two@one"],
        ["one@two", "two"],
        ["one@"],
    ],
)
def test_invalid_specs_fail_before_execution(tmp_path, monkeypatch, stages):
    _makefile(tmp_path, {"one": "touch executed", "two": "touch executed"})
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as error:
        run_stage_matrix.main(
            ["--name", "invalid", "--artifact", str(tmp_path / "out"), "--make", "make", *stages]
        )
    assert error.value.code == 2
    assert not (tmp_path / "executed").exists()
    assert not (tmp_path / "out").exists()


def test_launch_error_is_recorded_and_later_stage_is_blocked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = run_stage_matrix.main(
        [
            "--name",
            "launch",
            "--artifact",
            str(tmp_path / "out"),
            "--make",
            "missing-make-executable",
            "one",
            "two@one",
        ]
    )
    summary = json.loads((tmp_path / "out/launch-summary.json").read_text())
    assert result == 1
    assert [stage["status"] for stage in summary["stages"]] == ["failed", "blocked"]
    assert summary["stages"][0]["exit_code"] == 127


def test_interrupt_keeps_summary_incomplete(tmp_path):
    _makefile(tmp_path, {"slow": "sleep 30", "later": "echo later"})
    artifact = tmp_path / "out"
    process = subprocess.Popen(  # noqa: S603 - fixed interpreter and module under test
        [
            sys.executable,
            "-m",
            "backend.scripts.run_stage_matrix",
            "--name",
            "interrupt",
            "--artifact",
            str(artifact),
            "--make",
            "make",
            "slow",
            "later",
        ],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[4])},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    summary_path = artifact / "interrupt-summary.json"
    try:
        for _ in range(100):
            if (
                summary_path.exists()
                and json.loads(summary_path.read_text())["stages"][0]["status"] == "running"
            ):
                break
            time.sleep(0.02)
        else:
            pytest.fail("stage did not start")
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=10) == 130
        summary = json.loads(summary_path.read_text())
        assert summary["complete"] is False
        assert summary["passed"] is False
        assert [stage["status"] for stage in summary["stages"]] == ["interrupted", "pending"]
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
