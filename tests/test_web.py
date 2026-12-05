import datetime
import re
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
        support.make_cycle(self.harness, "done", position={"진행": "완료"})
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
        self.assertIn("<title>개발자 작업 현황</title>".encode("utf-8"), body)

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


class WebWorkSecondsTest(WebTestCase):
    def setUp(self):
        super().setUp()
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
        self.port = self.start_web()

    def find_measured_work_seconds(self, cycles: list) -> int:
        return next(cycle for cycle in cycles if cycle["name"] == "measured")["work_seconds"]

    def read_work_seconds(self) -> dict:
        """API 네 경로의 `measured` 사이클 `work_seconds`."""
        _, status = self.http_get_json(self.port, "/api/status?all=1")
        _, harness = self.http_get_json(self.port, "/api/harness?harness=" + quote("펭귄"))
        _, detail = self.http_get_json(self.port, "/api/cycle?harness=" + quote("펭귄") + "&cycle=measured")
        return {
            "status": self.find_measured_work_seconds(status["harnesses"][0]["cycles"]),
            "harness": self.find_measured_work_seconds(harness["cycles"]),
            "cycle": detail["work_seconds"],
        }

    def test_local_source_returns_work_seconds(self):
        self.assertEqual(self.read_work_seconds(), {"status": 900, "harness": 900, "cycle": 900})

    def test_daemon_source_returns_same_work_seconds(self):
        local_values = self.read_work_seconds()
        self.start_daemon()
        self.assertEqual(self.http_get_json(self.port, "/api/status")[1]["source"], "daemon")
        self.assertEqual(self.read_work_seconds(), local_values)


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

    def test_cycle_status_column_and_highlights(self):
        self.assertIn("<th>사이클 상태</th>", self.dashboard)
        for row_class in ("cycle-status-disconnected", "cycle-status-waiting", "cycle-status-waiting-reply"):
            self.assertIn(f"tr.{row_class} td", self.dashboard)
        for state in ("끊김", "권한 확인 기다리는 중", "입력 기다리는 중", "응답 기다리는 중", "끝남"):
            self.assertIn(f'"{state}":', self.dashboard)
        self.assertNotIn("세션", self.dashboard)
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
                     "cycle.duration_seconds", "detail.requirement", "cycle.error", "끝난 사이클 포함"):
            self.assertIn(text, self.dashboard)

    def test_cycle_view_shows_detail_sections(self):
        for text in ("실행 중인 에이전트", "최근 행동", "마지막 보고", "이력", "검사 명령", "recent_actions"):
            self.assertIn(text, self.dashboard)

    def test_data_source_and_failure_texts(self):
        self.assertIn("status.source", self.dashboard)
        self.assertIn("데몬에서 받았어요", self.dashboard)
        self.assertIn("데몬이 꺼져 있어서 하네스 파일을 직접 읽었어요", self.dashboard)
        self.assertIn("웹 서버가 응답하지 않아요", self.dashboard)
        self.assertNotIn("데몬 응답 실패", self.dashboard)

    def style_text(self):
        return re.search(r"<style>(.*?)</style>", self.dashboard, re.S).group(1)

    def test_summary_bar(self):
        for text in ('id="summary"', 'id="summary-harnesses"', 'id="summary-in-progress"', 'id="summary-attention"',
                     'id="summary-attention-detail"', "summarizeStatus", "renderSummary", "하네스", "진행 중인 사이클",
                     "확인이 필요한 사이클"):
            self.assertIn(text, self.dashboard)
        summarize = re.search(r"function summarizeStatus\(status\) \{.*?\n  \}\n", self.dashboard, re.S).group(0)
        self.assertIn("CYCLE_STATUS_ROW_CLASSES", summarize)
        self.assertIn("is_finished", summarize)

    def test_status_badges(self):
        self.assertIn("function makeBadge", self.dashboard)
        style = self.style_text()
        for selector in (".badge", ".badge-danger", ".badge-warning", ".badge-info", ".badge-success", ".badge-neutral",
                         ".badge-accent"):
            self.assertIn(selector, style)

    def test_dark_mode_and_color_variables(self):
        style = self.style_text()
        self.assertIn(':root[data-theme="dark"]', style)
        self.assertIn("color-scheme", style)
        outside_declarations = re.sub(r"--[\w-]+:[^;]+;", "", style)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", outside_declarations))

    def test_narrow_screen_layout(self):
        self.assertIn('<meta name="viewport"', self.dashboard)
        self.assertIn(".table-scroll", self.dashboard)
        self.assertIn("overflow-x: auto", self.dashboard)
        make_table = re.search(r"function makeTable\(.*?\n  \}\n", self.dashboard, re.S).group(0)
        self.assertIn("table-scroll", make_table)
        self.assertIn("max-width: 600px", self.dashboard)

    def test_duration_column_is_right_aligned(self):
        style = self.style_text()
        rule = re.search(r"th\.col-duration,\s*td\.col-duration\s*\{([^}]*)\}", style)
        self.assertIsNotNone(rule)
        self.assertIn("text-align: right", rule.group(1))
        make_table = re.search(r"function makeTable\(.*?\n  \}\n", self.dashboard, re.S).group(0)
        self.assertIn("DURATION_COLUMN_CLASS", make_table)

    def script_text(self):
        return re.search(r"<script>(.*)</script>", self.dashboard, re.S).group(1)

    def test_title_and_icon_navigation(self):
        self.assertIn("<title>개발자 작업 현황</title>", self.dashboard)
        self.assertIn("<h1><a href=\"#/\">개발자 작업 현황</a></h1>", self.dashboard)
        for label in ("개발자 대시보드", "자세히 보기"):
            self.assertIn(f'title="{label}"', self.dashboard)
            self.assertIn(f'aria-label="{label}"', self.dashboard)
        self.assertGreaterEqual(self.dashboard.count("<svg"), 4)
        self.assertIn("aria-current", self.dashboard)
        self.assertIn(".icon-link.active", self.style_text())

    def test_theme_toggle_survives_blocked_storage(self):
        script = self.script_text()
        self.assertIn('id="theme-toggle"', self.dashboard)
        self.assertIn("localStorage", script)
        for function_name in ("readSavedTheme", "saveTheme"):
            body = re.search(rf"function {function_name}\(.*?\n  \}}\n", script, re.S).group(0)
            self.assertIn("try {", body)
            self.assertIn("catch (error)", body)
        self.assertIn("prefers-color-scheme: dark", script)
        self.assertIn("dataset.theme", script)

    def test_year_filter_tags(self):
        script = self.script_text()
        self.assertIn('id="year-filter"', self.dashboard)
        for text in ("collectFinishedYears", "filterByStartYear", "resolveSelectedYear", "selectedYear", "전체"):
            self.assertIn(text, script)
        self.assertIn(".year-tag", self.style_text())

    def test_finished_table_scrolls_and_sticks_date_rows(self):
        script = self.script_text()
        for text in ("FINISHED_SCROLL_CYCLE_LIMIT = 5", "shouldLoadMoreRows", "describeStartMonthDay", "finishedTableStates",
                     "restoreScroll"):
            self.assertIn(text, script)
        for removed in ("findPinnedDateText", "pinned-date", "pinnedDateText"):
            self.assertNotIn(removed, self.dashboard)
        style = self.style_text()
        self.assertIn(".finished-scroll", style)
        self.assertIn("overflow-y: auto", style)
        date_rule = re.search(r"tr\.date-row td\s*\{([^}]*)\}", style)
        self.assertIsNotNone(date_rule)
        self.assertIn("position: sticky", date_rule.group(1))
        self.assertIn("--table-header-height", date_rule.group(1))

    def test_in_progress_table_shows_name_summary_and_badge_only(self):
        script = self.script_text()
        self.assertNotIn("describeCycleTarget", script)
        in_progress = re.search(r"function inProgressCells\(.*?\n  \}\n", script, re.S).group(0)
        self.assertIn("describeCurrentActionSummary", in_progress)
        self.assertNotIn("subtext", in_progress)
        self.assertNotIn("cycleStatusCell", in_progress)
        summary = re.search(r"function describeCurrentActionSummary\(.*?\n  \}\n", script, re.S).group(0)
        self.assertIn("description", summary)
        self.assertNotIn("target", summary)

    def test_shows_phase_and_detail_instead_of_position(self):
        script = self.script_text()
        self.assertIn("cycle.progress.phase", script)
        self.assertIn('["작업 상태", makePhaseFact(detail)]', script)
        self.assertIn("makeProgressSteps(detail.progress)", self.function_text("makePhaseFact"))
        self.assertIn("row.version_label", script)
        for old_name in ("describePosition", "describeFeedbackCounts", '"위치"'):
            self.assertNotIn(old_name, script)

    def test_detail_column_does_not_wrap(self):
        self.assertIn('className: "detail"', self.script_text())
        rule = re.search(r"td\.cycle-status,\s*td\.detail\s*\{([^}]*)\}", self.style_text())
        self.assertIsNotNone(rule)
        self.assertIn("white-space: nowrap", rule.group(1))

    def test_working_duration_flows_from_gray_to_text_color(self):
        script = self.script_text()
        style = self.style_text()
        self.assertIn("CYCLE_STATUS_WORKING", script)
        self.assertIn("syncDurationWave", script)
        self.assertIn("animationDelay", script)
        self.assertIn("@keyframes duration-flow", style)
        rule = re.search(r"\.duration-working\s*\{([^}]*)\}", style).group(1)
        self.assertIn("background-clip: text", rule)
        self.assertIn("--duration-dim-text", rule)
        reduced = re.search(r"@media \(prefers-reduced-motion: reduce\) \{(.*?)\n  \}", style, re.S).group(1)
        self.assertIn("animation: none", reduced)
        self.assertIn("--duration-dim-text", re.search(r':root\[data-theme="dark"\]\s*\{.*?\n  \}', style, re.S).group(0))

    def test_whole_row_navigates_to_cycle(self):
        script = self.script_text()
        self.assertIn("makeRowNavigate", script)
        navigate = re.search(r"function makeRowNavigate\(.*?\n  \}\n", script, re.S).group(0)
        self.assertIn("getSelection", navigate)
        self.assertIn("window.location.hash = href", navigate)
        for function_name in ("makeCycleTableRows", "makeInProgressSection", "makeFinishedRows"):
            body = re.search(rf"function {function_name}\(.*?\n  \}}\n", script, re.S).group(0)
            self.assertIn("cycleLinkHref", body)
        style = self.style_text()
        self.assertIn("tr.clickable-row", style)
        self.assertIn("cursor: pointer", style)

    def test_history_actor_is_colored_text_without_wrapping(self):
        script = self.script_text()
        for actor in ("./cycle", "개발자", "설계 에이전트", "실행 에이전트"):
            self.assertRegex(script, rf'"{actor}": "actor-[a-z-]+"')
        style = self.style_text()
        self.assertIn("white-space: nowrap", re.search(r"td\.history-actor\s*\{([^}]*)\}", style).group(1))
        for name in ("command", "developer", "design-agent", "execution-agent"):
            self.assertIn(f"td.actor-{name}", style)
            self.assertIn(f"--actor-{name}-text", style)

    def test_back_link_is_icon_only(self):
        link = re.search(r'<a href="#/" id="back-to-harnesses"[^>]*>(.*?)</a>', self.dashboard, re.S)
        self.assertIsNotNone(link)
        self.assertIn('aria-label="하네스별 보기로 돌아가기"', link.group(0))
        self.assertIn('title="하네스별 보기로 돌아가기"', link.group(0))
        self.assertIn("<svg", link.group(1))
        self.assertNotIn("돌아가기", re.sub(r"<[^>]*>", "", link.group(1)))

    def test_year_filter_has_tags_only(self):
        self.assertNotIn("시작 년도</span>", self.dashboard)
        self.assertNotIn("YEAR_FILTER_LABEL", self.dashboard)
        self.assertNotIn("year-filter-label", self.dashboard)

    def test_screen_state_is_kept_across_refresh(self):
        script = self.script_text()
        for text in ("collapsedHarnessPaths", "finishedTableStates", "selectedYear", "isUserScrollingTable", "aria-expanded"):
            self.assertIn(text, script)

    def test_cycle_view_cards_and_colors(self):
        script = self.script_text()
        for text in ("makeFactCard", "makeRunningAgentsCard", "makeRecentActionsCard", "makeLastReportCard", "makeHistoryCard",
                     "makeRecentActionItem", "action-time", "action-summary", "action-command", "HISTORY_ACTION_TONES",
                     "REVIEW_MODE_TONES", "makeReviewModeFact"):
            self.assertIn(text, script)
        for action in ("시작", "작성", "피드백", "승인", "되돌림", "결정", "커밋", "push", "PR", "중지"):
            self.assertRegex(script, rf'"{action}": "[a-z]+"')
        for mode in ("자동", "반자동", "수동"):
            self.assertRegex(script, rf'"{mode}": "[a-z]+"')
        self.assertIn(".action-time", self.style_text())
        self.assertIn(".card-title", self.style_text())

    def test_card_toggle_for_each_harness(self):
        script = self.script_text()
        self.assertIn("card-toggle", script)
        self.assertIn('toggle.setAttribute("aria-expanded"', script)

    def function_text(self, name: str) -> str:
        return re.search(rf"function {name}\(.*?\n  \}}\n", self.script_text(), re.S).group(0)

    def test_work_time_column_in_three_tables_and_detail_card(self):
        script = self.script_text()
        self.assertIn('const WORK_HEADER = "작업 시간"', script)
        self.assertIn("cycle.work_seconds", self.function_text("workCell"))
        self.assertIn("workCell(cycle)", self.function_text("inProgressCells"))
        self.assertIn("workCell(cycle)", self.function_text("finishedCells"))
        self.assertIn("workCell(cycle)", self.function_text("cycleTableCells"))
        self.assertIn('["작업 시간", formatDuration(detail.work_seconds)]', script)
        self.assertIn('"시작", DURATION_HEADER, WORK_HEADER]', script)
        self.assertIn('["시작", "끝", DURATION_HEADER, WORK_HEADER, "사이클", "결과"]', script)

    def test_cycles_table_header_has_work_time_after_start_without_duration(self):
        header_row = re.search(r"<thead>\s*<tr>(.*?)</tr>", self.dashboard, re.S).group(1)
        self.assertIn('<th>시작</th><th class="col-duration">작업 시간</th><th>작업 상태</th>', header_row)
        self.assertNotIn("걸린 시간", header_row)

    def test_work_time_cells_share_duration_class_and_animation(self):
        script = self.script_text()
        self.assertIn("WORK_HEADER", self.function_text("makeTable"))
        self.assertIn("DURATION_COLUMN_CLASS", self.function_text("makeSecondsCell"))
        self.assertIn("duration-working", self.function_text("makeSecondsCell"))
        self.assertIn("makeSecondsCell(cycle.work_seconds, cycle)", script)

    def test_column_count_constants_match_tables(self):
        script = self.script_text()
        self.assertIn("const CYCLES_COLUMN_COUNT = 10;", script)
        self.assertIn("const CYCLES_STATE_COLUMN = 4;", script)
        self.assertIn("const IN_PROGRESS_COLUMN_COUNT = 10;", script)
        self.assertIn("const FINISHED_COLUMN_COUNT = 6;", script)


if __name__ == "__main__":
    unittest.main()
