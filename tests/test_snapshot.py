import datetime
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import support
from harness_monitor import snapshot

NOW = datetime.datetime(2026, 12, 3, 2, 0, 0)
CLAUDE_PID = 4242


def is_claude_pid(pid: int) -> bool:
    return pid == CLAUDE_PID


class SnapshotTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.harness = support.make_harness(self.root, name="펭귄")

    def make_cycle_idle_for(self, cycle_name: str, state: str, idle: timedelta, **cycle_options):
        """마지막 활동(로그와 record.md 수정 시각)이 `NOW - idle`인 사이클."""
        last_time = NOW - idle
        return support.make_cycle(
            self.harness,
            cycle_name,
            position={"상태": state},
            activity=[support.activity_entry(last_time, "tool", tool="Bash", target="ls")],
            record_modified_at=last_time - timedelta(seconds=30),
            **cycle_options,
        )

    def build_cycle(self, cycle_path):
        return snapshot.build_cycle(cycle_path, NOW, is_claude_running=is_claude_pid)


class LastActivityTest(SnapshotTestCase):
    def test_log_entry_when_later_than_record(self):
        cycle = self.make_cycle_idle_for("coupon", "작성 중", timedelta(minutes=2))
        last_activity = self.build_cycle(cycle)["last_activity"]
        self.assertEqual(
            last_activity,
            {
                "time": (NOW - timedelta(minutes=2)).isoformat(timespec="seconds"),
                "agent": "개발자",
                "event": "tool",
                "tool": "Bash",
                "target": "ls",
                "detail": None,
            },
        )

    def test_detail_of_session_event(self):
        cycle = support.make_cycle(
            self.harness,
            "waiting",
            activity=[support.activity_entry(NOW, "notification", detail="permission_prompt", pid=CLAUDE_PID)],
            record_modified_at=NOW - timedelta(minutes=1),
        )
        last_activity = self.build_cycle(cycle)["last_activity"]
        self.assertEqual((last_activity["event"], last_activity["detail"]), ("notification", "permission_prompt"))

    def test_record_when_modified_after_last_log_entry(self):
        record_time = NOW - timedelta(minutes=1)
        cycle = support.make_cycle(
            self.harness,
            "stopped",
            position={"상태": "중지"},
            activity=[support.activity_entry(NOW - timedelta(minutes=20), "tool", tool="Bash", target="ls")],
            record_modified_at=record_time,
        )
        value = self.build_cycle(cycle)
        self.assertEqual(value["last_activity"]["event"], "record")
        self.assertEqual(value["last_activity"]["target"], "record.md 수정")
        self.assertEqual(value["last_activity"]["time"], record_time.isoformat(timespec="seconds"))
        self.assertIsNone(value["last_activity"]["detail"])
        self.assertEqual(value["idle_seconds"], 60)

    def test_no_activity_at_all(self):
        self.assertIsNone(snapshot.find_last_activity([], None))
        self.assertIsNone(snapshot.measure_idle_seconds(None, NOW))

    def test_future_activity_is_zero_idle(self):
        cycle = self.make_cycle_idle_for("future", "작성 중", timedelta(minutes=-5))
        self.assertEqual(self.build_cycle(cycle)["idle_seconds"], 0)

    def test_old_activity_keeps_counting(self):
        cycle = self.make_cycle_idle_for("quiet", "작성 중", timedelta(minutes=30))
        value = self.build_cycle(cycle)
        self.assertEqual(value["idle_seconds"], 1800)
        self.assertNotIn("is_stalled", value)


class CycleValueTest(SnapshotTestCase):
    def test_fields(self):
        start_time = NOW - timedelta(minutes=3)
        cycle = support.make_cycle(
            self.harness,
            "coupon",
            position={"작업": "실행", "단계": "구현", "피드백": "개발자 1, 사람 0"},
            activity=[support.activity_entry(start_time, "agent_start", agent="execution-agent", agent_id="x1")],
            session_id="session-1",
            record_modified_at=start_time - timedelta(minutes=1),
        )
        value = self.build_cycle(cycle)
        self.assertEqual(value["name"], "coupon")
        self.assertEqual(
            (value["task"], value["stage"], value["round"], value["version"], value["state"]),
            ("실행", "구현", "1", "v1", "작성 중"),
        )
        self.assertEqual(value["feedback"], {"developer": 1, "human": 0})
        self.assertFalse(value["is_finished"])
        self.assertEqual(
            value["running_agents"],
            [{"agent": "execution-agent", "agent_id": "x1", "since": start_time.isoformat(timespec="seconds")}],
        )
        self.assertEqual(value["session_id"], "session-1")
        self.assertEqual(value["options"]["브랜치"], "feature/coupon")

    def test_finished_cycle_has_no_running_agents(self):
        cycle = support.make_cycle(
            self.harness,
            "done",
            position={"상태": "완료"},
            activity=[support.activity_entry(NOW, "agent_start", agent="design-agent", agent_id="a1")],
        )
        value = self.build_cycle(cycle)
        self.assertTrue(value["is_finished"])
        self.assertEqual(value["running_agents"], [])

    def test_session_value(self):
        turn_end_time = NOW - timedelta(seconds=20)
        cycle = support.make_cycle(
            self.harness,
            "coupon",
            activity=[
                support.activity_entry(NOW - timedelta(minutes=1), "tool", tool="Bash", target="ls", pid=CLAUDE_PID),
                support.activity_entry(turn_end_time, "turn_end", pid=CLAUDE_PID, session_id="f18f1e57"),
                support.activity_entry(NOW, "notification", detail="auth_success", pid=CLAUDE_PID),
            ],
            session_id="here-session",
        )
        value = self.build_cycle(cycle)
        self.assertEqual(
            value["session"],
            {
                "state": "사람 차례",
                "pid": CLAUDE_PID,
                "time": turn_end_time.isoformat(timespec="seconds"),
                "event": "turn_end",
                "detail": None,
                "session_id": "f18f1e57",
            },
        )
        self.assertEqual(value["session_id"], "here-session")

    def test_session_waiting_and_crashed(self):
        waiting = support.make_cycle(
            self.harness,
            "waiting",
            activity=[support.activity_entry(NOW, "notification", detail="idle_prompt", pid=CLAUDE_PID)],
        )
        crashed = support.make_cycle(
            self.harness, "crashed", activity=[support.activity_entry(NOW, "turn_start", pid=CLAUDE_PID + 1)]
        )
        waiting_session = self.build_cycle(waiting)["session"]
        self.assertEqual((waiting_session["state"], waiting_session["detail"]), ("입력 대기", "idle_prompt"))
        crashed_session = self.build_cycle(crashed)["session"]
        self.assertEqual((crashed_session["state"], crashed_session["pid"]), ("비정상 종료", CLAUDE_PID + 1))

    def test_finished_cycle_session_is_judged(self):
        cycle = support.make_cycle(
            self.harness,
            "done",
            position={"상태": "완료"},
            activity=[support.activity_entry(NOW, "turn_end", pid=CLAUDE_PID)],
        )
        self.assertEqual(self.build_cycle(cycle)["session"]["state"], "사람 차례")

    def test_session_without_record(self):
        cycle = support.make_cycle(self.harness, "fresh")
        self.assertEqual(
            self.build_cycle(cycle)["session"],
            {"state": "기록 없음", "pid": None, "time": None, "event": None, "detail": None, "session_id": None},
        )

    def test_session_pid_is_kept_as_recorded(self):
        cycle = support.make_cycle(
            self.harness, "odd-pid", activity=[support.activity_entry(NOW, "turn_start", pid="4242")]
        )
        session = self.build_cycle(cycle)["session"]
        self.assertEqual((session["state"], session["pid"]), ("알 수 없음", "4242"))

    def test_missing_position_values_are_dash(self):
        cycle = self.harness / "cycles" / "bare"
        cycle.mkdir()
        (cycle / "record.md").write_text("# bare\n", encoding="utf-8")
        value = self.build_cycle(cycle)
        self.assertEqual((value["task"], value["state"]), ("-", "-"))
        self.assertIsNone(value["feedback"])


class CurrentActionAndReportTest(SnapshotTestCase):
    def test_new_and_old_entries_mixed(self):
        cycle = support.make_cycle(
            self.harness,
            "mixed",
            activity=[
                support.activity_entry(NOW - timedelta(seconds=30), "tool", tool="Bash", target="ls"),
                support.activity_entry(
                    NOW - timedelta(seconds=20), "tool", agent="design-agent", agent_id="a1",
                    tool="Bash", target="python3 -m unittest", description="테스트 실행",
                ),
                support.activity_entry(NOW - timedelta(seconds=10), "turn_end", report="설계를 끝냈다."),
            ],
        )
        value = self.build_cycle(cycle)
        self.assertEqual(
            value["current_action"],
            {
                "time": (NOW - timedelta(seconds=20)).isoformat(timespec="seconds"),
                "agent": "design-agent",
                "agent_id": "a1",
                "event": "tool",
                "tool": "Bash",
                "target": "python3 -m unittest",
                "description": "테스트 실행",
            },
        )
        self.assertEqual(
            value["last_report"],
            {
                "time": (NOW - timedelta(seconds=10)).isoformat(timespec="seconds"),
                "agent": "개발자",
                "event": "turn_end",
                "report": "설계를 끝냈다.",
            },
        )

    def test_old_entries_only(self):
        cycle = support.make_cycle(
            self.harness, "old", activity=[support.activity_entry(NOW, "tool", tool="Read", target="a.py")]
        )
        value = self.build_cycle(cycle)
        self.assertEqual(value["current_action"]["target"], "a.py")
        self.assertIsNone(value["current_action"]["description"])
        self.assertIsNone(value["last_report"])

    def test_report_comes_from_last_entry_with_report(self):
        cycle = support.make_cycle(
            self.harness,
            "reports",
            activity=[
                support.activity_entry(NOW - timedelta(seconds=30), "agent_stop", agent="design-agent", report="에이전트 보고"),
                support.activity_entry(NOW - timedelta(seconds=20), "report", report="핸드백 보고"),
                support.activity_entry(NOW - timedelta(seconds=10), "turn_end"),
            ],
        )
        last_report = self.build_cycle(cycle)["last_report"]
        self.assertEqual((last_report["event"], last_report["report"]), ("report", "핸드백 보고"))

    def test_no_tool_call_means_no_current_action(self):
        cycle = support.make_cycle(self.harness, "idle", activity=[support.activity_entry(NOW, "turn_start")])
        self.assertIsNone(self.build_cycle(cycle)["current_action"])

    def test_finished_cycle_has_no_current_action_but_keeps_report(self):
        cycle = support.make_cycle(
            self.harness,
            "done",
            position={"상태": "완료"},
            activity=[
                support.activity_entry(NOW - timedelta(seconds=5), "tool", tool="Bash", target="ls"),
                support.activity_entry(NOW, "turn_end", report="끝냈다."),
            ],
        )
        value = self.build_cycle(cycle)
        self.assertIsNone(value["current_action"])
        self.assertEqual(value["last_report"]["report"], "끝냈다.")

    def test_blank_description_is_none(self):
        cycle = support.make_cycle(
            self.harness, "blank", activity=[support.activity_entry(NOW, "tool", tool="Bash", target="ls", description=" ")]
        )
        self.assertIsNone(self.build_cycle(cycle)["current_action"]["description"])


class HarnessValueTest(SnapshotTestCase):
    def test_include_finished(self):
        support.make_cycle(self.harness, "active")
        support.make_cycle(self.harness, "done", position={"상태": "완료"})
        support.make_cycle(self.harness, "stopped", position={"상태": "중지"})
        active_only = snapshot.build_harness(str(self.harness), NOW, include_finished=False)
        everything = snapshot.build_harness(str(self.harness), NOW, include_finished=True)
        self.assertEqual([cycle["name"] for cycle in active_only["cycles"]], ["active"])
        self.assertEqual([cycle["name"] for cycle in everything["cycles"]], ["active", "done", "stopped"])

    def test_missing_folder_does_not_block_others(self):
        support.make_cycle(self.harness, "active")
        missing = str(self.root / "gone")
        status = snapshot.build_status([missing, str(self.harness)], NOW, include_finished=False, source="local")
        broken, healthy = status["harnesses"]
        self.assertTrue(broken["error"])
        self.assertEqual(broken["cycles"], [])
        self.assertIsNone(healthy["error"])
        self.assertEqual(healthy["title"], "개발자 펭귄")
        self.assertEqual([cycle["name"] for cycle in healthy["cycles"]], ["active"])
        self.assertEqual(
            {key: value for key, value in status.items() if key != "harnesses"},
            {"generated_at": "2026-12-03T02:00:00", "source": "local", "include_finished": False},
        )

    def test_unnamed_harness_title(self):
        unnamed = support.make_harness(self.root, folder_name="nameless")
        value = snapshot.build_harness(str(unnamed), NOW, include_finished=False)
        self.assertIsNone(value["name"])
        self.assertEqual(value["title"], "(이름 없음) nameless")


class CycleDetailTest(SnapshotTestCase):
    def test_detail_fields(self):
        history = [("12-03 01:%02d" % minute, "설계", "v1", "작성", "개발자", f"줄 {minute}") for minute in range(12)]
        activity = [
            support.activity_entry(NOW - timedelta(seconds=30 - second), "tool", tool="Bash", target=str(second))
            for second in range(11)
        ]
        activity.append(support.activity_entry(NOW, "blocked", tool="Edit"))
        support.make_cycle(self.harness, "coupon", history=history, activity=activity, requirement="쿠폰을 만든다.")
        detail = snapshot.build_cycle_detail(str(self.harness), "coupon", NOW, is_claude_running=is_claude_pid)
        self.assertEqual(detail["harness"], {"path": str(self.harness), "title": "개발자 펭귄"})
        self.assertEqual(detail["requirement"], "쿠폰을 만든다.")
        self.assertEqual([row["content"] for row in detail["history"]], [f"줄 {minute}" for minute in range(2, 12)])
        self.assertEqual(len(detail["recent_actions"]), 10)
        self.assertEqual(detail["recent_actions"][-1]["event"], "blocked")
        for action in detail["recent_actions"]:
            self.assertEqual(set(action), set(snapshot.ACTION_KEYS))

    def test_recent_actions_carry_description(self):
        support.make_cycle(
            self.harness,
            "described",
            activity=[support.activity_entry(NOW, "tool", tool="Bash", target="ls", description="목록 보기")],
        )
        detail = snapshot.build_cycle_detail(str(self.harness), "described", NOW, is_claude_running=is_claude_pid)
        self.assertEqual(detail["recent_actions"][0]["description"], "목록 보기")

    def test_missing_cycle(self):
        with self.assertRaises(snapshot.NotFoundError):
            snapshot.build_cycle_detail(str(self.harness), "nothing", NOW)


class FindHarnessPathsTest(SnapshotTestCase):
    def test_by_path_name_and_title(self):
        other = support.make_harness(self.root, name="곰", folder_name="other")
        registered = [str(self.harness), str(other)]
        self.assertEqual(snapshot.find_harness_paths(registered, str(self.harness)), [str(self.harness)])
        self.assertEqual(snapshot.find_harness_paths(registered, str(other) + "/"), [str(other)])
        self.assertEqual(snapshot.find_harness_paths(registered, "펭귄"), [str(self.harness)])
        self.assertEqual(snapshot.find_harness_paths(registered, "개발자 곰"), [str(other)])
        self.assertEqual(snapshot.find_harness_paths(registered, "여우"), [])

    def test_same_name_twice(self):
        twin = support.make_harness(self.root, name="펭귄", folder_name="twin")
        registered = [str(self.harness), str(twin)]
        self.assertEqual(snapshot.find_harness_paths(registered, "펭귄"), registered)
        with self.assertRaises(snapshot.AmbiguousError):
            snapshot.select_harness_path(registered, "펭귄")
        with self.assertRaises(snapshot.NotFoundError):
            snapshot.select_harness_path(registered, "여우")


if __name__ == "__main__":
    unittest.main()
