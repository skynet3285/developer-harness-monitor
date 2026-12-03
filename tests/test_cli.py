import datetime
import json
import re
import shutil
import subprocess
import sys
import unittest
from datetime import timedelta

import support
from developer_harness_monitor.cli import (
    describe_action,
    describe_current_action,
    describe_feedback_counts,
    describe_position,
    describe_position_with_warning,
    display_width,
    format_clock,
)

PS_HEADERS = ["하네스", "사이클", "시작", "작업 시간", "상태", "세션", "위치", "에이전트", "마지막 활동", "지금 하는 일"]
STATUS_KEYS = {"generated_at", "source", "include_finished", "harnesses"}
HARNESS_KEYS = {"path", "name", "title", "label", "error", "cycles"}
CYCLE_KEYS = {
    "name",
    "task",
    "stage",
    "round",
    "version",
    "state",
    "feedback",
    "is_finished",
    "started_at",
    "ended_at",
    "duration_seconds",
    "work_seconds",
    "requirement",
    "error",
    "running_agents",
    "current_action",
    "last_report",
    "last_activity",
    "idle_seconds",
    "session",
    "session_id",
    "options",
}
CYCLE_DETAIL_KEYS = CYCLE_KEYS | {"harness", "history", "recent_actions"}
LOCAL_SOURCE_LINE = "데몬이 꺼져 있어 하네스 파일을 직접 읽음"
CLEAR_SCREEN = "\033[2J\033[H"
LONG_TARGET = "echo " + "아주 긴 명령 " * 20
# 자르기 시험의 터미널 폭. 지금 하는 일 앞 칸들은 들어가고 LONG_TARGET은 잘린다.
TERMINAL_COLUMNS = 120
LOG_DEFAULTS = {"log_max_bytes": 1048576, "log_backup_count": 3}


def text_from_display_column(line: str, column: int) -> str:
    """`line`에서 보이는 폭으로 `column`칸 뒤부터의 글."""
    width = 0
    for index, char in enumerate(line):
        if width >= column:
            return line[index:]
        width += display_width(char)
    return ""


class CliTestCase(support.MonitorTestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime.datetime.now()
        self.harness = support.make_harness(self.harnesses_root, name="펭귄")

    def add(self, harness_path):
        self.assert_succeeded(self.run_cli("add", str(harness_path)))

    def make_working_cycle(self, cycle_name="coupon", **cycle_options):
        """2분 전에 실행 에이전트가 도구를 부른, 진행 중인 사이클."""
        recent = self.now - timedelta(minutes=2)
        activity = [
            support.activity_entry(
                recent - timedelta(minutes=1), "agent_start", agent="execution-agent", agent_id="x1"
            ),
            support.activity_entry(
                recent, "tool", agent="execution-agent", agent_id="x1", tool="Bash", target="python3 -m unittest"
            ),
        ]
        options = {
            "position": {"작업": "실행", "단계": "구현", "피드백": "개발자 1, 사람 0"},
            "activity": activity,
            "record_modified_at": recent - timedelta(minutes=5),
        }
        options.update(cycle_options)
        return support.make_cycle(self.harness, cycle_name, **options)

    def run_json(self, *args):
        completed = self.run_cli(*args)
        self.assert_succeeded(completed)
        return completed.stdout, json.loads(completed.stdout)

    def ps_lines(self, *args, columns=None):
        completed = self.run_cli("ps", *args, columns=columns)
        self.assert_succeeded(completed)
        return completed.stdout.splitlines()

    def find_line(self, lines, text):
        matching = [line for line in lines if text in line]
        self.assertEqual(len(matching), 1, f"'{text}'가 든 줄이 하나가 아니다:\n" + "\n".join(lines))
        return matching[0]


class AddTest(CliTestCase):
    def test_registers_absolute_path(self):
        completed = self.run_cli("add", str(self.harness))
        self.assert_succeeded(completed)
        self.assertIn("개발자 펭귄", completed.stdout)
        self.assertEqual(self.read_registered_harnesses(), [str(self.harness)])

    def test_relative_path_is_stored_absolute(self):
        completed = self.run_cli("add", "harness", cwd=str(self.harnesses_root))
        self.assert_succeeded(completed)
        self.assertEqual(self.read_registered_harnesses(), [str(self.harness)])

    def test_missing_folder(self):
        completed = self.run_cli("add", str(self.root / "nothing"))
        self.assertEqual(completed.returncode, 1)
        self.assertIn("폴더가 없습니다", completed.stderr)

    def test_folder_that_is_not_harness(self):
        plain = self.root / "plain"
        plain.mkdir()
        completed = self.run_cli("add", str(plain))
        self.assertEqual(completed.returncode, 1)
        self.assertIn("하네스 폴더가 아닙니다", completed.stderr)

    def test_same_path_twice(self):
        self.add(self.harness)
        completed = self.run_cli("add", str(self.harness) + "/")
        self.assert_succeeded(completed)
        self.assertIn("이미 등록한 하네스입니다", completed.stdout)
        self.assertEqual(self.read_registered_harnesses(), [str(self.harness)])


class ListTest(CliTestCase):
    def test_lists_name_path_and_active_cycle_count(self):
        self.make_working_cycle("coupon")
        self.make_working_cycle("login")
        support.make_cycle(self.harness, "done", position={"상태": "완료"})
        gone = support.make_harness(self.harnesses_root, name="곰", folder_name="gone")
        self.add(self.harness)
        self.add(gone)
        shutil.rmtree(gone)
        completed = self.run_cli("list")
        self.assert_succeeded(completed)
        lines = completed.stdout.splitlines()
        penguin_line = self.find_line(lines, "개발자 펭귄")
        self.assertIn(str(self.harness), penguin_line)
        self.assertTrue(penguin_line.rstrip().endswith("2"))
        self.assertIn("오류: 폴더가 없습니다", self.find_line(lines, str(gone)))

    def test_read_only_commands_do_not_create_config_dir(self):
        self.assert_succeeded(self.run_cli("list"))
        self.assert_succeeded(self.run_cli("ps"))
        self.assert_succeeded(self.run_cli("ps", "--json"))
        self.assertFalse(self.config_dir.exists())


class RemoveTest(CliTestCase):
    def test_remove_by_name_title_and_path(self):
        for spec in ("펭귄", "개발자 펭귄", str(self.harness)):
            with self.subTest(spec=spec):
                self.add(self.harness)
                completed = self.run_cli("remove", spec)
                self.assert_succeeded(completed)
                self.assertIn("등록을 뺐습니다", completed.stdout)
                self.assertEqual(self.read_registered_harnesses(), [])

    def test_remove_unknown(self):
        self.add(self.harness)
        completed = self.run_cli("remove", "여우")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("등록한 하네스 중에 없습니다", completed.stderr)

    def test_remove_ambiguous_name(self):
        twin = support.make_harness(self.harnesses_root, name="펭귄", folder_name="twin")
        self.add(self.harness)
        self.add(twin)
        completed = self.run_cli("remove", "펭귄")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("모호합니다", completed.stderr)
        self.assertEqual(len(self.read_registered_harnesses()), 2)


class PsTest(CliTestCase):
    def setUp(self):
        super().setUp()
        self.make_working_cycle("coupon")
        support.make_cycle(self.harness, "done", position={"상태": "완료"})
        support.make_cycle(self.harness, "stopped", position={"상태": "중지"})
        self.idle_harness = support.make_harness(self.harnesses_root, name="곰", folder_name="bear")
        self.broken_harness = support.make_harness(self.harnesses_root, name="여우", folder_name="fox")
        for harness in (self.harness, self.idle_harness, self.broken_harness):
            self.add(harness)
        shutil.rmtree(self.broken_harness)

    def test_header_and_cycle_row(self):
        lines = self.ps_lines()
        header = lines[0]
        positions = [header.index(column) for column in PS_HEADERS]
        self.assertEqual(positions, sorted(positions))
        cycle_line = self.find_line(lines, "coupon")
        for expected in ("개발자 펭귄", "실행 · 구현 · v1", "작성 중", "execution-agent", "python3 -m unittest"):
            self.assertIn(expected, cycle_line)
        self.assertNotIn("피드백", cycle_line)
        self.assertIn("2분 전", cycle_line)
        self.assertNotIn("멈춘 듯", cycle_line)

    def test_finished_cycles_hidden_without_all(self):
        output = "\n".join(self.ps_lines())
        self.assertNotIn("done", output)
        self.assertNotIn("stopped", output)

    def test_all_shows_finished_cycles(self):
        lines = self.ps_lines("-a")
        self.assertIn("완료", self.find_line(lines, "done"))
        self.assertIn("중지", self.find_line(lines, "stopped"))

    def test_idle_and_broken_harness_rows(self):
        lines = self.ps_lines()
        self.assertIn("쉬는 중", self.find_line(lines, "개발자 곰"))
        self.assertIn("오류: 폴더가 없습니다", self.find_line(lines, "fox"))

    def test_source_line(self):
        self.assertEqual(self.ps_lines()[-1], LOCAL_SOURCE_LINE)

    def test_long_idle_cycle_is_not_marked(self):
        long_ago = self.now - timedelta(minutes=30)
        support.make_cycle(
            self.harness,
            "quiet",
            activity=[support.activity_entry(long_ago, "tool", tool="Bash", target="ls")],
            record_modified_at=long_ago,
        )
        quiet_line = self.find_line(self.ps_lines(), "quiet")
        self.assertIn("작성 중", quiet_line)
        self.assertIn("30분 전", quiet_line)
        self.assertNotIn("멈춘 듯", quiet_line)

    def test_harness_only_rows_have_empty_session(self):
        lines = self.ps_lines()
        session_column = display_width(lines[0][: lines[0].index("세션")])
        for title in ("개발자 곰", "fox"):
            with self.subTest(title=title):
                session_cell = text_from_display_column(self.find_line(lines, title), session_column)
                self.assertTrue(session_cell.startswith("- "), session_cell)


class PsSessionTest(CliTestCase):
    def test_session_column(self):
        claude_pid = self.spawn_sleeper("claude")
        ended_pid = self.find_ended_pid()
        recent = self.now - timedelta(minutes=1)
        last_entries = {
            "s-working": support.activity_entry(recent, "turn_start", pid=claude_pid),
            "s-human": support.activity_entry(recent, "turn_end", pid=claude_pid),
            "s-permission": support.activity_entry(recent, "notification", detail="permission_prompt", pid=claude_pid),
            "s-input": support.activity_entry(recent, "notification", detail="idle_prompt", pid=claude_pid),
            "s-crashed": support.activity_entry(recent, "turn_start", pid=ended_pid),
            "s-ended": support.activity_entry(recent, "session_end", detail="prompt_input_exit", pid=claude_pid),
            "s-unknown": support.activity_entry(recent, "tool", tool="Bash", target="ls"),
        }
        for cycle_name, entry in last_entries.items():
            support.make_cycle(self.harness, cycle_name, activity=[entry], record_modified_at=recent)
        support.make_cycle(self.harness, "s-no-record", record_modified_at=recent)
        self.add(self.harness)

        lines = self.ps_lines()
        session_column = display_width(lines[0][: lines[0].index("세션")])
        expected_states = {
            "s-working": "일하는 중",
            "s-human": "사람 차례",
            "s-permission": "권한 대기",
            "s-input": "입력 대기",
            "s-crashed": "비정상 종료",
            "s-ended": "세션 끝남",
            "s-unknown": "알 수 없음",
            "s-no-record": "기록 없음",
        }
        for cycle_name, expected_state in expected_states.items():
            with self.subTest(cycle=cycle_name):
                session_cell = text_from_display_column(self.find_line(lines, cycle_name), session_column)
                self.assertTrue(session_cell.startswith(expected_state + " "), session_cell)

    def test_session_event_labels_are_in_show_not_in_ps_row(self):
        recent = self.now - timedelta(minutes=1)
        earlier = recent - timedelta(minutes=1)
        support.make_cycle(
            self.harness,
            "turning",
            activity=[support.activity_entry(recent, "turn_start")],
            record_modified_at=earlier,
        )
        support.make_cycle(
            self.harness,
            "asking",
            activity=[support.activity_entry(recent, "notification", detail="permission_prompt")],
            record_modified_at=earlier,
        )
        self.add(self.harness)
        lines = self.ps_lines()
        self.assertIn("개발자 턴 시작", self.run_cli("show", "펭귄", "turning").stdout)
        self.assertIn("개발자 알림 permission_prompt", self.run_cli("show", "펭귄", "asking").stdout)
        self.assertIn("1분 전", self.find_line(lines, "turning"))
        self.assertNotIn("턴 시작", self.find_line(lines, "turning"))
        self.assertNotIn("permission_prompt", self.find_line(lines, "asking"))


class DescribeActionTest(unittest.TestCase):
    def test_description_and_target(self):
        action = {"description": "테스트 실행", "target": "python3 -m unittest"}
        self.assertEqual(describe_action(action), "테스트 실행 · python3 -m unittest")

    def test_description_inside_target_shows_target_only(self):
        action = {"description": "설계 쓰기", "target": "design-agent: 설계 쓰기"}
        self.assertEqual(describe_action(action), "design-agent: 설계 쓰기")

    def test_without_description_shows_target(self):
        self.assertEqual(describe_action({"description": None, "target": "ls"}), "ls")

    def test_without_target_shows_description(self):
        self.assertEqual(describe_action({"description": "목록 보기", "target": None}), "목록 보기")

    def test_current_action_cell(self):
        described = {"current_action": {"description": "테스트 실행", "target": "python3 -m unittest"}}
        self.assertEqual(describe_current_action(described), "테스트 실행")
        inside = {"current_action": {"description": "설계 쓰기", "target": "design-agent: 설계 쓰기"}}
        self.assertEqual(describe_current_action(inside), "design-agent: 설계 쓰기")
        old = {"current_action": {"description": None, "target": "ls"}}
        self.assertEqual(describe_current_action(old), "ls")
        self.assertEqual(describe_current_action({"current_action": {"description": None, "target": None}}), "-")
        self.assertEqual(describe_current_action({"current_action": None}), "-")


def make_position(task="실행", stage="구현", round_number="1", version="v2", developer_feedback=1, human_feedback=0):
    return {
        "task": task,
        "stage": stage,
        "round": round_number,
        "version": version,
        "feedback": {"developer": developer_feedback, "human": human_feedback},
    }


class DescribePositionTest(unittest.TestCase):
    def test_first_round_shows_version_only(self):
        self.assertEqual(describe_position(make_position()), "실행 · 구현 · v2")

    def test_later_round_shows_round_before_version(self):
        self.assertEqual(describe_position(make_position(task="설계", stage="-", round_number="2", version="v1")), "설계 · 2회차 v1")

    def test_unknown_task_is_empty_cell(self):
        self.assertEqual(describe_position(make_position(task="-", stage="-", round_number="-", version="-")), "-")

    def test_feedback_counts(self):
        self.assertEqual(describe_feedback_counts({"developer": 1, "human": 0}), "개발자 1/5 · 사람 0/5")
        self.assertEqual(describe_feedback_counts(None), "-")

    def test_warning_only_near_limit(self):
        self.assertEqual(describe_position_with_warning(make_position(developer_feedback=3, human_feedback=3)), "실행 · 구현 · v2")
        self.assertEqual(
            describe_position_with_warning(make_position(developer_feedback=4, human_feedback=0)),
            "실행 · 구현 · v2 · 피드백 개발자 4/5",
        )
        self.assertEqual(
            describe_position_with_warning(make_position(developer_feedback=5, human_feedback=4)),
            "실행 · 구현 · v2 · 피드백 개발자 5/5 · 사람 4/5",
        )


class PsCurrentActionTest(CliTestCase):
    def test_current_action_and_last_activity_columns(self):
        recent = self.now - timedelta(minutes=2)
        support.make_cycle(
            self.harness,
            "described",
            activity=[
                support.activity_entry(recent, "tool", tool="Bash", target="python3 -m unittest", description="테스트 실행")
            ],
            record_modified_at=recent - timedelta(minutes=5),
        )
        support.make_cycle(
            self.harness, "old", activity=[support.activity_entry(recent, "tool", tool="Read", target="a.py")]
        )
        support.make_cycle(self.harness, "idle", activity=[support.activity_entry(recent, "turn_end")])
        self.add(self.harness)
        lines = self.ps_lines()
        described_line = self.find_line(lines, "described")
        self.assertTrue(described_line.endswith("테스트 실행"), described_line)
        self.assertNotIn("python3 -m unittest", described_line)
        self.assertIn("2분 전", described_line)
        self.assertTrue(self.find_line(lines, "old").endswith("a.py"))
        self.assertTrue(self.find_line(lines, "idle").endswith("-"))


class PsTruncationTest(CliTestCase):
    def setUp(self):
        super().setUp()
        support.make_cycle(
            self.harness,
            "long-target",
            activity=[support.activity_entry(self.now, "tool", tool="Bash", target=LONG_TARGET)],
            record_modified_at=self.now - timedelta(minutes=1),
        )
        self.add(self.harness)

    def test_pipe_output_is_not_truncated(self):
        long_line = self.find_line(self.ps_lines(columns=80), "long-target")
        self.assertIn(LONG_TARGET.strip(), long_line)
        self.assertNotIn("…", long_line)

    def test_terminal_output_is_truncated_to_width(self):
        completed = self.run_cli_in_terminal("ps", columns=TERMINAL_COLUMNS)
        self.assert_succeeded(completed)
        lines = completed.stdout.splitlines()
        table_lines = lines[: lines.index("")]
        for line in table_lines:
            self.assertLessEqual(display_width(line), TERMINAL_COLUMNS, line)
        self.assertTrue(self.find_line(lines, "long-target").endswith("…"))


class WorkTimeCliTest(CliTestCase):
    def setUp(self):
        super().setUp()
        start = self.now - timedelta(hours=2)
        activity = [
            support.activity_entry(start, "agent_start", agent="design-agent", agent_id="d1"),
            support.activity_entry(start + timedelta(minutes=12), "agent_stop", agent="design-agent", agent_id="d1"),
        ]
        support.make_cycle(self.harness, "measured", position={"상태": "완료"}, activity=activity)
        support.make_cycle(
            self.harness,
            "lost",
            position={"상태": "완료"},
            activity=activity,
            rotated_activity={3: activity},
        )
        self.add(self.harness)

    def test_ps_json_has_same_value_as_show_json(self):
        _, status = self.run_json("ps", "-a", "--json")
        _, detail = self.run_json("show", "펭귄", "measured", "--json")
        listed = {cycle["name"]: cycle["work_seconds"] for cycle in status["harnesses"][0]["cycles"]}
        self.assertEqual(listed, {"measured": 720, "lost": None})
        self.assertEqual(detail["work_seconds"], 720)

    def test_ps_header_and_row(self):
        lines = self.ps_lines("-a")
        self.assertEqual(split_cells(lines[0]), PS_HEADERS)
        measured = split_cells(self.find_line(lines, "measured"))
        self.assertEqual(measured[PS_HEADERS.index("작업 시간")], "12분")
        lost = split_cells(self.find_line(lines, "lost"))
        self.assertEqual(lost[PS_HEADERS.index("작업 시간")], "-")
        self.assertEqual(PS_HEADERS.index("작업 시간"), PS_HEADERS.index("시작") + 1)

    def test_show_harness_row(self):
        lines = self.run_cli("show", "펭귄").stdout.splitlines()
        header_cells = next(split_cells(line) for line in lines if "걸린 시간" in split_cells(line))
        work_index = header_cells.index("작업 시간")
        measured = split_cells(self.find_line(lines, "measured"))
        self.assertEqual(measured[work_index], "12분")

    def test_show_cycle_prints_work_time_after_duration(self):
        lines = self.run_cli("show", "펭귄", "measured").stdout.splitlines()
        duration_index = next(index for index, line in enumerate(lines) if line.startswith("걸린 시간:"))
        self.assertEqual(lines[duration_index + 1], "작업 시간: 12분")

    def test_show_cycle_prints_dash_for_null(self):
        lines = self.run_cli("show", "펭귄", "lost").stdout.splitlines()
        self.assertIn("작업 시간: -", lines)


class ShowTest(CliTestCase):
    def setUp(self):
        super().setUp()
        self.make_working_cycle(
            "coupon",
            session_id="session-42",
            requirement="쿠폰 정액 할인을 추가한다.",
            history=[
                ("12-03 01:42", "-", "-", "시작", "사람", "./cycle start"),
                ("12-03 01:47", "설계", "v1", "승인", "개발자", "design/approved.md"),
            ],
        )
        support.make_cycle(self.harness, "done", position={"상태": "완료"})
        self.add(self.harness)

    def test_show_harness(self):
        completed = self.run_cli("show", "펭귄")
        self.assert_succeeded(completed)
        lines = completed.stdout.splitlines()
        self.assertEqual(lines[0], "개발자 펭귄")
        self.assertIn(str(self.harness), completed.stdout)
        self.assertIn("작성 중", self.find_line(lines, "실행 · 구현 · v1"))
        self.assertIn("완료", self.find_line(lines, "2026-12-03 01:42  2026-12-03 01:42"))

    def test_show_unknown_harness(self):
        completed = self.run_cli("show", "여우")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("등록한 하네스 중에 없습니다", completed.stderr)

    def test_show_cycle(self):
        completed = self.run_cli("show", "개발자 펭귄", "coupon")
        self.assert_succeeded(completed)
        output = completed.stdout
        lines = output.splitlines()
        self.assertIn("쿠폰 정액 할인을 추가한다.", self.find_line(lines, "요구사항"))
        self.assertIn("workspace/shop-backend (브랜치 feature/coupon)", output)
        self.assertIn("설계 자동", self.find_line(lines, "검토 모드"))
        self.assertIn("결과 반자동", self.find_line(lines, "검토 모드"))
        self.assertIn("python3 -m unittest discover -s tests", self.find_line(lines, "검사 명령"))
        self.assertEqual(self.find_line(lines, "위치:"), "위치: 실행 · 구현 · v1")
        self.assertEqual(self.find_line(lines, "피드백:"), "피드백: 개발자 1/5 · 사람 0/5")
        self.assertIn("작성 중", self.find_line(lines, "상태:"))
        self.assertEqual(self.find_line(lines, "--here 세션 ID:"), "--here 세션 ID: session-42")
        self.assertIn("execution-agent (x1)", output)
        self.assertIn("Bash python3 -m unittest", output)
        self.assertIn("design/approved.md", output)

    def test_show_cycle_recent_actions_and_last_report(self):
        recent = self.now - timedelta(minutes=2)
        support.make_cycle(
            self.harness,
            "reported",
            activity=[
                support.activity_entry(
                    recent, "tool", agent="design-agent", agent_id="a1", tool="Bash", target="ls", description="목록 보기"
                ),
                support.activity_entry(recent, "tool", tool="Read", target="a.py"),
                support.activity_entry(recent, "turn_end", agent="design-agent", report="설계를 끝냈다."),
            ],
        )
        support.make_cycle(
            self.harness, "silent", activity=[support.activity_entry(recent, "tool", tool="Read", target="a.py")]
        )
        clock = format_clock(recent.isoformat(timespec="seconds"), datetime.datetime.now())

        reported = self.run_cli("show", "펭귄", "reported")
        self.assert_succeeded(reported)
        lines = reported.stdout.splitlines()
        self.assertIn(f"{clock} design-agent Bash 목록 보기 · ls", lines[lines.index("최근 행동") + 1])
        self.assertIn(f"{clock} 개발자 Read a.py", reported.stdout)
        report_index = lines.index(f"마지막 보고 (design-agent · {clock})")
        self.assertEqual(lines[report_index + 1], "  설계를 끝냈다.")

        silent = self.run_cli("show", "펭귄", "silent")
        self.assert_succeeded(silent)
        silent_lines = silent.stdout.splitlines()
        self.assertEqual(silent_lines[silent_lines.index("마지막 보고") + 1], "  없음")

    def test_show_session_line(self):
        claude_pid = self.spawn_sleeper("claude")
        turn_end_time = self.now - timedelta(minutes=1)
        support.make_cycle(
            self.harness, "human", activity=[support.activity_entry(turn_end_time, "turn_end", pid=claude_pid)]
        )
        support.make_cycle(self.harness, "fresh")
        clock = format_clock(turn_end_time.isoformat(timespec="seconds"), datetime.datetime.now())

        human = self.run_cli("show", "펭귄", "human")
        self.assert_succeeded(human)
        self.assertEqual(
            self.find_line(human.stdout.splitlines(), "세션:"),
            f"세션: 사람 차례 (프로세스 {claude_pid}, {clock} 기록 기준)",
        )
        fresh = self.run_cli("show", "펭귄", "fresh")
        self.assert_succeeded(fresh)
        self.assertEqual(self.find_line(fresh.stdout.splitlines(), "세션:"), "세션: 기록 없음")

    def test_unknown_session_shows_no_process_id_whatever_pid_is_recorded(self):
        recorded_time = self.now - timedelta(minutes=1)
        clock = format_clock(recorded_time.isoformat(timespec="seconds"), datetime.datetime.now())
        recorded_pids = {"no-pid": None, "string-pid": "4242", "zero-pid": 0}
        for cycle_name, recorded_pid in recorded_pids.items():
            with self.subTest(pid=recorded_pid):
                support.make_cycle(
                    self.harness,
                    cycle_name,
                    activity=[support.activity_entry(recorded_time, "turn_start", pid=recorded_pid)],
                )
                completed = self.run_cli("show", "펭귄", cycle_name)
                self.assert_succeeded(completed)
                self.assertEqual(
                    self.find_line(completed.stdout.splitlines(), "세션:"),
                    f"세션: 알 수 없음 ({clock} 기록 기준, 프로세스 ID 없음)",
                )
                detail = json.loads(self.run_cli("show", "펭귄", cycle_name, "--json").stdout)
                self.assertEqual(detail["session"]["state"], "알 수 없음")
                self.assertEqual(detail["session"]["pid"], recorded_pid)

    def test_show_unknown_cycle(self):
        completed = self.run_cli("show", "펭귄", "nothing")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("사이클이 없습니다", completed.stderr)


class JsonTest(CliTestCase):
    def setUp(self):
        super().setUp()
        self.make_working_cycle("coupon", requirement="쿠폰을 만든다.")
        support.make_cycle(self.harness, "done", position={"상태": "완료"})
        self.add(self.harness)

    def test_ps_json(self):
        raw_output, status = self.run_json("ps", "--json")
        self.assertEqual(set(status), STATUS_KEYS)
        self.assertEqual(status["source"], "local")
        self.assertFalse(status["include_finished"])
        harness = status["harnesses"][0]
        self.assertEqual(set(harness), HARNESS_KEYS)
        self.assertEqual([cycle["name"] for cycle in harness["cycles"]], ["coupon"])
        self.assertEqual(set(harness["cycles"][0]), CYCLE_KEYS)
        self.assertIn("개발자 펭귄", raw_output)

    def test_ps_all_json(self):
        _, status = self.run_json("ps", "-a", "--json")
        self.assertTrue(status["include_finished"])
        self.assertEqual([cycle["name"] for cycle in status["harnesses"][0]["cycles"]], ["coupon", "done"])

    def test_show_harness_json(self):
        _, harness = self.run_json("show", "펭귄", "--json")
        self.assertEqual(set(harness), HARNESS_KEYS)
        self.assertEqual([cycle["name"] for cycle in harness["cycles"]], ["coupon", "done"])

    def test_show_cycle_json(self):
        _, detail = self.run_json("show", "펭귄", "coupon", "--json")
        self.assertEqual(set(detail), CYCLE_DETAIL_KEYS)
        self.assertEqual(detail["harness"], {"path": str(self.harness), "title": "개발자 펭귄", "label": "개발자 펭귄"})
        self.assertEqual(detail["requirement"], "쿠폰을 만든다.")


class WatchTest(CliTestCase):
    def test_watch_count(self):
        self.make_working_cycle("coupon")
        self.add(self.harness)
        completed = self.run_cli("watch", "--count", "2", "-n", "0.1")
        self.assert_succeeded(completed)
        self.assertEqual(completed.stdout.count(CLEAR_SCREEN), 2)
        self.assertEqual(completed.stdout.count("coupon"), 2)


class ConfigCommandTest(CliTestCase):
    def read_config(self):
        return json.loads((self.config_dir / "config.json").read_text(encoding="utf-8"))

    def test_show_defaults(self):
        completed = self.run_cli("config")
        self.assert_succeeded(completed)
        self.assertIn("포트: 8765", completed.stdout)
        self.assertIn("웹 포트: 8766", completed.stdout)
        self.assertIn("로그 크기 한도: 1048576 바이트", completed.stdout)
        self.assertIn("로그 보관 개수: 3개", completed.stdout)
        self.assertNotIn("멈춤", completed.stdout)

    def test_set_log_settings_writes_both_and_says_restart_needed(self):
        completed = self.run_cli("config", "--log-max-bytes", "2048", "--log-backup-count", "5")
        self.assert_succeeded(completed)
        stored = self.read_config()
        self.assertEqual((stored["log_max_bytes"], stored["log_backup_count"]), (2048, 5))
        self.assertIn("로그 크기 한도: 2048 바이트", completed.stdout)
        self.assertIn("로그 보관 개수: 5개", completed.stdout)
        self.assertIn("데몬을 다시 띄워야 반영됩니다", completed.stdout)

    def test_invalid_log_settings_are_rejected_without_writing(self):
        for option in ("--log-max-bytes", "--log-backup-count"):
            for invalid in ("0", "-1"):
                with self.subTest(option=option, invalid=invalid):
                    completed = self.run_cli("config", option, invalid)
                    self.assertEqual(completed.returncode, 1)
                    self.assertIn(option, completed.stderr)
                    self.assertFalse((self.config_dir / "config.json").exists())

    def test_stall_minutes_option_is_rejected(self):
        completed = self.run_cli("config", "--stall-minutes", "5")
        self.assertEqual(completed.returncode, 2)
        self.assertFalse((self.config_dir / "config.json").exists())

    def test_stored_stall_minutes_is_ignored(self):
        self.make_working_cycle("coupon")
        self.config_dir.mkdir()
        stored = {"port": 8765, "stall_minutes": 5, "harnesses": [str(self.harness)]}
        (self.config_dir / "config.json").write_text(json.dumps(stored), encoding="utf-8")
        self.find_line(self.ps_lines(), "coupon")
        completed = self.run_cli("config")
        self.assert_succeeded(completed)
        self.assertNotIn("멈춤", completed.stdout)
        self.assert_succeeded(self.run_cli("config", "--port", "9000"))
        self.assertEqual(self.read_config(), {**LOG_DEFAULTS, "port": 9000, "web_port": 8766, "harnesses": [str(self.harness)]})

    def test_set_port_says_restart_needed(self):
        completed = self.run_cli("config", "--port", "9000")
        self.assert_succeeded(completed)
        self.assertEqual(self.read_config()["port"], 9000)
        self.assertIn("데몬을 다시 띄워야 반영됩니다", completed.stdout)

    def test_set_web_port_says_restart_needed(self):
        completed = self.run_cli("config", "--web-port", "9100")
        self.assert_succeeded(completed)
        self.assertEqual(self.read_config()["web_port"], 9100)
        self.assertEqual(self.read_config()["port"], 8765)
        self.assertIn("웹 포트: 9100", completed.stdout)
        self.assertIn("developer-harness-monitor web stop 뒤 developer-harness-monitor web start", completed.stdout)

    def test_invalid_web_port(self):
        completed = self.run_cli("config", "--web-port", "70000")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("0부터 65535 사이", completed.stderr)

    def test_invalid_port(self):
        completed = self.run_cli("config", "--port", "70000")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("0부터 65535 사이", completed.stderr)


class ReadOnlyTest(CliTestCase):
    def test_commands_do_not_change_harness_files(self):
        self.make_working_cycle("coupon", session_id="session-1", requirement="쿠폰을 만든다.")
        support.make_cycle(self.harness, "done", position={"상태": "완료"})
        before = support.collect_file_states(self.harnesses_root)
        commands = [
            ("add", str(self.harness)),
            ("list",),
            ("ps",),
            ("ps", "-a"),
            ("ps", "--json"),
            ("show", "펭귄"),
            ("show", "펭귄", "--json"),
            ("show", "펭귄", "coupon"),
            ("show", "펭귄", "coupon", "--json"),
            ("watch", "--count", "1"),
        ]
        for command in commands:
            self.assert_succeeded(self.run_cli(*command))
        self.assertEqual(support.collect_file_states(self.harnesses_root), before)


if __name__ == "__main__":
    unittest.main()


COLUMN_SEPARATOR = re.compile(r"\s{2,}")
PENGUIN_A_LABEL = "개발자 펭귄 (penguin-a)"
PENGUIN_B_LABEL = "개발자 펭귄 (penguin-b)"
BEAR_LABEL = "개발자 곰"
# 하네스 순서와 상관없이 시작 시각 최신순으로 늘어놓은 (하네스 label, 사이클)
EXPECTED_PS_ORDER = [
    (PENGUIN_A_LABEL, "coupon"),
    (BEAR_LABEL, "bear-work"),
    (PENGUIN_B_LABEL, "coupon"),
    (PENGUIN_B_LABEL, "done-b"),
    (PENGUIN_A_LABEL, "done-a"),
    (BEAR_LABEL, "bear-stop"),
    (PENGUIN_A_LABEL, "stopped-a"),
    (PENGUIN_A_LABEL, "no-history"),
    (PENGUIN_A_LABEL, "new-year"),
]


def split_cells(line: str) -> list:
    return COLUMN_SEPARATOR.split(line.strip())


class TimelineCliTestCase(support.MonitorTestCase):
    def setUp(self):
        super().setUp()
        self.fixture = support.make_timeline_fixture(self.harnesses_root)
        for path in self.fixture.paths:
            self.assert_succeeded(self.run_cli("add", path))

    def run_ok(self, *args: str, columns=None) -> list:
        completed = self.run_cli(*args, columns=columns)
        self.assert_succeeded(completed)
        return completed.stdout.splitlines()

    def split_blocks(self, lines: list) -> list:
        """빈 줄로 나뉜 묶음. 마지막 묶음은 출처 줄이다."""
        blocks = [[]]
        for line in lines:
            if line:
                blocks[-1].append(line)
            else:
                blocks.append([])
        return [block for block in blocks if block]

    def find_row(self, lines: list, cycle_name: str) -> list:
        rows = [split_cells(line) for line in lines if cycle_name in split_cells(line)]
        self.assertEqual(len(rows), 1, "\n".join(lines))
        return rows[0]


class HistoryTest(TimelineCliTestCase):
    def test_groups_follow_registration_order_with_blank_lines(self):
        blocks = self.split_blocks(self.run_ok("history"))
        heads = [block[0] for block in blocks[:-1]]
        self.assertEqual(
            heads,
            [
                f"{PENGUIN_A_LABEL} · {self.fixture.penguin_a}",
                f"{PENGUIN_B_LABEL} · {self.fixture.penguin_b}",
                f"{BEAR_LABEL} · {self.fixture.bear}",
            ],
        )
        self.assertEqual(blocks[-1], [LOCAL_SOURCE_LINE])

    def test_table_header_and_date_lines_of_a_harness(self):
        penguin_a = self.split_blocks(self.run_ok("history"))[0]
        self.assertEqual(
            split_cells(penguin_a[1]),
            ["시작", "끝", "걸린 시간", "작업 시간", "사이클", "상태", "위치", "세션", "지금 하는 일"],
        )
        date_lines = [line for line in penguin_a if re.fullmatch(r"\d{4}-\d{2}-\d{2}", line)]
        self.assertEqual(date_lines, ["2026-12-03", "2026-12-02", "2026-12-01", "2026-11-20", "2025-12-31"])
        self.assertEqual(penguin_a[2], "2026-12-03")

    def test_cycle_rows(self):
        penguin_a = self.split_blocks(self.run_ok("history"))[0]
        coupon = self.find_row(penguin_a, "coupon")
        self.assertEqual((coupon[0], coupon[1], coupon[4], coupon[5], coupon[6]), ("2026-12-03 15:40", "-", "coupon", "작성 중", "설계 · v1"))
        self.assertNotEqual(coupon[2], "-")
        self.assertEqual(coupon[-1], "brief.md")
        self.assertEqual(
            self.find_row(penguin_a, "done-a"),
            ["2026-12-02 09:10", "2026-12-02 11:02", "1시간 52분", "0초", "done-a", "완료", "-", "-", "-"],
        )
        self.assertEqual(
            self.find_row(penguin_a, "stopped-a")[:6],
            ["2026-12-01 10:00", "2026-12-01 10:45", "45분", "0초", "stopped-a", "중지"],
        )
        self.assertEqual(self.find_row(penguin_a, "new-year")[:3], ["2025-12-31 23:50", "2026-01-01 00:20", "30분"])
        self.assertEqual(self.find_row(penguin_a, "no-history")[:3], ["2026-11-20 08:00", "2026-11-20 08:00", "0초"])

    def test_requirement_line_follows_each_cycle(self):
        penguin_a = self.split_blocks(self.run_ok("history"))[0]
        coupon_index = next(index for index, line in enumerate(penguin_a) if "coupon" in split_cells(line))
        self.assertEqual(
            penguin_a[coupon_index + 1].strip(), "쿠폰 정액 할인을 만든다. · workspace/shop-backend (feature/coupon)"
        )
        self.assertTrue(penguin_a[coupon_index + 1].startswith(" " * 18))
        no_requirement = penguin_a[penguin_a.index(next(line for line in penguin_a if "stopped-a" in line)) + 1]
        self.assertEqual(no_requirement.strip(), "- · workspace/shop-backend (feature/coupon)")

    def test_harness_argument_selects_one_harness_by_label(self):
        lines = self.run_ok("history", PENGUIN_B_LABEL)
        blocks = self.split_blocks(lines)
        self.assertEqual(len(blocks), 2)
        self.assertTrue(blocks[0][0].startswith(PENGUIN_B_LABEL))
        self.assertIn("다른 하네스의 쿠폰 · workspace/shop-backend (feature/coupon)", "\n".join(blocks[0]))
        self.assertNotIn("done-a", "\n".join(lines))

    def test_ambiguous_harness_name_is_rejected(self):
        completed = self.run_cli("history", "펭귄")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("모호", completed.stderr)

    def test_json_of_one_harness_and_of_all(self):
        one = json.loads(self.run_cli("history", PENGUIN_B_LABEL, "--json").stdout)
        self.assertEqual((one["label"], one["path"]), (PENGUIN_B_LABEL, str(self.fixture.penguin_b)))
        self.assertEqual([cycle["name"] for cycle in one["cycles"]], ["coupon", "done-b"])
        everything = json.loads(self.run_cli("history", "--json").stdout)
        self.assertTrue(everything["include_finished"])
        self.assertEqual([harness["label"] for harness in everything["harnesses"]], [PENGUIN_A_LABEL, PENGUIN_B_LABEL, BEAR_LABEL])

    def test_without_harnesses(self):
        self.assert_succeeded(self.run_cli("remove", str(self.fixture.penguin_a)))
        self.assert_succeeded(self.run_cli("remove", str(self.fixture.penguin_b)))
        self.assert_succeeded(self.run_cli("remove", str(self.fixture.bear)))
        self.assertIn("등록한 하네스가 없습니다", self.run_cli("history").stdout)

    def test_harness_without_cycles(self):
        empty = support.make_harness(self.harnesses_root, name="여우", folder_name="fox")
        self.assert_succeeded(self.run_cli("add", str(empty)))
        lines = self.run_ok("history", "여우")
        self.assertEqual(lines[1], "사이클이 없습니다.")

    def test_lines_are_cut_to_terminal_width(self):
        completed = self.run_cli_in_terminal("history", PENGUIN_A_LABEL, columns=60)
        self.assert_succeeded(completed)
        target_lines = [line for line in completed.stdout.splitlines() if line.startswith(" " * 18)]
        self.assertEqual(len(target_lines), 5)
        for line in target_lines:
            self.assertLessEqual(display_width(line), 60, line)
        self.assertTrue(target_lines[0].endswith("…"), target_lines[0])

    def test_daemon_source(self):
        self.start_daemon()
        lines = self.run_ok("history")
        self.assertIn("데몬 http://127.0.0.1:", lines[-1])
        self.assertEqual([line for line in lines if re.fullmatch(r"\d{4}-\d{2}-\d{2}", line)][:5],
                         ["2026-12-03", "2026-12-02", "2026-12-01", "2026-11-20", "2025-12-31"])


class TimelineShowTest(TimelineCliTestCase):
    def test_show_harness_by_label_prints_name_path_and_table(self):
        lines = self.run_ok("show", PENGUIN_B_LABEL)
        self.assertEqual(lines[0], PENGUIN_B_LABEL)
        self.assertEqual(lines[1], f"경로: {self.fixture.penguin_b}")
        self.assertEqual(lines[2], "이름: 펭귄")
        self.assertEqual(split_cells(lines[4])[:5], ["시작", "끝", "걸린 시간", "작업 시간", "사이클"])
        self.assertEqual(lines[5], "2026-12-03")
        self.assertEqual(self.find_row(lines, "done-b")[:3], ["2026-12-02 14:00", "2026-12-02 15:30", "1시간 30분"])

    def test_show_cycle_keeps_same_named_cycles_apart(self):
        for harness_label, requirement in ((PENGUIN_A_LABEL, "쿠폰 정액 할인을 만든다."), (PENGUIN_B_LABEL, "다른 하네스의 쿠폰")):
            with self.subTest(harness=harness_label):
                lines = self.run_ok("show", harness_label, "coupon")
                self.assertEqual(lines[0], f"{harness_label} / coupon")
                self.assertEqual(lines[1], f"요구사항: {requirement}")

    def test_show_cycle_times(self):
        lines = self.run_ok("show", PENGUIN_B_LABEL, "done-b")
        self.assertIn("시작: 2026-12-02 14:00", lines)
        self.assertIn("끝: 2026-12-02 15:30", lines)
        self.assertIn("걸린 시간: 1시간 30분", lines)
        in_progress = self.run_ok("show", PENGUIN_B_LABEL, "coupon")
        self.assertIn("시작: 2026-12-03 09:00", in_progress)
        self.assertIn("끝: -", in_progress)

    def test_ambiguous_name_for_show_is_rejected(self):
        completed = self.run_cli("show", "펭귄", "coupon")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("모호", completed.stderr)

    def test_label_with_slash_works_with_and_without_daemon(self):
        first = support.make_harness(self.harnesses_root, name="너구리", folder_name="group-a/work")
        second = support.make_harness(self.harnesses_root, name="너구리", folder_name="group-b/work")
        support.make_timed_cycle(first, "raccoon", datetime.datetime(2026, 12, 3, 8, 0), requirement="첫째")
        support.make_timed_cycle(second, "raccoon", datetime.datetime(2026, 12, 3, 8, 0), requirement="둘째")
        for harness in (first, second):
            self.assert_succeeded(self.run_cli("add", str(harness)))
        label = f"개발자 너구리 ({second})"
        expected_lines = {"요구사항: 둘째", f"{label} / raccoon"}
        local_lines = self.run_ok("show", label, "raccoon")
        self.assertTrue(expected_lines <= set(local_lines))
        self.assertEqual(self.run_ok("show", label)[0], label)
        self.start_daemon()
        daemon_lines = self.run_ok("show", label, "raccoon")
        self.assertTrue(expected_lines <= set(daemon_lines))
        self.assertIn("데몬 http://127.0.0.1:", daemon_lines[-1])
        self.assertEqual(self.run_ok("show", label)[0], label)
        self.assertIn("데몬 http://127.0.0.1:", self.run_ok("show", label)[-1])


class TimelinePsTest(TimelineCliTestCase):
    def ps_cells(self, *args) -> list:
        return [split_cells(line) for line in self.run_ok(*args)]

    def test_ps_all_is_ordered_across_harnesses_by_start_time(self):
        rows = self.ps_cells("ps", "-a")
        header, *cycle_rows = [row for row in rows if len(row) > 3]
        self.assertEqual(header[:3], ["하네스", "사이클", "시작"])
        self.assertEqual([(row[0], row[1]) for row in cycle_rows], EXPECTED_PS_ORDER)
        self.assertEqual(cycle_rows[0][2], "2026-12-03 15:40")
        self.assertEqual(cycle_rows[-1][2], "2025-12-31 23:50")

    def test_ps_without_all_hides_finished_cycles(self):
        rows = [row for row in self.ps_cells("ps") if len(row) > 3][1:]
        self.assertEqual([(row[0], row[1]) for row in rows], EXPECTED_PS_ORDER[:3])

    def test_watch_uses_the_same_order(self):
        completed = self.run_cli("watch", "-a", "--count", "1")
        self.assert_succeeded(completed)
        lines = completed.stdout.replace(CLEAR_SCREEN, "").splitlines()
        rows = [split_cells(line) for line in lines if len(split_cells(line)) > 3][1:]
        self.assertEqual([(row[0], row[1]) for row in rows], EXPECTED_PS_ORDER)

    def test_idle_and_broken_harness_rows_come_after_cycle_rows(self):
        empty = support.make_harness(self.harnesses_root, name="여우", folder_name="fox")
        self.assert_succeeded(self.run_cli("add", str(empty)))
        shutil.rmtree(self.fixture.bear)
        lines = self.run_ok("ps", "-a")
        body = [split_cells(line) for line in lines[1:-2]]
        self.assertEqual([row[0] for row in body[-2:]], ["(이름 없음) bear", "개발자 여우"])
        self.assertIn("오류: 폴더가 없습니다", lines[-4])
        self.assertIn("쉬는 중", lines[-3])

    def test_list_shows_labels(self):
        lines = self.run_ok("list")
        self.assertEqual([split_cells(line)[0] for line in lines[1:4]], [PENGUIN_A_LABEL, PENGUIN_B_LABEL, BEAR_LABEL])


class TimelineProblemIsolationTest(TimelineCliTestCase):
    def test_cycle_problem_stays_in_its_row(self):
        (self.fixture.penguin_b / "cycles" / "coupon" / "activity.log").mkdir()
        for command in (("ps", "-a"), ("history",)):
            with self.subTest(command=command):
                completed = self.run_cli(*command)
                self.assert_succeeded(completed)
                error_lines = [line for line in completed.stdout.splitlines() if "오류: 읽을 수 없습니다" in line]
                self.assertEqual(len(error_lines), 1)
                self.assertIn("coupon", error_lines[0])
                self.assertIn("done-a", completed.stdout)
        show = self.run_cli("show", PENGUIN_B_LABEL, "coupon")
        self.assert_succeeded(show)
        self.assertIn("오류: 읽을 수 없습니다", show.stdout)

    def test_removed_harness_does_not_block_others(self):
        shutil.rmtree(self.fixture.penguin_a)
        for command in (("ps", "-a"), ("history",), ("list",)):
            with self.subTest(command=command):
                completed = self.run_cli(*command)
                self.assert_succeeded(completed)
                self.assertIn("오류: 폴더가 없습니다", completed.stdout)
                self.assertIn("bear", completed.stdout)
        history = self.run_ok("history")
        self.assertEqual(history[1], "오류: 폴더가 없습니다")


class ModuleRunTest(support.MonitorTestCase):
    def test_runs_as_python_module(self):
        completed = subprocess.run(
            [sys.executable, "-m", "developer_harness_monitor", "--config-dir", str(self.config_dir), "list"],
            env=self.environment,
            cwd=support.REPOSITORY_ROOT,
            capture_output=True,
            text=True,
            timeout=support.CLI_TIMEOUT_SECONDS,
        )
        self.assert_succeeded(completed)
        self.assertIn("developer-harness-monitor add", completed.stdout)
