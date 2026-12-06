"""Run the API and the PostgreSQL-backed ingestion worker in one web service.

This is intended for small Render deployments where a separate background
worker is not available. The worker still uses the database lease, so a second
worker can be added later without changing the queue contract.
"""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


def main() -> int:
    expected_host = os.getenv("REPOSCOPE_EXPECTED_DB_HOST", "").strip()
    if not expected_host:
        print("REPOSCOPE_EXPECTED_DB_HOST is required", flush=True)
        return 2
    port = os.getenv("PORT", "10000")
    with tempfile.TemporaryDirectory(prefix="reposcope-jobs-") as workspace:
        api = [sys.executable, "-m", "uvicorn", "reposcope.main:app",
               "--host", "0.0.0.0", "--port", port, "--workers", "1",
               "--timeout-graceful-shutdown", "15"]
        worker = [sys.executable, "-m", "reposcope.jobs.worker",
                  "--workspace", workspace, "--expected-db-host", expected_host,
                  "--poll-seconds", "5", "--lease-seconds", "300",
                  "--clone-timeout-seconds", "120", "--max-job-seconds", "1800"]
        children = [
            subprocess.Popen(api, start_new_session=True),
            subprocess.Popen(worker, start_new_session=True),
        ]

        def stop(*_):
            for child in children:
                if child.poll() is None:
                    try:
                        os.killpg(child.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        try:
            while True:
                for child in children:
                    if child.poll() is not None:
                        stop()
                        return child.returncode or 1
                time.sleep(1)
        finally:
            stop()
            for child in children:
                try:
                    child.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    child.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
