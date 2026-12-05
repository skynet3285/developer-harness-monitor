import datetime
import json
import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

import support
from developer_harness_monitor import daemon, service
from developer_harness_monitor.service import is_monitor_service_command, is_process_alive

TIME_DEPENDENT_CYCLE_KEYS = ("idle_seconds", "duration_seconds")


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
        process_command = service.read_process_command(int(entry.name))
        if process_command and is_monitor_service_command(service.DAEMON, process_command, config_dir):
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
    """고정 데이터의 기록에는 pid가 없어 사이클 상태가 시각과 프로세스에 상관없이 알 수 없음이다."""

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
        support.make_cycle(self.harness, "done", position={"진행": "완료"})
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
        self.assertEqual(health["app"], "developer-harness-monitor")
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


class WorkSecondsApiTest(support.MonitorTestCase):
    def setUp(self):
        super().setUp()
        self.harness = support.make_harness(self.harnesses_root, name="펭귄")
        start = datetime.datetime(2026, 12, 2, 9, 0, 0)
        support.make_cycle(
            self.harness,
            "measured",
            position={"진행": "완료"},
            activity=[
                support.activity_entry(start, "agent_start", agent="design-agent", agent_id="d1"),
                support.activity_entry(start + timedelta(minutes=15), "agent_stop", agent="design-agent", agent_id="d1"),
            ],
        )
        self.assert_succeeded(self.run_cli("add", str(self.harness)))
        self.port = self.start_daemon()

    def find_measured(self, cycles: list) -> dict:
        return next(cycle for cycle in cycles if cycle["name"] == "measured")

    def test_all_paths_return_work_seconds(self):
        _, status = self.http_get_json(self.port, "/api/status?all=1")
        _, harness = self.http_get_json(self.port, "/api/harness?harness=" + quote("펭귄"))
        _, detail = self.http_get_json(self.port, "/api/cycle?harness=" + quote("펭귄") + "&cycle=measured")
        self.assertEqual(self.find_measured(status["harnesses"][0]["cycles"])["work_seconds"], 900)
        self.assertEqual(self.find_measured(harness["cycles"])["work_seconds"], 900)
        self.assertEqual(detail["work_seconds"], 900)

    def test_in_progress_status_has_work_seconds_key(self):
        support.make_cycle(self.harness, "running", activity=[])
        _, status = self.http_get_json(self.port, "/api/status")
        self.assertEqual(status["harnesses"][0]["cycles"][0]["work_seconds"], 0)


class ApiTest(DaemonTestCase):
    def setUp(self):
        super().setUp()
        self.port = self.start_daemon()

    def test_root_is_not_served(self):
        status, content_type, body = self.http_get(self.port, "/")
        self.assertEqual(status, 404)
        self.assertTrue(content_type.startswith("application/json"))
        self.assertNotIn(b"<table", body)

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

    def test_cycle_status_value(self):
        claude_pid = self.spawn_sleeper("claude")
        turn_end_time = datetime.datetime.now() - timedelta(minutes=1)
        support.make_cycle(
            self.harness,
            "waiting-reply",
            activity=[support.activity_entry(turn_end_time, "turn_end", pid=claude_pid, session_id="f18f1e57")],
        )
        expected_cycle_status = {
            "state": "응답 기다리는 중",
            "pid": claude_pid,
            "time": turn_end_time.isoformat(timespec="seconds"),
            "event": "turn_end",
            "detail": None,
            "session_id": "f18f1e57",
        }
        _, status = self.http_get_json(self.port, "/api/status")
        cycle_statuses_by_cycle = {cycle["name"]: cycle["cycle_status"] for cycle in status["harnesses"][0]["cycles"]}
        self.assertEqual(cycle_statuses_by_cycle["waiting-reply"], expected_cycle_status)
        self.assertEqual(cycle_statuses_by_cycle["coupon"]["state"], "알 수 없음")
        _, detail = self.http_get_json(self.port, "/api/cycle?harness=" + quote("펭귄") + "&cycle=waiting-reply")
        self.assertEqual(detail["cycle_status"], expected_cycle_status)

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


@unittest.skipUnless(sys.platform.startswith("linux"), "응답하지 않는 데몬은 /proc가 있는 Linux에서만 알아본다")
class ServiceWorkingFolderTest(DaemonTestCase):
    def test_service_runs_in_config_dir_and_survives_removed_launch_folder(self):
        launch_folder = self.root / "launch-folder"
        launch_folder.mkdir()
        self.addCleanup(self.stop_daemons)
        completed = self.run_cli("daemon", "start", "--port", "0", cwd=launch_folder)
        self.daemon_pids.append(self.read_daemon_info()["pid"])
        self.assert_succeeded(completed)
        pid = self.read_daemon_info()["pid"]
        self.assertEqual(Path(os.readlink(f"/proc/{pid}/cwd")), self.config_dir.resolve())
        shutil.rmtree(launch_folder)
        port = self.read_daemon_info()["port"]
        self.assertEqual(self.http_get(port, "/api/status")[0], 200)
        self.assert_succeeded(self.run_cli("daemon", "stop", cwd=self.root))


class TwoMonitorsTest(support.MonitorTestCase):
    """설정 폴더가 다른 모니터 두 벌은 서로의 하네스, 상태 파일, 로그, 프로세스와 상관없다."""

    def setUp(self):
        super().setUp()
        self.service_pids = []
        self.other_config_dir = self.root / "config-other"
        self.addCleanup(self.stop_all_services)
        self.penguin = support.make_harness(self.harnesses_root, name="펭귄", folder_name="penguin")
        self.bear = support.make_harness(self.harnesses_root, name="곰", folder_name="bear")
        support.make_cycle(self.penguin, "coupon")
        support.make_cycle(self.bear, "honey")
        self.assert_succeeded(self.run_in(self.config_dir, "add", str(self.penguin)))
        self.assert_succeeded(self.run_in(self.other_config_dir, "add", str(self.bear)))

    def run_in(self, config_dir, *args: str):
        command = [sys.executable, str(support.EXECUTABLE), "--config-dir", str(config_dir), *args]
        return subprocess.run(
            command, env=self.environment, capture_output=True, text=True, timeout=support.CLI_TIMEOUT_SECONDS
        )

    def start_in(self, config_dir, service_command: str, info_file: str) -> int:
        completed = self.run_in(config_dir, service_command, "start", "--port", "0")
        info_path = Path(config_dir) / info_file
        if info_path.exists():
            self.service_pids.append(json.loads(info_path.read_text(encoding="utf-8"))["pid"])
        self.assert_succeeded(completed)
        return json.loads(info_path.read_text(encoding="utf-8"))["port"]

    def stop_all_services(self):
        for config_dir in (self.config_dir, self.other_config_dir):
            for service_command in ("web", "daemon"):
                try:
                    self.run_in(config_dir, service_command, "stop")
                except subprocess.TimeoutExpired:
                    pass
        for pid in self.service_pids:
            if is_process_alive(pid):
                support.kill_process_group(pid)

    def labels_of(self, port: int) -> list:
        _, status = self.http_get_json(port, "/api/status")
        return [harness["label"] for harness in status["harnesses"]]

    def test_each_monitor_shows_only_its_own_harness(self):
        ports = {
            (config_dir, service_command): self.start_in(config_dir, service_command, f"{service_command}.json")
            for config_dir in (self.config_dir, self.other_config_dir)
            for service_command in ("daemon", "web")
        }
        for (config_dir, service_command), port in ports.items():
            expected = ["개발자 펭귄"] if config_dir == self.config_dir else ["개발자 곰"]
            with self.subTest(config_dir=config_dir.name, service=service_command):
                self.assertEqual(self.labels_of(port), expected)
        for config_dir in (self.config_dir, self.other_config_dir):
            for file_name in ("daemon.json", "web.json", "daemon.log", "web.log"):
                self.assertTrue((config_dir / file_name).exists(), f"{config_dir.name}/{file_name}")
        self.assertEqual(len({info["pid"] for info in self.service_infos()}), 4)

    def service_infos(self) -> list:
        return [
            json.loads((config_dir / file_name).read_text(encoding="utf-8"))
            for config_dir in (self.config_dir, self.other_config_dir)
            for file_name in ("daemon.json", "web.json")
        ]

    def test_stopping_one_monitor_leaves_the_other_running(self):
        daemon_port = self.start_in(self.config_dir, "daemon", "daemon.json")
        web_port = self.start_in(self.config_dir, "web", "web.json")
        other_daemon_port = self.start_in(self.other_config_dir, "daemon", "daemon.json")
        other_web_port = self.start_in(self.other_config_dir, "web", "web.json")
        self.assert_succeeded(self.run_in(self.config_dir, "daemon", "stop"))
        self.assertEqual(self.labels_of(other_daemon_port), ["개발자 곰"])
        self.assertEqual(self.labels_of(other_web_port), ["개발자 곰"])
        self.assertEqual(self.labels_of(web_port), ["개발자 펭귄"])
        self.assert_succeeded(self.run_in(self.config_dir, "web", "stop"))
        self.assertEqual(self.labels_of(other_daemon_port), ["개발자 곰"])
        self.assertEqual(self.labels_of(other_web_port), ["개발자 곰"])
        with self.assertRaises(OSError):
            self.http_get(daemon_port, "/api/status")


class UnresponsiveDaemonTest(DaemonTestCase):
    def test_start_refuses_status_reports_and_stop_kills(self):
        self.start_daemon()
        pid = self.read_daemon_info()["pid"]
        os.kill(pid, signal.SIGSTOP)
        self.addCleanup(self.continue_process, pid)

        start = self.run_cli("daemon", "start")
        self.assertEqual(start.returncode, 1)
        self.assertIn("developer-harness-monitor daemon stop", start.stderr)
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


SMALL_LOG_MAX_BYTES = 400
SMALL_LOG_BACKUP_COUNT = 2
ROTATION_REQUEST_COUNT = 50


class DaemonLogTest(DaemonTestCase):
    def start_daemon_with_small_log(self) -> int:
        self.write_log_settings(SMALL_LOG_MAX_BYTES, SMALL_LOG_BACKUP_COUNT)
        return self.start_daemon()

    def send_not_found_requests(self, port: int, count: int) -> None:
        for number in range(count):
            self.assertEqual(self.http_get(port, f"/api/nope/{number}")[0], 404)

    def test_logs_only_errors_and_lifecycle(self):
        port = self.start_daemon()
        pid = self.read_daemon_info()["pid"]
        self.assertIn(f"데몬 시작: pid {pid}", self.read_daemon_log())

        before = self.read_daemon_log()
        for _ in range(3):
            for path in ("/api/health", "/api/status"):
                self.assertEqual(self.http_get(port, path)[0], 200)
        self.assertEqual(self.read_daemon_log(), before)

        self.assertEqual(self.http_get(port, "/api/nope")[0], 404)
        self.assertEqual(self.http_get(port, "/api/harness")[0], 400)
        (self.config_dir / "config.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.http_get(port, "/api/status")[0], 500)
        log_lines = self.read_daemon_log().splitlines()
        for path, status in (("/api/nope", "404"), ("/api/harness", "400"), ("/api/status", "500")):
            with self.subTest(path=path):
                self.assertTrue(any(path in line and status in line for line in log_lines), log_lines)

        self.assert_succeeded(self.run_cli("daemon", "stop"))
        self.assertIn(f"데몬 끝: pid {pid}", self.read_daemon_log())

    def test_rotates_by_size_and_keeps_backup_count(self):
        port = self.start_daemon_with_small_log()
        self.send_not_found_requests(port, ROTATION_REQUEST_COUNT)
        self.assert_succeeded(self.run_cli("daemon", "stop"))

        for suffix in ("", ".1", ".2"):
            with self.subTest(suffix=suffix):
                log_file = self.config_dir / f"daemon.log{suffix}"
                self.assertTrue(log_file.exists())
                self.assertLessEqual(log_file.stat().st_size, SMALL_LOG_MAX_BYTES)
        self.assertFalse((self.config_dir / "daemon.log.3").exists())
        self.assertIn(f"/api/nope/{ROTATION_REQUEST_COUNT - 1} ", self.read_daemon_log())

    @unittest.skipUnless(Path("/proc/self/fd").is_dir(), "/proc이 필요합니다")
    def test_does_not_hold_rotated_files(self):
        port = self.start_daemon_with_small_log()
        pid = self.read_daemon_info()["pid"]
        self.send_not_found_requests(port, ROTATION_REQUEST_COUNT)
        self.assertTrue((self.config_dir / "daemon.log.2").exists())

        fd_folder = Path(f"/proc/{pid}/fd")
        links = {entry.name: os.readlink(entry) for entry in fd_folder.iterdir()}
        self.assertEqual(links["1"], "/dev/null")
        self.assertEqual(links["2"], "/dev/null")
        for target in links.values():
            with self.subTest(target=target):
                self.assertNotIn("daemon.log.", target)
                self.assertNotIn("(deleted)", target)

        self.assertEqual(self.http_get(port, "/api/after-rotation")[0], 404)
        self.assertIn("/api/after-rotation", self.read_daemon_log())

    def test_start_failure_shows_log_tail(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupier:
            occupier.bind(("127.0.0.1", 0))
            occupier.listen()
            occupied_port = occupier.getsockname()[1]
            self.addCleanup(self.stop_daemons)
            completed = self.run_cli("daemon", "start", "--port", str(occupied_port))
        self.assertEqual(completed.returncode, 1)
        self.assertIn("daemon.log의 마지막 줄", completed.stderr)
        self.assertIn("서버를 열 수 없습니다", completed.stderr)

    def test_start_rejects_invalid_log_settings(self):
        self.addCleanup(self.stop_daemons)
        for max_bytes, backup_count in ((0, 3), ("abc", 3), (1024, 0), (1024, "abc")):
            with self.subTest(max_bytes=max_bytes, backup_count=backup_count):
                self.write_log_settings(max_bytes, backup_count)
                completed = self.run_cli("daemon", "start", "--port", "0")
                self.assertEqual(completed.returncode, 1)
                self.assertRegex(completed.stderr, "log_max_bytes|log_backup_count")
                self.assertIsNone(self.read_daemon_info())


class HandleErrorTest(unittest.TestCase):
    def test_handle_error_logs_traceback(self):
        config_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, config_dir, ignore_errors=True)
        server = service.MonitorServer(0, config_dir, daemon.DaemonRequestHandler)
        self.addCleanup(server.server_close)
        handler = service.ByteSizeRotatingFileHandler(
            config_dir / "daemon.log", maxBytes=1024 * 1024, backupCount=1, encoding="utf-8"
        )
        service.LOGGER.addHandler(handler)
        self.addCleanup(handler.close)
        self.addCleanup(service.LOGGER.removeHandler, handler)

        try:
            raise ValueError("터진 이유")
        except ValueError:
            server.handle_error(None, ("127.0.0.1", 1))

        log_text = (config_dir / "daemon.log").read_text(encoding="utf-8")
        self.assertIn("Traceback", log_text)
        self.assertIn("ValueError: 터진 이유", log_text)
        self.assertIn("127.0.0.1", log_text)


class ByteSizeRotatingFileHandlerTest(unittest.TestCase):
    MAX_BYTES = 200
    BACKUP_COUNT = 2

    def test_measures_korean_lines_in_bytes(self):
        config_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, config_dir, ignore_errors=True)
        logger = logging.getLogger("developer_harness_monitor.test.byte_size")
        logger.propagate = False
        handler = service.ByteSizeRotatingFileHandler(
            config_dir / "daemon.log", maxBytes=self.MAX_BYTES, backupCount=self.BACKUP_COUNT, encoding="utf-8"
        )
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        self.addCleanup(handler.close)

        for number in range(40):
            logger.warning("한국어로 쓴 로그 줄 %s번", number)

        log_files = sorted(config_dir.iterdir())
        self.assertEqual([path.name for path in log_files], ["daemon.log", "daemon.log.1", "daemon.log.2"])
        for path in log_files:
            with self.subTest(path=path.name):
                self.assertLessEqual(path.stat().st_size, self.MAX_BYTES)


if __name__ == "__main__":
    unittest.main()
