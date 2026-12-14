"""UTC daily file sink for processes sharing one local filesystem."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import stat
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows has no local flock contract
    fcntl = None

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_FLAGS = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
_FALLBACK_INTERVAL_SECONDS = 60


def _lock(fd: int) -> None:
    if fcntl is None:
        raise OSError("Local file logging requires fcntl")
    fcntl.flock(fd, fcntl.LOCK_EX)


def archive_path(active: Path, day: date) -> Path:
    return active.with_name(f"{active.stem}_{day.isoformat()}{active.suffix}")


def _archive_date(active: Path, name: str) -> date | None:
    prefix, suffix = f"{active.stem}_", active.suffix
    if name.startswith(prefix) and name.endswith(suffix):
        token = name[len(prefix) : -len(suffix) if suffix else None]
    elif name.startswith(active.name + "."):
        token = name[len(active.name) + 1 :]
    else:
        return None
    if not _DATE.fullmatch(token):
        return None
    try:
        return date.fromisoformat(token)
    except ValueError:
        return None


def cleanup_old_logs(active: Path, retention_days: int, *, today: date | None = None) -> int:
    """Prune recognized UTC archives; leave symlinks and unrelated files alone."""
    cutoff = (today or datetime.now(UTC).date()) - timedelta(days=max(retention_days, 1) - 1)
    deleted = 0
    if not active.parent.exists():
        return 0
    for path in active.parent.iterdir():
        if path == active or path.is_symlink() or not path.is_file():
            continue
        archived_day = _archive_date(active, path.name)
        if archived_day is not None and archived_day < cutoff:
            path.unlink()
            deleted += 1
    return deleted


def _open_regular(path: Path, flags: int, mode: int = 0o600) -> int:
    fd = os.open(path, flags | _FLAGS, mode)
    try:
        file_mode = os.fstat(fd).st_mode
        if not stat.S_ISREG(file_mode):
            raise OSError("Log path is not a regular file")
        if stat.S_IMODE(file_mode) & 0o077:
            os.fchmod(fd, stat.S_IMODE(file_mode) & ~0o077)
    except OSError:
        os.close(fd)
        raise
    return fd


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("Log write made no progress")
        view = view[written:]


def _append_existing_archive(active: Path, archive: Path) -> None:
    # Preserve the active file if copying fails; the collision is never overwritten.
    source = _open_regular(active, os.O_RDONLY)
    try:
        target = _open_regular(archive, os.O_WRONLY | os.O_APPEND)
        try:
            previous_size = os.fstat(target).st_size
            try:
                while chunk := os.read(source, 64 * 1024):
                    _write_all(target, chunk)
            except OSError:
                os.ftruncate(target, previous_size)
                raise
        finally:
            os.close(target)
    finally:
        os.close(source)
    cleared = _open_regular(active, os.O_WRONLY | os.O_TRUNC)
    os.close(cleared)


class DailyFileHandler(logging.Handler):
    """Serialize append, UTC rotation and pruning with an advisory file lock."""

    def __init__(
        self, path: Path, retention_days: int, *, clock: Callable[[], datetime] | None = None
    ) -> None:
        super().__init__()
        if fcntl is None:
            raise OSError("Local file logging requires fcntl")
        if any(parent.is_symlink() for parent in path.parents):
            raise OSError("Log directory cannot be a symlink")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.with_name(path.name + ".lock").is_symlink():
            raise OSError("Log file cannot be a symlink")
        self.path = path
        self.retention_days = retention_days
        self.clock = clock or (lambda: datetime.now(UTC))
        self._degraded = False
        self._last_fallback = float("-inf")
        self._last_cleanup_date: date | None = None

    def emit(self, record: logging.LogRecord) -> None:
        try:
            data = (self.format(record) + "\n").encode("utf-8", errors="replace")
            self._append(data)
        except Exception:
            self._degraded = True
            self._fallback(b"logging_sink_degraded\n")
        else:
            if self._degraded:
                self._degraded = False
                self._fallback(b"logging_sink_recovered\n", force=True)

    def _fallback(self, message: bytes, *, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last_fallback >= _FALLBACK_INTERVAL_SECONDS:
            self._last_fallback = now
            with contextlib.suppress(OSError):
                os.write(2, message)

    def _append(self, data: bytes) -> None:
        lock_path = self.path.with_name(self.path.name + ".lock")
        lock_fd = _open_regular(lock_path, os.O_CREAT | os.O_RDWR)
        try:
            _lock(lock_fd)
            now = self.clock().astimezone(UTC).date()
            self._rollover(now)
            active_fd = _open_regular(self.path, os.O_CREAT | os.O_WRONLY | os.O_APPEND)
            try:
                previous_size = os.fstat(active_fd).st_size
                try:
                    _write_all(active_fd, data)
                except OSError:
                    os.ftruncate(active_fd, previous_size)
                    raise
            finally:
                os.close(active_fd)
            if self._last_cleanup_date != now:
                self._last_cleanup_date = now
                try:
                    cleanup_old_logs(self.path, self.retention_days, today=now)
                except OSError:
                    self._fallback(b"logging_cleanup_failed\n")
        finally:
            os.close(lock_fd)

    def _rollover(self, now: date) -> None:
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return
        if not stat.S_ISREG(info.st_mode):
            raise OSError("Active log path is not a regular file")
        active_day = datetime.fromtimestamp(info.st_mtime, UTC).date()
        # Delayed records are filed on the day they reach this sink. Clock rollback
        # never moves an active file into a future-dated archive.
        if active_day > now:
            self._fallback(b"logging_clock_skew\n")
            return
        if info.st_size == 0 or active_day == now:
            return
        archive = archive_path(self.path, active_day)
        try:
            os.link(self.path, archive, follow_symlinks=False)
        except FileExistsError:
            pass
        else:
            os.unlink(self.path)
            return
        if archive.is_symlink():
            raise OSError("Archive path is a symlink")
        archive_info = archive.stat()
        if (archive_info.st_dev, archive_info.st_ino) == (info.st_dev, info.st_ino):
            # A crash after linking but before unlinking left the same file at
            # both paths. The archive is complete; remove only the active link.
            os.unlink(self.path)
            return
        _append_existing_archive(self.path, archive)
