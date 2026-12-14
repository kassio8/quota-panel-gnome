# SPDX-License-Identifier: GPL-2.0-or-later
import os
import json
import contextlib
import io
import signal
import sys
import subprocess
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1]))
from quota_panel.quota_core import QueryCancelled, normalize_rate_limits, query_quota, read_quota, _stop_process_group


class QuotaCoreTests(unittest.TestCase):
    def server(self, body):
        directory = tempfile.TemporaryDirectory(); self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "server.py"
        path.write_text(textwrap.dedent(body), encoding="utf-8")
        return [sys.executable, str(path)]

    def test_normalization_matches_reader(self):
        quota = normalize_rate_limits({"rateLimits": {"limitId": "codex", "primary": {
            "usedPercent": 25, "windowDurationMins": 300, "resetsAt": 1793030000}}}, 10)
        self.assertEqual(quota["buckets"][0]["windows"][0]["usedPercent"], 25)

    def test_reads_in_worker_thread(self):
        command = self.server('''
            import json, sys
            first = json.loads(sys.stdin.readline()); print(json.dumps({"id": first["id"], "result": {}}), flush=True)
            sys.stdin.readline(); second = json.loads(sys.stdin.readline())
            print(json.dumps({"id": second["id"], "result": {"rateLimits": {"primary": {"usedPercent": 1, "windowDurationMins": 300}}}}), flush=True)
        ''')
        result = []
        thread = threading.Thread(target=lambda: result.append(read_quota(command, timeout_seconds=2)))
        thread.start(); thread.join(3)
        self.assertFalse(thread.is_alive()); self.assertEqual(result[0]["status"], "ok")

    def test_timeout_kills_child(self):
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "pid"
            command = self.server(f'''import os, time
from pathlib import Path
Path({str(pid_file)!r}).write_text(str(os.getpid()))
time.sleep(60)
''')
            real_popen = subprocess.Popen
            owned_processes = []

            def start_owned_process(*args, **kwargs):
                process = real_popen(*args, **kwargs)
                owned_processes.append(process)
                return process

            with mock.patch("quota_panel.quota_core.subprocess.Popen", side_effect=start_owned_process):
                with self.assertRaises(TimeoutError):
                    read_quota(command, timeout_seconds=.1)
            self.assertTrue(pid_file.exists())
            self.assertEqual(len(owned_processes), 1)
            self.assertIsNotNone(owned_processes[0].poll(), "timed-out child was not reaped")

    def test_rpc_auth_is_error(self):
        command = self.server('''
            import json, sys
            first = json.loads(sys.stdin.readline()); print(json.dumps({"id": first["id"], "result": {}}), flush=True)
            sys.stdin.readline(); second = json.loads(sys.stdin.readline())
            print(json.dumps({"id": second["id"], "error": {"message": "authentication required"}}), flush=True)
        ''')
        with self.assertRaisesRegex(RuntimeError, "authentication required"):
            read_quota(command, timeout_seconds=2)
        self.assertEqual(query_quota(None)["status"], "error")

    def test_cancellation_terminates_only_the_query_process_group(self):
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "pids"
            unrelated = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                start_new_session=True,
            )

            def cleanup_unrelated_test_process():
                if unrelated.poll() is None:
                    unrelated.terminate()
                    try:
                        unrelated.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        unrelated.kill()
                        unrelated.wait(timeout=3)

            self.addCleanup(cleanup_unrelated_test_process)
            command = self.server(f'''import json, os, subprocess, sys, time
first = json.loads(sys.stdin.readline())
print(json.dumps({{"id": first["id"], "result": {{}}}}), flush=True)
sys.stdin.readline()
json.loads(sys.stdin.readline())
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
from pathlib import Path
Path({str(pid_file)!r}).write_text(f"{{os.getpid()}} {{child.pid}}")
time.sleep(60)
''')
            cancelled = threading.Event()
            outcome = []
            worker = threading.Thread(target=lambda: self._capture_cancel(
                outcome, command, cancelled
            ), daemon=True)
            worker.start()
            pids = []
            try:
                for _ in range(100):
                    if pid_file.exists():
                        break
                    time.sleep(0.02)
                self.assertTrue(pid_file.exists())
                pids = [int(value) for value in pid_file.read_text().split()]
            finally:
                cancelled.set()
                worker.join(timeout=4)
                if worker.is_alive() and pid_file.exists():
                    try:
                        process_group = int(pid_file.read_text().split()[0])
                        os.killpg(process_group, signal.SIGKILL)
                    except (OSError, ValueError, IndexError):
                        pass
                    worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(outcome, [QueryCancelled])
            for pid in pids:
                self.assertFalse(self._pid_running(pid), f"query process {pid} remained")
            self.assertIsNone(unrelated.poll(), "cancellation affected a separate test-owned process")

    def test_cancellation_escalates_when_owned_child_ignores_sigterm(self):
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "pid"
            command = self.server(f'''import json, signal, time
from pathlib import Path
first = json.loads(__import__("sys").stdin.readline())
print(json.dumps({{"id": first["id"], "result": {{}}}}), flush=True)
__import__("sys").stdin.readline()
__import__("sys").stdin.readline()
signal.signal(signal.SIGTERM, signal.SIG_IGN)
Path({str(pid_file)!r}).write_text(str(__import__("os").getpid()))
time.sleep(60)
''')
            real_popen = subprocess.Popen
            owned_processes = []

            def start_owned_process(*args, **kwargs):
                process = real_popen(*args, **kwargs)
                owned_processes.append(process)
                return process

            def cleanup_owned_processes():
                for process in owned_processes:
                    if process.poll() is None:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.wait(timeout=3)

            self.addCleanup(cleanup_owned_processes)
            cancelled = threading.Event()
            outcome = []
            with mock.patch("quota_panel.quota_core.subprocess.Popen", side_effect=start_owned_process):
                worker = threading.Thread(
                    target=lambda: self._capture_cancel(outcome, command, cancelled),
                    daemon=True,
                )
                worker.start()
                try:
                    for _ in range(150):
                        if pid_file.exists():
                            break
                        time.sleep(0.02)
                    self.assertTrue(pid_file.exists(), "test-owned child did not reach the signal handler")
                    cancelled.set()
                    worker.join(timeout=5)
                    self.assertFalse(worker.is_alive(), "query cleanup did not finish after SIGKILL escalation")
                    self.assertEqual(outcome, [QueryCancelled])
                    self.assertEqual(len(owned_processes), 1)
                    self.assertIsNotNone(owned_processes[0].poll())
                    self.assertFalse(self._pid_running(int(pid_file.read_text())))
                finally:
                    cancelled.set()
                    worker.join(timeout=5)

    def test_wait_after_sigkill_uses_timed_checks_until_child_is_reaped(self):
        process = mock.Mock(spec=subprocess.Popen)
        process.pid = 12345  # simulated only; killpg is patched, never signals a PID
        timeout = subprocess.TimeoutExpired("owned child", 1)
        process.wait.side_effect = [timeout, timeout, 0]
        with mock.patch("quota_panel.quota_core.os.killpg") as killpg, \
             contextlib.redirect_stderr(io.StringIO()) as errors:
            _stop_process_group(process)
        self.assertEqual(process.wait.call_args_list, [mock.call(timeout=1)] * 3)
        self.assertEqual(killpg.call_args_list, [mock.call(process.pid, signal.SIGTERM),
                                                 mock.call(process.pid, signal.SIGKILL)])
        self.assertIn("aguardando", errors.getvalue().lower())

    @staticmethod
    def _capture_cancel(outcome, command, cancelled):
        try:
            read_quota(command, timeout_seconds=10, cancel_event=cancelled)
        except QueryCancelled:
            outcome.append(QueryCancelled)

    @staticmethod
    def _pid_running(pid):
        result = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)],
            capture_output=True, text=True, timeout=2,
        )
        state = result.stdout.strip()
        return result.returncode == 0 and bool(state) and not state.startswith("Z")

    def test_oversized_rpc_line_fails_and_reaps_child(self):
        command = self.server('''import json, sys
first = json.loads(sys.stdin.readline())
print(json.dumps({"id": first["id"], "result": {}}), flush=True)
sys.stdin.readline()
second = json.loads(sys.stdin.readline())
print(json.dumps({"id": second["id"], "result": "x" * (1024 * 1024 + 1)}), flush=True)
''')
        with self.assertRaisesRegex(ValueError, "too large"):
            read_quota(command, timeout_seconds=3)

