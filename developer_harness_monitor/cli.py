"""developer-harness-monitor 명령 인터페이스.

`ps`, `history`, `show`, `watch`, `list`는 이 설정 폴더의 데몬이 응답하면 API로 받고, 아니면 하네스 파일을 직접 읽는다.
종료 코드: 성공 0, 사용자 입력 오류 1, `daemon status`와 `web status`에서 서비스가 꺼져 있음 3.
"""

import argparse
import datetime
import itertools
import json
import os
import shutil
import sys
import time
import unicodedata
from pathlib import Path
from typing import List, Optional, Tuple

from developer_harness_monitor import config, daemon, harness_files, snapshot, web
from developer_harness_monitor.data_source import (
    describe_source,
    find_running_daemon_port,
    load_cycle_detail,
    load_harness_detail,
    load_status,
)

EXIT_SUCCESS = 0
EXIT_USER_ERROR = 1

DEFAULT_WATCH_INTERVAL_SECONDS = 2.0
CLEAR_SCREEN = "\033[2J\033[H"
FEEDBACK_LIMIT_PER_ROUND = 5
FIRST_ROUND = "1"
UNKNOWN_POSITION = snapshot.UNKNOWN_VALUE
MAX_PORT = 65535

COLUMN_GAP = "  "
ELLIPSIS = "…"
EMPTY_CELL = "-"
IDLE_STATE = "쉬는 중"
PS_HEADERS = ["하네스", "사이클", "시작", "작업 시간", "상태", "세션", "위치", "에이전트", "마지막 활동", "지금 하는 일"]
LIST_HEADERS = ["하네스", "경로", "진행 중인 사이클"]
TIMELINE_HEADERS = ["시작", "끝", "걸린 시간", "작업 시간", "사이클", "상태", "위치", "세션", "지금 하는 일"]
START_COLUMN_WIDTH = len("YYYY-MM-DD HH:MM")
UNKNOWN_DATE_LINE = "시작 시각 없음"
DETAIL_SEPARATOR = " · "
HISTORY_HEADERS = ["시각", "작업", "버전", "일", "누가", "내용"]
SECTION_INDENT = "  "
EVENT_LABELS = {
    harness_files.EVENT_SESSION_START: "세션 시작",
    harness_files.EVENT_SESSION_END: "세션 끝",
    harness_files.EVENT_TURN_START: "턴 시작",
    harness_files.EVENT_TURN_END: "턴 끝",
    harness_files.EVENT_TURN_ERROR: "API 오류",
    harness_files.EVENT_NOTIFICATION: "알림",
    harness_files.EVENT_AGENT_START: "시작",
    harness_files.EVENT_AGENT_STOP: "끝",
    harness_files.EVENT_BLOCKED: "막힘",
    harness_files.EVENT_REPORT: "보고",
}
NO_HARNESS_MESSAGE = "등록한 하네스가 없습니다. developer-harness-monitor add <하네스 폴더>로 등록합니다."


class UserInputError(Exception):
    """사람이 준 입력으로는 명령을 할 수 없다. 메시지는 사람에게 보여 줄 한국어 설명이다."""


# ---------- 표 출력 ----------

def display_width(text: str) -> int:
    """터미널에 보이는 폭. 한글처럼 두 칸을 차지하는 글자는 2로 센다."""
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def pad(text: str, width: int) -> str:
    return text + " " * max(width - display_width(text), 0)


def truncate_to_width(text: str, max_width: int) -> str:
    """폭이 `max_width`를 넘으면 잘라 `…`을 붙인다. 결과의 폭은 `max_width` 이하다."""
    if display_width(text) <= max_width:
        return text
    kept_chars = []
    kept_width = 0
    ellipsis_width = display_width(ELLIPSIS)
    for char in text:
        char_width = display_width(char)
        if kept_width + char_width + ellipsis_width > max_width:
            break
        kept_chars.append(char)
        kept_width += char_width
    return "".join(kept_chars) + ELLIPSIS


def format_table(rows: List[List[str]], terminal_width: Optional[int]) -> List[str]:
    """첫 줄이 머리글인 표. 줄이 `terminal_width`를 넘으면 마지막 칸을 잘라 `…`을 붙인다. None이면 자르지 않는다."""
    leading_column_count = len(rows[0]) - 1
    widths = [max(display_width(row[index]) for row in rows) for index in range(leading_column_count)]
    lines = []
    for row in rows:
        prefix = "".join(pad(cell, width) + COLUMN_GAP for cell, width in zip(row, widths))
        last_cell = row[-1]
        if terminal_width is not None:
            available_width = max(terminal_width - display_width(prefix), display_width(ELLIPSIS))
            last_cell = truncate_to_width(last_cell, available_width)
        lines.append(prefix + last_cell)
    return lines


def terminal_columns() -> Optional[int]:
    """표를 맞출 폭. 출력이 터미널이면 `COLUMNS` 또는 터미널 크기, 터미널이 아니면(파이프, 파일) None."""
    if not sys.stdout.isatty():
        return None
    return shutil.get_terminal_size().columns


def format_elapsed(seconds: int) -> str:
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}일"
    if hours:
        return f"{hours}시간 {minutes}분"
    if minutes:
        return f"{minutes}분"
    return f"{seconds}초"


def format_clock(time_text: str, now: datetime.datetime) -> str:
    """오늘이면 `HH:MM:SS`, 아니면 `MM-DD HH:MM`."""
    moment = datetime.datetime.fromisoformat(time_text)
    if moment.date() == now.date():
        return moment.strftime("%H:%M:%S")
    return moment.strftime("%m-%d %H:%M")


def describe_event(entry: dict) -> str:
    """`<agent> <tool> <target>`. 도구 호출이 아닌 항목은 `턴 시작`, `알림` 같은 말과 `detail`을 붙인다.

    예: `개발자 Bash ls`, `개발자 알림 permission_prompt`, `design-agent 시작`.
    """
    parts = [
        entry.get("agent"),
        entry.get("tool"),
        EVENT_LABELS.get(entry.get("event")),
        entry.get("detail"),
        entry.get("target"),
    ]
    return " ".join(part for part in parts if part)


def describe_action(action: dict) -> str:
    """`설명 · 대상`. 설명이 없거나 대상에 들어 있으면 대상만, 대상이 비면 설명만.

    Agent 도구는 대상이 `<종류>: <설명>`이라 설명이 대상에 들어 있어 대상만 나온다.
    """
    description = action.get("description")
    target = action.get("target")
    if not target:
        return description or ""
    if description and description not in target:
        return f"{description} · {target}"
    return target


def describe_current_action(cycle: dict) -> str:
    """`ps`의 지금 하는 일 칸. 설명이 있고 대상에 들어 있지 않으면 설명, 아니면 대상. 둘 다 없으면 `-`."""
    action = cycle["current_action"]
    if action is None:
        return EMPTY_CELL
    description = action.get("description")
    target = action.get("target")
    if description and (not target or description not in target):
        return description
    return target or EMPTY_CELL


def describe_last_activity_time(cycle: dict, now: datetime.datetime) -> str:
    """`HH:MM:SS <경과> 전`. 활동이 없으면 `-`."""
    last_activity = cycle["last_activity"]
    if last_activity is None:
        return EMPTY_CELL
    parts = [format_clock(last_activity["time"], now)]
    if cycle["idle_seconds"] is not None:
        parts.append(f"{format_elapsed(cycle['idle_seconds'])} 전")
    return " ".join(parts)


def describe_last_activity(cycle: dict, now: datetime.datetime) -> str:
    """`HH:MM:SS <경과> 전 <agent> <tool> <target>`. 활동이 없으면 `-`."""
    last_activity = cycle["last_activity"]
    if last_activity is None:
        return EMPTY_CELL
    return f"{describe_last_activity_time(cycle, now)} {describe_event(last_activity)}".strip()


def describe_recent_action(action: dict, now: datetime.datetime) -> str:
    """`show`의 최근 행동 줄. `HH:MM:SS <agent> <tool> <설명 · 대상>`. `blocked`는 `describe_event` 형식."""
    if action["event"] != harness_files.EVENT_TOOL:
        return f"{format_clock(action['time'], now)} {describe_event(action)}"
    parts = [format_clock(action["time"], now), action["agent"], action["tool"], describe_action(action)]
    return " ".join(part for part in parts if part)


def describe_session(session: dict, now: datetime.datetime) -> str:
    """`show`의 세션 줄. `일하는 중 (프로세스 996003, 02:10:53 기록 기준)`.

    알 수 없음이면 기록의 pid 값이 무엇이든 `프로세스 ID 없음`이다. 기록이 없거나 읽지 못했으면 상태만 쓴다.
    """
    state = session["state"]
    if session["time"] is None:
        return state
    clock = format_clock(session["time"], now)
    if state == harness_files.SESSION_UNKNOWN:
        return f"{state} ({clock} 기록 기준, 프로세스 ID 없음)"
    return f"{state} (프로세스 {session['pid']}, {clock} 기록 기준)"


def describe_position(cycle: dict) -> str:
    """`실행 · 구현 · v2`. 회차는 되돌려 다시 하는 2회차부터 버전 앞에 붙인다(`설계 · 2회차 v1`)."""
    task = cycle["task"]
    if task == UNKNOWN_POSITION:
        return EMPTY_CELL
    parts = [task]
    if cycle["stage"] != UNKNOWN_POSITION:
        parts.append(cycle["stage"])
    if cycle["round"] in (UNKNOWN_POSITION, FIRST_ROUND):
        parts.append(cycle["version"])
    else:
        parts.append(f"{cycle['round']}회차 {cycle['version']}")
    return DETAIL_SEPARATOR.join(parts)


def describe_feedback_counts(feedback: Optional[dict]) -> str:
    """`개발자 1/5 · 사람 0/5`. 피드백 기록이 없으면 `-`."""
    if feedback is None:
        return EMPTY_CELL
    return (
        f"개발자 {feedback['developer']}/{FEEDBACK_LIMIT_PER_ROUND}"
        f"{DETAIL_SEPARATOR}사람 {feedback['human']}/{FEEDBACK_LIMIT_PER_ROUND}"
    )


def describe_feedback_warning(feedback: Optional[dict]) -> str:
    """상한에 가까운(상한 - 1 이상) 쪽의 피드백 횟수. 없으면 빈 문자열."""
    if feedback is None:
        return ""
    near_limit = [
        f"{who} {feedback[key]}/{FEEDBACK_LIMIT_PER_ROUND}"
        for who, key in (("개발자", "developer"), ("사람", "human"))
        if feedback[key] >= FEEDBACK_LIMIT_PER_ROUND - 1
    ]
    return DETAIL_SEPARATOR.join(near_limit)


def describe_position_with_warning(cycle: dict) -> str:
    """목록의 위치 칸. 피드백이 상한에 가까우면 `· 피드백 개발자 4/5`를 덧붙인다."""
    position = describe_position(cycle)
    warning = describe_feedback_warning(cycle["feedback"])
    if position == EMPTY_CELL or not warning:
        return position
    return f"{position}{DETAIL_SEPARATOR}피드백 {warning}"


def describe_running_agents(cycle: dict) -> str:
    agent_kinds = [agent["agent"] or EMPTY_CELL for agent in cycle["running_agents"]]
    return ",".join(agent_kinds) or EMPTY_CELL


def format_moment(iso_time: Optional[str]) -> str:
    """`YYYY-MM-DD HH:MM`. 시각이 없으면 `-`."""
    if iso_time is None:
        return EMPTY_CELL
    return datetime.datetime.fromisoformat(iso_time).strftime("%Y-%m-%d %H:%M")


def format_duration(duration_seconds: Optional[int]) -> str:
    if duration_seconds is None:
        return EMPTY_CELL
    return format_elapsed(duration_seconds)


def describe_cycle_state(cycle: dict) -> str:
    """상태 칸. 사이클을 읽지 못했으면 `오류: <이유>`, 아니면 사이클 상태."""
    if cycle["error"]:
        return f"오류: {cycle['error']}"
    return cycle["state"]


def make_cycle_row(label: str, cycle: dict, now: datetime.datetime) -> List[str]:
    return [
        label,
        cycle["name"],
        format_moment(cycle["started_at"]),
        format_duration(cycle.get("work_seconds")),
        describe_cycle_state(cycle),
        cycle["session"]["state"],
        describe_position_with_warning(cycle),
        describe_running_agents(cycle),
        describe_last_activity_time(cycle, now),
        describe_current_action(cycle),
    ]


def make_harness_only_row(label: str, state_text: str) -> List[str]:
    row = [EMPTY_CELL] * len(PS_HEADERS)
    row[0] = label
    row[PS_HEADERS.index("상태")] = state_text
    return row


def make_harness_only_rows(harnesses: List[dict]) -> List[List[str]]:
    """사이클이 없는 하네스(쉬는 중)와 읽지 못한 하네스(오류)의 ps 줄. 등록 순서."""
    rows = []
    for harness in harnesses:
        if harness["error"]:
            rows.append(make_harness_only_row(harness["label"], f"오류: {harness['error']}"))
        elif not harness["cycles"]:
            rows.append(make_harness_only_row(harness["label"], IDLE_STATE))
    return rows


def sort_cycle_rows_newest_first(harnesses: List[dict]) -> List[Tuple[dict, dict]]:
    """모든 하네스의 (하네스, 사이클). `started_at` 내림차순, 같으면 `label`, 사이클 이름순. 시작 시각이 없으면 맨 뒤."""
    pairs = [(harness, cycle) for harness in harnesses for cycle in harness["cycles"]]
    by_label_and_name = sorted(pairs, key=lambda pair: (pair[0]["label"], pair[1]["name"]))
    return sorted(by_label_and_name, key=lambda pair: pair[1]["started_at"] or "", reverse=True)


def render_ps(config_dir: Path, include_finished: bool) -> str:
    status, daemon_port = load_status(config_dir, include_finished)
    if not status["harnesses"]:
        return NO_HARNESS_MESSAGE + "\n"
    now = datetime.datetime.now()
    rows = [PS_HEADERS]
    for harness, cycle in sort_cycle_rows_newest_first(status["harnesses"]):
        rows.append(make_cycle_row(harness["label"], cycle, now))
    rows.extend(make_harness_only_rows(status["harnesses"]))
    lines = format_table(rows, terminal_columns())
    return "\n".join(lines) + "\n\n" + describe_source(daemon_port) + "\n"


# ---------- 하네스 기준 보기 ----------

def make_timeline_row(cycle: dict) -> List[str]:
    """`TIMELINE_HEADERS` 순서의 표 줄. 끝난 사이클은 위치, 세션, 지금 하는 일이 `-`다."""
    if cycle["is_finished"]:
        position = session = current_action = EMPTY_CELL
    else:
        position = describe_position_with_warning(cycle)
        session = cycle["session"]["state"]
        current_action = describe_current_action(cycle)
    return [
        format_moment(cycle["started_at"]),
        format_moment(cycle["ended_at"]),
        format_duration(cycle["duration_seconds"]),
        format_duration(cycle.get("work_seconds")),
        cycle["name"],
        describe_cycle_state(cycle),
        position,
        session,
        current_action,
    ]


def describe_cycle_target(cycle: dict) -> str:
    """`요구사항 · 대상 저장소 (브랜치)`."""
    options = cycle["options"]
    repository = options.get(harness_files.OPTION_TARGET_REPOSITORY, EMPTY_CELL)
    branch = options.get(harness_files.OPTION_BRANCH, EMPTY_CELL)
    return f"{cycle['requirement'] or EMPTY_CELL}{DETAIL_SEPARATOR}{repository} ({branch})"


def describe_start_date(cycle: dict) -> str:
    """날짜 구분 줄의 글. 시작 날짜 `YYYY-MM-DD`, 시작 시각이 없으면 `UNKNOWN_DATE_LINE`."""
    if cycle["started_at"] is None:
        return UNKNOWN_DATE_LINE
    return cycle["started_at"][:10]


def format_timeline_table(harness: dict, terminal_width: Optional[int]) -> List[str]:
    """하네스의 사이클을 시작 날짜별로 묶은 표. 사이클이 없으면 `사이클이 없습니다.` 한 줄.

    `harness["cycles"]` 순서(시작 시각 최신순)를 따른다. 날짜가 바뀌는 곳마다 날짜 줄을 넣고, 사이클 표 줄
    아래에 `describe_cycle_target`을 들여 써 넣는다. `terminal_width`가 있으면 줄을 그 폭에 맞춰 자른다.
    """
    if not harness["cycles"]:
        return ["사이클이 없습니다."]
    rows = [TIMELINE_HEADERS] + [make_timeline_row(cycle) for cycle in harness["cycles"]]
    table_lines = format_table(rows, terminal_width)
    indent = " " * (START_COLUMN_WIDTH + len(COLUMN_GAP))
    target_width = None if terminal_width is None else max(terminal_width - len(indent), display_width(ELLIPSIS))
    lines = [table_lines[0]]
    previous_date_line = None
    for cycle, table_line in zip(harness["cycles"], table_lines[1:]):
        date_line = describe_start_date(cycle)
        if date_line != previous_date_line:
            lines.append(date_line)
            previous_date_line = date_line
        lines.append(table_line)
        target_text = describe_cycle_target(cycle)
        lines.append(indent + (target_text if target_width is None else truncate_to_width(target_text, target_width)))
    return lines


def render_harness_timeline(harness: dict, terminal_width: Optional[int]) -> List[str]:
    """`history`의 하네스 묶음. 머리 줄 `label · 경로`, 하네스를 읽지 못했으면 `오류: <이유>`, 아니면 사이클 표."""
    lines = [f"{harness['label']}{DETAIL_SEPARATOR}{harness['path']}"]
    if harness["error"]:
        lines.append(f"오류: {harness['error']}")
    else:
        lines.extend(format_timeline_table(harness, terminal_width))
    return lines


def print_json(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


# ---------- 명령 ----------

def run_add(args, config_dir: Path) -> int:
    harness_path = snapshot.to_absolute_path(args.harness_folder)
    if not os.path.isdir(harness_path):
        raise UserInputError(f"폴더가 없습니다: {harness_path}")
    if not harness_files.is_harness_folder(harness_path):
        raise UserInputError(f"하네스 폴더가 아닙니다(harness.local.json도 cycles/도 없음): {harness_path}")
    settings = config.load_config(config_dir)
    title = snapshot.make_title(harness_files.read_harness_name(harness_path), harness_path)
    if harness_path in settings["harnesses"]:
        print(f"이미 등록한 하네스입니다: {title} ({harness_path})")
        return EXIT_SUCCESS
    settings["harnesses"].append(harness_path)
    config.save_config(config_dir, settings)
    print(f"등록했습니다: {title} ({harness_path})")
    return EXIT_SUCCESS


def read_title_safely(harness_path: str) -> str:
    try:
        name = harness_files.read_harness_name(harness_path)
    except OSError:
        name = None
    return snapshot.make_title(name, harness_path)


def run_remove(args, config_dir: Path) -> int:
    settings = config.load_config(config_dir)
    harness_path = snapshot.select_harness_path(settings["harnesses"], args.harness)
    title = read_title_safely(harness_path)
    settings["harnesses"].remove(harness_path)
    config.save_config(config_dir, settings)
    print(f"등록을 뺐습니다: {title} ({harness_path})")
    return EXIT_SUCCESS


def run_list(args, config_dir: Path) -> int:
    status, daemon_port = load_status(config_dir, include_finished=False)
    if not status["harnesses"]:
        print(NO_HARNESS_MESSAGE)
        return EXIT_SUCCESS
    rows = [LIST_HEADERS]
    for harness in status["harnesses"]:
        if harness["error"]:
            cycle_summary = f"오류: {harness['error']}"
        else:
            cycle_summary = str(len(harness["cycles"]))
        rows.append([harness["label"], harness["path"], cycle_summary])
    print("\n".join(format_table(rows, terminal_columns())))
    print()
    print(describe_source(daemon_port))
    return EXIT_SUCCESS


def run_ps(args, config_dir: Path) -> int:
    if args.json:
        status, _ = load_status(config_dir, args.all)
        print_json(status)
        return EXIT_SUCCESS
    sys.stdout.write(render_ps(config_dir, args.all))
    return EXIT_SUCCESS


def print_harness_detail(harness: dict, daemon_port: Optional[int]) -> None:
    print(harness["label"])
    print(f"경로: {harness['path']}")
    print(f"이름: {harness['name'] or '없음 (하네스에서 ./init <이름>으로 정한다)'}")
    if harness["error"]:
        print(f"오류: {harness['error']}")
    else:
        print()
        print("\n".join(format_timeline_table(harness, terminal_columns())))
    print()
    print(describe_source(daemon_port))


def run_history(args, config_dir: Path) -> int:
    if args.harness is not None:
        harness, daemon_port = load_harness_detail(config_dir, args.harness)
        harnesses = [harness]
        json_value = harness
    else:
        status, daemon_port = load_status(config_dir, include_finished=True)
        harnesses = status["harnesses"]
        json_value = status
    if args.json:
        print_json(json_value)
        return EXIT_SUCCESS
    if not harnesses:
        print(NO_HARNESS_MESSAGE)
        return EXIT_SUCCESS
    blocks = ["\n".join(render_harness_timeline(harness, terminal_columns())) for harness in harnesses]
    print("\n\n".join(blocks))
    print()
    print(describe_source(daemon_port))
    return EXIT_SUCCESS


def describe_running_agent(agent: dict, now: datetime.datetime) -> str:
    since = datetime.datetime.fromisoformat(agent["since"])
    elapsed_seconds = max(int((now - since).total_seconds()), 0)
    return (
        f"{agent['agent'] or EMPTY_CELL} ({agent['agent_id'] or EMPTY_CELL}) "
        f"{format_clock(agent['since'], now)}부터, {format_elapsed(elapsed_seconds)}째"
    )


def print_section(title: str, lines: List[str]) -> None:
    print()
    print(title)
    for line in lines or ["없음"]:
        print(f"{SECTION_INDENT}{line}")


def find_section_table_width() -> Optional[int]:
    """`print_section` 안에 들여 쓰는 표의 폭. 터미널이 아니면 None."""
    columns = terminal_columns()
    if columns is None:
        return None
    return columns - display_width(SECTION_INDENT)


def print_cycle_detail(detail: dict, daemon_port: Optional[int]) -> None:
    now = datetime.datetime.now()
    options = detail["options"]
    print(f"{detail['harness']['label']} / {detail['name']}")
    if detail["error"]:
        print(f"오류: {detail['error']}")
    print(f"요구사항: {detail['requirement'] or EMPTY_CELL}")
    print(
        f"대상 저장소: {options.get(harness_files.OPTION_TARGET_REPOSITORY, EMPTY_CELL)}"
        f" (브랜치 {options.get(harness_files.OPTION_BRANCH, EMPTY_CELL)})"
    )
    print(
        f"검토 모드: 설계 {options.get(harness_files.OPTION_DESIGN_REVIEW, EMPTY_CELL)}"
        f" · 결과 {options.get(harness_files.OPTION_RESULT_REVIEW, EMPTY_CELL)}"
    )
    print(f"검사 명령: {options.get(harness_files.OPTION_CHECK_COMMAND, EMPTY_CELL)}")
    print(f"시작: {format_moment(detail['started_at'])}")
    print(f"끝: {format_moment(detail['ended_at'])}")
    print(f"걸린 시간: {format_duration(detail['duration_seconds'])}")
    print(f"작업 시간: {format_duration(detail.get('work_seconds'))}")
    print(f"위치: {describe_position(detail)}")
    print(f"피드백: {describe_feedback_counts(detail['feedback'])}")
    print(f"상태: {detail['state']}")
    print(f"세션: {describe_session(detail['session'], now)}")
    print(f"마지막 활동: {describe_last_activity(detail, now)}")
    print(f"--here 세션 ID: {detail['session_id'] or EMPTY_CELL}")
    print_section("실행 중인 에이전트", [describe_running_agent(agent, now) for agent in detail["running_agents"]])
    print_section(
        "최근 행동",
        [describe_recent_action(action, now) for action in detail["recent_actions"]],
    )
    last_report = detail["last_report"]
    if last_report is None:
        print_section("마지막 보고", [])
    else:
        report_title = f"마지막 보고 ({last_report['agent'] or EMPTY_CELL} · {format_clock(last_report['time'], now)})"
        print_section(report_title, [last_report["report"]])
    history_rows = [HISTORY_HEADERS] + [
        [row["time"], row["task"], row["version"], row["action"], row["actor"], row["content"]]
        for row in detail["history"]
    ]
    history_lines = format_table(history_rows, find_section_table_width()) if detail["history"] else []
    print_section("이력", history_lines)
    print()
    print(describe_source(daemon_port))


def run_show(args, config_dir: Path) -> int:
    if args.cycle is None:
        value, daemon_port = load_harness_detail(config_dir, args.harness)
        print_detail = print_harness_detail
    else:
        value, daemon_port = load_cycle_detail(config_dir, args.harness, args.cycle)
        print_detail = print_cycle_detail
    if args.json:
        print_json(value)
    else:
        print_detail(value, daemon_port)
    return EXIT_SUCCESS


def run_watch(args, config_dir: Path) -> int:
    if args.interval < 0:
        raise UserInputError("-n에는 0 이상의 초를 줍니다.")
    try:
        for iteration in itertools.count(1):
            sys.stdout.write(CLEAR_SCREEN + render_ps(config_dir, args.all))
            sys.stdout.flush()
            if args.count is not None and iteration >= args.count:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print()
    return EXIT_SUCCESS


def run_config(args, config_dir: Path) -> int:
    settings = config.load_config(config_dir)
    validate_port(args.port)
    validate_port(args.web_port)
    for option_name, value in (("--log-max-bytes", args.log_max_bytes), ("--log-backup-count", args.log_backup_count)):
        if value is not None and value < 1:
            raise UserInputError(f"{option_name}는 1 이상으로 줍니다: {value}")
    changes = {
        "port": args.port,
        "web_port": args.web_port,
        "log_max_bytes": args.log_max_bytes,
        "log_backup_count": args.log_backup_count,
    }
    changed_values = {key: value for key, value in changes.items() if value is not None}
    if changed_values:
        settings.update(changed_values)
        config.save_config(config_dir, settings)
        print("설정을 저장했습니다.")
    print(f"설정 폴더: {config_dir}")
    print(f"포트: {settings['port']}")
    print(f"웹 포트: {settings['web_port']}")
    print(f"로그 크기 한도: {settings['log_max_bytes']} 바이트")
    print(f"로그 보관 개수: {settings['log_backup_count']}개")
    print(f"등록한 하네스: {len(settings['harnesses'])}개")
    if changed_values:
        print(
            "포트와 로그 설정은 데몬을 다시 띄워야 반영됩니다: developer-harness-monitor daemon stop 뒤 developer-harness-monitor daemon start."
            " 웹 대시보드는 developer-harness-monitor web stop 뒤 developer-harness-monitor web start"
        )
    return EXIT_SUCCESS


def validate_port(port: Optional[int]) -> None:
    if port is not None and not 0 <= port <= MAX_PORT:
        raise UserInputError(f"포트는 0부터 {MAX_PORT} 사이로 줍니다: {port}")


def run_daemon_command(args, config_dir: Path) -> int:
    validate_port(args.port)
    if args.action == "start":
        return daemon.start_daemon(config_dir, args.port)
    if args.action == "stop":
        return daemon.stop_daemon(config_dir)
    if args.action == "status":
        return daemon.print_daemon_status(config_dir)
    return daemon.run_daemon(config_dir, args.port)


def run_web_command(args, config_dir: Path) -> int:
    validate_port(args.port)
    if args.action == "start":
        return web.start_web(config_dir, args.port)
    if args.action == "stop":
        return web.stop_web(config_dir)
    if args.action == "status":
        exit_code = web.print_web_status(config_dir)
        if exit_code == EXIT_SUCCESS:
            print(describe_source(find_running_daemon_port(config_dir)))
        return exit_code
    return web.run_web(config_dir, args.port)


# ---------- 인자 ----------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="developer-harness-monitor", description="여러 개발자 하네스의 작업 사이클 상태를 보여 준다."
    )
    parser.add_argument(
        "--config-dir", help="설정 폴더. 없으면 환경 변수 DEVELOPER_HARNESS_MONITOR_HOME, 그것도 없으면 ~/.developer-harness-monitor"
    )
    commands = parser.add_subparsers(dest="command", metavar="<명령>")
    commands.required = True

    add_parser = commands.add_parser("add", help="하네스 등록")
    add_parser.add_argument("harness_folder", metavar="<하네스 폴더>")
    add_parser.set_defaults(handler=run_add)

    remove_parser = commands.add_parser("remove", help="등록 빼기. 이름, title, label, 경로로 지정")
    remove_parser.add_argument("harness", metavar="<하네스>")
    remove_parser.set_defaults(handler=run_remove)

    list_parser = commands.add_parser("list", help="등록한 하네스: 이름, 경로, 진행 중인 사이클 수 또는 오류")
    list_parser.set_defaults(handler=run_list)

    ps_parser = commands.add_parser("ps", help="사이클마다 한 줄")
    ps_parser.add_argument("-a", "--all", action="store_true", help="끝난 사이클도 보인다")
    ps_parser.add_argument("--json", action="store_true", help="API와 같은 JSON으로 출력")
    ps_parser.set_defaults(handler=run_ps)

    history_parser = commands.add_parser("history", help="하네스마다 사이클을 시작 시각 최신순으로 묶어 보인다")
    history_parser.add_argument("harness", metavar="<하네스>", nargs="?")
    history_parser.add_argument("--json", action="store_true", help="API와 같은 JSON으로 출력")
    history_parser.set_defaults(handler=run_history)

    show_parser = commands.add_parser("show", help="하네스 하나 또는 사이클 하나를 자세히")
    show_parser.add_argument("harness", metavar="<하네스>")
    show_parser.add_argument("cycle", metavar="<사이클>", nargs="?")
    show_parser.add_argument("--json", action="store_true", help="API와 같은 JSON으로 출력")
    show_parser.set_defaults(handler=run_show)

    watch_parser = commands.add_parser("watch", help="ps를 주기적으로 새로 고침")
    watch_parser.add_argument("-a", "--all", action="store_true", help="끝난 사이클도 보인다")
    watch_parser.add_argument(
        "-n", dest="interval", type=float, default=DEFAULT_WATCH_INTERVAL_SECONDS, metavar="초", help="새로 고침 간격"
    )
    watch_parser.add_argument("--count", type=int, metavar="횟수", help="이만큼 출력하고 끝낸다")
    watch_parser.set_defaults(handler=run_watch)

    config_parser = commands.add_parser("config", help="설정 보기와 바꾸기")
    config_parser.add_argument("--port", type=int, help="데몬 포트")
    config_parser.add_argument("--web-port", type=int, help="웹 대시보드 포트")
    config_parser.add_argument("--log-max-bytes", type=int, metavar="N", help="daemon.log 한 파일의 크기 한도(바이트)")
    config_parser.add_argument(
        "--log-backup-count", type=int, metavar="N", help="돌린 뒤 남기는 daemon.log.1 ~ .N 파일 수"
    )
    config_parser.set_defaults(handler=run_config)

    daemon_parser = commands.add_parser("daemon", help="데몬 시작, 중지, 상태 확인, 포그라운드 실행")
    daemon_parser.add_argument("action", choices=["start", "stop", "status", "run"])
    daemon_parser.add_argument("--port", type=int, help="포트. 없으면 config.json의 port, 0이면 운영체제가 고른다")
    daemon_parser.set_defaults(handler=run_daemon_command)

    web_parser = commands.add_parser("web", help="웹 대시보드 시작, 중지, 상태 확인, 포그라운드 실행")
    web_parser.add_argument("action", choices=["start", "stop", "status", "run"])
    web_parser.add_argument("--port", type=int, help="포트. 없으면 config.json의 web_port, 0이면 운영체제가 고른다")
    web_parser.set_defaults(handler=run_web_command)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    config_dir = config.resolve_config_dir(args.config_dir, os.environ, Path.home())
    try:
        return args.handler(args, config_dir)
    except (UserInputError, snapshot.NotFoundError, snapshot.AmbiguousError, config.ConfigError) as error:
        print(f"오류: {error}", file=sys.stderr)
        return EXIT_USER_ERROR
