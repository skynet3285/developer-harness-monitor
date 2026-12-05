import datetime
import functools
import json
import tempfile
import unittest
from pathlib import Path

import support
from developer_harness_monitor import harness_files, processes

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

    def test_strips_surrounding_spaces(self):
        harness = support.make_harness(self.root)
        (harness / "harness.local.json").write_text('{"name": " 펭귄  "}', encoding="utf-8")
        self.assertEqual(harness_files.read_harness_name(harness), "펭귄")

    def test_missing_file_is_none(self):
        harness = support.make_harness(self.root)
        self.assertIsNone(harness_files.read_harness_name(harness))

    def test_missing_name_key_is_none(self):
        harness = support.make_harness(self.root)
        (harness / "harness.local.json").write_text('{"design_review": "auto"}', encoding="utf-8")
        self.assertIsNone(harness_files.read_harness_name(harness))

    def test_broken_json_is_none(self):
        harness = support.make_harness(self.root)
        (harness / "harness.local.json").write_text('{"name": "펭귄"', encoding="utf-8")
        self.assertIsNone(harness_files.read_harness_name(harness))


class IsHarnessFolderTest(HarnessFilesTestCase):
    def test_name_file_only(self):
        folder = self.root / "only-name"
        folder.mkdir()
        (folder / "harness.local.json").write_text('{"name": "펭귄"}', encoding="utf-8")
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
            position={"작업": "실행", "작업 단계": "구현", "피드백": "3", "진행": "검토 중"},
            history=[
                ("12-03 01:42", "-", "-", "시작", "./cycle", "./cycle start"),
                ("12-03 01:47", "설계", "v1", "작성", "설계 에이전트", "design/r1-v1.md"),
            ],
        )
        record = harness_files.read_record(cycle)
        self.assertEqual(record["options"]["대상 저장소"], "workspace/shop-backend")
        self.assertEqual(record["options"]["검사 명령"], "python3 -m unittest discover -s tests")
        self.assertEqual(
            record["position"],
            {"작업": "실행", "작업 단계": "구현", "회차": "1", "버전": "v1", "피드백": "3", "진행": "검토 중"},
        )
        self.assertEqual(harness_files.parse_feedback_count(record["position"]["피드백"]), 3)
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
        self.assertEqual(record, {"options": {}, "position": {}, "history": [], "started_at": None})

    def test_options_as_last_section(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = harness / "cycles" / "only-options"
        cycle.mkdir()
        (cycle / "record.md").write_text("# only-options\n\n## 옵션\n- 브랜치: main\n", encoding="utf-8")
        self.assertEqual(harness_files.read_record(cycle)["options"], {"브랜치": "main"})

    def test_position_is_read_under_old_keys(self):
        """현재 위치는 "작업 단계", "진행" 키로 적는다. "단계", "상태" 키로 적은 이전 형식도 같은 칸으로 읽는다."""
        for stage_key, state_key in (("작업 단계", "진행"), ("단계", "상태")):
            with self.subTest(stage_key=stage_key, state_key=state_key):
                record = f"## 현재 위치\n- 작업: 실행 / {stage_key}: 구현 / 회차: 1 / 버전: v2 / 피드백: 1 / {state_key}: 응답 대기\n"
                position = harness_files.read_position(record)
                self.assertEqual(position[harness_files.POSITION_STATE], "응답 대기")
                self.assertEqual(position[harness_files.POSITION_STAGE], "구현")
                self.assertNotIn("상태", position)
                self.assertNotIn("단계", position)

    def test_split_feedback_is_added_up(self):
        """피드백을 두 쪽으로 나눠 적은 형식은 합친 수다."""
        self.assertEqual(harness_files.parse_feedback_count("개발자 2, 사람 1"), 3)

    def test_feedback_without_number_is_none(self):
        self.assertIsNone(harness_files.parse_feedback_count("두 번"))
        self.assertIsNone(harness_files.parse_feedback_count(None))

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


class ReadActivityBrokenBytesTest(HarnessFilesTestCase):
    def make_activity_file(self, raw: bytes) -> Path:
        harness = support.make_harness(self.root, name="펭귄")
        cycle = support.make_cycle(harness, "coupon")
        (cycle / "activity.log").write_bytes(raw)
        return cycle

    def test_skips_line_with_invalid_utf8_and_cut_last_line(self):
        first = json.dumps(support.activity_entry(NOW, "tool", tool="Bash", description="목록 보기"), ensure_ascii=False)
        third = json.dumps(support.activity_entry(NOW, "turn_end", report="끝"), ensure_ascii=False)
        broken_middle = b'{"time": "2026-12-03T02:00:01", "event": "tool", "description": "\xff\xfe"}'
        last = json.dumps(support.activity_entry(NOW, "tool", tool="Read", description="한글"), ensure_ascii=False)
        cut_last = last.encode("utf-8")[: last.encode("utf-8").index("한".encode("utf-8")) + 1]
        raw = b"\n".join([first.encode("utf-8"), broken_middle, third.encode("utf-8"), cut_last])
        entries = harness_files.read_activity(self.make_activity_file(raw))
        self.assertEqual([entry["event"] for entry in entries], ["tool", "turn_end"])
        self.assertEqual(entries[0]["description"], "목록 보기")

    def test_decode_activity_lines_keeps_hangul_without_replacement_characters(self):
        line = json.dumps(support.activity_entry(NOW, "tool", tool="Bash", description="한글 설명"), ensure_ascii=False)
        entries = harness_files.decode_activity_lines(line.encode("utf-8") + b"\n")
        self.assertEqual(entries[0]["description"], "한글 설명")

    def test_decode_activity_lines_of_empty_bytes(self):
        self.assertEqual(harness_files.decode_activity_lines(b""), [])

    def test_activity_log_that_disappears_is_empty(self):
        cycle = self.make_activity_file(b"")
        (cycle / "activity.log").unlink()
        self.assertEqual(harness_files.read_activity(cycle), [])

    def test_activity_log_that_is_a_folder_raises_os_error(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = support.make_cycle(harness, "coupon")
        (cycle / "activity.log").mkdir()
        with self.assertRaises(OSError):
            harness_files.read_activity(cycle)

    def test_conversation_id_and_requirement_missing_file_disappearing_is_none(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = support.make_cycle(harness, "coupon")
        self.assertIsNone(harness_files.read_conversation_id(cycle))
        self.assertIsNone(harness_files.read_requirement_line(cycle))

    def test_conversation_id_file_that_is_a_folder_raises_os_error(self):
        harness = support.make_harness(self.root, name="펭귄")
        cycle = support.make_cycle(harness, "coupon")
        (cycle / "session").mkdir()
        with self.assertRaises(OSError):
            harness_files.read_conversation_id(cycle)


def make_record_text(history_times, options=None) -> str:
    rows = [(time, "-", "-", "시작", "./cycle", "./cycle start") for time in history_times]
    return support.format_record("coupon", support.DEFAULT_POSITION, options or {}, rows)


class ReadStartedAtTest(unittest.TestCase):
    def test_cases_follow_harness_cycle_started_at(self):
        for started_day, history_times, expected in support.STARTED_AT_CASES:
            with self.subTest(started_day=started_day, history_times=history_times):
                options = {"시작일": started_day}
                record_text = make_record_text(history_times, options)
                self.assertEqual(harness_files.read_started_at(record_text, options), expected)

    def test_uses_first_matching_row(self):
        options = {"시작일": "2026-12-03"}
        record_text = make_record_text(["12-03 01:42", "12-03 02:10"], options)
        self.assertEqual(harness_files.read_started_at(record_text, options), datetime.datetime(2026, 12, 3, 1, 42))

    def test_missing_start_day_option_is_none(self):
        record_text = make_record_text(["12-03 01:42"])
        self.assertIsNone(harness_files.read_started_at(record_text, {}))


class ReadEndedAtTest(unittest.TestCase):
    STARTED_AT = datetime.datetime(2026, 12, 30, 23, 0)

    @staticmethod
    def history_rows(times):
        return [{"time": time, "task": "-", "version": "-", "action": "시작", "actor": "./cycle", "content": "-"} for time in times]

    def test_last_row_time(self):
        history = self.history_rows(["12-30 23:00", "12-30 23:40"])
        self.assertEqual(harness_files.read_ended_at(history, self.STARTED_AT), datetime.datetime(2026, 12, 30, 23, 40))

    def test_year_increases_when_month_day_goes_back(self):
        history = self.history_rows(["12-30 23:00", "12-31 23:50", "01-01 00:10", "01-02 09:00"])
        self.assertEqual(harness_files.read_ended_at(history, self.STARTED_AT), datetime.datetime(2027, 1, 2, 9, 0))

    def test_unreadable_last_row_is_none(self):
        history = self.history_rows(["12-30 23:00", "-"])
        self.assertIsNone(harness_files.read_ended_at(history, self.STARTED_AT))

    def test_impossible_date_is_none(self):
        history = self.history_rows(["12-30 23:00", "02-30 10:00"])
        self.assertIsNone(harness_files.read_ended_at(history, self.STARTED_AT))

    def test_empty_history_is_none(self):
        self.assertIsNone(harness_files.read_ended_at([], self.STARTED_AT))

    def test_unreadable_middle_row_does_not_break_year_count(self):
        history = self.history_rows(["12-30 23:00", "알 수 없음", "01-01 00:10"])
        self.assertEqual(harness_files.read_ended_at(history, self.STARTED_AT), datetime.datetime(2027, 1, 1, 0, 10))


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
            support.activity_entry(NOW, "tool", tool="Bash", target="work_status"),
            support.activity_entry(NOW, "tool", agent_id="a1", agent="design-agent", tool="Read", target="2"),
            support.activity_entry(NOW, "agent_start", agent_id="a1", agent="design-agent"),
            support.activity_entry(NOW, "tool", agent_id="a1", agent="design-agent", tool="Write", target="3"),
        ]
        recent = harness_files.find_recent_actions(entries, agent_id="a1", count=2)
        self.assertEqual([entry["target"] for entry in recent], ["2", "3"])
        developer_actions = harness_files.find_recent_actions(entries, agent_id=None, count=5)
        self.assertEqual([entry["target"] for entry in developer_actions], ["work_status"])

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


class ConversationIdAndRequirementTest(HarnessFilesTestCase):
    def test_conversation_id(self):
        harness = support.make_harness(self.root, name="펭귄")
        bound = support.make_cycle(harness, "bound", conversation_id="abc-123")
        unbound = support.make_cycle(harness, "unbound")
        self.assertEqual(harness_files.read_conversation_id(bound), "abc-123")
        self.assertIsNone(harness_files.read_conversation_id(unbound))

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


class WorkStatusTest(support.MonitorTestCase):
    """하네스 `cycle`의 `work_status()`와 같은 판단."""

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
        return harness_files.find_work_status(entries, self.is_claude_running)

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

    def test_waiting_reply_after_turn_end(self):
        self.assert_state([self.entry("turn_end", self.living_pid)], "응답 기다리는 중")

    def test_waiting_notifications(self):
        cases = [
            ("permission_prompt", "권한 확인 기다리는 중"),
            ("idle_prompt", "입력 기다리는 중"),
            ("elicitation_dialog", "입력 기다리는 중"),
        ]
        for detail, expected_state in cases:
            with self.subTest(detail=detail):
                self.assert_state([self.entry("notification", self.living_pid, detail=detail)], expected_state)

    def test_other_notification_is_skipped(self):
        turn_end = self.entry("turn_end", self.living_pid)
        auth_notification = self.entry("notification", self.living_pid, detail="auth_success")
        state, last_entry = self.find_state([turn_end, auth_notification])
        self.assertEqual(state, "응답 기다리는 중")
        self.assertIs(last_entry, turn_end)

    def test_api_error(self):
        self.assert_state([self.entry("turn_error", self.living_pid)], "API 오류")

    def test_ended_even_if_process_ended(self):
        self.assert_state([self.entry("session_end", self.ended_pid)], "끝남")

    def test_disconnected_when_process_ended(self):
        self.assert_state([self.entry("turn_start", self.ended_pid)], "끊김")

    @unittest.skipUnless(Path("/proc/self/comm").exists(), "/proc이 없으면 프로세스 이름을 보지 않는다")
    def test_disconnected_when_living_process_is_not_claude(self):
        entries = [self.entry("turn_start", self.living_pid)]
        state, _ = harness_files.find_work_status(entries, processes.is_claude_running)
        self.assertEqual(state, "끊김")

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


class RotatedActivityTest(HarnessFilesTestCase):
    def make_cycle_with_rotated(self, rotated_activity, activity=None):
        harness = support.make_harness(self.root, name="펭귄")
        return support.make_cycle(harness, "coupon", activity=activity, rotated_activity=rotated_activity)

    def test_reads_oldest_first_and_reports_third_file(self):
        cycle = self.make_cycle_with_rotated(
            {
                1: [support.activity_entry(NOW, "tool", tool="Bash", target="first")],
                2: [support.activity_entry(NOW, "tool", tool="Bash", target="second")],
                3: [support.activity_entry(NOW, "tool", tool="Bash", target="third")],
            }
        )
        entries, has_third_file = harness_files.read_rotated_activity(cycle)
        self.assertEqual([entry["target"] for entry in entries], ["third", "second", "first"])
        self.assertTrue(has_third_file)

    def test_without_third_file(self):
        cycle = self.make_cycle_with_rotated({1: [support.activity_entry(NOW, "turn_end")]})
        entries, has_third_file = harness_files.read_rotated_activity(cycle)
        self.assertEqual(len(entries), 1)
        self.assertFalse(has_third_file)

    def test_no_rotated_files(self):
        cycle = self.make_cycle_with_rotated(None, activity=[])
        self.assertEqual(harness_files.read_rotated_activity(cycle), ([], False))

    def test_unreadable_file_raises(self):
        cycle = self.make_cycle_with_rotated(None)
        (cycle / "activity.log.1").mkdir()
        with self.assertRaises(OSError):
            harness_files.read_rotated_activity(cycle)

    def test_signature_has_one_slot_per_file(self):
        cycle = self.make_cycle_with_rotated({2: [support.activity_entry(NOW, "turn_end")]})
        signature = harness_files.rotated_activity_signature(cycle)
        self.assertEqual(len(signature), 3)
        self.assertIsNone(signature[0])
        self.assertIsNone(signature[2])
        self.assertEqual(len(signature[1]), 3)

    def test_signature_changes_when_file_is_replaced(self):
        cycle = self.make_cycle_with_rotated({1: [support.activity_entry(NOW, "turn_end")]})
        before = harness_files.rotated_activity_signature(cycle)
        replacement = cycle / "replacement"
        support.write_activity_file(replacement, [support.activity_entry(NOW, "turn_end")] * 2)
        replacement.rename(cycle / "activity.log.1")
        self.assertNotEqual(harness_files.rotated_activity_signature(cycle), before)

    def test_signature_is_stable_without_changes(self):
        cycle = self.make_cycle_with_rotated({1: [support.activity_entry(NOW, "turn_end")]})
        self.assertEqual(
            harness_files.rotated_activity_signature(cycle), harness_files.rotated_activity_signature(cycle)
        )


class MeasureWorkSecondsTest(unittest.TestCase):
    START = datetime.datetime(2026, 12, 3, 2, 0, 0)
    LIVING_PID = 4242

    def at(self, minutes: int) -> datetime.datetime:
        return self.START + datetime.timedelta(minutes=minutes)

    def agent_entry(self, minutes, event, agent_id="a1", **fields):
        fields.setdefault("pid", self.LIVING_PID)
        return support.activity_entry(self.at(minutes), event, agent="design-agent", agent_id=agent_id, **fields)

    def measure(
        self,
        entries,
        now_minutes=60,
        is_finished=False,
        may_have_lost_records=False,
        is_claude_running=None,
    ):
        return harness_files.measure_work_seconds(
            entries,
            may_have_lost_records,
            is_finished,
            self.at(now_minutes),
            is_claude_running or (lambda pid: pid == self.LIVING_PID),
        )

    def test_no_entries_is_zero(self):
        self.assertEqual(self.measure([]), 0)

    def test_only_developer_entries_is_zero(self):
        entries = [support.activity_entry(self.at(0), "tool", tool="Bash", pid=self.LIVING_PID)]
        self.assertEqual(self.measure(entries), 0)

    def test_single_agent(self):
        entries = [self.agent_entry(1, "agent_start"), self.agent_entry(6, "agent_stop")]
        self.assertEqual(self.measure(entries), 300)

    def test_overlapping_agents_count_union(self):
        entries = [
            self.agent_entry(0, "agent_start", "a1"),
            self.agent_entry(5, "agent_start", "b2"),
            self.agent_entry(10, "agent_stop", "a1"),
            self.agent_entry(20, "agent_stop", "b2"),
        ]
        self.assertEqual(self.measure(entries), 20 * 60)

    def test_separate_intervals_are_summed(self):
        entries = [
            self.agent_entry(0, "agent_start", "a1"),
            self.agent_entry(5, "agent_stop", "a1"),
            self.agent_entry(10, "agent_start", "b2"),
            self.agent_entry(12, "agent_stop", "b2"),
        ]
        self.assertEqual(self.measure(entries), 7 * 60)

    def test_restarted_agent_counts_both_intervals(self):
        entries = [
            self.agent_entry(0, "agent_start"),
            self.agent_entry(5, "agent_stop"),
            self.agent_entry(10, "agent_start"),
            self.agent_entry(13, "agent_stop"),
        ]
        self.assertEqual(self.measure(entries), 8 * 60)

    def test_copied_agent_start_counts_once(self):
        entries = [
            self.agent_entry(0, "agent_start"),
            self.agent_entry(3, "tool", tool="Read"),
            self.agent_entry(0, "agent_start"),
            self.agent_entry(10, "agent_stop"),
        ]
        self.assertEqual(self.measure(entries), 600)

    def test_copied_agent_start_after_later_records_keeps_last_record_time(self):
        entries = [
            self.agent_entry(0, "agent_start"),
            self.agent_entry(8, "tool", tool="Read", pid=999),
            self.agent_entry(0, "agent_start", pid=999),
        ]
        self.assertEqual(self.measure(entries, now_minutes=60, is_claude_running=lambda pid: False), 8 * 60)

    def test_repeated_file_content_equals_single_read(self):
        entries = [
            self.agent_entry(0, "agent_start", "a1"),
            self.agent_entry(4, "agent_stop", "a1"),
            self.agent_entry(5, "agent_start", "b2"),
            self.agent_entry(9, "agent_stop", "b2"),
        ]
        self.assertEqual(self.measure(entries + entries), self.measure(entries))

    def test_open_agent_with_living_pid_counts_until_now(self):
        entries = [self.agent_entry(0, "agent_start")]
        self.assertEqual(self.measure(entries, now_minutes=30), 30 * 60)

    def test_open_agent_counts_until_now_even_if_last_entry_is_turn_end(self):
        entries = [self.agent_entry(0, "agent_start"), support.activity_entry(self.at(5), "turn_end", pid=self.LIVING_PID)]
        self.assertEqual(self.measure(entries, now_minutes=30), 30 * 60)

    def test_open_agent_with_dead_pid_counts_until_last_agent_entry(self):
        entries = [
            self.agent_entry(0, "agent_start", pid=999),
            self.agent_entry(7, "tool", pid=999, tool="Read"),
        ]
        self.assertEqual(self.measure(entries, is_claude_running=lambda pid: False), 7 * 60)

    def test_open_agent_after_session_end_counts_until_last_agent_entry(self):
        entries = [
            self.agent_entry(0, "agent_start"),
            self.agent_entry(7, "tool", tool="Read"),
            support.activity_entry(self.at(8), "session_end", pid=self.LIVING_PID),
        ]
        self.assertEqual(self.measure(entries), 7 * 60)

    def test_session_end_at_same_time_counts_as_ended(self):
        entries = [
            self.agent_entry(0, "agent_start"),
            support.activity_entry(self.at(7), "session_end", pid=self.LIVING_PID),
            self.agent_entry(7, "tool", tool="Read"),
        ]
        self.assertEqual(self.measure(entries), 7 * 60)

    def test_session_end_of_other_conversation_is_ignored(self):
        entries = [
            self.agent_entry(0, "agent_start"),
            support.activity_entry(self.at(8), "session_end", pid=self.LIVING_PID, session_id="other"),
        ]
        self.assertEqual(self.measure(entries, now_minutes=30), 30 * 60)

    def test_open_agent_without_pid_counts_until_last_agent_entry(self):
        entries = [support.activity_entry(self.at(0), "agent_start", agent_id="a1", agent="design-agent")]
        entries.append(support.activity_entry(self.at(4), "tool", agent_id="a1", agent="design-agent", tool="Read"))
        self.assertEqual(self.measure(entries), 4 * 60)

    def test_disconnected_agent_is_judged_by_agent_entry_not_cycle_last_entry(self):
        entries = [
            self.agent_entry(0, "agent_start", pid=999),
            self.agent_entry(6, "tool", pid=999, tool="Read"),
            support.activity_entry(self.at(20), "session_start", pid=self.LIVING_PID, session_id="resumed"),
        ]
        self.assertEqual(self.measure(entries, is_claude_running=lambda pid: pid == self.LIVING_PID), 6 * 60)

    def test_finished_cycle_counts_until_last_agent_entry_without_checking_process(self):
        checked_pids = []

        def record_check(pid):
            checked_pids.append(pid)
            return True

        entries = [self.agent_entry(0, "agent_start"), self.agent_entry(9, "tool", tool="Read")]
        self.assertEqual(self.measure(entries, is_finished=True, is_claude_running=record_check), 9 * 60)
        self.assertEqual(checked_pids, [])

    def test_stop_without_start_is_skipped(self):
        entries = [
            self.agent_entry(0, "agent_start", "a1"),
            self.agent_entry(5, "agent_stop", "internal"),
            self.agent_entry(10, "agent_stop", "a1"),
        ]
        self.assertEqual(self.measure(entries), 600)
        self.assertEqual(self.measure([self.agent_entry(5, "agent_stop")]), 0)

    def test_tool_entry_without_start_is_skipped(self):
        entries = [
            self.agent_entry(1, "tool", "internal", tool="Read"),
            self.agent_entry(2, "agent_start", "a1"),
            self.agent_entry(7, "agent_stop", "a1"),
        ]
        self.assertEqual(self.measure(entries), 300)

    def test_record_before_start_of_same_agent_is_skipped(self):
        entries = [self.agent_entry(1, "tool", tool="Read"), self.agent_entry(2, "agent_start")]
        self.assertEqual(self.measure(entries, now_minutes=10), 8 * 60)

    def test_internal_agent_stops_around_design_agent_interval(self):
        def internal_stop(minutes, agent_id):
            return support.activity_entry(
                self.at(minutes), "agent_stop", agent="개발자", agent_id=agent_id, pid=self.LIVING_PID, report="보고"
            )

        entries = [
            internal_stop(-3, "i1"),
            self.agent_entry(0, "agent_start", "d1"),
            internal_stop(4, "i2"),
            self.agent_entry(6, "tool", "d1", tool="Read"),
            internal_stop(8, "i3"),
            self.agent_entry(12, "agent_stop", "d1"),
            internal_stop(15, "i4"),
        ]
        self.assertEqual(self.measure(entries), 12 * 60)

    def test_may_have_lost_records_is_none(self):
        entries = [self.agent_entry(0, "agent_start"), self.agent_entry(5, "agent_stop")]
        self.assertIsNone(self.measure(entries, may_have_lost_records=True))

    def test_interval_ending_before_start_counts_zero(self):
        entries = [self.agent_entry(10, "agent_start"), self.agent_entry(5, "agent_stop")]
        self.assertEqual(self.measure(entries), 0)

    def test_stop_without_open_interval_is_skipped(self):
        entries = [
            self.agent_entry(0, "agent_start"),
            self.agent_entry(5, "agent_stop"),
            self.agent_entry(6, "agent_stop"),
        ]
        self.assertEqual(self.measure(entries), 300)


if __name__ == "__main__":
    unittest.main()
