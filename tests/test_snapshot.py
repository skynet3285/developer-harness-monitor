import datetime
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import support
from harness_monitor import snapshot

NOW = datetime.datetime(2026, 12, 3, 2, 0, 0)
STALL_MINUTES = 10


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
        return snapshot.build_cycle(cycle_path, STALL_MINUTES, NOW)


class StallTest(SnapshotTestCase):
    def test_watched_states_stall_at_threshold(self):
        for state in ("작성 중", "검토 대기"):
            with self.subTest(state=state):
                cycle = self.make_cycle_idle_for(f"stalled-{len(state)}", state, timedelta(minutes=10))
                value = self.build_cycle(cycle)
                self.assertEqual(value["idle_seconds"], 600)
                self.assertTrue(value["is_stalled"])

    def test_watched_states_below_threshold(self):
        for state in ("작성 중", "검토 대기"):
            with self.subTest(state=state):
                cycle = self.make_cycle_idle_for(f"active-{len(state)}", state, timedelta(minutes=9))
                self.assertFalse(self.build_cycle(cycle)["is_stalled"])

    def test_other_states_never_stall(self):
        for index, state in enumerate(("사람 대기", "준비", "완료", "중지")):
            with self.subTest(state=state):
                cycle = self.make_cycle_idle_for(f"other-{index}", state, timedelta(minutes=30))
                value = self.build_cycle(cycle)
                self.assertEqual(value["idle_seconds"], 1800)
                self.assertFalse(value["is_stalled"])

    def test_no_activity_at_all(self):
        self.assertIsNone(snapshot.find_last_activity([], None))
        self.assertIsNone(snapshot.measure_idle_seconds(None, NOW))
        self.assertFalse(snapshot.is_stalled("작성 중", None, STALL_MINUTES))

    def test_future_activity_is_zero_idle(self):
        cycle = self.make_cycle_idle_for("future", "작성 중", timedelta(minutes=-5))
        value = self.build_cycle(cycle)
        self.assertEqual(value["idle_seconds"], 0)
        self.assertFalse(value["is_stalled"])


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
            },
        )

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
        self.assertEqual(value["idle_seconds"], 60)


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

    def test_missing_position_values_are_dash(self):
        cycle = self.harness / "cycles" / "bare"
        cycle.mkdir()
        (cycle / "record.md").write_text("# bare\n", encoding="utf-8")
        value = self.build_cycle(cycle)
        self.assertEqual((value["task"], value["state"]), ("-", "-"))
        self.assertIsNone(value["feedback"])


class HarnessValueTest(SnapshotTestCase):
    def test_include_finished(self):
        support.make_cycle(self.harness, "active")
        support.make_cycle(self.harness, "done", position={"상태": "완료"})
        support.make_cycle(self.harness, "stopped", position={"상태": "중지"})
        active_only = snapshot.build_harness(str(self.harness), STALL_MINUTES, NOW, include_finished=False)
        everything = snapshot.build_harness(str(self.harness), STALL_MINUTES, NOW, include_finished=True)
        self.assertEqual([cycle["name"] for cycle in active_only["cycles"]], ["active"])
        self.assertEqual([cycle["name"] for cycle in everything["cycles"]], ["active", "done", "stopped"])

    def test_missing_folder_does_not_block_others(self):
        support.make_cycle(self.harness, "active")
        missing = str(self.root / "gone")
        status = snapshot.build_status(
            [missing, str(self.harness)], STALL_MINUTES, NOW, include_finished=False, source="local"
        )
        broken, healthy = status["harnesses"]
        self.assertTrue(broken["error"])
        self.assertEqual(broken["cycles"], [])
        self.assertIsNone(healthy["error"])
        self.assertEqual(healthy["title"], "개발자 펭귄")
        self.assertEqual([cycle["name"] for cycle in healthy["cycles"]], ["active"])
        self.assertEqual(
            {key: status[key] for key in ("generated_at", "source", "stall_minutes", "include_finished")},
            {"generated_at": "2026-12-03T02:00:00", "source": "local", "stall_minutes": 10, "include_finished": False},
        )

    def test_unnamed_harness_title(self):
        unnamed = support.make_harness(self.root, folder_name="nameless")
        value = snapshot.build_harness(str(unnamed), STALL_MINUTES, NOW, include_finished=False)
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
        detail = snapshot.build_cycle_detail(str(self.harness), "coupon", STALL_MINUTES, NOW)
        self.assertEqual(detail["harness"], {"path": str(self.harness), "title": "개발자 펭귄"})
        self.assertEqual(detail["requirement"], "쿠폰을 만든다.")
        self.assertEqual([row["content"] for row in detail["history"]], [f"줄 {minute}" for minute in range(2, 12)])
        self.assertEqual(len(detail["recent_actions"]), 10)
        self.assertEqual(detail["recent_actions"][-1]["event"], "blocked")

    def test_missing_cycle(self):
        with self.assertRaises(snapshot.NotFoundError):
            snapshot.build_cycle_detail(str(self.harness), "nothing", STALL_MINUTES, NOW)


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
