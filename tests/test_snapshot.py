import datetime
import os
import shutil
import tempfile
import unittest
from datetime import timedelta
from unittest import mock
from pathlib import Path

import support
from developer_harness_monitor import harness_files, snapshot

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

    def test_detail_of_notification_event(self):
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
            position={"작업": "실행", "단계": "구현", "피드백": "1"},
            activity=[support.activity_entry(start_time, "agent_start", agent="execution-agent", agent_id="x1")],
            conversation_id="session-1",
            record_modified_at=start_time - timedelta(minutes=1),
        )
        value = self.build_cycle(cycle)
        self.assertEqual(value["name"], "coupon")
        self.assertEqual(
            (value["task"], value["stage"], value["round"], value["version"], value["state"]),
            ("실행", "구현", "1", "v1", "작성 중"),
        )
        self.assertEqual(value["feedback"], 1)
        self.assertEqual(
            value["progress"],
            {
                "phase": "실행",
                "detail": "구현 › 초안 › 작성 중",
                "reached_phase": "실행",
                "feedback_left": None,
                "is_near_feedback_limit": False,
            },
        )
        self.assertFalse(value["is_finished"])
        self.assertEqual(
            value["running_agents"],
            [{"agent": "execution-agent", "agent_id": "x1", "since": start_time.isoformat(timespec="seconds")}],
        )
        self.assertEqual(value["conversation_id"], "session-1")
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

    def test_developer_value(self):
        turn_end_time = NOW - timedelta(seconds=20)
        cycle = support.make_cycle(
            self.harness,
            "coupon",
            activity=[
                support.activity_entry(NOW - timedelta(minutes=1), "tool", tool="Bash", target="ls", pid=CLAUDE_PID),
                support.activity_entry(turn_end_time, "turn_end", pid=CLAUDE_PID, session_id="f18f1e57"),
                support.activity_entry(NOW, "notification", detail="auth_success", pid=CLAUDE_PID),
            ],
            conversation_id="here-conversation",
        )
        value = self.build_cycle(cycle)
        self.assertEqual(
            value["developer"],
            {
                "state": "응답 기다리는 중",
                "pid": CLAUDE_PID,
                "time": turn_end_time.isoformat(timespec="seconds"),
                "event": "turn_end",
                "detail": None,
                "session_id": "f18f1e57",
            },
        )
        self.assertEqual(value["conversation_id"], "here-conversation")

    def test_developer_waiting_and_disconnected(self):
        waiting = support.make_cycle(
            self.harness,
            "waiting",
            activity=[support.activity_entry(NOW, "notification", detail="idle_prompt", pid=CLAUDE_PID)],
        )
        disconnected = support.make_cycle(
            self.harness, "disconnected", activity=[support.activity_entry(NOW, "turn_start", pid=CLAUDE_PID + 1)]
        )
        waiting_developer = self.build_cycle(waiting)["developer"]
        self.assertEqual((waiting_developer["state"], waiting_developer["detail"]), ("입력 기다리는 중", "idle_prompt"))
        disconnected_developer = self.build_cycle(disconnected)["developer"]
        self.assertEqual((disconnected_developer["state"], disconnected_developer["pid"]), ("끊김", CLAUDE_PID + 1))

    def test_finished_cycle_developer_is_judged(self):
        cycle = support.make_cycle(
            self.harness,
            "done",
            position={"상태": "완료"},
            activity=[support.activity_entry(NOW, "turn_end", pid=CLAUDE_PID)],
        )
        self.assertEqual(self.build_cycle(cycle)["developer"]["state"], "응답 기다리는 중")

    def test_developer_without_record(self):
        cycle = support.make_cycle(self.harness, "fresh")
        self.assertEqual(
            self.build_cycle(cycle)["developer"],
            {"state": "기록 없음", "pid": None, "time": None, "event": None, "detail": None, "session_id": None},
        )

    def test_developer_pid_is_kept_as_recorded(self):
        cycle = support.make_cycle(
            self.harness, "odd-pid", activity=[support.activity_entry(NOW, "turn_start", pid="4242")]
        )
        developer = self.build_cycle(cycle)["developer"]
        self.assertEqual((developer["state"], developer["pid"]), ("알 수 없음", "4242"))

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
        self.assertEqual(detail["harness"], {"path": str(self.harness), "title": "개발자 펭귄", "label": "개발자 펭귄"})
        self.assertEqual(detail["requirement"], "쿠폰을 만든다.")
        self.assertEqual([row["content"] for row in detail["history"]], [f"줄 {minute}" for minute in range(2, 12)])
        self.assertEqual({row["version_label"] for row in detail["history"]}, {"초안"})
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


class TimelineFieldsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fixture = support.make_timeline_fixture(temporary.name)
        self.now = self.fixture.NOW

    def build_harness(self, harness) -> dict:
        return snapshot.build_harness(str(harness), self.now, include_finished=True, is_claude_running=is_claude_pid)

    def cycles_by_name(self, harness) -> dict:
        return {cycle["name"]: cycle for cycle in self.build_harness(harness)["cycles"]}

    def test_times_of_in_progress_cycle(self):
        coupon = self.cycles_by_name(self.fixture.penguin_a)["coupon"]
        self.assertEqual(coupon["started_at"], "2026-12-03T15:40:00")
        self.assertIsNone(coupon["ended_at"])
        self.assertEqual(coupon["duration_seconds"], 2 * 3600 + 20 * 60)
        self.assertEqual(coupon["requirement"], "쿠폰 정액 할인을 만든다.")
        self.assertIsNone(coupon["error"])

    def test_times_of_finished_and_stopped_cycles(self):
        cycles = self.cycles_by_name(self.fixture.penguin_a)
        self.assertEqual(
            (cycles["done-a"]["started_at"], cycles["done-a"]["ended_at"], cycles["done-a"]["duration_seconds"]),
            ("2026-12-02T09:10:00", "2026-12-02T11:02:00", 112 * 60),
        )
        self.assertEqual(
            (cycles["stopped-a"]["ended_at"], cycles["stopped-a"]["duration_seconds"]),
            ("2026-12-01T10:45:00", 45 * 60),
        )

    def test_history_across_new_year(self):
        new_year = self.cycles_by_name(self.fixture.penguin_a)["new-year"]
        self.assertEqual(new_year["started_at"], "2025-12-31T23:50:00")
        self.assertEqual(new_year["ended_at"], "2026-01-01T00:20:00")
        self.assertEqual(new_year["duration_seconds"], 30 * 60)

    def test_record_modified_time_replaces_missing_history_times(self):
        no_history = self.cycles_by_name(self.fixture.penguin_a)["no-history"]
        modified_at = self.fixture.NO_HISTORY_MODIFIED_AT.isoformat(timespec="seconds")
        self.assertEqual((no_history["started_at"], no_history["ended_at"]), (modified_at, modified_at))
        self.assertEqual(no_history["duration_seconds"], 0)

    def test_started_at_follows_harness_cycle_for_same_inputs(self):
        modified_at = datetime.datetime(2026, 5, 6, 7, 8, 9)
        for case_number, (started_day, history_times, expected) in enumerate(support.STARTED_AT_CASES):
            with self.subTest(started_day=started_day, history_times=history_times):
                harness = support.make_harness(self.fixture.root, name="표", folder_name=f"case-{case_number}")
                history = [(time, "-", "-", "시작", "./cycle", "-") for time in history_times]
                cycle = support.make_cycle(
                    harness, "case", options={"시작일": started_day}, history=history, record_modified_at=modified_at
                )
                value = snapshot.build_cycle(cycle, self.now, is_claude_running=is_claude_pid)
                self.assertEqual(value["started_at"], (expected or modified_at).isoformat(timespec="seconds"))

    def test_duration_is_never_negative(self):
        harness = support.make_harness(self.fixture.root, name="미래", folder_name="future")
        support.make_timed_cycle(harness, "future", self.now + timedelta(hours=1))
        value = snapshot.build_cycle(harness / "cycles" / "future", self.now, is_claude_running=is_claude_pid)
        self.assertEqual(value["duration_seconds"], 0)

    def test_cycles_are_newest_first_within_harness(self):
        names = [cycle["name"] for cycle in self.build_harness(self.fixture.penguin_a)["cycles"]]
        self.assertEqual(names, ["coupon", "done-a", "stopped-a", "no-history", "new-year"])

    def test_status_orders_each_harness_and_all_flag_is_not_needed_for_order(self):
        status = snapshot.build_status(self.fixture.paths, self.now, include_finished=False, source="local")
        self.assertEqual([[cycle["name"] for cycle in harness["cycles"]] for harness in status["harnesses"]],
                         [["coupon"], ["coupon"], ["bear-work"]])

    def test_sort_puts_null_started_at_last_and_breaks_ties_by_name(self):
        cycles = [
            {"name": "b", "started_at": None},
            {"name": "z", "started_at": "2026-12-03T10:00:00"},
            {"name": "a", "started_at": "2026-12-03T10:00:00"},
            {"name": "a-null", "started_at": None},
            {"name": "newest", "started_at": "2026-12-04T00:00:00"},
        ]
        names = [cycle["name"] for cycle in snapshot.sort_cycles_newest_first(cycles)]
        self.assertEqual(names, ["newest", "a", "z", "a-null", "b"])

    def test_labels_tell_same_named_harnesses_apart(self):
        status = snapshot.build_status(self.fixture.paths, self.now, include_finished=False, source="local")
        self.assertEqual(
            [harness["label"] for harness in status["harnesses"]],
            ["개발자 펭귄 (penguin-a)", "개발자 펭귄 (penguin-b)", "개발자 곰"],
        )

    def test_same_named_cycles_stay_in_their_harness(self):
        for harness, requirement in ((self.fixture.penguin_a, "쿠폰 정액 할인을 만든다."), (self.fixture.penguin_b, "다른 하네스의 쿠폰")):
            detail = snapshot.build_cycle_detail(
                str(harness), "coupon", self.now, label=snapshot.find_label(self.fixture.paths, str(harness)),
                is_claude_running=is_claude_pid,
            )
            self.assertEqual(detail["requirement"], requirement)
            self.assertEqual(detail["harness"]["path"], str(harness))
            self.assertEqual(detail["harness"]["label"], f"개발자 펭귄 ({harness.name})")

    def test_registered_harness_uses_label_of_registered_list(self):
        value = snapshot.build_registered_harness(
            self.fixture.paths, self.fixture.paths[1], self.now, is_claude_running=is_claude_pid
        )
        self.assertEqual(value["label"], "개발자 펭귄 (penguin-b)")
        self.assertEqual(sorted(cycle["name"] for cycle in value["cycles"]), ["coupon", "done-b"])


class MakeLabelsTest(unittest.TestCase):
    def test_unique_titles_are_kept(self):
        self.assertEqual(snapshot.make_labels(["/a/x", "/b/y"], ["개발자 펭귄", "개발자 곰"]), ["개발자 펭귄", "개발자 곰"])

    def test_same_title_uses_last_folder_name(self):
        self.assertEqual(
            snapshot.make_labels(["/a/x", "/b/y", "/c/z"], ["개발자 펭귄", "개발자 펭귄", "개발자 곰"]),
            ["개발자 펭귄 (x)", "개발자 펭귄 (y)", "개발자 곰"],
        )

    def test_same_title_and_folder_name_uses_full_path(self):
        self.assertEqual(
            snapshot.make_labels(["/a/work", "/b/work", "/c/other"], ["개발자 펭귄"] * 3),
            ["개발자 펭귄 (/a/work)", "개발자 펭귄 (/b/work)", "개발자 펭귄 (other)"],
        )

    def test_label_can_select_a_harness(self):
        with tempfile.TemporaryDirectory() as root:
            fixture = support.make_timeline_fixture(root)
            self.assertEqual(
                snapshot.find_harness_paths(fixture.paths, "개발자 펭귄 (penguin-b)"), [str(fixture.penguin_b)]
            )
            self.assertEqual(snapshot.find_harness_paths(fixture.paths, "곰"), [str(fixture.bear)])


class WorkSecondsTest(SnapshotTestCase):
    def setUp(self):
        super().setUp()
        snapshot.rotated_activity_cache.clear()

    def agent_pair(self, start_minutes: int, stop_minutes: int, agent_id: str = "a1") -> list:
        return [
            self.agent_entry("agent_start", start_minutes, agent_id),
            self.agent_entry("agent_stop", stop_minutes, agent_id),
        ]

    def agent_entry(self, event: str, minutes: int, agent_id: str = "a1") -> dict:
        moment = NOW - timedelta(hours=1) + timedelta(minutes=minutes)
        return support.activity_entry(moment, event, agent="design-agent", agent_id=agent_id, pid=CLAUDE_PID)

    def make_finished_cycle(self, **cycle_options):
        return support.make_cycle(self.harness, "coupon", position={"상태": "완료"}, **cycle_options)

    def test_agent_started_in_rotated_file_and_stopped_in_log(self):
        cycle = self.make_finished_cycle(
            activity=[self.agent_entry("agent_stop", 20)],
            rotated_activity={2: [self.agent_entry("agent_start", 5)]},
        )
        self.assertEqual(self.build_cycle(cycle)["work_seconds"], 15 * 60)

    def test_only_first_rotated_file_exists(self):
        cycle = self.make_finished_cycle(rotated_activity={1: self.agent_pair(0, 10)})
        self.assertEqual(self.build_cycle(cycle)["work_seconds"], 600)

    def test_without_any_activity_file_is_zero(self):
        cycle = self.make_finished_cycle()
        self.assertEqual(self.build_cycle(cycle)["work_seconds"], 0)

    def test_third_rotated_file_makes_it_null(self):
        cycle = self.make_finished_cycle(activity=[], rotated_activity={3: self.agent_pair(0, 10)})
        built = self.build_cycle(cycle)
        self.assertIsNone(built["work_seconds"])
        self.assertIsNone(built["error"])

    def test_unreadable_rotated_file_makes_it_null_without_error(self):
        cycle = self.make_finished_cycle(activity=self.agent_pair(0, 10))
        (cycle / "activity.log.1").mkdir()
        built = self.build_cycle(cycle)
        self.assertIsNone(built["work_seconds"])
        self.assertIsNone(built["error"])

    def test_unreadable_cycle_is_null(self):
        cycle = self.make_finished_cycle()
        (cycle / "activity.log").mkdir()
        built = self.build_cycle(cycle)
        self.assertIsNotNone(built["error"])
        self.assertIsNone(built["work_seconds"])
        self.assertIn("work_seconds", built)

    def test_duration_seconds_is_not_changed(self):
        cycle = self.make_finished_cycle(activity=self.agent_pair(0, 10))
        built = self.build_cycle(cycle)
        self.assertEqual(built["work_seconds"], 600)
        self.assertNotEqual(built["duration_seconds"], built["work_seconds"])


class RotatedActivityCacheTest(SnapshotTestCase):
    def setUp(self):
        super().setUp()
        snapshot.rotated_activity_cache.clear()

    def agent_entry(self, event: str, minutes: int, agent_id: str = "a1") -> dict:
        moment = NOW - timedelta(hours=1) + timedelta(minutes=minutes)
        return support.activity_entry(moment, event, agent="design-agent", agent_id=agent_id, pid=CLAUDE_PID)

    def build_counting_reads(self, cycle) -> tuple:
        """사이클 값과, 그 값을 만들며 돌린 파일을 읽은 횟수."""
        with mock.patch.object(
            harness_files, "read_rotated_activity", wraps=harness_files.read_rotated_activity
        ) as read_rotated:
            built = self.build_cycle(cycle)
        return built, read_rotated.call_count

    def make_cycle_for_state(self, state: str):
        return support.make_cycle(
            self.harness,
            f"coupon-{state}",
            position={"상태": state},
            activity=[self.agent_entry("agent_start", 30), self.agent_entry("agent_stop", 40)],
            rotated_activity={1: [self.agent_entry("agent_start", 0), self.agent_entry("agent_stop", 10, "a1")]},
        )

    def test_unchanged_rotated_files_are_read_once(self):
        for state in ("작성 중", "완료"):
            with self.subTest(state=state):
                cycle = self.make_cycle_for_state(state)
                first, first_reads = self.build_counting_reads(cycle)
                second, second_reads = self.build_counting_reads(cycle)
                self.assertEqual(first_reads, 1)
                self.assertEqual(second_reads, 0)
                self.assertEqual(first["work_seconds"], second["work_seconds"])
                self.assertEqual(second["work_seconds"], 20 * 60)

    def test_changing_only_activity_log_does_not_reread(self):
        cycle = self.make_cycle_for_state("작성 중")
        self.build_counting_reads(cycle)
        support.write_activity_file(
            cycle / "activity.log",
            [self.agent_entry("agent_start", 30), self.agent_entry("agent_stop", 50)],
        )
        built, reads = self.build_counting_reads(cycle)
        self.assertEqual(reads, 0)
        self.assertEqual(built["work_seconds"], 30 * 60)

    def test_replacing_first_rotated_file_rereads(self):
        cycle = self.make_cycle_for_state("완료")
        self.build_counting_reads(cycle)
        replacement = cycle / "replacement"
        support.write_activity_file(replacement, [self.agent_entry("agent_start", 0), self.agent_entry("agent_stop", 25)])
        replacement.rename(cycle / "activity.log.1")
        built, reads = self.build_counting_reads(cycle)
        self.assertEqual(reads, 1)
        self.assertEqual(built["work_seconds"], 35 * 60)

    def test_new_third_rotated_file_rereads_and_makes_null(self):
        cycle = self.make_cycle_for_state("완료")
        self.build_counting_reads(cycle)
        support.write_activity_file(cycle / "activity.log.3", [self.agent_entry("agent_start", 0, "z9")])
        built, reads = self.build_counting_reads(cycle)
        self.assertEqual(reads, 1)
        self.assertIsNone(built["work_seconds"])

    def test_read_error_is_not_cached(self):
        cycle = self.make_cycle_for_state("완료")
        (cycle / "activity.log.2").mkdir()
        self.assertIsNone(self.build_cycle(cycle)["work_seconds"])
        self.assertEqual(snapshot.rotated_activity_cache, {})

    def test_cached_entries_keep_only_calculation_keys(self):
        cycle = self.make_cycle_for_state("완료")
        entries, _ = snapshot.read_rotated_activity_cached(cycle)
        self.assertEqual(
            set(entries[0]), {"time", "event", "agent_id", "pid", "session_id"}
        )


class UnreadableTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fixture = support.make_timeline_fixture(temporary.name)
        self.now = self.fixture.NOW

    def build_status(self) -> dict:
        return snapshot.build_status(self.fixture.paths, self.now, include_finished=True, source="local", is_claude_running=is_claude_pid)

    def assert_only_cycle_has_error(self, status: dict, harness_index: int, cycle_name: str) -> None:
        for index, harness in enumerate(status["harnesses"]):
            self.assertIsNone(harness["error"])
            for cycle in harness["cycles"]:
                is_broken = index == harness_index and cycle["name"] == cycle_name
                self.assertEqual(cycle["error"] is not None, is_broken, f"{harness['label']} {cycle['name']}")

    def test_harness_folder_removed(self):
        shutil.rmtree(self.fixture.penguin_b)
        status = self.build_status()
        broken = status["harnesses"][1]
        self.assertIn("폴더가 없습니다", broken["error"])
        self.assertEqual(broken["cycles"], [])
        self.assertEqual(len(status["harnesses"][0]["cycles"]), 5)
        self.assertIsNone(status["harnesses"][2]["error"])

    def test_record_without_read_permission(self):
        if os.geteuid() == 0:
            self.skipTest("root는 읽기 권한과 상관없이 읽는다")
        record = self.fixture.penguin_a / "cycles" / "done-a" / "record.md"
        record.chmod(0)
        self.addCleanup(record.chmod, 0o644)
        status = self.build_status()
        self.assert_only_cycle_has_error(status, 0, "done-a")
        broken = [cycle for cycle in status["harnesses"][0]["cycles"] if cycle["name"] == "done-a"][0]
        self.assertTrue(broken["error"].startswith("읽을 수 없습니다"))
        self.assertEqual((broken["state"], broken["task"], broken["started_at"], broken["running_agents"]), ("-", "-", None, []))
        self.assertEqual(broken["progress"]["phase"], "-")

    def test_record_with_broken_content(self):
        record = self.fixture.penguin_a / "cycles" / "done-a" / "record.md"
        record.write_bytes(b"\xff\xfe\x00 broken \x80")
        status = self.build_status()
        self.assert_only_cycle_has_error(status, 0, "done-a")
        broken = [cycle for cycle in status["harnesses"][0]["cycles"] if cycle["name"] == "done-a"][0]
        self.assertEqual(broken["error"], "record.md에 현재 위치가 없습니다")

    def test_activity_log_is_a_folder(self):
        (self.fixture.penguin_b / "cycles" / "coupon" / "activity.log").mkdir()
        status = self.build_status()
        self.assert_only_cycle_has_error(status, 1, "coupon")
        same_name_other_harness = [c for c in status["harnesses"][0]["cycles"] if c["name"] == "coupon"][0]
        self.assertIsNone(same_name_other_harness["error"])

    def test_activity_log_without_read_permission(self):
        if os.geteuid() == 0:
            self.skipTest("root는 읽기 권한과 상관없이 읽는다")
        activity_log = self.fixture.penguin_a / "cycles" / "coupon" / "activity.log"
        activity_log.chmod(0)
        self.addCleanup(activity_log.chmod, 0o644)
        self.assert_only_cycle_has_error(self.build_status(), 0, "coupon")

    def test_detail_of_unreadable_cycle_keeps_error(self):
        (self.fixture.penguin_b / "cycles" / "coupon" / "activity.log").mkdir()
        detail = snapshot.build_cycle_detail(str(self.fixture.penguin_b), "coupon", self.now, is_claude_running=is_claude_pid)
        self.assertTrue(detail["error"].startswith("읽을 수 없습니다"))
        self.assertEqual((detail["history"], detail["recent_actions"]), ([], []))

    def test_missing_position_keeps_other_values(self):
        record = self.fixture.penguin_a / "cycles" / "coupon" / "record.md"
        text = record.read_text(encoding="utf-8").replace("## 현재 위치", "## 어딘가")
        record.write_text(text, encoding="utf-8")
        coupon = [c for c in self.build_status()["harnesses"][0]["cycles"] if c["name"] == "coupon"][0]
        self.assertEqual(coupon["error"], "record.md에 현재 위치가 없습니다")
        self.assertEqual(coupon["started_at"], "2026-12-03T15:40:00")
        self.assertEqual(coupon["state"], "-")


if __name__ == "__main__":
    unittest.main()
