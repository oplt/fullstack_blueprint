"""Enforce the coverage policy from a Cobertura XML report.

Statement coverage is the hard gate. The current enforced floor is the measured
baseline (0.50); raise it toward the 0.80 target as tests are added. Branch
coverage is measured and reported on every run. The 0.80 branch floor is a
staged target: opt in with ``--branch-fail-under`` (Makefile/CI pass this once
the baseline reaches the floor). Statement and branch coverage are never
combined.

Exit codes: 2 = invalid or missing report data, 1 = policy failure, 0 = pass.
"""

from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass
from pathlib import Path

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import ParseError, parse

STATEMENT_FAIL_UNDER = 0.50
DEFAULT_BRANCH_FAIL_UNDER = 0.80
MAX_REPORT_BYTES = 64 * 1024 * 1024
RATE_TOLERANCE = 0.001
EXPECTED_ROOT_TAG = "coverage"
USAGE_ERROR = 2
POLICY_FAILURE = 1
SUCCESS = 0


class CoverageReportError(ValueError):
    """Raised when a report is missing, malformed or internally inconsistent."""


@dataclass(frozen=True, slots=True)
class CoverageReport:
    """Validated coverage counters from the report root element."""

    line_rate: float
    branch_rate: float
    lines_covered: int
    lines_valid: int
    branches_covered: int
    branches_valid: int

    @property
    def statement_ratio(self) -> float:
        return self.lines_covered / self.lines_valid

    @property
    def branch_ratio(self) -> float:
        return self.branches_covered / self.branches_valid


def _required(attributes: dict[str, str], name: str) -> str:
    try:
        return attributes[name]
    except KeyError as exc:
        raise CoverageReportError(f"missing required attribute {name!r}") from exc


def _parse_rate(raw: str, field: str) -> float:
    try:
        rate = float(raw)
    except (TypeError, ValueError) as exc:
        raise CoverageReportError(f"{field} is not numeric: {raw!r}") from exc
    if not math.isfinite(rate) or not 0.0 <= rate <= 1.0:
        raise CoverageReportError(f"{field} must be a finite rate in [0, 1]: {raw!r}")
    return rate


def _parse_count(raw: str, field: str) -> int:
    try:
        count = int(raw)
    except (TypeError, ValueError) as exc:
        raise CoverageReportError(f"{field} is not an integer: {raw!r}") from exc
    if count < 0:
        raise CoverageReportError(f"{field} must not be negative: {raw!r}")
    return count


def _check_ratio(name: str, reported: float, covered: int, valid: int) -> None:
    actual = covered / valid
    if abs(reported - actual) > RATE_TOLERANCE:
        raise CoverageReportError(
            f"{name} rate {reported:.4f} disagrees with counts {covered}/{valid} ({actual:.4f})"
        )


def _build_report(attributes: dict[str, str]) -> CoverageReport:
    report = CoverageReport(
        line_rate=_parse_rate(_required(attributes, "line-rate"), "line-rate"),
        branch_rate=_parse_rate(_required(attributes, "branch-rate"), "branch-rate"),
        lines_covered=_parse_count(_required(attributes, "lines-covered"), "lines-covered"),
        lines_valid=_parse_count(_required(attributes, "lines-valid"), "lines-valid"),
        branches_covered=_parse_count(
            _required(attributes, "branches-covered"), "branches-covered"
        ),
        branches_valid=_parse_count(_required(attributes, "branches-valid"), "branches-valid"),
    )
    if report.lines_valid <= 0:
        raise CoverageReportError("lines-valid must be greater than zero")
    if report.branches_valid <= 0:
        raise CoverageReportError(
            "branches-valid is zero: branch measurement is missing (run with --cov-branch)"
        )
    if report.lines_covered > report.lines_valid:
        raise CoverageReportError("lines-covered must not exceed lines-valid")
    if report.branches_covered > report.branches_valid:
        raise CoverageReportError("branches-covered must not exceed branches-valid")
    _check_ratio("line", report.line_rate, report.lines_covered, report.lines_valid)
    _check_ratio("branch", report.branch_rate, report.branches_covered, report.branches_valid)
    return report


def load_report(path: Path) -> CoverageReport:
    """Parse and validate a coverage XML report without network access."""
    if not path.is_file():
        raise CoverageReportError(f"report not found: {path}")
    size = path.stat().st_size
    if size == 0:
        raise CoverageReportError("report is empty")
    if size > MAX_REPORT_BYTES:
        raise CoverageReportError(f"report is too large: {size} bytes")
    try:
        tree = parse(path, forbid_dtd=True)
    except (OSError, ParseError, DefusedXmlException) as exc:
        raise CoverageReportError(f"cannot parse XML: {exc}") from exc
    if tree is None:
        raise CoverageReportError("cannot parse XML: empty document")
    root = tree.getroot()
    if root is None:
        raise CoverageReportError("cannot parse XML: missing root element")
    if root.tag != EXPECTED_ROOT_TAG:
        raise CoverageReportError(f"unexpected root element {root.tag!r}")
    return _build_report(dict(root.attrib))


def _parse_threshold(raw: float, name: str) -> float:
    if not math.isfinite(raw) or not 0.0 <= raw <= 1.0:
        raise CoverageReportError(f"{name} must be a finite rate in [0, 1]")
    return raw


def _policy_failures(
    report: CoverageReport, statement_floor: float, branch_floor: float | None
) -> list[str]:
    failures: list[str] = []
    if report.line_rate < statement_floor:
        failures.append(f"statement coverage {report.line_rate:.2%} is below {statement_floor:.0%}")
    if branch_floor is not None and report.branch_rate < branch_floor:
        failures.append(f"branch coverage {report.branch_rate:.2%} is below {branch_floor:.0%}")
    return failures


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", help="path to coverage.xml")
    parser.add_argument(
        "--statement-fail-under",
        type=float,
        default=STATEMENT_FAIL_UNDER,
        help="statement coverage floor in [0, 1] (default: 0.50)",
    )
    parser.add_argument(
        "--branch-fail-under",
        type=float,
        default=None,
        help="staged branch coverage floor in [0, 1] (default: report only, target 0.80)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        statement_floor = _parse_threshold(args.statement_fail_under, "--statement-fail-under")
        branch_floor = (
            None
            if args.branch_fail_under is None
            else _parse_threshold(args.branch_fail_under, "--branch-fail-under")
        )
    except CoverageReportError as exc:
        print(f"Invalid threshold: {exc}", file=sys.stderr)
        return USAGE_ERROR

    try:
        report = load_report(Path(args.report))
    except CoverageReportError as exc:
        print(f"Invalid coverage report {args.report!r}: {exc}", file=sys.stderr)
        return USAGE_ERROR

    print(
        f"Statement coverage: {report.line_rate:.2%} "
        f"({report.lines_covered}/{report.lines_valid} lines)"
    )
    print(
        f"Branch coverage:    {report.branch_rate:.2%} "
        f"({report.branches_covered}/{report.branches_valid} branches)"
    )
    if branch_floor is None:
        print(
            f"Branch floor:       not enforced yet (staged target {DEFAULT_BRANCH_FAIL_UNDER:.0%})"
        )

    failures = _policy_failures(report, statement_floor, branch_floor)
    for failure in failures:
        print(f"FAIL: {failure}", file=sys.stderr)
    return POLICY_FAILURE if failures else SUCCESS


if __name__ == "__main__":
    raise SystemExit(main())
