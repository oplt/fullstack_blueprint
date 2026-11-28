"""Regression tests for the coverage XML gate policy and parser."""

from __future__ import annotations

import pytest

from backend.scripts import check_coverage

VALID_ATTRIBUTES = {
    "line-rate": "0.80",
    "branch-rate": "0.80",
    "lines-covered": "80",
    "lines-valid": "100",
    "branches-covered": "40",
    "branches-valid": "50",
}


def write_report(tmp_path, attributes: dict[str, str], *, tag: str = "coverage"):
    body = " ".join(f'{key}="{value}"' for key, value in attributes.items())
    path = tmp_path / "coverage.xml"
    path.write_text(f"<{tag} {body}></{tag}>", encoding="utf-8")
    return path


def test_valid_report_passes(tmp_path):
    path = write_report(tmp_path, VALID_ATTRIBUTES)
    assert check_coverage.main([str(path)]) == check_coverage.SUCCESS


def test_statement_floor_failure(tmp_path):
    attributes = {**VALID_ATTRIBUTES, "line-rate": "0.40", "lines-covered": "40"}
    path = write_report(tmp_path, attributes)
    assert check_coverage.main([str(path)]) == check_coverage.POLICY_FAILURE


def test_branch_floor_is_staged_and_enforced_on_opt_in(tmp_path):
    attributes = {**VALID_ATTRIBUTES, "branch-rate": "0.50", "branches-covered": "25"}
    path = write_report(tmp_path, attributes)
    assert check_coverage.main([str(path)]) == check_coverage.SUCCESS
    assert (
        check_coverage.main([str(path), "--branch-fail-under", "0.8"])
        == check_coverage.POLICY_FAILURE
    )


def test_branch_floor_passes_when_met(tmp_path):
    path = write_report(tmp_path, VALID_ATTRIBUTES)
    assert check_coverage.main([str(path), "--branch-fail-under", "0.8"]) == (
        check_coverage.SUCCESS
    )


@pytest.mark.parametrize("missing", ["branch-rate", "branches-covered", "branches-valid"])
def test_missing_branch_measurement_is_invalid(tmp_path, missing):
    attributes = {key: value for key, value in VALID_ATTRIBUTES.items() if key != missing}
    path = write_report(tmp_path, attributes)
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


def test_zero_executable_branches_is_invalid(tmp_path):
    attributes = {
        **VALID_ATTRIBUTES,
        "branch-rate": "0",
        "branches-covered": "0",
        "branches-valid": "0",
    }
    path = write_report(tmp_path, attributes)
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


def test_zero_executable_lines_is_invalid(tmp_path):
    attributes = {**VALID_ATTRIBUTES, "line-rate": "0", "lines-covered": "0", "lines-valid": "0"}
    path = write_report(tmp_path, attributes)
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


@pytest.mark.parametrize("value", ["nan", "inf", "-0.1", "1.1", "not-a-number"])
def test_invalid_rates_are_rejected(tmp_path, value):
    attributes = {**VALID_ATTRIBUTES, "line-rate": value}
    path = write_report(tmp_path, attributes)
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


def test_counts_above_valid_are_rejected(tmp_path):
    attributes = {**VALID_ATTRIBUTES, "lines-covered": "101"}
    path = write_report(tmp_path, attributes)
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


def test_inconsistent_rate_and_counts_are_rejected(tmp_path):
    attributes = {**VALID_ATTRIBUTES, "line-rate": "0.99"}
    path = write_report(tmp_path, attributes)
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


def test_unexpected_root_is_rejected(tmp_path):
    path = write_report(tmp_path, VALID_ATTRIBUTES, tag="not-coverage")
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


def test_malformed_xml_is_rejected(tmp_path):
    path = tmp_path / "coverage.xml"
    path.write_text("<coverage line-rate='0.8'", encoding="utf-8")
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


def test_entity_declaration_is_rejected(tmp_path):
    body = " ".join(f'{key}="{value}"' for key, value in VALID_ATTRIBUTES.items())
    path = tmp_path / "coverage.xml"
    path.write_text(
        f'<?xml version="1.0"?><!DOCTYPE coverage [<!ENTITY boom "x">]>'
        f"<coverage {body}>&boom;</coverage>",
        encoding="utf-8",
    )
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


def test_external_dtd_is_rejected(tmp_path):
    body = " ".join(f'{key}="{value}"' for key, value in VALID_ATTRIBUTES.items())
    path = tmp_path / "coverage.xml"
    path.write_text(
        f'<?xml version="1.0"?><!DOCTYPE coverage SYSTEM "http://example.invalid/coverage.dtd">'
        f"<coverage {body}></coverage>",
        encoding="utf-8",
    )
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


def test_empty_report_is_rejected(tmp_path):
    path = tmp_path / "coverage.xml"
    path.write_text("", encoding="utf-8")
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


def test_missing_report_is_rejected(tmp_path):
    assert check_coverage.main([str(tmp_path / "absent.xml")]) == check_coverage.USAGE_ERROR


def test_oversized_report_is_rejected(tmp_path, monkeypatch):
    path = write_report(tmp_path, VALID_ATTRIBUTES)
    monkeypatch.setattr(check_coverage, "MAX_REPORT_BYTES", 8)
    assert check_coverage.main([str(path)]) == check_coverage.USAGE_ERROR


@pytest.mark.parametrize("threshold", ["-0.1", "1.1", "nan"])
def test_invalid_thresholds_are_rejected(tmp_path, threshold):
    path = write_report(tmp_path, VALID_ATTRIBUTES)
    assert (
        check_coverage.main([str(path), "--branch-fail-under", threshold])
        == check_coverage.USAGE_ERROR
    )
