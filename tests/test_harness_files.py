import datetime
import functools
import tempfile
import unittest
from pathlib import Path

import support
from harness_monitor import harness_files, processes

NOW = datetime.datetime(2026, 12, 3, 2, 0, 0)


class HarnessFilesTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)


class ReadHarnessNameTest(HarnessFilesTestCase):
    def test_reads_name_from_init_format(self):
        harness = support.make_harness(self.root, name="펭귄")
        self.assertEqual(harness_files.read_harness_name(harness), "펭귄")

    def test_strips_trailing_spaces(self):
        harness = support.make_harness(self.root)
        (harness / "harness.local.md").write_text("# 설정\n\n- 이름: 펭귄  \n", encoding="utf-8")
        self.assertEqual(harness_files.read_harness_name(harness), "펭귄")

    def test_missing_file_is_none(self):
        harness = support.make_harness(self.root)
        self.assertIsNone(harness_files.read_harness_name(harness))

    def test_missing_name_line_is_none(self):
        harness = support.make_harness(self.root)
        (harness / "harness.local.md").write_text("# 이 하네스의 이름과 설정\n\n- 하네스: 무엇\n", encoding="utf-8")
        self.assertIsNone(harness_files.read_harness_name(harness))


class IsHarnessFolderTest(HarnessFilesTestCase):
    def test_name_file_only(self):
        folder = self.root / "only-name"
        folder.mkdir()
        (folder / "harness.local.md").write_text("- 이름: 펭귄\n", encoding="utf-8")
        self.assertTrue(harness_files.is_harness_folder(folder))

    def test_cycles_folder_only(self):
        folder = self.root / "only-cycles"
        (folder / "cycles").mkdir(parents=True)
        self.assertTrue(harness_files.is_harness_folder(folder))

    def test_neither(self):
        folder = self.root / "plain"
        folder.mkdir()
        self.assertFalse(harness_files.is_harness_folder(folder))


class ListCycleNamesTest(HarnessFilesTestCase):
    def test_sorted_and_skips_folders_without_record(self):
        harness = support.make_harness(self.root, name="펭귄")
        support.make_cycle(harness, "zeta")
        support.make_cycle(harness, "alpha")
        (harness / "cycles" / "no-record").mkdir()
        self.assertEqual(harness_files.list_cycle_names(harness), ["alpha", "zeta"])

    def test_no_cycles_folder(self):
        folder = self.root / "empty"
        folder.mkdir()
        self.assertEqual(harness_files.list_cycle_names(folder), [])


class ReadRecordTest(HarnessFilesTestCase):
    def test_reads_options_position_and_history(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = support.make_cycle(
            harness,
            "coupon",
            position={"작업": "실행", "단계": "구현", "피드백": "개발자 2, 사람 1", "상태": "검토 대기"},
            history=[
                ("12-03 01:42", "-", "-", "시작", "사람", "./cycle start"),
                ("12-03 01:47", "설계", "v1", "작성", "설계 에이전트", "design/r1-v1.md"),
            ],
        )
        record = harness_files.read_record(cycle)
        self.assertEqual(record["options"]["대상 저장소"], "workspace/shop-backend")
        self.assertEqual(record["options"]["검사 명령"], "python3 -m unittest discover -s tests")
        self.assertEqual(
            record["position"],
            {"작업": "실행", "단계": "구현", "회차": "1", "버전": "v1", "피드백": "개발자 2, 사람 1", "상태": "검토 대기"},
        )
        self.assertEqual(
            harness_files.parse_feedback_counts(record["position"]["피드백"]), {"developer": 2, "human": 1}
        )
        self.assertEqual(len(record["history"]), 2)
        self.assertEqual(
            record["history"][1],
            {
                "time": "12-03 01:47",
                "task": "설계",
                "version": "v1",
                "action": "작성",
                "actor": "설계 에이전트",
                "content": "design/r1-v1.md",
            },
        )

    def test_history_content_keeps_pipes(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = support.make_cycle(
            harness,
            "coupon",
            history=[("12-03 01:50", "실행", "v1", "결정", "개발자", "grep a | sort | uniq")],
        )
        record = harness_files.read_record(cycle)
        self.assertEqual(record["history"][0]["content"], "grep a | sort | uniq")

    def test_missing_sections(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = harness / "cycles" / "bare"
        cycle.mkdir()
        (cycle / "record.md").write_text("# bare\n\n아직 아무것도 없다.\n", encoding="utf-8")
        record = harness_files.read_record(cycle)
        self.assertEqual(record, {"options": {}, "position": {}, "history": []})

    def test_options_as_last_section(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = harness / "cycles" / "only-options"
        cycle.mkdir()
        (cycle / "record.md").write_text("# only-options\n\n## 옵션\n- 브랜치: main\n", encoding="utf-8")
        self.assertEqual(harness_files.read_record(cycle)["options"], {"브랜치": "main"})

    def test_feedback_in_other_format_is_none(self):
        self.assertIsNone(harness_files.parse_feedback_counts("두 번"))
        self.assertIsNone(harness_files.parse_feedback_counts(None))

    def test_record_modified_at(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = support.make_cycle(harness, "coupon", record_modified_at=NOW)
        self.assertEqual(harness_files.read_record_modified_at(cycle), NOW)
        self.assertIsNone(harness_files.read_record_modified_at(harness / "cycles" / "none"))


class ReadActivityTest(HarnessFilesTestCase):
    def make_cycle_with_activity(self, activity):
        harness = support.make_harness(self.root, name="펭귄")
        return support.make_cycle(harness, "coupon", activity=activity)

    def test_skips_broken_and_incomplete_lines(self):
        cycle = self.make_cycle_with_activity(
            [
                support.activity_entry(NOW, "tool", tool="Bash", target="ls"),
                '{"agent": "개발자", "event": "tool"}',
                '{"time": "2026-12-03T02:00:01", "agent": "개발자"}',
                support.activity_entry(NOW, "blocked", tool="Edit"),
                '{"time": "2026-12-03T02:00:02", "agent_id": null, "ag',
            ]
        )
        entries = harness_files.read_activity(cycle)
        self.assertEqual([entry["event"] for entry in entries], ["tool", "blocked"])
        self.assertEqual(entries[1]["tool"], "Edit")
        self.assertNotIn("target", entries[1])

    def test_missing_file_is_empty(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = support.make_cycle(harness, "coupon")
        self.assertEqual(harness_files.read_activity(cycle), [])


class RunningAgentsTest(unittest.TestCase):
    def test_start_without_stop_is_running(self):
        entries = [
            support.activity_entry(NOW, "agent_start", agent="design-agent", agent_id="a1"),
            support.activity_entry(NOW, "agent_start", agent="execution-agent", agent_id="b2"),
            support.activity_entry(NOW, "agent_stop", agent="design-agent", agent_id="a1"),
        ]
        running = harness_files.find_running_agents(entries)
        self.assertEqual([entry["agent_id"] for entry in running], ["b2"])

    def test_entries_without_agent_id_do_not_break(self):
        entries = [
            {"time": "2026-12-03T02:00:00", "event": "agent_start"},
            {"time": "2026-12-03T02:00:01", "event": "agent_stop"},
            {"time": "2026-12-03T02:00:02", "event": "tool"},
        ]
        self.assertEqual(harness_files.find_running_agents(entries), [])


class RecentActionsTest(unittest.TestCase):
    def test_last_tool_calls_of_same_agent(self):
        entries = [
            support.activity_entry(NOW, "tool", agent_id="a1", agent="design-agent", tool="Read", target="1"),
            support.activity_entry(NOW, "tool", tool="Bash", target="developer"),
            support.activity_entry(NOW, "tool", agent_id="a1", agent="design-agent", tool="Read", target="2"),
            support.activity_entry(NOW, "agent_start", agent_id="a1", agent="design-agent"),
            support.activity_entry(NOW, "tool", agent_id="a1", agent="design-agent", tool="Write", target="3"),
        ]
        recent = harness_files.find_recent_actions(entries, agent_id="a1", count=2)
        self.assertEqual([entry["target"] for entry in recent], ["2", "3"])
        developer_actions = harness_files.find_recent_actions(entries, agent_id=None, count=5)
        self.assertEqual([entry["target"] for entry in developer_actions], ["developer"])

    def test_recent_tool_events_include_blocked(self):
        entries = [
            support.activity_entry(NOW, "tool", tool="Bash", target="ls"),
            support.activity_entry(NOW, "agent_start", agent_id="a1", agent="design-agent"),
            support.activity_entry(NOW, "blocked", tool="Edit"),
        ]
        recent = harness_files.find_recent_tool_events(entries, count=10)
        self.assertEqual([entry["event"] for entry in recent], ["tool", "blocked"])


class LastToolCallAndReportTest(unittest.TestCase):
    def test_last_tool_call_ignores_other_events(self):
        entries = [
            support.activity_entry(NOW, "tool", tool="Read", target="1"),
            support.activity_entry(NOW, "tool", tool="Bash", target="2"),
            support.activity_entry(NOW, "blocked", tool="Edit"),
            support.activity_entry(NOW, "turn_end"),
        ]
        self.assertEqual(harness_files.find_last_tool_call(entries)["target"], "2")

    def test_last_tool_call_is_none_without_tool_entries(self):
        entries = [support.activity_entry(NOW, "turn_start"), support.activity_entry(NOW, "blocked", tool="Edit")]
        self.assertIsNone(harness_files.find_last_tool_call(entries))
        self.assertIsNone(harness_files.find_last_tool_call([]))

    def test_last_report_is_last_entry_with_report_text(self):
        entries = [
            support.activity_entry(NOW, "turn_end", report="첫 보고"),
            support.activity_entry(NOW, "report", report="둘째 보고"),
            support.activity_entry(NOW, "tool", tool="Bash", target="ls"),
            support.activity_entry(NOW, "turn_end"),
        ]
        last_report = harness_files.find_last_report(entries)
        self.assertEqual(last_report["event"], "report")
        self.assertEqual(last_report["report"], "둘째 보고")

    def test_last_report_skips_blank_and_non_string_reports(self):
        entries = [
            support.activity_entry(NOW, "agent_stop", report="유효한 보고"),
            support.activity_entry(NOW, "turn_end", report="   "),
            support.activity_entry(NOW, "turn_end", report=""),
            support.activity_entry(NOW, "agent_stop", report=123),
        ]
        self.assertEqual(harness_files.find_last_report(entries)["report"], "유효한 보고")

    def test_last_report_is_none_without_reports(self):
        self.assertIsNone(harness_files.find_last_report([support.activity_entry(NOW, "turn_end")]))
        self.assertIsNone(harness_files.find_last_report([]))


class SessionAndRequirementTest(HarnessFilesTestCase):
    def test_session_id(self):
        harness = support.make_harness(self.root, name="펭귄")
        with_session = support.make_cycle(harness, "with-session", session_id="abc-123")
        without_session = support.make_cycle(harness, "without-session")
        self.assertEqual(harness_files.read_session_id(with_session), "abc-123")
        self.assertIsNone(harness_files.read_session_id(without_session))

    def test_requirement_line(self):
        harness = support.make_harness(self.root, name="펭귄")
        with_brief = support.make_cycle(harness, "with-brief", requirement="쿠폰 정액 할인을 추가한다.\n둘째 줄")
        without_brief = support.make_cycle(harness, "without-brief")
        self.assertEqual(harness_files.read_requirement_line(with_brief), "쿠폰 정액 할인을 추가한다.")
        self.assertIsNone(harness_files.read_requirement_line(without_brief))

    def test_requirement_section_missing(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = support.make_cycle(harness, "coupon")
        (cycle / "brief.md").write_text("# 브리프\n\n## 옵션\n", encoding="utf-8")
        self.assertIsNone(harness_files.read_requirement_line(cycle))


class SessionStateTest(support.MonitorTestCase):
    """하네스 `cycle`의 `session_state()`와 같은 판단."""

    def setUp(self):
        super().setUp()
        self.living_pid = self.spawn_sleeper()
        self.ended_pid = self.find_ended_pid()
        self.is_claude_running = functools.partial(
            processes.is_claude_running, is_claude_command=lambda command_name: True
        )

    def entry(self, event, pid, **fields):
        return support.activity_entry(NOW, event, pid=pid, **fields)

    def find_state(self, entries):
        return harness_files.find_session_state(entries, self.is_claude_running)

    def assert_state(self, entries, expected_state):
        state, last_entry = self.find_state(entries)
        self.assertEqual(state, expected_state)
        self.assertIs(last_entry, entries[-1])

    def test_no_record(self):
        auth_notification = self.entry("notification", self.living_pid, detail="auth_success")
        self.assertEqual(self.find_state([]), ("기록 없음", None))
        self.assertEqual(self.find_state([auth_notification]), ("기록 없음", None))

    def test_working_events(self):
        for event in ("turn_start", "tool", "blocked", "agent_start", "agent_stop", "session_start"):
            with self.subTest(event=event):
                self.assert_state([self.entry(event, self.living_pid)], "일하는 중")

    def test_human_turn(self):
        self.assert_state([self.entry("turn_end", self.living_pid)], "사람 차례")

    def test_waiting_notifications(self):
        cases = [("permission_prompt", "권한 대기"), ("idle_prompt", "입력 대기"), ("elicitation_dialog", "입력 대기")]
        for detail, expected_state in cases:
            with self.subTest(detail=detail):
                self.assert_state([self.entry("notification", self.living_pid, detail=detail)], expected_state)

    def test_other_notification_is_skipped(self):
        turn_end = self.entry("turn_end", self.living_pid)
        auth_notification = self.entry("notification", self.living_pid, detail="auth_success")
        state, last_entry = self.find_state([turn_end, auth_notification])
        self.assertEqual(state, "사람 차례")
        self.assertIs(last_entry, turn_end)

    def test_api_error(self):
        self.assert_state([self.entry("turn_error", self.living_pid)], "API 오류")

    def test_session_end_even_if_process_ended(self):
        self.assert_state([self.entry("session_end", self.ended_pid)], "세션 끝남")

    def test_crashed_when_process_ended(self):
        self.assert_state([self.entry("turn_start", self.ended_pid)], "비정상 종료")

    @unittest.skipUnless(Path("/proc/self/comm").exists(), "/proc이 없으면 프로세스 이름을 보지 않는다")
    def test_crashed_when_living_process_is_not_claude(self):
        entries = [self.entry("turn_start", self.living_pid)]
        state, _ = harness_files.find_session_state(entries, processes.is_claude_running)
        self.assertEqual(state, "비정상 종료")

    def test_unknown_without_valid_pid(self):
        null_pid_entry = self.entry("turn_start", None)
        null_pid_entry["pid"] = None
        cases = {
            "pid 키 없음": self.entry("turn_start", None),
            "null": null_pid_entry,
            "문자열": self.entry("turn_start", str(self.living_pid)),
            "0": self.entry("turn_start", 0),
            "true": self.entry("turn_start", True),
        }
        for case_name, entry in cases.items():
            with self.subTest(case=case_name):
                self.assert_state([entry], "알 수 없음")


if __name__ == "__main__":
    unittest.main()
