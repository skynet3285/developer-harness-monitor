import unittest

from developer_harness_monitor.progress import describe_progress, describe_steps, describe_version


def make_position(task="설계", stage="-", round_number="1", version="v1", feedback="0", state="작성 중"):
    return {"작업": task, "작업 단계": stage, "회차": round_number, "버전": version, "피드백": feedback, "진행": state}


def make_history(*rows):
    """(작업, 일) 쌍으로 이력 줄을 만든다."""
    return [
        {"time": "12-03 10:00", "task": task, "version": "-", "action": action, "actor": "개발자", "content": "-"}
        for task, action in rows
    ]


def phase_and_detail(position, history=()):
    progress = describe_progress(position, list(history))
    return progress["phase"], progress["detail"]


class DescribeVersionTest(unittest.TestCase):
    def test_first_version_is_draft(self):
        self.assertEqual(describe_version("v1"), "초안")

    def test_later_versions_count_revisions(self):
        self.assertEqual(describe_version("v2"), "1차 수정")
        self.assertEqual(describe_version("v4"), "3차 수정")

    def test_file_style_version_drops_round(self):
        self.assertEqual(describe_version("r2-v3"), "2차 수정")

    def test_missing_and_unknown_values(self):
        self.assertIsNone(describe_version("-"))
        self.assertIsNone(describe_version(""))
        self.assertEqual(describe_version("초판"), "초판")


class RequirementPhaseTest(unittest.TestCase):
    def test_preparing(self):
        position = make_position(task="-", round_number="-", version="-", state="준비")
        self.assertEqual(phase_and_detail(position), ("요구사항 정의", "준비 중"))

    def test_backtrack_from_design_waits_for_decision(self):
        history = make_history(("설계", "피드백"), ("설계", "되돌림"))
        self.assertEqual(phase_and_detail(make_position(version="v6", state="응답 대기"), history), ("요구사항 정의", "결정 기다리는 중"))


class DesignPhaseTest(unittest.TestCase):
    def test_draft_and_review(self):
        self.assertEqual(phase_and_detail(make_position()), ("설계", "초안 › 작성 중"))
        self.assertEqual(phase_and_detail(make_position(state="검토 중")), ("설계", "초안 › 검토 중"))

    def test_revision(self):
        self.assertEqual(phase_and_detail(make_position(version="v2")), ("설계", "1차 수정 › 작성 중"))

    def test_later_round_waits_for_review(self):
        position = make_position(round_number="2", version="v4", state="응답 대기")
        self.assertEqual(phase_and_detail(position), ("설계", "2회차 › 3차 수정 › 검토 기다리는 중"))

    def test_old_state_names_read_the_same(self):
        """상태 이름이 다른 형식("검토 대기", "사람 대기")으로 적힌 record.md도 같은 세부를 보인다."""
        self.assertEqual(phase_and_detail(make_position(state="검토 대기")), ("설계", "초안 › 검토 중"))
        self.assertEqual(phase_and_detail(make_position(state="사람 대기")), ("설계", "초안 › 검토 기다리는 중"))


class ExecutionPhaseTest(unittest.TestCase):
    def test_planning_has_no_version(self):
        position = make_position(task="실행", stage="계획")
        self.assertEqual(phase_and_detail(position, make_history(("설계", "승인"))), ("실행", "계획 › 작성 중"))

    def test_implementation(self):
        position = make_position(task="실행", stage="구현", version="v3", state="검토 중")
        self.assertEqual(phase_and_detail(position), ("실행", "구현 › 2차 수정 › 검토 중"))

    def test_backtrack_from_execution_waits_for_decision(self):
        position = make_position(task="실행", stage="구현", version="v6", state="응답 대기")
        history = make_history(("실행", "피드백"), ("실행", "되돌림"))
        self.assertEqual(phase_and_detail(position, history), ("실행", "구현 › 결정 기다리는 중"))

    def test_wrap_up_commits_after_result_approval(self):
        position = make_position(task="실행", stage="구현", version="v2", state="검토 중")
        self.assertEqual(phase_and_detail(position, make_history(("실행", "승인"))), ("실행", "마무리 › 커밋 중"))

    def test_wrap_up_waits_for_push_approval(self):
        position = make_position(task="실행", stage="구현", version="v2", state="응답 대기")
        history = make_history(("실행", "승인"), ("실행", "커밋"))
        self.assertEqual(phase_and_detail(position, history), ("실행", "마무리 › 승인 기다리는 중"))


class FinishedTest(unittest.TestCase):
    def test_done_shows_last_outcome(self):
        history = make_history(("실행", "승인"), ("실행", "커밋"), ("실행", "push"))
        self.assertEqual(phase_and_detail(make_position(task="실행", stage="구현", state="완료"), history), ("완료", "push"))

    def test_done_without_change(self):
        position = make_position(task="실행", stage="구현", state="완료")
        self.assertEqual(phase_and_detail(position, make_history(("실행", "승인"))), ("완료", "변경 없음"))

    def test_stopped_keeps_place(self):
        position = make_position(task="실행", stage="구현", version="v2", state="중지")
        history = make_history(("실행", "피드백"), ("실행", "중지"), ("-", "중지"))
        self.assertEqual(phase_and_detail(position, history), ("중지", "구현 › 1차 수정 › 중지"))


class FeedbackTest(unittest.TestCase):
    def test_feedback_left(self):
        progress = describe_progress(make_position(feedback="1"), [])
        self.assertEqual(progress["feedback_left"], "4번 남음")
        self.assertFalse(progress["is_near_feedback_limit"])

    def test_no_feedback_shows_nothing(self):
        self.assertIsNone(describe_progress(make_position(), [])["feedback_left"])

    def test_near_limit(self):
        near = describe_progress(make_position(feedback="4"), [])
        self.assertEqual(near["feedback_left"], "1번 남음")
        self.assertTrue(near["is_near_feedback_limit"])
        used_up = describe_progress(make_position(feedback="5"), [])
        self.assertEqual(used_up["feedback_left"], "0번 남음")
        self.assertTrue(used_up["is_near_feedback_limit"])

    def test_split_feedback_is_added_up(self):
        """피드백을 두 쪽으로 나눠 적은 형식("개발자 2, 사람 2")은 합친 수로 센다."""
        progress = describe_progress(make_position(feedback="개발자 2, 사람 2"), [])
        self.assertEqual(progress["feedback_left"], "1번 남음")
        self.assertTrue(progress["is_near_feedback_limit"])

    def test_no_warning_after_iteration_ends(self):
        wrap_up = make_position(task="실행", stage="구현", feedback="5", state="응답 대기")
        backtrack = make_position(version="v6", feedback="5", state="응답 대기")
        for position, history in ((wrap_up, make_history(("실행", "커밋"))), (backtrack, make_history(("설계", "되돌림")))):
            progress = describe_progress(position, history)
            self.assertIsNone(progress["feedback_left"])
            self.assertFalse(progress["is_near_feedback_limit"])

    def test_execution_has_no_limit(self):
        position = make_position(task="실행", stage="구현", version="v8", feedback="7")
        progress = describe_progress(position, [])
        self.assertIsNone(progress["feedback_left"])
        self.assertFalse(progress["is_near_feedback_limit"])

    def test_finished_cycle_has_no_warning(self):
        progress = describe_progress(make_position(feedback="5", state="완료"), [])
        self.assertIsNone(progress["feedback_left"])
        self.assertFalse(progress["is_near_feedback_limit"])


class UnknownTest(unittest.TestCase):
    def test_missing_position(self):
        progress = describe_progress({}, [])
        self.assertEqual((progress["phase"], progress["detail"], progress["reached_phase"]), ("-", "-", "-"))
        self.assertEqual(describe_steps(progress), "-")


class DescribeStepsTest(unittest.TestCase):
    def test_current_phase(self):
        progress = describe_progress(make_position(task="실행", stage="구현"), [])
        self.assertEqual(describe_steps(progress), "요구사항 정의 ✓ ─ 설계 ✓ ─ 실행 ● ─ 완료")

    def test_done(self):
        progress = describe_progress(make_position(state="완료"), [])
        self.assertEqual(describe_steps(progress), "요구사항 정의 ✓ ─ 설계 ✓ ─ 실행 ✓ ─ 완료 ✓")

    def test_stopped(self):
        progress = describe_progress(make_position(state="중지"), [])
        self.assertEqual(describe_steps(progress), "요구사항 정의 ✓ ─ 설계 ✕ ─ 실행 ─ 완료")

    def test_stopped_while_preparing(self):
        """작업을 시작하기 전에 중지한 사이클은 요구사항 정의에서 멈춘 것으로 보인다."""
        position = make_position(task="-", round_number="-", version="-", state="중지")
        progress = describe_progress(position, make_history(("-", "시작"), ("-", "중지")))
        self.assertEqual((progress["phase"], progress["detail"]), ("중지", "중지"))
        self.assertEqual(describe_steps(progress), "요구사항 정의 ✕ ─ 설계 ─ 실행 ─ 완료")


if __name__ == "__main__":
    unittest.main()
