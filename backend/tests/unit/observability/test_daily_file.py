"""Local daily log sink behavior and independent process serialization."""

import json
import logging
import os
import re
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from backend.core.observability.daily_file import DailyFileHandler, archive_path, cleanup_old_logs
from backend.core.observability.logging import EventFormatter, JsonFormatter


def _emit(path: Path, identifiers: list[str]) -> None:
    handler = DailyFileHandler(path, 14)
    handler.setFormatter(JsonFormatter())
    for identifier in identifiers:
        record = logging.LogRecord("test", logging.INFO, __file__, 1, identifier, (), None)
        handler.emit(record)
    handler.close()


def _messages(path: Path) -> list[str]:
    return [json.loads(line)["message"] for line in path.read_text().splitlines()]


def test_utc_rollover_restart_and_existing_archive_collision(tmp_path):
    active = tmp_path / "custom.log"
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    archive = archive_path(active, yesterday)
    archive.write_text('{"message":"existing"}\n')
    active.write_text('{"message":"old"}\n')
    timestamp = datetime.combine(yesterday, datetime.min.time(), UTC).timestamp()
    os.utime(active, (timestamp, timestamp))

    _emit(active, ["new"])

    assert _messages(archive) == ["existing", "old"]
    assert _messages(active) == ["new"]
    _emit(active, ["later"])
    assert _messages(active) == ["new", "later"]
    assert not (tmp_path / "custom.log.lock").is_symlink()


def test_restart_after_linked_archive_does_not_duplicate(tmp_path):
    active = tmp_path / "logs.txt"
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    active.write_text('{"message":"old"}\n')
    timestamp = datetime.combine(yesterday, datetime.min.time(), UTC).timestamp()
    os.utime(active, (timestamp, timestamp))
    archive = archive_path(active, yesterday)
    os.link(active, archive)

    _emit(active, ["new"])

    assert _messages(archive) == ["old"]
    assert _messages(active) == ["new"]


def test_retention_legacy_and_symlinks(tmp_path):
    active = tmp_path / "logs.txt"
    today = date(2026, 12, 14)
    current = archive_path(active, today - timedelta(days=13))
    expired = archive_path(active, today - timedelta(days=14))
    legacy = tmp_path / "logs.txt.2026-11-01"
    unrelated = tmp_path / "unrelated.txt"
    for path in (current, expired, legacy, unrelated):
        path.write_text("keep or prune")
    linked = tmp_path / "logs_2026-01-01.txt"
    linked.symlink_to(unrelated)

    assert cleanup_old_logs(active, 14, today=today) == 2
    assert current.exists() and unrelated.exists() and linked.is_symlink()
    assert not expired.exists() and not legacy.exists()


def test_processes_append_and_rotate_without_duplicate_lines(tmp_path):
    active = tmp_path / "logs.txt"
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    active.write_text('{"message":"yesterday"}\n')
    timestamp = datetime.combine(yesterday, datetime.min.time(), UTC).timestamp()
    os.utime(active, (timestamp, timestamp))
    script = """
import logging, sys
from pathlib import Path
from backend.core.observability.daily_file import DailyFileHandler
from backend.core.observability.logging import JsonFormatter
handler = DailyFileHandler(Path(sys.argv[1]), 14)
handler.setFormatter(JsonFormatter())
for n in range(20):
    identifier = f'{sys.argv[2]}-{n}'
    handler.emit(logging.LogRecord('test', logging.INFO, 'test', 1, identifier, (), None))
"""
    workers = [
        subprocess.Popen(  # noqa: S603 - fixed interpreter and script
            [sys.executable, "-c", script, str(active), str(index)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for index in range(3)
    ]
    for worker in workers:
        _, stderr = worker.communicate(timeout=15)
        assert worker.returncode == 0, stderr

    assert _messages(archive_path(active, yesterday)) == ["yesterday"]
    messages = _messages(active)
    assert len(messages) == len(set(messages)) == 60


def test_file_failure_is_bounded_and_recovers(tmp_path, capfd):
    active = tmp_path / "logs.txt"
    handler = DailyFileHandler(active, 14)
    handler.setFormatter(JsonFormatter())
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "safe", (), None)
    with patch.object(handler, "_append", side_effect=OSError("private-canary")):
        handler.emit(record)
        handler.emit(record)
    assert capfd.readouterr().err == "logging_sink_degraded\n"
    handler.emit(record)
    assert capfd.readouterr().err == "logging_sink_recovered\n"
    assert _messages(active) == ["safe"]


def test_symlink_is_never_followed(tmp_path):
    target = tmp_path / "private.txt"
    target.write_text("private-canary")
    active = tmp_path / "logs.txt"
    active.symlink_to(target)
    with pytest.raises(OSError, match="symlink"):
        DailyFileHandler(active, 14)
    assert target.read_text() == "private-canary"


def test_existing_active_file_permissions_are_restricted(tmp_path):
    active = tmp_path / "logs.txt"
    active.write_text('{"message":"existing"}\n')
    active.chmod(0o664)

    _emit(active, ["new"])

    assert active.stat().st_mode & 0o777 == 0o600
    assert _messages(active) == ["existing", "new"]


def test_cleanup_failure_keeps_event_and_reports_once(tmp_path, capfd):
    active = tmp_path / "logs.txt"
    handler = DailyFileHandler(active, 14)
    handler.setFormatter(JsonFormatter())
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "safe", (), None)
    with patch(
        "backend.core.observability.daily_file.cleanup_old_logs", side_effect=OSError("private")
    ):
        handler.emit(record)
        handler.emit(record)
    assert _messages(active) == ["safe", "safe"]
    assert capfd.readouterr().err == "logging_cleanup_failed\n"


def test_idle_days_create_no_empty_archives(tmp_path):
    active = tmp_path / "logs.txt"
    old_day = datetime.now(UTC).date() - timedelta(days=3)
    active.write_text('{"message":"old"}\n')
    timestamp = datetime.combine(old_day, datetime.min.time(), UTC).timestamp()
    os.utime(active, (timestamp, timestamp))
    _emit(active, ["new"])
    assert _messages(archive_path(active, old_day)) == ["old"]
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "logs.txt",
        "logs.txt.lock",
        archive_path(active, old_day).name,
    ]


def test_text_and_json_show_event_and_drop_nonfinite_fields():
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "safe", (), None)
    record.correlation_id = "request-1"
    record.event = "request_complete"
    record.duration_ms = float("nan")
    text = EventFormatter(fmt="%(message)s").format(record)
    payload = json.loads(JsonFormatter().format(record))
    assert "event=request_complete" in text
    assert payload["event"] == "request_complete"
    assert "duration_ms" not in payload
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", payload["timestamp"])


def test_disabled_file_sink_does_not_create_path(tmp_path):
    active = tmp_path / "logs" / "logs.txt"
    env = dict(os.environ, LOG_TO_FILE="false", LOG_TO_CONSOLE="false", LOG_FILE_PATH=str(active))
    script = "from backend.core.observability.logging import setup_logging; setup_logging()"
    subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, "-c", script], env=env, check=True, capture_output=True, text=True
    )
    assert not active.exists()
    assert not active.parent.exists()
