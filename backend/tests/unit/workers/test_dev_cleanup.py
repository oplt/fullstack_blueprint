"""Development cleanup is restricted to this checkout and known entrypoints."""

import subprocess
import sys
from pathlib import Path

from backend.workers.dev_cleanup import owned_background_processes, stop_leftovers


def test_cleanup_stops_only_workers_in_selected_checkout(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    processes = [
        subprocess.Popen(  # noqa: S603 - fixed local test process
            [sys.executable, "-c", "import time; time.sleep(60)", *args], cwd=cwd
        )
        for cwd, args in [
            (tmp_path, ["backend.workers.run_worker"]),
            (other, ["backend.workers.run_worker"]),
            (tmp_path, ["unrelated-service"]),
        ]
    ]
    try:
        assert set(owned_background_processes(Path(tmp_path))) == {processes[0].pid}
        stop_leftovers(Path(tmp_path), timeout=1)
        assert processes[0].wait(timeout=2) != 0
        assert all(process.poll() is None for process in processes[1:])
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=2)
