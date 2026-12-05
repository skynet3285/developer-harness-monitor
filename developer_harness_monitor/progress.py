"""사이클의 사이클 단계와 세부를 record.md의 현재 위치와 이력으로 정한다.

규칙은 하네스 `docs/용어와 단위 정의.md`의 "사이클 표시"를 따르고, 하네스 `cycle`의 `describe_progress()`와 같은
결과를 낸다. 세부는 `[회차 ›] [작업 단계 ›] [버전 ›] 지금 하는 일` 문법으로 쓴다.
"""

import re
from typing import Dict, List, Optional

from developer_harness_monitor import harness_files

PHASE_REQUIREMENT = "요구사항 정의"
PHASE_DESIGN = "설계"
PHASE_EXECUTION = "실행"
PHASE_DONE = "완료"
PHASE_STOPPED = "중지"
# 사이클 단계 줄에 그리는 순서. 중지는 사이클 단계 줄의 칸이 아니라 멈춘 칸의 표시다.
PHASE_STEPS = (PHASE_REQUIREMENT, PHASE_DESIGN, PHASE_EXECUTION, PHASE_DONE)

UNKNOWN_VALUE = "-"
SEGMENT_SEPARATOR = " › "
# 설계 작업의 한 회차에 줄 수 있는 피드백. 누가 준 피드백이든 함께 센다. 실행 작업에는 상한이 없다.
FEEDBACK_LIMIT_PER_ROUND = 5

# record.md "현재 위치"의 작업, 작업 단계, 진행 값
TASK_DESIGN = "설계"
TASK_EXECUTION = "실행"
STAGE_PLANNING = "계획"
STAGE_IMPLEMENTATION = "구현"
STAGE_WRAP_UP = "마무리"
STATE_PREPARING = "준비"
STATE_DONE = "완료"
STATE_STOPPED = "중지"

# record.md 이력의 "일" 값
ACTION_APPROVAL = "승인"
ACTION_BACKTRACK = "되돌림"
ACTION_COMMIT = "커밋"
ACTION_PUSH = "push"
ACTION_PR = "PR"
ACTION_STOP = "중지"
WRAP_UP_ACTIONS = (ACTION_COMMIT, ACTION_PUSH, ACTION_PR)
# 완료한 사이클의 세부. 이력에 있는 것 중 가장 뒤의 순서를 쓴다.
OUTCOME_ACTIONS_LAST_FIRST = (ACTION_PR, ACTION_PUSH, ACTION_COMMIT)
OUTCOME_NO_CHANGE = "변경 없음"

# 세부의 마지막 칸(지금 하는 일). 진행 값이 다른 형식("검토 대기", "사람 대기")으로 적힌 record.md도
# 같은 뜻으로 읽는다.
NOW_BY_STATE = {
    STATE_PREPARING: "준비 중",
    "작성 중": "작성 중",
    "검토 중": "검토 중",
    "응답 대기": "검토 기다리는 중",
    "검토 대기": "검토 중",
    "사람 대기": "검토 기다리는 중",
}
NOW_COMMITTING = "커밋 중"
NOW_WAITING_APPROVAL = "승인 기다리는 중"
NOW_WAITING_DECISION = "결정 기다리는 중"
NOW_STOPPED = "중지"

# record.md의 버전: "v2", 또는 산출물 파일 이름처럼 회차를 붙인 "r1-v2"
VERSION_PATTERN = re.compile(r"(?:r\d+-)?v(\d+)")
FIRST_DRAFT = "초안"
FIRST_ROUND = 1

STEP_DONE_MARK = "✓"
STEP_CURRENT_MARK = "●"
STEP_STOPPED_MARK = "✕"
STEP_SEPARATOR = " ─ "


def find_last_work_row(history: List[Dict[str, str]]) -> Optional[Dict[str, str]]:
    """이력에서 `./cycle stop`이 적은 중지 줄을 뺀 마지막 줄. 멈추기 직전에 무엇을 하고 있었는지 본다."""
    work_rows = [row for row in history if row.get("action") != ACTION_STOP]
    return work_rows[-1] if work_rows else None


def is_backtrack_pending(last_row: Optional[Dict[str, str]]) -> bool:
    """되돌림 보고서를 쓰고 다음 방향의 결정을 기다리는 중이다."""
    return last_row is not None and last_row.get("action") == ACTION_BACKTRACK


def is_wrapping_up(task: str, last_row: Optional[Dict[str, str]]) -> bool:
    """결과물이 승인되어 커밋, push, PR을 하는 중이다."""
    if task != TASK_EXECUTION or last_row is None:
        return False
    action = last_row.get("action")
    is_result_approved = action == ACTION_APPROVAL and last_row.get("task") == TASK_EXECUTION
    return is_result_approved or action in WRAP_UP_ACTIONS


def find_reached_phase(position: Dict[str, str], last_row: Optional[Dict[str, str]]) -> str:
    """사이클 단계 줄에서 사이클이 와 있는 칸. 완료와 중지는 따지지 않고 현재 위치만으로 정한다.

    작업을 시작하기 전이면 요구사항 정의다. 준비하다가 중지한 사이클도 여기서 멈춘 것으로 본다.
    """
    task = position.get(harness_files.POSITION_TASK, UNKNOWN_VALUE)
    state = position.get(harness_files.POSITION_STATE, UNKNOWN_VALUE)
    is_stopped_before_task = task == UNKNOWN_VALUE and state == STATE_STOPPED
    if state == STATE_PREPARING or is_stopped_before_task:
        return PHASE_REQUIREMENT
    if task == TASK_DESIGN:
        # 설계 작업에서 되돌리면 요구사항 재검토다.
        return PHASE_REQUIREMENT if is_backtrack_pending(last_row) else PHASE_DESIGN
    if task == TASK_EXECUTION:
        return PHASE_EXECUTION
    return UNKNOWN_VALUE


def describe_round(round_text: str) -> Optional[str]:
    """`2회차`. 1회차이거나 숫자가 아니면 None."""
    if not round_text.isdigit() or int(round_text) <= FIRST_ROUND:
        return None
    return f"{round_text}회차"


def describe_version(version_text: str) -> Optional[str]:
    """`v1` → `초안`, `v3`과 `r2-v3` → `2차 수정`. 값이 없으면 None, 형식이 다르면 그대로. 회차(`r2-`)는 쓰지 않는다."""
    if version_text in ("", UNKNOWN_VALUE):
        return None
    match = VERSION_PATTERN.fullmatch(version_text)
    if not match or int(match.group(1)) < 1:
        return version_text
    revision_count = int(match.group(1)) - 1
    return FIRST_DRAFT if revision_count == 0 else f"{revision_count}차 수정"


def build_place_segments(position: Dict[str, str], reached_phase: str, last_row: Optional[Dict[str, str]]) -> List[str]:
    """세부의 앞쪽 칸: 회차, 작업 단계, 버전 중 해당하는 것. 순서는 언제나 회차 › 작업 단계 › 버전이다."""
    segments = []
    round_segment = describe_round(position.get(harness_files.POSITION_ROUND, UNKNOWN_VALUE))
    if round_segment:
        segments.append(round_segment)
    if reached_phase not in (PHASE_DESIGN, PHASE_EXECUTION):
        return segments

    task = position.get(harness_files.POSITION_TASK, UNKNOWN_VALUE)
    stage = position.get(harness_files.POSITION_STAGE, UNKNOWN_VALUE)
    if is_wrapping_up(task, last_row):
        return segments + [STAGE_WRAP_UP]
    if reached_phase == PHASE_EXECUTION and stage in (STAGE_PLANNING, STAGE_IMPLEMENTATION):
        segments.append(stage)
    # 계획 단계는 피드백 반복이 없어 버전이 없다. 되돌림을 결정하는 동안에는 고쳐 가는 산출물이 없다.
    has_versions = reached_phase == PHASE_DESIGN or stage == STAGE_IMPLEMENTATION
    if has_versions and not is_backtrack_pending(last_row):
        version_segment = describe_version(position.get(harness_files.POSITION_VERSION, UNKNOWN_VALUE))
        if version_segment:
            segments.append(version_segment)
    return segments


def describe_now(position: Dict[str, str], last_row: Optional[Dict[str, str]]) -> str:
    """세부의 마지막 칸: 지금 하는 일."""
    if is_backtrack_pending(last_row):
        return NOW_WAITING_DECISION
    if is_wrapping_up(position.get(harness_files.POSITION_TASK, UNKNOWN_VALUE), last_row):
        return NOW_COMMITTING if last_row["action"] == ACTION_APPROVAL else NOW_WAITING_APPROVAL
    state = position.get(harness_files.POSITION_STATE, UNKNOWN_VALUE)
    return NOW_BY_STATE.get(state, state)


def describe_outcome(history: List[Dict[str, str]]) -> str:
    """완료한 사이클의 세부: 이력에 남은 커밋, push, PR 중 가장 뒤의 순서. 하나도 없으면 `변경 없음`."""
    actions = {row.get("action") for row in history}
    for action in OUTCOME_ACTIONS_LAST_FIRST:
        if action in actions:
            return action
    return OUTCOME_NO_CHANGE


def describe_feedback_left(feedback_count: Optional[int]) -> Optional[str]:
    """`1번 남음`. 이 회차에 받은 피드백이 없으면 None."""
    if not feedback_count:
        return None
    return f"{max(FEEDBACK_LIMIT_PER_ROUND - feedback_count, 0)}번 남음"


def is_near_feedback_limit(feedback_count: Optional[int]) -> bool:
    """피드백이 피드백 상한까지 1번 이하로 남았다."""
    return feedback_count is not None and feedback_count >= FEEDBACK_LIMIT_PER_ROUND - 1


def make_unknown_progress() -> dict:
    return {
        "phase": UNKNOWN_VALUE,
        "detail": UNKNOWN_VALUE,
        "reached_phase": UNKNOWN_VALUE,
        "feedback_left": None,
        "is_near_feedback_limit": False,
    }


def describe_progress(position: Dict[str, str], history: List[Dict[str, str]]) -> dict:
    """사이클 하나의 사이클 단계와 세부. 필드는 README.md의 "웹 대시보드와 API"에 있다.

    `position`은 record.md "현재 위치"의 `{키: 값}`, `history`는 `harness_files.read_history()`의 줄이다.
    """
    state = position.get(harness_files.POSITION_STATE, UNKNOWN_VALUE)
    if state == STATE_DONE:
        return {
            "phase": PHASE_DONE,
            "detail": describe_outcome(history),
            "reached_phase": PHASE_DONE,
            "feedback_left": None,
            "is_near_feedback_limit": False,
        }

    last_row = find_last_work_row(history)
    reached_phase = find_reached_phase(position, last_row)
    if reached_phase == UNKNOWN_VALUE:
        return make_unknown_progress()
    segments = build_place_segments(position, reached_phase, last_row)
    if state == STATE_STOPPED:
        return {
            "phase": PHASE_STOPPED,
            "detail": SEGMENT_SEPARATOR.join(segments + [NOW_STOPPED]),
            "reached_phase": reached_phase,
            "feedback_left": None,
            "is_near_feedback_limit": False,
        }
    # 피드백 상한은 설계 작업에만 있고, 설계안을 피드백으로 고쳐 가는 동안만 보여 준다.
    # 되돌림 결정을 기다리면 끝난 이야기다.
    is_feedback_limited = (
        position.get(harness_files.POSITION_TASK) == TASK_DESIGN and not is_backtrack_pending(last_row)
    )
    feedback_count = (
        harness_files.parse_feedback_count(position.get(harness_files.POSITION_FEEDBACK)) if is_feedback_limited else None
    )
    return {
        "phase": reached_phase,
        "detail": SEGMENT_SEPARATOR.join(segments + [describe_now(position, last_row)]),
        "reached_phase": reached_phase,
        "feedback_left": describe_feedback_left(feedback_count),
        "is_near_feedback_limit": is_near_feedback_limit(feedback_count),
    }


def describe_steps(progress: dict) -> str:
    """사이클 단계 줄. `요구사항 정의 ✓ ─ 설계 ✓ ─ 실행 ● ─ 완료`. 중지한 칸에는 `✕`를 붙인다. 모르면 `-`."""
    reached_phase = progress["reached_phase"]
    if reached_phase not in PHASE_STEPS:
        return UNKNOWN_VALUE
    reached_index = PHASE_STEPS.index(reached_phase)
    is_finished = progress["phase"] == PHASE_DONE
    current_mark = STEP_STOPPED_MARK if progress["phase"] == PHASE_STOPPED else STEP_CURRENT_MARK
    steps = []
    for index, phase in enumerate(PHASE_STEPS):
        if index < reached_index or is_finished:
            steps.append(f"{phase} {STEP_DONE_MARK}")
        elif index == reached_index:
            steps.append(f"{phase} {current_mark}")
        else:
            steps.append(phase)
    return STEP_SEPARATOR.join(steps)
