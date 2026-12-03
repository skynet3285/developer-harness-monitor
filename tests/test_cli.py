import datetime
import json
import shutil
import unittest
from datetime import timedelta

import support
from harness_monitor.cli import display_width

PS_HEADERS = ["하네스", "사이클", "작업", "단계", "회차", "상태", "피드백", "에이전트", "마지막 활동"]
STATUS_KEYS = {"generated_at", "source", "stall_minutes", "include_finished", "harnesses"}
HARNESS_KEYS = {"path", "name", "title", "error", "cycles"}
CYCLE_KEYS = {
    "name",
    "task",
    "stage",
    "round",
    "version",
    "state",
    "feedback",
    "is_finished",
    "running_agents",
    "last_activity",
    "idle_seconds",
    "is_stalled",
    "session_id",
    "options",
}
CYCLE_DETAIL_KEYS = CYCLE_KEYS | {"harness", "requirement", "history", "recent_actions"}
LOCAL_SOURCE_LINE = "데몬이 꺼져 있어 하네스 파일을 직접 읽음"
CLEAR_SCREEN = "\033[2J\033[H"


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
        for expected in ("개발자 펭귄", "실행", "구현", "1 v1", "작성 중", "1/0", "execution-agent", "python3 -m unittest"):
            self.assertIn(expected, cycle_line)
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

    def test_stalled_cycle(self):
        long_ago = self.now - timedelta(minutes=30)
        support.make_cycle(
            self.harness,
            "stuck",
            activity=[support.activity_entry(long_ago, "tool", tool="Bash", target="ls")],
            record_modified_at=long_ago,
        )
        self.assertIn("작성 중 (멈춘 듯)", self.find_line(self.ps_lines(), "stuck"))


class PsTruncationTest(CliTestCase):
    def test_truncates_last_column_to_terminal_width(self):
        long_target = "echo " + "아주 긴 명령 " * 20
        support.make_cycle(
            self.harness,
            "long-target",
            activity=[support.activity_entry(self.now, "tool", tool="Bash", target=long_target)],
            record_modified_at=self.now - timedelta(minutes=1),
        )
        self.add(self.harness)
        lines = self.ps_lines(columns=80)
        table_lines = lines[: lines.index("")]
        for line in table_lines:
            self.assertLessEqual(display_width(line), 80, line)
        self.assertTrue(self.find_line(lines, "long-target").endswith("…"))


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
        self.find_line(lines, "coupon")
        self.assertIn("완료", self.find_line(lines, "done"))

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
        self.assertIn("개발자 1/5, 사람 0/5", self.find_line(lines, "위치"))
        self.assertIn("작성 중", self.find_line(lines, "상태:"))
        self.assertIn("session-42", output)
        self.assertIn("execution-agent (x1)", output)
        self.assertIn("Bash python3 -m unittest", output)
        self.assertIn("design/approved.md", output)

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

    def run_json(self, *args):
        completed = self.run_cli(*args)
        self.assert_succeeded(completed)
        return completed.stdout, json.loads(completed.stdout)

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
        self.assertEqual(detail["harness"], {"path": str(self.harness), "title": "개발자 펭귄"})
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
        self.assertIn("멈춤 기준 시간: 10분", completed.stdout)

    def test_set_stall_minutes(self):
        self.assert_succeeded(self.run_cli("config", "--stall-minutes", "5"))
        self.assertEqual(self.read_config()["stall_minutes"], 5)

    def test_set_port_says_restart_needed(self):
        completed = self.run_cli("config", "--port", "9000")
        self.assert_succeeded(completed)
        self.assertEqual(self.read_config()["port"], 9000)
        self.assertIn("데몬을 다시 띄워야 반영됩니다", completed.stdout)

    def test_invalid_stall_minutes(self):
        completed = self.run_cli("config", "--stall-minutes", "0")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("1분 이상", completed.stderr)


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
