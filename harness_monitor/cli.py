"""harness-monitor 명령 인터페이스.

`ps`, `show`, `watch`, `list`는 이 설정 폴더의 데몬이 응답하면 API로 받고, 아니면 하네스 파일을 직접 읽는다.
종료 코드: 성공 0, 사용자 입력 오류 1, `daemon status`에서 데몬이 꺼져 있음 3.
"""

import argparse
import datetime
import http.client
import itertools
import json
import os
import shutil
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, List, Optional, Tuple
from urllib.parse import urlencode

from harness_monitor import config, daemon, harness_files, snapshot

EXIT_SUCCESS = 0
EXIT_USER_ERROR = 1

API_TIMEOUT_SECONDS = 5.0
DEFAULT_WATCH_INTERVAL_SECONDS = 2.0
CLEAR_SCREEN = "\033[2J\033[H"
FEEDBACK_LIMIT_PER_ROUND = 5
MAX_PORT = 65535

COLUMN_GAP = "  "
ELLIPSIS = "…"
EMPTY_CELL = "-"
IDLE_STATE = "쉬는 중"
PS_HEADERS = ["하네스", "사이클", "작업", "단계", "회차", "상태", "세션", "피드백", "에이전트", "마지막 활동"]
LIST_HEADERS = ["하네스", "경로", "진행 중인 사이클"]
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
}
NO_HARNESS_MESSAGE = "등록한 하네스가 없습니다. harness-monitor add <하네스 폴더>로 등록합니다."
LOCAL_SOURCE_LINE = "데몬이 꺼져 있어 하네스 파일을 직접 읽음"


class UserInputError(Exception):
    """사람이 준 입력으로는 명령을 할 수 없다. 메시지는 사람에게 보여 줄 한국어 설명이다."""


class DaemonUnavailableError(Exception):
    """데몬 API 호출이 실패했다. 하네스 파일을 직접 읽는 쪽으로 넘어간다."""


# ---------- 데몬 API 또는 직접 읽기 ----------

def find_running_daemon_port(config_dir: Path) -> Optional[int]:
    state = daemon.inspect_daemon(config_dir)
    if state.kind != daemon.STATE_RUNNING:
        return None
    return state.info["port"]


def request_daemon(port: int, api_path: str) -> dict:
    """데몬 API의 JSON 응답.

    예외: 404이면 snapshot.NotFoundError, 409이면 snapshot.AmbiguousError(데몬의 설명을 그대로 담는다).
    그 밖의 실패는 DaemonUnavailableError.
    """
    url = daemon.daemon_url(port) + api_path.lstrip("/")
    try:
        with urllib.request.urlopen(url, timeout=API_TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        message = read_error_message(error)
        if error.code == 404 and message:
            raise snapshot.NotFoundError(message)
        if error.code == 409 and message:
            raise snapshot.AmbiguousError(message)
        raise DaemonUnavailableError(str(error))
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise DaemonUnavailableError(str(error))


def read_error_message(error: urllib.error.HTTPError) -> Optional[str]:
    try:
        body = json.loads(error.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return body.get("error") if isinstance(body, dict) else None


def load_view(config_dir: Path, api_path: str, build_locally: Callable[[], dict]) -> Tuple[dict, Optional[int]]:
    """(값, 받은 데몬의 포트). 데몬이 꺼져 있거나 API 호출이 실패하면 직접 읽고 포트는 None이다."""
    port = find_running_daemon_port(config_dir)
    if port is not None:
        try:
            return request_daemon(port, api_path), port
        except DaemonUnavailableError:
            pass
    return build_locally(), None


def describe_source(daemon_port: Optional[int]) -> str:
    if daemon_port is None:
        return LOCAL_SOURCE_LINE
    return f"데몬 {daemon.daemon_url(daemon_port)} 에서 받음"


def spec_for_daemon(spec: str) -> str:
    """하네스 지정을 데몬에 보낼 형태로. 경로는 데몬의 현재 폴더와 상관없게 절대 경로로 바꾼다.

    하네스 이름과 title에는 `/`가 들어가지 않으므로 `/`가 있으면 경로로 본다.
    """
    if os.sep in spec or spec in (".", ".."):
        return snapshot.to_absolute_path(spec)
    return spec


def load_status(config_dir: Path, include_finished: bool) -> Tuple[dict, Optional[int]]:
    def build_locally() -> dict:
        settings = config.load_config(config_dir)
        return snapshot.build_status(
            settings["harnesses"], datetime.datetime.now(), include_finished=include_finished, source="local"
        )

    api_path = "/api/status?all=1" if include_finished else "/api/status"
    return load_view(config_dir, api_path, build_locally)


def load_harness_detail(config_dir: Path, spec: str) -> Tuple[dict, Optional[int]]:
    def build_locally() -> dict:
        settings = config.load_config(config_dir)
        harness_path = snapshot.select_harness_path(settings["harnesses"], spec)
        return snapshot.build_harness(harness_path, datetime.datetime.now(), include_finished=True)

    api_path = "/api/harness?" + urlencode({"harness": spec_for_daemon(spec)})
    return load_view(config_dir, api_path, build_locally)


def load_cycle_detail(config_dir: Path, spec: str, cycle_name: str) -> Tuple[dict, Optional[int]]:
    def build_locally() -> dict:
        settings = config.load_config(config_dir)
        harness_path = snapshot.select_harness_path(settings["harnesses"], spec)
        return snapshot.build_cycle_detail(harness_path, cycle_name, datetime.datetime.now())

    api_path = "/api/cycle?" + urlencode({"harness": spec_for_daemon(spec), "cycle": cycle_name})
    return load_view(config_dir, api_path, build_locally)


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


def describe_last_activity(cycle: dict, now: datetime.datetime) -> str:
    """`HH:MM:SS <경과> 전 <agent> <tool> <target>`. 활동이 없으면 `-`."""
    last_activity = cycle["last_activity"]
    if last_activity is None:
        return EMPTY_CELL
    parts = [format_clock(last_activity["time"], now)]
    if cycle["idle_seconds"] is not None:
        parts.append(f"{format_elapsed(cycle['idle_seconds'])} 전")
    parts.append(describe_event(last_activity))
    return " ".join(part for part in parts if part)


def describe_session(session: dict, now: datetime.datetime) -> str:
    """`show`의 세션 줄. `일하는 중 (프로세스 996003, 02:10:53 기록 기준)`.

    알 수 없음이면 기록의 pid 값이 무엇이든 `프로세스 ID 없음`이다. 기록 없음이면 상태만 쓴다.
    """
    state = session["state"]
    if state == harness_files.SESSION_NO_RECORD:
        return state
    clock = format_clock(session["time"], now)
    if state == harness_files.SESSION_UNKNOWN:
        return f"{state} ({clock} 기록 기준, 프로세스 ID 없음)"
    return f"{state} (프로세스 {session['pid']}, {clock} 기록 기준)"


def describe_feedback(feedback: Optional[dict]) -> str:
    if feedback is None:
        return EMPTY_CELL
    return f"{feedback['developer']}/{feedback['human']}"


def describe_running_agents(cycle: dict) -> str:
    agent_kinds = [agent["agent"] or EMPTY_CELL for agent in cycle["running_agents"]]
    return ",".join(agent_kinds) or EMPTY_CELL


def make_cycle_row(title: str, cycle: dict, now: datetime.datetime) -> List[str]:
    return [
        title,
        cycle["name"],
        cycle["task"],
        cycle["stage"],
        f"{cycle['round']} {cycle['version']}",
        cycle["state"],
        cycle["session"]["state"],
        describe_feedback(cycle["feedback"]),
        describe_running_agents(cycle),
        describe_last_activity(cycle, now),
    ]


def make_harness_only_row(title: str, state_text: str) -> List[str]:
    row = [EMPTY_CELL] * len(PS_HEADERS)
    row[0] = title
    row[PS_HEADERS.index("상태")] = state_text
    return row


def make_harness_rows(harness: dict, now: datetime.datetime) -> List[List[str]]:
    """하네스 하나의 ps 줄. 오류면 `오류: <이유>` 한 줄, 사이클이 없으면 `쉬는 중` 한 줄."""
    if harness["error"]:
        return [make_harness_only_row(harness["title"], f"오류: {harness['error']}")]
    if not harness["cycles"]:
        return [make_harness_only_row(harness["title"], IDLE_STATE)]
    return [make_cycle_row(harness["title"], cycle, now) for cycle in harness["cycles"]]


def render_ps(config_dir: Path, include_finished: bool) -> str:
    status, daemon_port = load_status(config_dir, include_finished)
    if not status["harnesses"]:
        return NO_HARNESS_MESSAGE + "\n"
    now = datetime.datetime.now()
    rows = [PS_HEADERS]
    for harness in status["harnesses"]:
        rows.extend(make_harness_rows(harness, now))
    lines = format_table(rows, terminal_columns())
    return "\n".join(lines) + "\n\n" + describe_source(daemon_port) + "\n"


def print_json(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


# ---------- 명령 ----------

def run_add(args, config_dir: Path) -> int:
    harness_path = snapshot.to_absolute_path(args.harness_folder)
    if not os.path.isdir(harness_path):
        raise UserInputError(f"폴더가 없습니다: {harness_path}")
    if not harness_files.is_harness_folder(harness_path):
        raise UserInputError(f"하네스 폴더가 아닙니다(harness.local.md도 cycles/도 없음): {harness_path}")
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
        rows.append([harness["title"], harness["path"], cycle_summary])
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
    now = datetime.datetime.now()
    print(harness["title"])
    print(f"경로: {harness['path']}")
    print(f"이름: {harness['name'] or '없음 (하네스에서 ./init <이름>으로 정한다)'}")
    if harness["error"]:
        print(f"오류: {harness['error']}")
    print()
    if harness["cycles"]:
        rows = [PS_HEADERS] + [make_cycle_row(harness["title"], cycle, now) for cycle in harness["cycles"]]
        print("\n".join(format_table(rows, terminal_columns())))
    else:
        print("사이클이 없습니다.")
    print()
    print(describe_source(daemon_port))


def describe_position(cycle: dict) -> str:
    feedback = cycle["feedback"]
    if feedback is None:
        feedback_text = EMPTY_CELL
    else:
        feedback_text = (
            f"개발자 {feedback['developer']}/{FEEDBACK_LIMIT_PER_ROUND}, "
            f"사람 {feedback['human']}/{FEEDBACK_LIMIT_PER_ROUND}"
        )
    return (
        f"작업 {cycle['task']} · 단계 {cycle['stage']} · 회차 {cycle['round']} · 버전 {cycle['version']}"
        f" · 피드백 {feedback_text}"
    )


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
    print(f"{detail['harness']['title']} / {detail['name']}")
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
    print(f"위치: {describe_position(detail)}")
    print(f"상태: {detail['state']}")
    print(f"세션: {describe_session(detail['session'], now)}")
    print(f"마지막 활동: {describe_last_activity(detail, now)}")
    print(f"--here 세션 ID: {detail['session_id'] or EMPTY_CELL}")
    print_section("실행 중인 에이전트", [describe_running_agent(agent, now) for agent in detail["running_agents"]])
    print_section(
        "최근 행동",
        [f"{format_clock(entry['time'], now)} {describe_event(entry)}" for entry in detail["recent_actions"]],
    )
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
    if args.port is not None and not 0 <= args.port <= MAX_PORT:
        raise UserInputError(f"포트는 0부터 {MAX_PORT} 사이로 줍니다: {args.port}")
    for option_name, value in (("--log-max-bytes", args.log_max_bytes), ("--log-backup-count", args.log_backup_count)):
        if value is not None and value < 1:
            raise UserInputError(f"{option_name}는 1 이상으로 줍니다: {value}")
    changes = {
        "port": args.port,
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
    print(f"로그 크기 한도: {settings['log_max_bytes']} 바이트")
    print(f"로그 보관 개수: {settings['log_backup_count']}개")
    print(f"등록한 하네스: {len(settings['harnesses'])}개")
    if changed_values:
        print("포트와 로그 설정은 데몬을 다시 띄워야 반영됩니다: harness-monitor daemon stop 뒤 harness-monitor daemon start")
    return EXIT_SUCCESS


def run_daemon_command(args, config_dir: Path) -> int:
    if args.port is not None and not 0 <= args.port <= MAX_PORT:
        raise UserInputError(f"포트는 0부터 {MAX_PORT} 사이로 줍니다: {args.port}")
    if args.action == "start":
        return daemon.start_daemon(config_dir, args.port)
    if args.action == "stop":
        return daemon.stop_daemon(config_dir)
    if args.action == "status":
        return daemon.print_daemon_status(config_dir)
    return daemon.run_daemon(config_dir, args.port)


# ---------- 인자 ----------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="harness-monitor", description="여러 개발자 하네스의 작업 사이클 상태를 보여 준다."
    )
    parser.add_argument(
        "--config-dir", help="설정 폴더. 없으면 환경 변수 HARNESS_MONITOR_HOME, 그것도 없으면 ~/.harness-monitor"
    )
    commands = parser.add_subparsers(dest="command", metavar="<명령>")
    commands.required = True

    add_parser = commands.add_parser("add", help="하네스 등록")
    add_parser.add_argument("harness_folder", metavar="<하네스 폴더>")
    add_parser.set_defaults(handler=run_add)

    remove_parser = commands.add_parser("remove", help="등록 빼기. 이름, title, 경로로 지정")
    remove_parser.add_argument("harness", metavar="<하네스>")
    remove_parser.set_defaults(handler=run_remove)

    list_parser = commands.add_parser("list", help="등록한 하네스: 이름, 경로, 진행 중인 사이클 수 또는 오류")
    list_parser.set_defaults(handler=run_list)

    ps_parser = commands.add_parser("ps", help="사이클마다 한 줄")
    ps_parser.add_argument("-a", "--all", action="store_true", help="끝난 사이클도 보인다")
    ps_parser.add_argument("--json", action="store_true", help="API와 같은 JSON으로 출력")
    ps_parser.set_defaults(handler=run_ps)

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
    config_parser.add_argument("--log-max-bytes", type=int, metavar="N", help="daemon.log 한 파일의 크기 한도(바이트)")
    config_parser.add_argument(
        "--log-backup-count", type=int, metavar="N", help="돌린 뒤 남기는 daemon.log.1 ~ .N 파일 수"
    )
    config_parser.set_defaults(handler=run_config)

    daemon_parser = commands.add_parser("daemon", help="데몬 시작, 중지, 상태 확인, 포그라운드 실행")
    daemon_parser.add_argument("action", choices=["start", "stop", "status", "run"])
    daemon_parser.add_argument("--port", type=int, help="포트. 없으면 config.json의 port, 0이면 운영체제가 고른다")
    daemon_parser.set_defaults(handler=run_daemon_command)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    config_dir = config.resolve_config_dir(args.config_dir, os.environ, Path.home())
    try:
        return args.handler(args, config_dir)
    except (UserInputError, snapshot.NotFoundError, snapshot.AmbiguousError, config.ConfigError) as error:
        print(f"오류: {error}", file=sys.stderr)
        return EXIT_USER_ERROR
