"""Stop leftover development workers belonging to this exact checkout."""

from __future__ import annotations

import os
import signal
import time
from pathlib import Path


def owned_background_processes(root: Path) -> dict[int, str]:
    processes = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdecimal() or int(entry.name) == os.getpid():
            continue
        try:
            if entry.stat().st_uid != os.getuid() or (entry / "cwd").resolve() != root:
                continue
            args = (entry / "cmdline").read_bytes().split(b"\0")
            args = [arg.decode(errors="replace") for arg in args if arg]
            worker = "backend.workers.run_worker" in args
            celery = "celery" in args or any(Path(arg).name == "celery" for arg in args[:2])
            app = "backend.workers.celery_app:celery_app" in args
            if worker or (celery and app and ("worker" in args or "beat" in args)):
                # The start tick protects against PID reuse while waiting for exit.
                processes[int(entry.name)] = (
                    (entry / "stat").read_text().rsplit(")", 1)[1].split()[19]
                )
        except (OSError, ValueError, IndexError):
            continue
    return processes


def stop_leftovers(root: Path, timeout: float = 30) -> None:
    processes = owned_background_processes(root)
    for pid in processes:
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"Stopping leftover development worker PID {pid}", flush=True)  # noqa: T201 - CLI progress
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + timeout
    while processes and time.monotonic() < deadline:
        current = owned_background_processes(root)
        processes = {pid: start for pid, start in processes.items() if current.get(pid) == start}
        if processes:
            time.sleep(0.2)
    if processes:
        raise SystemExit(f"Workers still shutting down: {sorted(processes)}. Startup cancelled.")


if __name__ == "__main__":
    stop_leftovers(Path(__file__).resolve().parents[2])
