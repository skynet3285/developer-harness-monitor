"""등록한 하네스들의 상태를 JSON으로 보낼 dict로 모은다.

CLI가 하네스 파일을 직접 읽을 때와 데몬이 API로 줄 때 같은 함수를 쓴다. 값의 형태는 README.md의
"웹 대시보드와 API" 절에 있다.
"""

import datetime
import os
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from developer_harness_monitor import harness_files, processes, progress

UNKNOWN_VALUE = "-"
DETAIL_HISTORY_COUNT = 10
DETAIL_RECENT_ACTION_COUNT = 10
RECORD_EVENT = "record"
RECORD_EVENT_TARGET = "record.md 수정"
UNNAMED_TITLE_PREFIX = "(이름 없음)"
UNREADABLE_PREFIX = "읽을 수 없습니다"
MISSING_POSITION_ERROR = "record.md에 현재 위치가 없습니다"
ACTION_KEYS = ("time", "agent", "agent_id", "event", "tool", "target", "description")
REPORT_KEYS = ("time", "agent", "event", "report")
WORK_ENTRY_KEYS = ("time", "event", "agent_id", "pid", "session_id")

# 돌린 파일(activity.log.1~.3)의 해석 결과: {사이클 경로: (서명, 작업 시간 계산에 쓰는 항목, .3 있음)}.
# 돌린 파일은 훅이 돌릴 때만 바뀌므로 서명이 같으면 다시 읽지 않는다. 데몬과 웹 서버의 요청 스레드가 함께 쓴다.
rotated_activity_cache: Dict[str, Tuple[tuple, List[dict], bool]] = {}
rotated_activity_cache_lock = threading.Lock()


class NotFoundError(Exception):
    """지정한 하네스나 사이클이 없다. 메시지는 화면에 보여 줄 한국어 설명이다."""


class AmbiguousError(Exception):
    """지정한 이름에 맞는 하네스가 둘 이상이다. 메시지는 화면에 보여 줄 한국어 설명이다."""


def format_time(moment: datetime.datetime) -> str:
    return moment.isoformat(timespec="seconds")


def make_title(name: Optional[str], harness_path) -> str:
    if name:
        return f"개발자 {name}"
    return f"{UNNAMED_TITLE_PREFIX} {Path(harness_path).name}"


def make_labels(harness_paths: List[str], titles: List[str]) -> List[str]:
    """하네스마다 서로 구분되는 이름(`label`)을 만든다. `titles[i]`는 `harness_paths[i]`의 `title`이다.

    `title`이 하나뿐이면 `title`, 겹치면 `title (경로의 마지막 부분)`, 그것도 겹치면 `title (전체 경로)`다.
    """
    paths_by_title = {}
    for path, title in zip(harness_paths, titles):
        paths_by_title.setdefault(title, []).append(path)
    labels = []
    for path, title in zip(harness_paths, titles):
        paths_with_title = paths_by_title[title]
        if len(paths_with_title) == 1:
            labels.append(title)
            continue
        folder_names = [Path(other).name for other in paths_with_title]
        if folder_names.count(Path(path).name) == 1:
            labels.append(f"{title} ({Path(path).name})")
        else:
            labels.append(f"{title} ({path})")
    return labels


def read_name_or_none(harness_path) -> Optional[str]:
    """하네스 이름. 이름이 없거나 읽지 못하면 None."""
    try:
        return harness_files.read_harness_name(harness_path)
    except OSError:
        return None


def read_title(harness_path) -> str:
    """등록한 하네스의 `title`. 이름을 읽지 못하면 이름 없는 하네스의 `title`이다."""
    return make_title(read_name_or_none(harness_path), harness_path)


def find_label(registered_paths: List[str], harness_path: str) -> str:
    """등록한 하네스 전체 사이에서 `harness_path`의 `label`."""
    labels = make_labels(registered_paths, [read_title(path) for path in registered_paths])
    if harness_path in registered_paths:
        return labels[registered_paths.index(harness_path)]
    return read_title(harness_path)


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


def build_cycle_status(entries: List[dict], is_claude_running: Callable[[int], bool]) -> dict:
    """사이클 값의 `cycle_status`: 사이클 상태와, 판단에 쓴 기록의 `pid`, `time`, `event`, `detail`, `session_id`.

    기록이 없으면 `state` 말고는 모두 None이다. `pid`는 기록에 적힌 값이다(알 수 없음이면 None이거나 잘못된 값).
    """
    state, judged_entry = harness_files.find_cycle_status(entries, is_claude_running)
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


def describe_read_error(error: Exception) -> str:
    return f"{UNREADABLE_PREFIX}: {getattr(error, 'strerror', None) or error}"


def measure_times(
    started_at_in_record: Optional[datetime.datetime],
    history: List[dict],
    is_finished: bool,
    record_modified_at: Optional[datetime.datetime],
    now: datetime.datetime,
) -> dict:
    """사이클 값의 `started_at`, `ended_at`, `duration_seconds`.

    시작 시각은 record.md에서 읽은 값, 없으면 record.md 수정 시각이다. 끝 시각은 끝난 사이클에만 구하며
    이력 마지막 줄의 시각, 없으면 record.md 수정 시각이다.
    """
    modified_at = record_modified_at.replace(microsecond=0) if record_modified_at else None
    started_at = started_at_in_record or modified_at
    ended_at = None
    if is_finished:
        if started_at_in_record is not None:
            ended_at = harness_files.read_ended_at(history, started_at_in_record)
        ended_at = ended_at or modified_at
    duration_seconds = None
    finish_moment = ended_at if is_finished else now
    if started_at is not None and finish_moment is not None:
        duration_seconds = max(int((finish_moment - started_at).total_seconds()), 0)
    return {
        "started_at": format_time(started_at) if started_at else None,
        "ended_at": format_time(ended_at) if ended_at else None,
        "duration_seconds": duration_seconds,
    }


def keep_work_entry_keys(entries: List[dict]) -> List[dict]:
    """작업 시간 계산에 쓰는 항목(`agent_id`가 있는 기록과 `session_end`)만 필요한 키로 줄인다."""
    kept_entries = []
    for entry in entries:
        agent_id = entry.get("agent_id")
        is_agent_entry = isinstance(agent_id, str) and bool(agent_id)
        if is_agent_entry or entry.get("event") == harness_files.EVENT_SESSION_END:
            kept_entries.append({key: entry.get(key) for key in WORK_ENTRY_KEYS})
    return kept_entries


def read_rotated_activity_cached(cycle_path) -> Tuple[List[dict], bool]:
    """`harness_files.read_rotated_activity`의 결과를 돌린 파일의 서명이 같은 동안 재사용한다.

    돌려주는 항목은 작업 시간 계산에 쓰는 키(`WORK_ENTRY_KEYS`)만 가진다.
    예외: 돌린 파일을 읽지 못하면 `OSError`. 이때는 저장하지 않는다.
    """
    cache_key = str(cycle_path)
    signature = harness_files.rotated_activity_signature(cycle_path)
    with rotated_activity_cache_lock:
        cached = rotated_activity_cache.get(cache_key)
    if cached is not None and cached[0] == signature:
        return cached[1], cached[2]
    entries, has_third_file = harness_files.read_rotated_activity(cycle_path)
    kept_entries = keep_work_entry_keys(entries)
    with rotated_activity_cache_lock:
        rotated_activity_cache[cache_key] = (signature, kept_entries, has_third_file)
    return kept_entries, has_third_file


def measure_cycle_work_seconds(
    cycle_path,
    entries: List[dict],
    is_finished: bool,
    now: datetime.datetime,
    is_claude_running: Callable[[int], bool],
) -> Optional[int]:
    """사이클 값의 `work_seconds`. `entries`는 activity.log의 항목이다. 돌린 파일을 읽지 못하면 None."""
    try:
        rotated_entries, has_third_file = read_rotated_activity_cached(cycle_path)
    except OSError:
        return None
    return harness_files.measure_work_seconds(
        rotated_entries + entries, has_third_file, is_finished, now, is_claude_running
    )


def make_unreadable_cycle(cycle_path, error: str) -> dict:
    """읽지 못한 사이클의 값. 이름과 `error` 말고는 `-`, `null`, 빈 값이다."""
    return {
        "name": Path(cycle_path).name,
        "task": UNKNOWN_VALUE,
        "stage": UNKNOWN_VALUE,
        "round": UNKNOWN_VALUE,
        "version": UNKNOWN_VALUE,
        "state": UNKNOWN_VALUE,
        "feedback": None,
        "progress": progress.make_unknown_progress(),
        "is_finished": False,
        "started_at": None,
        "ended_at": None,
        "duration_seconds": None,
        "work_seconds": None,
        "requirement": None,
        "error": error,
        "running_agents": [],
        "current_action": None,
        "last_report": None,
        "last_activity": None,
        "idle_seconds": None,
        "cycle_status": {
            "state": UNKNOWN_VALUE,
            "pid": None,
            "time": None,
            "event": None,
            "detail": None,
            "session_id": None,
        },
        "conversation_id": None,
        "options": {},
    }


def read_cycle(cycle_path, now: datetime.datetime, is_claude_running: Callable[[int], bool]) -> dict:
    record = harness_files.read_record(cycle_path)
    position = record["position"]
    entries = harness_files.read_activity(cycle_path)
    state = position_value(position, harness_files.POSITION_STATE)
    is_finished = state in harness_files.FINISHED_STATES
    record_modified_at = harness_files.read_record_modified_at(cycle_path)
    last_activity = find_last_activity(entries, record_modified_at)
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
    times = measure_times(record["started_at"], record["history"], is_finished, record_modified_at, now)
    return {
        "name": Path(cycle_path).name,
        "task": position_value(position, harness_files.POSITION_TASK),
        "stage": position_value(position, harness_files.POSITION_STAGE),
        "round": position_value(position, harness_files.POSITION_ROUND),
        "version": position_value(position, harness_files.POSITION_VERSION),
        "state": state,
        "feedback": harness_files.parse_feedback_count(position.get(harness_files.POSITION_FEEDBACK)),
        "progress": progress.describe_progress(position, record["history"]),
        "is_finished": is_finished,
        **times,
        "work_seconds": measure_cycle_work_seconds(cycle_path, entries, is_finished, now, is_claude_running),
        "requirement": harness_files.read_requirement_line(cycle_path),
        "error": None if position else MISSING_POSITION_ERROR,
        "running_agents": running_agents,
        "current_action": current_action,
        "last_report": make_last_report(entries),
        "last_activity": last_activity,
        "idle_seconds": idle_seconds,
        "cycle_status": build_cycle_status(entries, is_claude_running),
        "conversation_id": harness_files.read_conversation_id(cycle_path),
        "options": record["options"],
    }


def build_cycle(
    cycle_path,
    now: datetime.datetime,
    *,
    is_claude_running: Callable[[int], bool] = processes.is_claude_running,
) -> dict:
    """사이클 하나의 값. 필드는 README.md의 "웹 대시보드와 API"에 있다.

    사이클 상태는 작업 상태(완료, 중지)와 상관없이 판단한다. `is_claude_running`은 테스트에서 바꿔 끼우는 자리다.
    사이클 파일을 읽지 못하면 예외 대신 `error`에 이유를 담은 값을 돌려준다.
    """
    try:
        return read_cycle(cycle_path, now, is_claude_running)
    except (OSError, ValueError) as error:
        return make_unreadable_cycle(cycle_path, describe_read_error(error))


def sort_cycles_newest_first(cycles: List[dict]) -> List[dict]:
    """`started_at` 내림차순. `started_at`이 null인 사이클은 맨 뒤, 같으면 이름순."""
    by_name = sorted(cycles, key=lambda cycle: cycle["name"])
    return sorted(by_name, key=lambda cycle: cycle["started_at"] or "", reverse=True)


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
    label: Optional[str] = None,
    is_claude_running: Callable[[int], bool] = processes.is_claude_running,
) -> dict:
    """하네스 하나의 값. 폴더를 읽지 못하면 `error`에 이유를 넣고 `cycles`는 빈 목록이다.

    `label`은 등록한 하네스 사이에서 정한 구분 이름이다. 없으면 `title`을 쓴다.
    사이클은 `started_at` 최신순이고, 사이클 하나를 읽지 못해도 그 사이클의 `error`에만 남는다.
    """
    harness = {
        "path": str(harness_path),
        "name": None,
        "title": make_title(None, harness_path),
        "label": None,
        "error": describe_folder_problem(harness_path),
        "cycles": [],
    }
    try:
        if not harness["error"]:
            name = harness_files.read_harness_name(harness_path)
            harness["name"] = name
            harness["title"] = make_title(name, harness_path)
            cycles = [
                build_cycle(
                    harness_files.cycle_folder(harness_path, cycle_name), now, is_claude_running=is_claude_running
                )
                for cycle_name in harness_files.list_cycle_names(harness_path)
            ]
            if not include_finished:
                cycles = [cycle for cycle in cycles if not cycle["is_finished"]]
            harness["cycles"] = sort_cycles_newest_first(cycles)
    except OSError as error:
        harness["error"] = describe_read_error(error)
        harness["cycles"] = []
    harness["label"] = label or harness["title"]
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
    labels = make_labels(harness_paths, [harness["title"] for harness in harnesses])
    for harness, label in zip(harnesses, labels):
        harness["label"] = label
    return {
        "generated_at": format_time(now),
        "source": source,
        "include_finished": include_finished,
        "harnesses": harnesses,
    }


def build_registered_harness(
    registered_paths: List[str],
    harness_path: str,
    now: datetime.datetime,
    *,
    is_claude_running: Callable[[int], bool] = processes.is_claude_running,
) -> dict:
    """등록한 하네스 하나의 값(`/api/harness`). 끝난 사이클을 포함하고, `label`은 등록 목록 전체로 정한다."""
    label = find_label(registered_paths, harness_path)
    return build_harness(harness_path, now, include_finished=True, label=label, is_claude_running=is_claude_running)


def add_version_label(history_row: dict) -> dict:
    """이력 줄에 `version_label`(`v2` → `1차 수정`)을 더한다. 버전이 없으면 `-`."""
    return {**history_row, "version_label": progress.describe_version(history_row["version"]) or UNKNOWN_VALUE}


def add_cycle_detail_fields(detail: dict, cycle_path) -> None:
    """사이클 값 `detail`에 `history`, `recent_actions`를 더한다. 읽지 못하면 빈 목록으로 두고 `error`가 비었으면 채운다."""
    detail["history"] = []
    detail["recent_actions"] = []
    try:
        entries = harness_files.read_activity(cycle_path)
        history = harness_files.read_record(cycle_path)["history"][-DETAIL_HISTORY_COUNT:]
    except (OSError, ValueError) as error:
        detail["error"] = detail["error"] or describe_read_error(error)
        return
    detail["history"] = [add_version_label(row) for row in history]
    detail["recent_actions"] = [
        make_action(entry) for entry in harness_files.find_recent_tool_events(entries, DETAIL_RECENT_ACTION_COUNT)
    ]


def build_cycle_detail(
    harness_path,
    cycle_name: str,
    now: datetime.datetime,
    *,
    label: Optional[str] = None,
    is_claude_running: Callable[[int], bool] = processes.is_claude_running,
) -> dict:
    """사이클 자세히(`/api/cycle`). 사이클 값에 `harness`(`path`, `title`, `label`), `history`, `recent_actions`를 더한다.

    예외: 사이클이 없으면 NotFoundError.
    """
    if cycle_name not in harness_files.list_cycle_names(harness_path):
        raise NotFoundError(f"사이클이 없습니다: {cycle_name}")
    cycle_path = harness_files.cycle_folder(harness_path, cycle_name)
    detail = build_cycle(cycle_path, now, is_claude_running=is_claude_running)
    title = read_title(harness_path)
    detail["harness"] = {"path": str(harness_path), "title": title, "label": label or title}
    add_cycle_detail_fields(detail, cycle_path)
    return detail


def to_absolute_path(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path))


def find_harness_paths(registered_paths: List[str], spec: str) -> List[str]:
    """등록한 경로 중 `spec`과 맞는 것. `spec`은 경로, 하네스 이름(`펭귄`), `title`(`개발자 펭귄`), `label` 중 하나다."""
    spec_path = to_absolute_path(spec)
    titles = [read_title(path) for path in registered_paths]
    labels = make_labels(registered_paths, titles)
    matches = []
    for path, title, label in zip(registered_paths, titles, labels):
        names = {title, label}
        name = read_name_or_none(path)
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
