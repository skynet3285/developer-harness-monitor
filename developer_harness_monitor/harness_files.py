"""하네스 폴더의 파일을 읽는다.

하네스 파일의 경로와 형식에 기대는 코드는 모두 이 모듈에 있다. 하네스의 형식이 바뀌면 이 모듈만 고친다.
형식은 하네스의 `init`(harness.local.json), `cycle`(record.md, brief.md 읽기),
`.claude/hooks/cycle-activity.py`(activity.log, session 쓰기)를 따른다. 작업 상태 판단(`find_work_status`)은
하네스 `cycle`이 작업 상태를 정하는 규칙과 같다.

이 모듈의 함수는 파일을 읽기만 한다. 쓰거나 지우거나 만들지 않는다.
"""

import datetime
import json
import re
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

CONFIG_FILE = "harness.local.json"
CONFIG_NAME_KEY = "name"
CYCLES_FOLDER = "cycles"
RECORD_FILE = "record.md"
ACTIVITY_FILE = "activity.log"
# 훅(.claude/hooks/cycle-activity.py)의 ROTATED_LOG_COUNT와 같다. activity.log.1이 가장 새것이고 .3이 가장 오래된 것이다.
ROTATED_ACTIVITY_COUNT = 3
# `--here`로 사이클을 맡은 대화의 ID(Claude Code의 session_id)를 적은 파일
CONVERSATION_ID_FILE = "session"
BRIEF_FILE = "brief.md"

FINISHED_STATES = ("완료", "중지")

# record.md "현재 위치" 줄의 키
POSITION_TASK = "작업"
POSITION_STAGE = "작업 단계"
POSITION_ROUND = "회차"
POSITION_VERSION = "버전"
POSITION_FEEDBACK = "피드백"
POSITION_STATE = "진행"
# 이전 형식의 record.md는 진행을 "상태", 작업 단계를 "단계"라는 키로 적었다.
POSITION_OLD_KEYS = {POSITION_STATE: "상태", POSITION_STAGE: "단계"}

# record.md "옵션"의 키
OPTION_TARGET_REPOSITORY = "대상 저장소"
OPTION_BRANCH = "브랜치"
OPTION_DESIGN_REVIEW = "설계 검토"
OPTION_RESULT_REVIEW = "결과 검토"
OPTION_CHECK_COMMAND = "검사 명령"

# activity.log의 event 값
EVENT_SESSION_START = "session_start"
EVENT_SESSION_END = "session_end"
EVENT_TURN_START = "turn_start"
EVENT_TURN_END = "turn_end"
EVENT_TURN_ERROR = "turn_error"
EVENT_NOTIFICATION = "notification"
EVENT_TOOL = "tool"
EVENT_BLOCKED = "blocked"
EVENT_AGENT_START = "agent_start"
EVENT_AGENT_STOP = "agent_stop"
EVENT_REPORT = "report"

# 작업 상태. 하네스 `cycle`이 출력하는 글과 같다.
WORK_STATUS_WORKING = "일하는 중"
WORK_STATUS_WAITING_REPLY = "응답 기다리는 중"
WORK_STATUS_WAITING_PERMISSION = "권한 확인 기다리는 중"
WORK_STATUS_WAITING_INPUT = "입력 기다리는 중"
WORK_STATUS_API_ERROR = "API 오류"
WORK_STATUS_ENDED = "끝남"
WORK_STATUS_DISCONNECTED = "끊김"
WORK_STATUS_UNKNOWN = "알 수 없음"
WORK_STATUS_NO_RECORD = "기록 없음"

# 권한 확인이나 입력을 기다린다는 뜻의 notification `detail`과 그때의 작업 상태.
# 그 밖의 알림(auth_success 등)은 작업 상태를 바꾸지 않는다.
WAITING_NOTIFICATIONS = {
    "permission_prompt": WORK_STATUS_WAITING_PERMISSION,
    "idle_prompt": WORK_STATUS_WAITING_INPUT,
    "elicitation_dialog": WORK_STATUS_WAITING_INPUT,
}

HISTORY_FIELDS = ("time", "task", "version", "action", "actor", "content")

OPTIONS_SECTION = re.compile(r"^## 옵션\n(.*?)(?=^## |\Z)", re.M | re.S)
# "- 대상 저장소: workspace/developer-harness-monitor"
OPTION_LINE = re.compile(r"- ([^:]+):\s*(.*)")
# "- 작업: 설계 / 작업 단계: - / 회차: 1 / 버전: v1 / 피드백: 0 / 진행: 작성 중"
POSITION_LINE = re.compile(r"^## 현재 위치\n- (.+)", re.M)
HISTORY_SECTION = re.compile(r"^## 이력\n(.*?)(?=^## |\Z)", re.M | re.S)
# 피드백 칸의 수: "3"의 3. 두 쪽으로 나눠 센 형식 "개발자 2, 사람 1"에서는 2와 1이다.
FEEDBACK_NUMBER = re.compile(r"\d+")
REQUIREMENT_LINE = re.compile(r"## 요구사항\n+(.+)")
# "| 12-03 01:42 | - | - | 시작 | ./cycle | ./cycle start |"의 앞부분. 하네스 `cycle`의 HISTORY_TIME_PATTERN과 같다.
HISTORY_TIME_PATTERN = re.compile(r"^\| (\d{2})-(\d{2}) (\d{2}):(\d{2}) \|", re.M)
# 이력 줄의 "시각" 칸: "12-03 01:42"
HISTORY_TIME_CELL = re.compile(r"(\d{2})-(\d{2}) (\d{2}):(\d{2})")


def read_text(path: Path) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as file:
        return file.read()


def cycle_folder(harness_path, cycle_name: str) -> Path:
    return Path(harness_path) / CYCLES_FOLDER / cycle_name


def is_harness_folder(path) -> bool:
    """`harness.local.json`이나 `cycles/` 폴더가 있으면 하네스 폴더로 본다."""
    folder = Path(path)
    return (folder / CONFIG_FILE).is_file() or (folder / CYCLES_FOLDER).is_dir()


def read_harness_name(harness_path) -> Optional[str]:
    """`./init`이 harness.local.json에 적은 `name`. 파일이 없거나, JSON 객체가 아니거나, 이름이 비었으면 None."""
    config_file = Path(harness_path) / CONFIG_FILE
    if not config_file.is_file():
        return None
    try:
        config = json.loads(read_text(config_file))
    except json.JSONDecodeError:
        return None
    if not isinstance(config, dict):
        return None
    name = config.get(CONFIG_NAME_KEY)
    if not isinstance(name, str) or not name.strip():
        return None
    return name.strip()


def list_cycle_names(harness_path) -> List[str]:
    """`cycles/*/record.md`가 있는 폴더 이름을 이름순으로 돌려준다."""
    cycles = Path(harness_path) / CYCLES_FOLDER
    if not cycles.is_dir():
        return []
    return sorted(record.parent.name for record in cycles.glob(f"*/{RECORD_FILE}") if record.is_file())


def read_options(record_text: str) -> Dict[str, str]:
    section = OPTIONS_SECTION.search(record_text)
    options = {}
    for line in (section.group(1) if section else "").splitlines():
        match = OPTION_LINE.match(line)
        if match:
            options[match.group(1).strip()] = match.group(2).strip()
    return options


def read_position(record_text: str) -> Dict[str, str]:
    """현재 위치 줄의 `키: 값`. 진행을 "상태", 작업 단계를 "단계"라는 키로 적은 이전 형식도 같은 칸으로 읽는다."""
    match = POSITION_LINE.search(record_text)
    if not match:
        return {}
    position = {}
    for part in match.group(1).split(" / "):
        key, _, value = part.partition(":")
        position[key.strip()] = value.strip()
    for key, old_key in POSITION_OLD_KEYS.items():
        if key not in position and old_key in position:
            position[key] = position.pop(old_key)
    return position


def read_history(record_text: str) -> List[Dict[str, str]]:
    """이력 표의 줄. 머리글 줄과 `|---` 줄은 건너뛴다. 마지막 칸 "내용"에는 `|`가 들어 있을 수 있다."""
    section = HISTORY_SECTION.search(record_text)
    rows = []
    table_lines = [line.strip() for line in (section.group(1) if section else "").splitlines()]
    body_lines = [line for line in table_lines if line.startswith("|") and not line.startswith("|---")]
    for line in body_lines[1:]:
        cells = [cell.strip() for cell in line.strip("|").split("|", len(HISTORY_FIELDS) - 1)]
        if len(cells) < len(HISTORY_FIELDS):
            continue
        rows.append(dict(zip(HISTORY_FIELDS, cells)))
    return rows


def read_record(cycle_path) -> dict:
    """record.md의 옵션, 현재 위치, 이력, 시작 시각.

    반환값: `{"options": {키: 값}, "position": {키: 값}, "history": [{"time", "task", "version", "action",
    "actor", "content"}, ...], "started_at": datetime 또는 None}`. 키는 record.md에 적힌 한국어 그대로다.
    절이 없으면 빈 dict, 빈 목록이다. `started_at`은 `read_started_at`의 값이다.
    """
    text = read_text(Path(cycle_path) / RECORD_FILE)
    options = read_options(text)
    return {
        "options": options,
        "position": read_position(text),
        "history": read_history(text),
        "started_at": read_started_at(text, options),
    }


def read_record_modified_at(cycle_path) -> Optional[datetime.datetime]:
    """record.md의 수정 시각(시간대 없는 지역 시각). 파일이 없으면 None."""
    try:
        modified_timestamp = (Path(cycle_path) / RECORD_FILE).stat().st_mtime
    except FileNotFoundError:
        return None
    return datetime.datetime.fromtimestamp(modified_timestamp)


def read_started_at(record_text: str, options: Dict[str, str]) -> Optional[datetime.datetime]:
    """사이클을 시작한 시각. "시작일"의 앞 4자리 연도와 이력에서 처음 맞는 `| MM-DD HH:MM |` 줄을 합친다.

    하네스 `cycle`의 `started_at()`과 같은 기준이다. 읽지 못하면(줄이 없음, 연도가 숫자가 아님, 없는 날짜) None.
    """
    match = HISTORY_TIME_PATTERN.search(record_text)
    year = options.get("시작일", "")[:4]
    if not match or not year.isdigit():
        return None
    month, day, hour, minute = map(int, match.groups())
    try:
        return datetime.datetime(int(year), month, day, hour, minute)
    except ValueError:
        return None


def read_ended_at(history: List[Dict[str, str]], started_at: datetime.datetime) -> Optional[datetime.datetime]:
    """끝난 사이클의 끝 시각. 이력 마지막 줄의 시각이다. 읽지 못하면 None.

    이력 시각에는 연도가 없다. 연도는 `started_at`의 연도에서 출발해, 이력을 따라가며 (월, 일)이 앞 줄보다
    작아지면 1 늘린다. 시각을 읽지 못하는 줄은 연도 계산에서 건너뛴다.
    """
    year = started_at.year
    previous_month_day = (started_at.month, started_at.day)
    last_time = None
    for row in history:
        match = HISTORY_TIME_CELL.fullmatch(row.get("time", ""))
        if not match:
            last_time = None
            continue
        month, day, hour, minute = map(int, match.groups())
        if (month, day) < previous_month_day:
            year += 1
        previous_month_day = (month, day)
        try:
            last_time = datetime.datetime(year, month, day, hour, minute)
        except ValueError:
            last_time = None
    return last_time


def parse_feedback_count(value: Optional[str]) -> Optional[int]:
    """피드백 칸의 수. "3" → 3. 두 쪽으로 나눠 센 형식 "개발자 2, 사람 1"은 합친 3. 수가 없으면 None."""
    numbers = FEEDBACK_NUMBER.findall(value or "")
    if not numbers:
        return None
    return sum(int(number) for number in numbers)


def parse_activity_line(line: str) -> Optional[dict]:
    try:
        entry = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(entry, dict) or not entry.get("event") or not isinstance(entry.get("time"), str):
        return None
    try:
        datetime.datetime.fromisoformat(entry["time"])
    except ValueError:
        return None
    return entry


def decode_activity_lines(raw: bytes) -> List[dict]:
    """activity.log의 바이트에서 읽히는 항목을 순서대로 돌려준다.

    `\n` 바이트로 나눈 줄마다 UTF-8로 엄격하게 디코딩한다. UTF-8에서 `\n` 바이트는 여러 바이트로 된 글자 안에
    나오지 않으므로, 깨진 바이트는 그 줄 안에만 머문다. 디코딩되지 않는 줄과 JSON으로 읽히지 않는 줄은 건너뛴다.
    """
    entries = []
    for raw_line in raw.split(b"\n"):
        try:
            line = raw_line.decode("utf-8")
        except UnicodeDecodeError:
            continue
        entry = parse_activity_line(line)
        if entry is not None:
            entries.append(entry)
    return entries


def read_activity(cycle_path) -> List[dict]:
    """activity.log의 항목을 순서대로 돌려준다. 파일이 없으면 빈 목록.

    훅이 쓰는 중인 마지막 줄은 잘려 있을 수 있다. 디코딩되지 않는 줄, JSON으로 읽히지 않는 줄, `time`이나
    `event`가 없는 줄도 건너뛴다. 잠금은 잡지 않으므로 훅이 파일을 돌리는 순간에 읽으면 빈 목록일 수 있다.

    예외: 파일을 읽지 못하면(폴더임, 권한 없음 등) `OSError`. 파일 내용 때문에 예외가 나지는 않는다.
    """
    try:
        with open(Path(cycle_path) / ACTIVITY_FILE, "rb") as file:
            raw = file.read()
    except FileNotFoundError:
        return []
    return decode_activity_lines(raw)


def rotated_activity_path(cycle_path, number: int) -> Path:
    return Path(cycle_path) / f"{ACTIVITY_FILE}.{number}"


def rotated_activity_signature(cycle_path) -> tuple:
    """돌린 파일 `.1`~`.3`의 `(st_ino, st_size, st_mtime_ns)`을 차례로 담은 튜플. 없는 파일은 None.

    돌린 파일의 내용이 바뀌었는지 알아보는 데 쓴다. 파일을 읽지는 않는다.
    """
    signature = []
    for number in range(1, ROTATED_ACTIVITY_COUNT + 1):
        try:
            file_stat = rotated_activity_path(cycle_path, number).stat()
        except FileNotFoundError:
            signature.append(None)
            continue
        signature.append((file_stat.st_ino, file_stat.st_size, file_stat.st_mtime_ns))
    return tuple(signature)


def read_rotated_activity(cycle_path) -> Tuple[List[dict], bool]:
    """돌린 파일의 항목을 오래된 것부터(`.3`, `.2`, `.1` 순서) 이어 돌려준다. 함께 `.3`이 있었는지 돌려준다.

    새것부터 읽으므로 훅이 그 사이에 파일을 돌려도 같은 줄을 두 번 읽을 뿐 빠뜨리지 않는다.
    읽는 도중 없어진 파일은 건너뛴다.

    예외: 있는 파일을 읽지 못하면(폴더임, 권한 없음 등) `OSError`.
    """
    entries_by_number = {}
    for number in range(1, ROTATED_ACTIVITY_COUNT + 1):
        try:
            with open(rotated_activity_path(cycle_path, number), "rb") as file:
                raw = file.read()
        except FileNotFoundError:
            continue
        entries_by_number[number] = decode_activity_lines(raw)
    entries = []
    for number in range(ROTATED_ACTIVITY_COUNT, 0, -1):
        entries.extend(entries_by_number.get(number, []))
    return entries, ROTATED_ACTIVITY_COUNT in entries_by_number


def find_running_agents(entries: List[dict]) -> List[dict]:
    """`agent_start`가 있고 같은 `agent_id`의 `agent_stop`이 아직 없는 항목. 시작한 순서대로."""
    running_by_id = {}
    for entry in entries:
        event = entry.get("event")
        if event == EVENT_AGENT_START:
            running_by_id[entry.get("agent_id")] = entry
        elif event == EVENT_AGENT_STOP:
            running_by_id.pop(entry.get("agent_id"), None)
    return list(running_by_id.values())


def find_recent_actions(entries: List[dict], agent_id: Optional[str], count: int) -> List[dict]:
    """`agent_id`가 같은 `tool` 항목의 마지막 `count`개."""
    tool_calls = [e for e in entries if e.get("event") == EVENT_TOOL and e.get("agent_id") == agent_id]
    return tool_calls[-count:] if count > 0 else []


def find_recent_tool_events(entries: List[dict], count: int) -> List[dict]:
    """에이전트 구분 없이 `tool`, `blocked` 항목의 마지막 `count`개."""
    tool_events = [e for e in entries if e.get("event") in (EVENT_TOOL, EVENT_BLOCKED)]
    return tool_events[-count:] if count > 0 else []


def find_last_tool_call(entries: List[dict]) -> Optional[dict]:
    """마지막 `tool` 항목. 없으면 None."""
    for entry in reversed(entries):
        if entry.get("event") == EVENT_TOOL:
            return entry
    return None


def find_last_report(entries: List[dict]) -> Optional[dict]:
    """`report`가 비어 있지 않은 문자열인 마지막 항목(`turn_end`, `agent_stop`, `report`). 없으면 None."""
    for entry in reversed(entries):
        report = entry.get("report")
        if isinstance(report, str) and report.strip():
            return entry
    return None


def is_valid_pid(value) -> bool:
    """양의 정수(`bool` 제외)이면 True.

    `0`이나 음수를 `os.kill`에 넘기면 프로세스 그룹에 시그널을 보내는 뜻이 되므로 프로세스 ID로 받지 않는다.
    """
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def is_meaningful_for_work_status(entry: dict) -> bool:
    """작업 상태를 정하는 기록이면 True. 권한 확인이나 입력을 기다리는 알림이 아닌 notification은 건너뛴다."""
    return entry.get("event") != EVENT_NOTIFICATION or entry.get("detail") in WAITING_NOTIFICATIONS


def find_work_status(
    entries: List[dict], is_claude_running: Callable[[int], bool]
) -> Tuple[str, Optional[dict]]:
    """activity.log의 마지막 기록으로 판단한 작업 상태(`WORK_STATUS_*`)와 그 기록. 기록이 없으면 (기록 없음, None).

    `is_claude_running`은 pid를 받아 그 프로세스가 살아 있는 Claude Code인지 돌려준다.
    기록 사이의 시간으로는 판단하지 않는다. 모델이 생각하는 동안에는 몇 분씩 기록이 없을 수 있다.
    """
    meaningful_entries = [entry for entry in entries if is_meaningful_for_work_status(entry)]
    if not meaningful_entries:
        return WORK_STATUS_NO_RECORD, None
    last_entry = meaningful_entries[-1]
    event = last_entry.get("event")
    if event == EVENT_SESSION_END:
        return WORK_STATUS_ENDED, last_entry
    pid = last_entry.get("pid")
    if not is_valid_pid(pid):
        return WORK_STATUS_UNKNOWN, last_entry
    if not is_claude_running(pid):
        return WORK_STATUS_DISCONNECTED, last_entry
    if event == EVENT_TURN_END:
        return WORK_STATUS_WAITING_REPLY, last_entry
    if event == EVENT_NOTIFICATION:
        return WAITING_NOTIFICATIONS[last_entry.get("detail")], last_entry
    if event == EVENT_TURN_ERROR:
        return WORK_STATUS_API_ERROR, last_entry
    return WORK_STATUS_WORKING, last_entry


def is_agent_disconnected(
    last_entry: dict,
    session_end_times: Dict[str, List[datetime.datetime]],
    is_finished: bool,
    is_claude_running: Callable[[int], bool],
) -> bool:
    """에이전트의 마지막 기록으로 보아 그 에이전트가 끊겼으면 True.

    끝난 사이클이거나, 그 기록 뒤(같은 시각 포함)에 같은 `session_id`의 `session_end`가 있거나, `pid`가 양의 정수가
    아니거나, `pid`의 프로세스가 살아 있는 Claude Code가 아니면 끊긴 것이다. 작업 상태 판단(`find_work_status`)과
    같은 규칙을 사이클의 마지막 기록 대신 에이전트의 마지막 기록에 적용한다. 끝난 사이클이면 `is_claude_running`을
    부르지 않는다.
    """
    if is_finished:
        return True
    last_time = datetime.datetime.fromisoformat(last_entry["time"])
    ends_of_session = session_end_times.get(last_entry.get("session_id"), [])
    if any(end_time >= last_time for end_time in ends_of_session):
        return True
    pid = last_entry.get("pid")
    if not is_valid_pid(pid):
        return True
    return not is_claude_running(pid)


def sum_union_seconds(intervals: List[Tuple[datetime.datetime, datetime.datetime]]) -> int:
    """구간들의 합집합 길이(초, 정수). 끝이 시작보다 이른 구간은 길이 0으로 본다."""
    valid_intervals = sorted((start, max(start, end)) for start, end in intervals)
    total_seconds = 0.0
    union_end = None
    for start, end in valid_intervals:
        if union_end is None or start > union_end:
            total_seconds += (end - start).total_seconds()
            union_end = end
        elif end > union_end:
            total_seconds += (end - union_end).total_seconds()
            union_end = end
    return int(total_seconds)


def measure_work_seconds(
    entries: List[dict],
    may_have_lost_records: bool,
    is_finished: bool,
    now: datetime.datetime,
    is_claude_running: Callable[[int], bool],
) -> Optional[int]:
    """설계·실행 에이전트(`agent_id`가 있는 기록)가 일한 시간을 초로 돌려준다. 계산할 수 없으면 None.

    `entries`는 `activity.log.3`, `.2`, `.1`, `activity.log` 순서로 이은 항목이다. 에이전트마다 `agent_start`부터
    `agent_stop`까지를 구간으로 보고 모든 에이전트 구간의 합집합 길이를 더한다. 돌릴 때 옮겨 적은 `agent_start`와 중복해
    읽은 줄은 길이에 영향을 주지 않는다. 끝까지 열린 구간은 끊긴 에이전트(`is_agent_disconnected`)이면 그 에이전트의
    마지막 기록 시각까지, 아니면 `max(now, 마지막 기록 시각)`까지 센다.

    `agent_start`가 없는 `agent_id`의 기록(`agent_type` 없이 `agent_stop`만 남기는 Claude Code 내부 에이전트 등)은
    세지 않고 건너뛴다. None인 경우: `may_have_lost_records`가 참이다.
    """
    if may_have_lost_records:
        return None
    started_agent_ids = set()
    intervals = []
    open_starts = {}
    last_entry_by_agent = {}
    session_end_times = {}
    for entry in entries:
        agent_id = entry.get("agent_id")
        event = entry.get("event")
        entry_time = datetime.datetime.fromisoformat(entry["time"])
        if not isinstance(agent_id, str) or not agent_id:
            if event == EVENT_SESSION_END:
                session_end_times.setdefault(entry.get("session_id"), []).append(entry_time)
            continue
        if event == EVENT_AGENT_START:
            started_agent_ids.add(agent_id)
            open_starts.setdefault(agent_id, entry_time)
        elif agent_id not in started_agent_ids:
            continue
        elif event == EVENT_AGENT_STOP and agent_id in open_starts:
            intervals.append((open_starts.pop(agent_id), entry_time))
        last_entry = last_entry_by_agent.get(agent_id)
        if last_entry is None or entry_time >= datetime.datetime.fromisoformat(last_entry["time"]):
            last_entry_by_agent[agent_id] = entry
    for agent_id, start in open_starts.items():
        last_entry = last_entry_by_agent[agent_id]
        end = datetime.datetime.fromisoformat(last_entry["time"])
        if not is_agent_disconnected(last_entry, session_end_times, is_finished, is_claude_running):
            end = max(now, end)
        intervals.append((start, end))
    return sum_union_seconds(intervals)


def read_conversation_id(cycle_path) -> Optional[str]:
    """`--here`로 사이클을 맡은 대화의 ID. 파일이 없으면 None."""
    try:
        return read_text(Path(cycle_path) / CONVERSATION_ID_FILE).strip() or None
    except FileNotFoundError:
        return None


def read_requirement_line(cycle_path) -> Optional[str]:
    """brief.md의 `## 요구사항` 다음 첫 글 줄. 없으면 None."""
    try:
        brief_text = read_text(Path(cycle_path) / BRIEF_FILE)
    except FileNotFoundError:
        return None
    match = REQUIREMENT_LINE.search(brief_text)
    return match.group(1).strip() if match else None
