import datetime
import socket
import unittest
from datetime import timedelta
from urllib.parse import quote

import support
from developer_harness_monitor.service import is_process_alive

DASHBOARD_PATH = support.REPOSITORY_ROOT / "developer_harness_monitor" / "dashboard.html"
LOCAL_SOURCE_LINE = "데몬이 꺼져 있어 하네스 파일을 직접 읽음"
TIME_DEPENDENT_CYCLE_KEYS = ("idle_seconds", "duration_seconds")


def find_unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def drop_time_dependent_values(status: dict) -> list:
    harnesses = status["harnesses"]
    for harness in harnesses:
        for cycle in harness["cycles"]:
            for key in TIME_DEPENDENT_CYCLE_KEYS:
                cycle.pop(key)
    return harnesses


class WebTestCase(support.MonitorTestCase):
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
                    now - timedelta(minutes=2), "tool", agent="design-agent", agent_id="a1",
                    tool="Read", target="x", description="파일 읽기",
                ),
                support.activity_entry(now - timedelta(minutes=1), "turn_end", report="설계를 끝냈다."),
            ],
            record_modified_at=now - timedelta(minutes=4),
        )
        support.make_cycle(self.harness, "done", position={"상태": "완료"})
        self.assert_succeeded(self.run_cli("add", str(self.harness)))


class WebLifecycleTest(WebTestCase):
    def test_start_status_restart_stop(self):
        port = self.start_web()
        info = self.read_web_info()
        pid = info["pid"]
        self.assertEqual(info["port"], port)

        status = self.run_cli("web", "status")
        self.assert_succeeded(status)
        self.assertIn(f"http://127.0.0.1:{port}/", status.stdout)
        self.assertIn(str(pid), status.stdout)
        self.assertEqual(status.stdout.splitlines()[-1], LOCAL_SOURCE_LINE)

        _, health = self.http_get_json(port, "/api/health")
        self.assertEqual((health["app"], health["pid"]), ("developer-harness-monitor", pid))

        again = self.run_cli("web", "start")
        self.assert_succeeded(again)
        self.assertIn("이미 실행 중", again.stdout)
        self.assertEqual(self.read_web_info()["pid"], pid)

        stop = self.run_cli("web", "stop")
        self.assert_succeeded(stop)
        self.assertIn("웹 대시보드(pid", stop.stdout)
        self.assertFalse(is_process_alive(pid))
        self.assertIsNone(self.read_web_info())
        self.assertEqual(self.run_cli("web", "status").returncode, 3)

    def test_start_output_names_pid_and_address(self):
        self.addCleanup(self.stop_webs)
        completed = self.run_cli("web", "start", "--port", "0")
        self.assert_succeeded(completed)
        info = self.read_web_info()
        self.web_pids.append(info["pid"])
        self.assertIn("웹 대시보드를 시작했습니다", completed.stdout)
        self.assertIn(f"pid {info['pid']}", completed.stdout)
        self.assertIn(f"http://127.0.0.1:{info['port']}/", completed.stdout)

    def test_stop_when_not_running(self):
        completed = self.run_cli("web", "stop")
        self.assert_succeeded(completed)
        self.assertIn("실행 중이 아님", completed.stdout)
        self.assertEqual(self.run_cli("web", "status").returncode, 3)

    def test_start_uses_configured_web_port(self):
        configured_port = find_unused_port()
        self.assert_succeeded(self.run_cli("config", "--web-port", str(configured_port)))
        self.addCleanup(self.stop_webs)
        completed = self.run_cli("web", "start")
        info = self.read_web_info()
        if info is not None:
            self.web_pids.append(info["pid"])
        self.assert_succeeded(completed)
        self.assertEqual(info["port"], configured_port)
        self.assertEqual(self.http_get(configured_port, "/")[0], 200)

    def test_invalid_port(self):
        completed = self.run_cli("web", "start", "--port", "70000")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("0부터 65535 사이", completed.stderr)

    def test_start_fails_when_port_is_taken(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
            holder.bind(("127.0.0.1", 0))
            holder.listen()
            taken_port = holder.getsockname()[1]
            completed = self.run_cli("web", "start", "--port", str(taken_port))
        self.assertEqual(completed.returncode, 1)
        self.assertIn("web.log의 마지막 줄", completed.stderr)
        self.assertIsNone(self.read_web_info())

    def test_web_log_records_lifecycle(self):
        self.start_web()
        pid = self.read_web_info()["pid"]
        self.assertIn(f"웹 대시보드 시작: pid {pid}", (self.config_dir / "web.log").read_text(encoding="utf-8"))
        self.assert_succeeded(self.run_cli("web", "stop"))
        self.assertIn(f"웹 대시보드 끝: pid {pid}", (self.config_dir / "web.log").read_text(encoding="utf-8"))
        self.assertFalse((self.config_dir / "daemon.log").exists())


class WebAndDaemonAreIndependentTest(WebTestCase):
    def test_stopping_one_does_not_stop_the_other(self):
        daemon_port = self.start_daemon()
        web_port = self.start_web()
        daemon_pid = self.read_daemon_info()["pid"]
        web_pid = self.read_web_info()["pid"]
        self.assertNotEqual(daemon_pid, web_pid)

        self.assert_succeeded(self.run_cli("web", "stop"))
        self.assertTrue(is_process_alive(daemon_pid))
        self.assertEqual(self.http_get(daemon_port, "/api/health")[0], 200)
        self.assertEqual(self.run_cli("daemon", "status").returncode, 0)
        self.assertEqual(self.run_cli("web", "status").returncode, 3)

        web_port = self.start_web()
        web_pid = self.read_web_info()["pid"]
        self.assert_succeeded(self.run_cli("daemon", "stop"))
        self.assertTrue(is_process_alive(web_pid))
        self.assertEqual(self.http_get(web_port, "/api/health")[0], 200)
        self.assertEqual(self.run_cli("web", "status").returncode, 0)
        self.assertEqual(self.run_cli("daemon", "status").returncode, 3)

    def test_daemon_works_without_web(self):
        self.start_daemon()
        self.assertIsNone(self.read_web_info())
        self.assert_succeeded(self.run_cli("ps"))
        self.assert_succeeded(self.run_cli("show", "펭귄", "coupon"))

    def test_web_run_is_not_taken_for_daemon_run(self):
        self.start_web()
        self.assertEqual(self.run_cli("daemon", "status").returncode, 3)
        self.assertIsNone(self.read_daemon_info())


class WebRoutesTest(WebTestCase):
    def setUp(self):
        super().setUp()
        self.port = self.start_web()

    def test_root_is_dashboard_html(self):
        status, content_type, body = self.http_get(self.port, "/")
        self.assertEqual(status, 200)
        self.assertTrue(content_type.startswith("text/html"))
        self.assertIn(b"<table", body)
        self.assertIn(b"<title>developer-harness-monitor</title>", body)

    def test_unknown_paths_are_not_found(self):
        for path in ("/api/nope", "/api/cycles", "/api/status/x"):
            with self.subTest(path=path):
                status, value = self.http_get_json(self.port, path)
                self.assertEqual(status, 404)
                self.assertEqual(list(value), ["error"])

    def test_broken_config_is_500(self):
        (self.config_dir / "config.json").write_text("{", encoding="utf-8")
        status, value = self.http_get_json(self.port, "/api/status")
        self.assertEqual(status, 500)
        self.assertTrue(value["error"])

    def test_status_source_is_local_without_daemon(self):
        status, value = self.http_get_json(self.port, "/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(value["source"], "local")
        self.assertEqual([cycle["name"] for cycle in value["harnesses"][0]["cycles"]], ["coupon"])
        cycle = value["harnesses"][0]["cycles"][0]
        self.assertEqual(cycle["current_action"]["description"], "파일 읽기")
        self.assertEqual(cycle["last_report"]["report"], "설계를 끝냈다.")

    def test_status_all_includes_finished(self):
        _, value = self.http_get_json(self.port, "/api/status?all=1")
        self.assertTrue(value["include_finished"])
        self.assertEqual([cycle["name"] for cycle in value["harnesses"][0]["cycles"]], ["coupon", "done"])

    def test_status_source_follows_daemon_and_has_same_cycles(self):
        _, from_files = self.http_get_json(self.port, "/api/status?all=1")
        self.assertEqual(from_files["source"], "local")

        self.start_daemon()
        _, from_daemon = self.http_get_json(self.port, "/api/status?all=1")
        self.assertEqual(from_daemon["source"], "daemon")
        status_line = self.run_cli("web", "status").stdout.splitlines()[-1]
        self.assertTrue(status_line.startswith("데몬 http://127.0.0.1:"), status_line)
        self.assertEqual(drop_time_dependent_values(from_daemon), drop_time_dependent_values(from_files))

        self.assert_succeeded(self.run_cli("daemon", "stop"))
        _, again_from_files = self.http_get_json(self.port, "/api/status?all=1")
        self.assertEqual(again_from_files["source"], "local")

    def test_requests_do_not_change_harness_files(self):
        before = support.collect_file_states(self.harnesses_root)
        for path in ("/", "/api/status", "/api/status?all=1"):
            self.assertEqual(self.http_get(self.port, path)[0], 200)
        self.start_daemon()
        self.assertEqual(self.http_get(self.port, "/api/status")[0], 200)
        self.assertEqual(support.collect_file_states(self.harnesses_root), before)


class WebDetailApiTest(WebTestCase):
    def setUp(self):
        super().setUp()
        self.port = self.start_web()
        self.harness_query = "/api/harness?harness=" + quote("펭귄")

    def cycle_path(self, harness_spec: str, cycle_name: str) -> str:
        return f"/api/cycle?harness={quote(harness_spec, safe='')}&cycle={quote(cycle_name, safe='')}"

    def test_harness_value_has_label_and_all_cycles(self):
        status, value = self.http_get_json(self.port, self.harness_query)
        self.assertEqual(status, 200)
        self.assertEqual((value["path"], value["label"]), (str(self.harness), "개발자 펭귄"))
        self.assertEqual([cycle["name"] for cycle in value["cycles"]], ["coupon", "done"])

    def test_cycle_value(self):
        status, value = self.http_get_json(self.port, self.cycle_path("개발자 펭귄", "coupon"))
        self.assertEqual(status, 200)
        self.assertEqual(value["name"], "coupon")
        self.assertEqual(value["harness"], {"path": str(self.harness), "title": "개발자 펭귄", "label": "개발자 펭귄"})
        self.assertEqual(value["last_report"]["report"], "설계를 끝냈다.")
        self.assertIn("history", value)

    def test_error_statuses(self):
        cases = [
            ("/api/harness", 400),
            ("/api/harness?harness=" + quote("여우"), 404),
            ("/api/cycle?harness=" + quote("펭귄"), 400),
            ("/api/cycle?cycle=coupon", 400),
            (self.cycle_path("펭귄", "nope"), 404),
            (self.cycle_path("여우", "coupon"), 404),
        ]
        for path, expected_status in cases:
            with self.subTest(path=path):
                status, value = self.http_get_json(self.port, path)
                self.assertEqual(status, expected_status)
                self.assertTrue(value["error"])

    def test_same_name_harnesses_are_ambiguous_and_label_selects_one(self):
        twin = support.make_harness(self.harnesses_root, name="펭귄", folder_name="twin")
        support.make_cycle(twin, "coupon", requirement="쌍둥이의 쿠폰")
        self.assert_succeeded(self.run_cli("add", str(twin)))
        status, _ = self.http_get_json(self.port, self.harness_query)
        self.assertEqual(status, 409)
        status, value = self.http_get_json(self.port, self.cycle_path("개발자 펭귄 (twin)", "coupon"))
        self.assertEqual(status, 200)
        self.assertEqual(value["requirement"], "쌍둥이의 쿠폰")
        self.assertEqual(value["harness"]["label"], "개발자 펭귄 (twin)")
        _, other = self.http_get_json(self.port, self.cycle_path(str(self.harness), "coupon"))
        self.assertEqual(other["harness"]["label"], "개발자 펭귄 (harness)")
        self.assertIsNone(other["requirement"])

    def test_values_follow_daemon_and_match_files(self):
        _, harness_from_files = self.http_get_json(self.port, self.harness_query)
        _, cycle_from_files = self.http_get_json(self.port, self.cycle_path("펭귄", "coupon"))
        self.start_daemon()
        self.assertEqual(self.http_get_json(self.port, "/api/status")[1]["source"], "daemon")
        _, harness_from_daemon = self.http_get_json(self.port, self.harness_query)
        _, cycle_from_daemon = self.http_get_json(self.port, self.cycle_path("펭귄", "coupon"))
        for value in (harness_from_files, harness_from_daemon):
            for cycle in value["cycles"]:
                for key in TIME_DEPENDENT_CYCLE_KEYS:
                    cycle.pop(key)
        for value in (cycle_from_files, cycle_from_daemon):
            for key in TIME_DEPENDENT_CYCLE_KEYS:
                value.pop(key)
        self.assertEqual(harness_from_daemon, harness_from_files)
        self.assertEqual(cycle_from_daemon, cycle_from_files)

    def test_daemon_errors_pass_through_with_same_status(self):
        self.start_daemon()
        self.assertEqual(self.http_get(self.port, "/api/harness?harness=" + quote("여우"))[0], 404)
        self.assertEqual(self.http_get(self.port, self.cycle_path("펭귄", "nope"))[0], 404)

    def test_requests_do_not_change_harness_files(self):
        before = support.collect_file_states(self.harnesses_root)
        for path in (self.harness_query, self.cycle_path("펭귄", "coupon")):
            self.assertEqual(self.http_get(self.port, path)[0], 200)
        self.assertEqual(support.collect_file_states(self.harnesses_root), before)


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

    def test_current_action_and_last_report(self):
        self.assertIn("<th>지금 하는 일</th>", self.dashboard)
        self.assertIn("current_action", self.dashboard)
        self.assertIn("last_report", self.dashboard)
        self.assertIn("마지막 보고 (", self.dashboard)
        self.assertIn('report: "보고"', self.dashboard)

    def test_three_views_and_links(self):
        for view in ('id="view-harnesses"', 'id="view-cycles"', 'id="view-cycle"'):
            self.assertIn(view, self.dashboard)
        for route in ('"/cycles"', '"/cycle"', 'href="#/"', 'href="#/cycles"', "#/cycle?harness="):
            self.assertIn(route, self.dashboard)
        self.assertIn("/api/status?all=1", self.dashboard)
        self.assertIn("/api/cycle?harness=", self.dashboard)

    def test_link_arguments_are_encoded(self):
        self.assertIn("encodeURIComponent(harness.path)", self.dashboard)
        self.assertIn("encodeURIComponent(cycle.name)", self.dashboard)
        self.assertIn("encodeURIComponent(route.harness)", self.dashboard)
        self.assertIn("encodeURIComponent(route.cycle)", self.dashboard)

    def test_harness_cards_and_cycle_table_fields(self):
        for text in ("진행 중", "끝난 사이클", "date-row", "<th>시작</th>", "harness.label", "cycle.started_at", "cycle.ended_at",
                     "cycle.duration_seconds", "cycle.requirement", "cycle.error", "끝난 사이클 포함"):
            self.assertIn(text, self.dashboard)

    def test_cycle_view_shows_detail_sections(self):
        for text in ("실행 중인 에이전트", "최근 행동", "마지막 보고", "이력", "검사 명령", "하네스 보기로 돌아가기", "recent_actions"):
            self.assertIn(text, self.dashboard)

    def test_data_source_and_failure_texts(self):
        self.assertIn("status.source", self.dashboard)
        self.assertIn("데몬에서 받음", self.dashboard)
        self.assertIn("데몬이 꺼져 있어 하네스 파일을 직접 읽음", self.dashboard)
        self.assertIn("웹 서버 응답 실패", self.dashboard)
        self.assertNotIn("데몬 응답 실패", self.dashboard)


if __name__ == "__main__":
    unittest.main()
