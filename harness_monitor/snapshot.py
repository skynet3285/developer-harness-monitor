"""등록한 하네스들의 상태를 JSON으로 보낼 dict로 모은다.

CLI가 하네스 파일을 직접 읽을 때와 데몬이 API로 줄 때 같은 함수를 쓴다. 값의 형태는 README.md의
"웹 대시보드와 API" 절에 있다.
"""

import datetime
import os
from pathlib import Path
from typing import Callable, List, Optional

from harness_monitor import harness_files, processes

UNKNOWN_VALUE = "-"
DETAIL_HISTORY_COUNT = 10
DETAIL_RECENT_ACTION_COUNT = 10
RECORD_EVENT = "record"
RECORD_EVENT_TARGET = "record.md 수정"
UNNAMED_TITLE_PREFIX = "(이름 없음)"
ACTION_KEYS = ("time", "agent", "agent_id", "event", "tool", "target", "description")
REPORT_KEYS = ("time", "agent", "event", "report")


class NotFoundError(Exception):
    """지정한 하네스나 사이클이 없다. 메시지는 사람에게 보여 줄 한국어 설명이다."""


class AmbiguousError(Exception):
    """지정한 이름에 맞는 하네스가 둘 이상이다. 메시지는 사람에게 보여 줄 한국어 설명이다."""


def format_time(moment: datetime.datetime) -> str:
    return moment.isoformat(timespec="seconds")


def make_title(name: Optional[str], harness_path) -> str:
    if name:
        return f"개발자 {name}"
    return f"{UNNAMED_TITLE_PREFIX} {Path(harness_path).name}"


def find_last_activity(entries: List[dict], record_modified_at: Optional[datetime.datetime]) -> Optional[dict]:
    """activity.log의 마지막 항목과 record.md 수정 시각 중 늦은 것. 둘 다 없으면 None.

    `./cycle stop`처럼 훅을 거치지 않고 record.md만 바뀌는 경우를 잡으려고 record.md 수정 시각도 본다.
    """
    last_logged = None
    if entries:
        last_entry = entries[-1]
        last_logged = {
            "time": last_entry["time"],
            "agent": last_entry.get("agent"),
            "event": last_entry.get("event"),
            "tool": last_entry.get("tool"),
            "target": last_entry.get("target"),
            "detail": last_entry.get("detail"),
        }
    if record_modified_at is None:
        return last_logged
    record_time = record_modified_at.replace(microsecond=0)
    if last_logged is not None and datetime.datetime.fromisoformat(last_logged["time"]) >= record_time:
        return last_logged
    return {
        "time": format_time(record_time),
        "agent": None,
        "event": RECORD_EVENT,
        "tool": None,
        "target": RECORD_EVENT_TARGET,
        "detail": None,
    }


def measure_idle_seconds(last_activity: Optional[dict], now: datetime.datetime) -> Optional[int]:
    if last_activity is None:
        return None
    elapsed_seconds = (now - datetime.datetime.fromisoformat(last_activity["time"])).total_seconds()
    return max(int(elapsed_seconds), 0)


def position_value(position: dict, key: str) -> str:
    return position.get(key) or UNKNOWN_VALUE


def build_session(entries: List[dict], is_claude_running: Callable[[int], bool]) -> dict:
    """사이클 값의 `session`: 세션 상태와, 판단에 쓴 기록의 `pid`, `time`, `event`, `detail`, `session_id`.

    기록이 없으면 상태 말고는 모두 None이다. `pid`는 기록에 적힌 값이다(알 수 없음이면 None이거나 잘못된 값).
    """
    state, judged_entry = harness_files.find_session_state(entries, is_claude_running)
    judged_fields = judged_entry or {}
    return {
        "state": state,
        "pid": judged_fields.get("pid"),
        "time": judged_fields.get("time"),
        "event": judged_fields.get("event"),
        "detail": judged_fields.get("detail"),
        "session_id": judged_fields.get("session_id"),
    }


def make_action(entry: dict) -> dict:
    """`tool`, `blocked` 항목을 API 값(`ACTION_KEYS`)으로 바꾼다. 항목에 없는 필드는 None이다."""
    action = {key: entry.get(key) for key in ACTION_KEYS}
    if not isinstance(action["description"], str) or not action["description"].strip():
        action["description"] = None
    return action


def make_last_report(entries: List[dict]) -> Optional[dict]:
    """`report`가 있는 마지막 항목의 값(`REPORT_KEYS`). 없으면 None."""
    report_entry = harness_files.find_last_report(entries)
    if report_entry is None:
        return None
    return {key: report_entry.get(key) for key in REPORT_KEYS}


def build_cycle(
    cycle_path,
    now: datetime.datetime,
    *,
    is_claude_running: Callable[[int], bool] = processes.is_claude_running,
) -> dict:
    """사이클 하나의 값. 필드는 README.md의 "웹 대시보드와 API"에 있다.

    세션 상태는 사이클 상태(완료, 중지)와 상관없이 판단한다. `is_claude_running`은 테스트에서 바꿔 끼우는 자리다.
    """
    record = harness_files.read_record(cycle_path)
    position = record["position"]
    entries = harness_files.read_activity(cycle_path)
    state = position_value(position, harness_files.POSITION_STATE)
    is_finished = state in harness_files.FINISHED_STATES
    last_activity = find_last_activity(entries, harness_files.read_record_modified_at(cycle_path))
    idle_seconds = measure_idle_seconds(last_activity, now)
    running_agents = []
    current_action = None
    if not is_finished:
        last_tool_call = harness_files.find_last_tool_call(entries)
        current_action = make_action(last_tool_call) if last_tool_call else None
        running_agents = [
            {"agent": entry.get("agent"), "agent_id": entry.get("agent_id"), "since": entry["time"]}
            for entry in harness_files.find_running_agents(entries)
        ]
    return {
        "name": Path(cycle_path).name,
        "task": position_value(position, harness_files.POSITION_TASK),
        "stage": position_value(position, harness_files.POSITION_STAGE),
        "round": position_value(position, harness_files.POSITION_ROUND),
        "version": position_value(position, harness_files.POSITION_VERSION),
        "state": state,
        "feedback": harness_files.parse_feedback_counts(position.get(harness_files.POSITION_FEEDBACK)),
        "is_finished": is_finished,
        "running_agents": running_agents,
        "current_action": current_action,
        "last_report": make_last_report(entries),
        "last_activity": last_activity,
        "idle_seconds": idle_seconds,
        "session": build_session(entries, is_claude_running),
        "session_id": harness_files.read_session_id(cycle_path),
        "options": record["options"],
    }


def describe_folder_problem(harness_path) -> Optional[str]:
    folder = Path(harness_path)
    if not folder.exists():
        return "폴더가 없습니다"
    if not folder.is_dir():
        return "폴더가 아닙니다"
    return None


def build_harness(
    harness_path,
    now: datetime.datetime,
    include_finished: bool,
    *,
    is_claude_running: Callable[[int], bool] = processes.is_claude_running,
) -> dict:
    """하네스 하나의 값. 폴더를 읽지 못하면 `error`에 이유를 넣고 `cycles`는 빈 목록이다."""
    harness = {
        "path": str(harness_path),
        "name": None,
        "title": make_title(None, harness_path),
        "error": describe_folder_problem(harness_path),
        "cycles": [],
    }
    if harness["error"]:
        return harness
    try:
        name = harness_files.read_harness_name(harness_path)
        harness["name"] = name
        harness["title"] = make_title(name, harness_path)
        cycles = [
            build_cycle(
                harness_files.cycle_folder(harness_path, cycle_name), now, is_claude_running=is_claude_running
            )
            for cycle_name in harness_files.list_cycle_names(harness_path)
        ]
    except OSError as error:
        harness["error"] = f"읽을 수 없습니다: {error.strerror or error}"
        return harness
    if not include_finished:
        cycles = [cycle for cycle in cycles if not cycle["is_finished"]]
    harness["cycles"] = cycles
    return harness


def build_status(
    harness_paths: List[str],
    now: datetime.datetime,
    include_finished: bool,
    source: str,
    *,
    is_claude_running: Callable[[int], bool] = processes.is_claude_running,
) -> dict:
    """전체 값(`/api/status`, `ps --json`). `source`는 "daemon" 또는 "local"이다."""
    harnesses = [build_harness(path, now, include_finished, is_claude_running=is_claude_running) for path in harness_paths]
    return {
        "generated_at": format_time(now),
        "source": source,
        "include_finished": include_finished,
        "harnesses": harnesses,
    }


def build_cycle_detail(
    harness_path,
    cycle_name: str,
    now: datetime.datetime,
    *,
    is_claude_running: Callable[[int], bool] = processes.is_claude_running,
) -> dict:
    """사이클 자세히(`/api/cycle`). 사이클 값에 `harness`, `requirement`, `history`, `recent_actions`를 더한다.

    예외: 사이클이 없으면 NotFoundError.
    """
    if cycle_name not in harness_files.list_cycle_names(harness_path):
        raise NotFoundError(f"사이클이 없습니다: {cycle_name}")
    cycle_path = harness_files.cycle_folder(harness_path, cycle_name)
    detail = build_cycle(cycle_path, now, is_claude_running=is_claude_running)
    entries = harness_files.read_activity(cycle_path)
    detail["harness"] = {
        "path": str(harness_path),
        "title": make_title(harness_files.read_harness_name(harness_path), harness_path),
    }
    detail["requirement"] = harness_files.read_requirement_line(cycle_path)
    detail["history"] = harness_files.read_record(cycle_path)["history"][-DETAIL_HISTORY_COUNT:]
    detail["recent_actions"] = [
        make_action(entry) for entry in harness_files.find_recent_tool_events(entries, DETAIL_RECENT_ACTION_COUNT)
    ]
    return detail


def to_absolute_path(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path))


def find_harness_paths(registered_paths: List[str], spec: str) -> List[str]:
    """등록한 경로 중 `spec`과 맞는 것. `spec`은 경로, 하네스 이름(`펭귄`), `title`(`개발자 펭귄`) 중 하나다."""
    spec_path = to_absolute_path(spec)
    matches = []
    for path in registered_paths:
        try:
            name = harness_files.read_harness_name(path)
        except OSError:
            name = None
        names = {make_title(name, path)}
        if name:
            names.add(name)
        if to_absolute_path(path) == spec_path or spec in names:
            matches.append(path)
    return matches


def select_harness_path(registered_paths: List[str], spec: str) -> str:
    """`spec`에 맞는 하네스 경로 하나.

    예외: 맞는 것이 없으면 NotFoundError, 둘 이상이면 AmbiguousError.
    """
    matches = find_harness_paths(registered_paths, spec)
    if not matches:
        raise NotFoundError(f"등록한 하네스 중에 없습니다: {spec}")
    if len(matches) > 1:
        raise AmbiguousError(f"하네스 지정이 모호합니다: {spec} ({', '.join(matches)}). 경로로 지정합니다.")
    return matches[0]
