"""하네스 폴더의 파일을 읽는다.

하네스 파일의 경로와 형식에 기대는 코드는 모두 이 모듈에 있다. 하네스의 형식이 바뀌면 이 모듈만 고친다.
형식은 하네스의 `init`(harness.local.md), `cycle`(record.md, brief.md 읽기),
`.claude/hooks/cycle-activity.py`(activity.log, session 쓰기)를 따른다.

이 모듈의 함수는 파일을 읽기만 한다. 쓰거나 지우거나 만들지 않는다.
"""

import datetime
import json
import re
from pathlib import Path
from typing import Dict, List, Optional

NAME_FILE = "harness.local.md"
CYCLES_FOLDER = "cycles"
RECORD_FILE = "record.md"
ACTIVITY_FILE = "activity.log"
SESSION_FILE = "session"
BRIEF_FILE = "brief.md"

FINISHED_STATES = ("완료", "중지")

# record.md "현재 위치" 줄의 키
POSITION_TASK = "작업"
POSITION_STAGE = "단계"
POSITION_ROUND = "회차"
POSITION_VERSION = "버전"
POSITION_FEEDBACK = "피드백"
POSITION_STATE = "상태"

# record.md "옵션"의 키
OPTION_TARGET_REPOSITORY = "대상 저장소"
OPTION_BRANCH = "브랜치"
OPTION_DESIGN_REVIEW = "설계 검토"
OPTION_RESULT_REVIEW = "결과 검토"
OPTION_CHECK_COMMAND = "검사 명령"

# activity.log의 event 값
EVENT_TOOL = "tool"
EVENT_BLOCKED = "blocked"
EVENT_AGENT_START = "agent_start"
EVENT_AGENT_STOP = "agent_stop"

HISTORY_FIELDS = ("time", "task", "version", "action", "actor", "content")

# "- 이름: 펭귄"
NAME_LINE = re.compile(r"^- 이름: (.+)$", re.M)
OPTIONS_SECTION = re.compile(r"^## 옵션\n(.*?)(?=^## |\Z)", re.M | re.S)
# "- 대상 저장소: workspace/harness-monitor"
OPTION_LINE = re.compile(r"- ([^:]+):\s*(.*)")
# "- 작업: 설계 / 단계: - / 회차: 1 / 버전: v1 / 피드백: 개발자 0, 사람 0 / 상태: 작성 중"
POSITION_LINE = re.compile(r"^## 현재 위치\n- (.+)", re.M)
HISTORY_SECTION = re.compile(r"^## 이력\n(.*?)(?=^## |\Z)", re.M | re.S)
# "개발자 2, 사람 1"
FEEDBACK_COUNTS = re.compile(r"개발자 (\d+), 사람 (\d+)")
REQUIREMENT_LINE = re.compile(r"## 요구사항\n+(.+)")


def read_text(path: Path) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as file:
        return file.read()


def cycle_folder(harness_path, cycle_name: str) -> Path:
    return Path(harness_path) / CYCLES_FOLDER / cycle_name


def is_harness_folder(path) -> bool:
    """`harness.local.md`나 `cycles/` 폴더가 있으면 하네스 폴더로 본다."""
    folder = Path(path)
    return (folder / NAME_FILE).is_file() or (folder / CYCLES_FOLDER).is_dir()


def read_harness_name(harness_path) -> Optional[str]:
    """`./init`이 harness.local.md에 적은 이름. 파일이나 이름 줄이 없으면 None."""
    name_file = Path(harness_path) / NAME_FILE
    if not name_file.is_file():
        return None
    match = NAME_LINE.search(read_text(name_file))
    return match.group(1).strip() if match else None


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
    match = POSITION_LINE.search(record_text)
    if not match:
        return {}
    position = {}
    for part in match.group(1).split(" / "):
        key, _, value = part.partition(":")
        position[key.strip()] = value.strip()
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
    """record.md의 옵션, 현재 위치, 이력.

    반환값: `{"options": {키: 값}, "position": {키: 값}, "history": [{"time", "task", "version", "action",
    "actor", "content"}, ...]}`. 키는 record.md에 적힌 한국어 그대로다. 절이 없으면 빈 dict, 빈 목록이다.
    """
    text = read_text(Path(cycle_path) / RECORD_FILE)
    return {"options": read_options(text), "position": read_position(text), "history": read_history(text)}


def read_record_modified_at(cycle_path) -> Optional[datetime.datetime]:
    """record.md의 수정 시각(시간대 없는 지역 시각). 파일이 없으면 None."""
    try:
        modified_timestamp = (Path(cycle_path) / RECORD_FILE).stat().st_mtime
    except FileNotFoundError:
        return None
    return datetime.datetime.fromtimestamp(modified_timestamp)


def parse_feedback_counts(value: Optional[str]) -> Optional[Dict[str, int]]:
    """"개발자 2, 사람 1" → `{"developer": 2, "human": 1}`. 형식이 다르면 None."""
    match = FEEDBACK_COUNTS.match(value or "")
    if not match:
        return None
    return {"developer": int(match.group(1)), "human": int(match.group(2))}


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


def read_activity(cycle_path) -> List[dict]:
    """activity.log의 항목을 순서대로 돌려준다. 파일이 없으면 빈 목록.

    훅이 쓰는 중인 마지막 줄은 잘려 있을 수 있다. JSON으로 읽히지 않는 줄, `time`이나 `event`가 없는 줄은
    건너뛴다.
    """
    activity_file = Path(cycle_path) / ACTIVITY_FILE
    if not activity_file.is_file():
        return []
    entries = []
    for line in read_text(activity_file).splitlines():
        entry = parse_activity_line(line)
        if entry is not None:
            entries.append(entry)
    return entries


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


def read_session_id(cycle_path) -> Optional[str]:
    """`--here`로 연결된 세션 ID. 파일이 없으면 None."""
    session_file = Path(cycle_path) / SESSION_FILE
    if not session_file.is_file():
        return None
    return read_text(session_file).strip() or None


def read_requirement_line(cycle_path) -> Optional[str]:
    """brief.md의 `## 요구사항` 다음 첫 글 줄. 없으면 None."""
    brief_file = Path(cycle_path) / BRIEF_FILE
    if not brief_file.is_file():
        return None
    match = REQUIREMENT_LINE.search(read_text(brief_file))
    return match.group(1).strip() if match else None
