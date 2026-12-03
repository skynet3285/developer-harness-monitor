import datetime
import json
import os
import signal
import socket
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

import support
from harness_monitor import daemon
from harness_monitor.daemon import is_monitor_daemon_command, is_process_alive

DASHBOARD_PATH = support.REPOSITORY_ROOT / "harness_monitor" / "dashboard.html"
TIME_DEPENDENT_CYCLE_KEYS = ("idle_seconds",)


def find_unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def find_monitor_daemon_pids(config_dir) -> list:
    """이 설정 폴더의 `daemon run` 프로세스 pid. Linux `/proc`에서 찾는다."""
    pids = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        process_command = daemon.read_process_command(int(entry.name))
        if process_command and is_monitor_daemon_command(process_command, config_dir):
            if is_process_alive(int(entry.name)):
                pids.append(int(entry.name))
    return pids


def drop_time_dependent_values(harnesses: list) -> list:
    for harness in harnesses:
        for cycle in harness["cycles"]:
            for key in TIME_DEPENDENT_CYCLE_KEYS:
                cycle.pop(key)
    return harnesses


class DaemonTestCase(support.MonitorTestCase):
    """고정 데이터의 기록에는 pid가 없어 세션 상태가 시각과 프로세스에 상관없이 알 수 없음이다."""

    def setUp(self):
        super().setUp()
        now = datetime.datetime.now()
        self.harness = support.make_harness(self.harnesses_root, name="펭귄")
        support.make_cycle(
            self.harness,
            "coupon",
            activity=[
                support.activity_entry(now - timedelta(minutes=3), "agent_start", agent="design-agent", agent_id="a1"),
                support.activity_entry(
                    now - timedelta(minutes=2), "tool", agent="design-agent", agent_id="a1", tool="Read", target="x"
                ),
            ],
            record_modified_at=now - timedelta(minutes=4),
            requirement="쿠폰을 만든다.",
        )
        support.make_cycle(self.harness, "done", position={"상태": "완료"})
        self.assert_succeeded(self.run_cli("add", str(self.harness)))


class LifecycleTest(DaemonTestCase):
    def test_start_status_restart_stop(self):
        port = self.start_daemon()
        pid = self.read_daemon_info()["pid"]

        status = self.run_cli("daemon", "status")
        self.assert_succeeded(status)
        self.assertIn(f"http://127.0.0.1:{port}/", status.stdout)
        self.assertIn(str(pid), status.stdout)

        _, health = self.http_get_json(port, "/api/health")
        self.assertEqual(health["app"], "harness-monitor")
        self.assertEqual(health["pid"], pid)

        again = self.run_cli("daemon", "start")
        self.assert_succeeded(again)
        self.assertIn("이미 실행 중", again.stdout)
        self.assertEqual(self.read_daemon_info()["pid"], pid)

        stop = self.run_cli("daemon", "stop")
        self.assert_succeeded(stop)
        self.assertFalse(is_process_alive(pid))
        self.assertIsNone(self.read_daemon_info())
        self.assertEqual(self.run_cli("daemon", "status").returncode, 3)

    def test_start_over_stale_daemon_info(self):
        finished = self.spawn([sys.executable, "-c", "pass"])
        finished.wait()
        stale_info = {"pid": finished.pid, "host": "127.0.0.1", "port": find_unused_port(), "started_at": "x"}
        (self.config_dir / "daemon.json").write_text(json.dumps(stale_info), encoding="utf-8")
        port = self.start_daemon()
        info = self.read_daemon_info()
        self.assertNotEqual(info["pid"], finished.pid)
        self.assertEqual(self.http_get_json(port, "/api/health")[1]["pid"], info["pid"])

    def test_stop_when_not_running(self):
        completed = self.run_cli("daemon", "stop")
        self.assert_succeeded(completed)
        self.assertIn("실행 중이 아님", completed.stdout)


class ApiTest(DaemonTestCase):
    def setUp(self):
        super().setUp()
        self.port = self.start_daemon()

    def test_dashboard(self):
        status, content_type, body = self.http_get(self.port, "/")
        self.assertEqual(status, 200)
        self.assertTrue(content_type.startswith("text/html"))
        self.assertIn(b"<table", body)

    def test_status(self):
        status, value = self.http_get_json(self.port, "/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(value["source"], "daemon")
        self.assertEqual([cycle["name"] for cycle in value["harnesses"][0]["cycles"]], ["coupon"])
        _, everything = self.http_get_json(self.port, "/api/status?all=1")
        self.assertEqual([cycle["name"] for cycle in everything["harnesses"][0]["cycles"]], ["coupon", "done"])

    def test_harness_and_cycle(self):
        status, harness = self.http_get_json(self.port, "/api/harness?harness=" + quote("펭귄"))
        self.assertEqual(status, 200)
        self.assertEqual(harness["title"], "개발자 펭귄")
        self.assertEqual([cycle["name"] for cycle in harness["cycles"]], ["coupon", "done"])
        status, detail = self.http_get_json(self.port, "/api/cycle?harness=" + quote("개발자 펭귄") + "&cycle=coupon")
        self.assertEqual(status, 200)
        self.assertEqual(detail["name"], "coupon")
        self.assertEqual(detail["requirement"], "쿠폰을 만든다.")
        self.assertEqual(detail["running_agents"][0]["agent"], "design-agent")

    def test_errors(self):
        twin = support.make_harness(self.harnesses_root, name="곰", folder_name="twin-1")
        other_twin = support.make_harness(self.harnesses_root, name="곰", folder_name="twin-2")
        self.assert_succeeded(self.run_cli("add", str(twin)))
        self.assert_succeeded(self.run_cli("add", str(other_twin)))
        cases = [
            ("/nothing", 404),
            ("/api/harness?harness=" + quote("여우"), 404),
            ("/api/harness", 400),
            ("/api/cycle?harness=" + quote("펭귄"), 400),
            ("/api/cycle?harness=" + quote("펭귄") + "&cycle=nothing", 404),
            ("/api/harness?harness=" + quote("곰"), 409),
        ]
        for path, expected_status in cases:
            with self.subTest(path=path):
                status, value = self.http_get_json(self.port, path)
                self.assertEqual(status, expected_status)
                self.assertEqual(list(value), ["error"])
                self.assertTrue(value["error"])

    def test_requests_do_not_change_harness_files(self):
        before = support.collect_file_states(self.harnesses_root)
        paths = [
            "/api/status?all=1",
            "/api/harness?harness=" + quote("펭귄"),
            "/api/cycle?harness=" + quote("펭귄") + "&cycle=coupon",
        ]
        for path in paths:
            self.assertEqual(self.http_get(self.port, path)[0], 200)
        self.assertEqual(support.collect_file_states(self.harnesses_root), before)

    def test_session_value(self):
        claude_pid = self.spawn_sleeper("claude")
        turn_end_time = datetime.datetime.now() - timedelta(minutes=1)
        support.make_cycle(
            self.harness,
            "human",
            activity=[support.activity_entry(turn_end_time, "turn_end", pid=claude_pid, session_id="f18f1e57")],
        )
        expected_session = {
            "state": "사람 차례",
            "pid": claude_pid,
            "time": turn_end_time.isoformat(timespec="seconds"),
            "event": "turn_end",
            "detail": None,
            "session_id": "f18f1e57",
        }
        _, status = self.http_get_json(self.port, "/api/status")
        sessions_by_cycle = {cycle["name"]: cycle["session"] for cycle in status["harnesses"][0]["cycles"]}
        self.assertEqual(sessions_by_cycle["human"], expected_session)
        self.assertEqual(sessions_by_cycle["coupon"]["state"], "알 수 없음")
        _, detail = self.http_get_json(self.port, "/api/cycle?harness=" + quote("펭귄") + "&cycle=human")
        self.assertEqual(detail["session"], expected_session)

    def test_harness_added_after_start_appears(self):
        later = support.make_harness(self.harnesses_root, name="곰", folder_name="later")
        self.assert_succeeded(self.run_cli("add", str(later)))
        _, value = self.http_get_json(self.port, "/api/status")
        self.assertIn("개발자 곰", [harness["title"] for harness in value["harnesses"]])


class CliUsesApiTest(DaemonTestCase):
    def test_ps_uses_daemon_and_matches_local_reading(self):
        port = self.start_daemon()
        from_daemon = json.loads(self.run_cli("ps", "--json").stdout)
        self.assertEqual(from_daemon["source"], "daemon")
        table = self.run_cli("ps")
        self.assertIn(f"데몬 http://127.0.0.1:{port}/ 에서 받음", table.stdout)
        shown = json.loads(self.run_cli("show", str(self.harness), "coupon", "--json").stdout)
        self.assertEqual(shown["name"], "coupon")

        self.assert_succeeded(self.run_cli("daemon", "stop"))
        from_files = json.loads(self.run_cli("ps", "--json").stdout)
        self.assertEqual(from_files["source"], "local")
        self.assertEqual(
            drop_time_dependent_values(from_daemon["harnesses"]), drop_time_dependent_values(from_files["harnesses"])
        )


class DashboardFileTest(unittest.TestCase):
    def setUp(self):
        self.dashboard = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_values_are_inserted_as_text(self):
        self.assertIn("textContent", self.dashboard)
        self.assertNotIn("innerHTML", self.dashboard)
        self.assertIn("REFRESH_SECONDS = 3", self.dashboard)

    def test_session_column_and_highlights(self):
        self.assertIn("<th>세션</th>", self.dashboard)
        for row_class in ("session-crashed", "session-waiting", "session-human-turn"):
            self.assertIn(f"tr.{row_class} td", self.dashboard)
        self.assertNotIn("멈춘 듯", self.dashboard)
        self.assertNotIn("stalled", self.dashboard)


@unittest.skipUnless(sys.platform.startswith("linux"), "응답하지 않는 데몬은 /proc가 있는 Linux에서만 알아본다")
class UnresponsiveDaemonTest(DaemonTestCase):
    def test_start_refuses_status_reports_and_stop_kills(self):
        self.start_daemon()
        pid = self.read_daemon_info()["pid"]
        os.kill(pid, signal.SIGSTOP)
        self.addCleanup(self.continue_process, pid)

        start = self.run_cli("daemon", "start")
        self.assertEqual(start.returncode, 1)
        self.assertIn("harness-monitor daemon stop", start.stderr)
        self.assertEqual(self.read_daemon_info()["pid"], pid)
        self.assertEqual(find_monitor_daemon_pids(self.config_dir), [pid])

        status = self.run_cli("daemon", "status")
        self.assertEqual(status.returncode, 3)
        self.assertIn("응답하지 않음", status.stdout)

        stop = self.run_cli("daemon", "stop")
        self.assert_succeeded(stop)
        self.assertIn("응답하지 않는 데몬", stop.stdout)
        self.assertFalse(is_process_alive(pid))
        self.assertIsNone(self.read_daemon_info())

    @staticmethod
    def continue_process(pid: int) -> None:
        try:
            os.kill(pid, signal.SIGCONT)
        except ProcessLookupError:
            pass


class IsMonitorDaemonCommandTest(unittest.TestCase):
    CONFIG_DIR = "/tmp/monitor-config"

    def test_daemon_run_started_by_start(self):
        command = ["python3", "/x/harness-monitor", "--config-dir", self.CONFIG_DIR, "daemon", "run", "--port", "0"]
        self.assertTrue(is_monitor_daemon_command(command, self.CONFIG_DIR))

    def test_module_run_without_config_dir(self):
        command = ["python3", "-m", "harness_monitor", "daemon", "run"]
        self.assertTrue(is_monitor_daemon_command(command, self.CONFIG_DIR))

    def test_other_daemon_command(self):
        command = ["python3", "/x/harness-monitor", "--config-dir", self.CONFIG_DIR, "daemon", "status"]
        self.assertFalse(is_monitor_daemon_command(command, self.CONFIG_DIR))

    def test_other_program(self):
        self.assertFalse(is_monitor_daemon_command(["python3", "/x/server.py", "daemon", "run"], self.CONFIG_DIR))

    def test_other_config_dir(self):
        command = ["python3", "/x/harness-monitor", "--config-dir", "/tmp/other", "daemon", "run"]
        self.assertFalse(is_monitor_daemon_command(command, self.CONFIG_DIR))


if __name__ == "__main__":
    unittest.main()
