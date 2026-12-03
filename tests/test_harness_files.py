import datetime
import tempfile
import unittest
from pathlib import Path

import support
from harness_monitor import harness_files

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


if __name__ == "__main__":
    unittest.main()
