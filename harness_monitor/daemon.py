"""데몬: HTTP 서버(대시보드와 JSON API), 시작, 중지, 상태 확인.

데몬은 `127.0.0.1`에만 열고 인증이 없다. 요청마다 config.json을 다시 읽으므로 하네스 등록은 데몬을 다시 띄우지
않아도 반영된다. 세션 상태의 프로세스 확인은 데몬과 Claude Code가 같은 기계에서 같은 사용자로 돈다고 본다.

daemon.log에는 데몬 시작과 끝, 오류 응답(4xx, 5xx), 처리하지 못한 예외만 쓴다. 성공한 요청은 쓰지 않는다.
데몬이 파일을 직접 열고 한 파일이 `log_max_bytes`를 넘기 전에 daemon.log.1 ~ .N(`log_backup_count`)으로 돌린다.
"""

import datetime
import http.client
import json
import logging
import logging.handlers
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from harness_monitor import config, snapshot

APP_NAME = "harness-monitor"
HOST = "127.0.0.1"
EXECUTABLE_PATH = Path(__file__).resolve().parent.parent / APP_NAME
DASHBOARD_PATH = Path(__file__).resolve().parent / "dashboard.html"

HEALTH_TIMEOUT_SECONDS = 1.0
START_TIMEOUT_SECONDS = 5.0
STOP_TIMEOUT_SECONDS = 5.0
KILL_TIMEOUT_SECONDS = 2.0
POLL_INTERVAL_SECONDS = 0.1
LOG_TAIL_LINE_COUNT = 10

LOG_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"
NULL_DEVICE_PATH = "/dev/null"
STDOUT_FILE_DESCRIPTOR = 1
STDERR_FILE_DESCRIPTOR = 2
HTTP_ERROR_STATUS_MIN = 400

STATE_STOPPED = "stopped"
STATE_RUNNING = "running"
STATE_STALE = "stale"
STATE_UNRESPONSIVE = "unresponsive"

DaemonState = namedtuple("DaemonState", ["kind", "pid", "info"])
DaemonState.__doc__ = """`inspect_daemon`의 판단.

- `kind`: `stopped`(daemon.json 없음), `running`(응답함), `stale`(남은 daemon.json),
  `unresponsive`(이 설정 폴더의 데몬 프로세스가 살아 있지만 응답하지 않음)
- `pid`, `info`: daemon.json의 pid와 내용. 없거나 읽지 못하면 None
"""

JSON_CONTENT_TYPE = "application/json; charset=utf-8"
HTML_CONTENT_TYPE = "text/html; charset=utf-8"


def daemon_url(port: int) -> str:
    return f"http://{HOST}:{port}/"


def now_text() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


# ---------- 프로세스 확인 ----------

def read_process_state(pid: int) -> Optional[str]:
    """Linux `/proc/<pid>/stat`의 상태 글자(`R`, `S`, `T`, `Z` 등). 읽을 수 없으면 None."""
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as stat_file:
            stat_text = stat_file.read()
    except OSError:
        return None
    # "1234 (python3) S 1 ..." 프로세스 이름에 괄호와 공백이 들어갈 수 있어 마지막 ")" 뒤를 본다
    fields_after_name = stat_text.rpartition(")")[2].split()
    return fields_after_name[0] if fields_after_name else None


def is_process_alive(pid: int) -> bool:
    """pid의 프로세스가 있으면 True. Linux에서 좀비(`Z`)는 끝난 것으로 본다."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return read_process_state(pid) != "Z"


def read_process_command(pid: int) -> Optional[List[str]]:
    """Linux `/proc/<pid>/cmdline`의 인자 목록. 읽을 수 없으면(macOS 포함) None."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as cmdline_file:
            raw_command = cmdline_file.read()
    except OSError:
        return None
    return [arg.decode("utf-8", errors="replace") for arg in raw_command.split(b"\0") if arg]


def contains_sequence(args: List[str], sequence: List[str]) -> bool:
    length = len(sequence)
    return any(args[index:index + length] == sequence for index in range(len(args) - length + 1))


def find_option_value(args: List[str], option: str) -> Optional[str]:
    for index, arg in enumerate(args):
        if arg == option and index + 1 < len(args):
            return args[index + 1]
        if arg.startswith(option + "="):
            return arg[len(option) + 1:]
    return None


def is_monitor_daemon_command(args: List[str], config_dir) -> bool:
    """프로세스 인자 목록이 이 설정 폴더의 `harness-monitor daemon run`이면 True.

    `--config-dir`가 없으면(환경 변수로 설정 폴더를 정하고 직접 띄운 경우) 설정 폴더는 비교하지 않는다.
    """
    is_monitor_program = any(Path(arg).name == APP_NAME for arg in args) or contains_sequence(
        args, ["-m", "harness_monitor"]
    )
    if not is_monitor_program or not contains_sequence(args, ["daemon", "run"]):
        return False
    given_config_dir = find_option_value(args, "--config-dir")
    if given_config_dir is None:
        return True
    return os.path.abspath(given_config_dir) == os.path.abspath(str(config_dir))


def fetch_health(port: int, timeout_seconds: float) -> Optional[dict]:
    """`/api/health`의 응답. 응답이 없거나 이 프로그램의 응답이 아니면 None."""
    try:
        with urllib.request.urlopen(f"{daemon_url(port)}api/health", timeout=timeout_seconds) as response:
            health = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        return None
    if not isinstance(health, dict) or health.get("app") != APP_NAME:
        return None
    return health


def inspect_daemon(config_dir) -> DaemonState:
    """설정 폴더의 daemon.json과 그 프로세스를 보고 데몬 상태를 판단한다. 아무것도 바꾸지 않는다."""
    try:
        info = config.read_daemon_info(config_dir)
    except ValueError:
        return DaemonState(STATE_STALE, None, None)
    if info is None:
        return DaemonState(STATE_STOPPED, None, None)
    pid = info["pid"]
    health = fetch_health(info["port"], HEALTH_TIMEOUT_SECONDS)
    if health is not None and health.get("pid") == pid:
        return DaemonState(STATE_RUNNING, pid, info)
    if not is_process_alive(pid):
        return DaemonState(STATE_STALE, pid, info)
    process_command = read_process_command(pid)
    if process_command is not None and is_monitor_daemon_command(process_command, config_dir):
        return DaemonState(STATE_UNRESPONSIVE, pid, info)
    return DaemonState(STATE_STALE, pid, info)


# ---------- 로그 ----------

LOGGER = logging.getLogger("harness_monitor.daemon")
LOGGER.setLevel(logging.INFO)
LOGGER.propagate = False


class ByteSizeRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """한 줄을 쓰기 전에 파일이 `maxBytes`에 닿을 것 같으면 먼저 돌린다.

    표준 구현은 글자 수로 재서 한국어 줄이 들어가면 파일이 한도를 넘는다. 여기서는 UTF-8 바이트로 잰다.
    한 줄이 한도보다 길지 않으면 어느 파일도 한도를 넘지 않는다.
    """

    def shouldRollover(self, record: logging.LogRecord) -> bool:
        if self.stream is None:
            self.stream = self._open()
        self.stream.seek(0, os.SEEK_END)
        position = self.stream.tell()
        line_bytes = len(f"{self.format(record)}\n".encode("utf-8"))
        return position > 0 and position + line_bytes >= self.maxBytes


def is_stderr_daemon_log(log_path: Path) -> bool:
    """fd 2가 `log_path`와 같은 파일이면 True. `daemon start`가 띄운 데몬이 이 경우다."""
    try:
        stderr_stat = os.fstat(STDERR_FILE_DESCRIPTOR)
        log_stat = os.stat(log_path)
    except OSError:
        return False
    return (stderr_stat.st_dev, stderr_stat.st_ino) == (log_stat.st_dev, log_stat.st_ino)


def redirect_standard_streams_to_null() -> None:
    """fd 1, 2를 `/dev/null`로 돌려, 돌린 뒤의 옛 daemon.log를 계속 쥐고 쓰지 않게 한다."""
    null_descriptor = os.open(NULL_DEVICE_PATH, os.O_WRONLY)
    try:
        os.dup2(null_descriptor, STDOUT_FILE_DESCRIPTOR)
        os.dup2(null_descriptor, STDERR_FILE_DESCRIPTOR)
    finally:
        os.close(null_descriptor)


def open_daemon_log(config_dir: Path, max_bytes: int, backup_count: int) -> logging.Handler:
    """daemon.log를 직접 열어 `LOGGER`에 붙이고 그 파일 핸들러를 돌려준다. 끝낼 때 `close_daemon_log`로 닫는다.

    fd 2가 daemon.log이면(`daemon start`) fd 1, 2를 `/dev/null`로 돌린다. 아니면(포그라운드 `daemon run`)
    터미널(stderr)에도 같은 줄을 보인다.
    """
    log_path = config.daemon_log_path(config_dir)
    formatter = logging.Formatter("%(asctime)s %(message)s", datefmt=LOG_TIME_FORMAT)
    file_handler = ByteSizeRotatingFileHandler(
        log_path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    LOGGER.addHandler(file_handler)
    if is_stderr_daemon_log(log_path):
        redirect_standard_streams_to_null()
    else:
        terminal_handler = logging.StreamHandler(sys.stderr)
        terminal_handler.setFormatter(formatter)
        LOGGER.addHandler(terminal_handler)
    return file_handler


def close_daemon_log() -> None:
    for handler in list(LOGGER.handlers):
        LOGGER.removeHandler(handler)
        handler.close()


# ---------- HTTP 서버 ----------

class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class MonitorServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, config_dir: Path):
        super().__init__((HOST, port), MonitorRequestHandler)
        self.config_dir = config_dir
        self.started_at = now_text()

    @property
    def port(self) -> int:
        return self.server_address[1]

    def handle_error(self, request, client_address) -> None:
        """요청 처리 중 잡히지 않은 예외를 traceback과 함께 daemon.log에 남긴다. 호출은 `except` 블록 안이어야 한다."""
        LOGGER.exception("처리하지 못한 예외: %s:%s", client_address[0], client_address[1])


def require_query_value(query: dict, key: str) -> str:
    values = query.get(key)
    if not values or not values[0]:
        raise ApiError(400, f"{key} 인자가 필요합니다")
    return values[0]


def is_flag_set(query: dict, key: str) -> bool:
    return (query.get(key) or [""])[0] in ("1", "true", "yes")


# (상태 코드, Content-Type, 본문)
Response = Tuple[int, str, bytes]


def render_json(value: dict, status: int = 200) -> Response:
    return status, JSON_CONTENT_TYPE, json.dumps(value, ensure_ascii=False).encode("utf-8")


class MonitorRequestHandler(BaseHTTPRequestHandler):
    server: MonitorServer
    server_version = APP_NAME

    def do_GET(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        routes = {
            "/": self.render_dashboard,
            "/api/health": self.render_health,
            "/api/status": self.render_status,
            "/api/harness": self.render_harness,
            "/api/cycle": self.render_cycle,
        }
        try:
            route = routes.get(url.path)
            if route is None:
                raise ApiError(404, f"없는 경로입니다: {url.path}")
            status, content_type, body = route(query)
        except ApiError as error:
            status, content_type, body = render_json({"error": error.message}, error.status)
        except snapshot.NotFoundError as error:
            status, content_type, body = render_json({"error": str(error)}, 404)
        except snapshot.AmbiguousError as error:
            status, content_type, body = render_json({"error": str(error)}, 409)
        except config.ConfigError as error:
            status, content_type, body = render_json({"error": str(error)}, 500)
        except OSError as error:
            status, content_type, body = render_json({"error": f"파일을 읽을 수 없습니다: {error}"}, 500)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def render_dashboard(self, query: dict) -> Response:
        return 200, HTML_CONTENT_TYPE, DASHBOARD_PATH.read_bytes()

    def render_health(self, query: dict) -> Response:
        health = {"app": APP_NAME, "pid": os.getpid(), "port": self.server.port, "started_at": self.server.started_at}
        return render_json(health)

    def render_status(self, query: dict) -> Response:
        settings = config.load_config(self.server.config_dir)
        status = snapshot.build_status(
            settings["harnesses"],
            datetime.datetime.now(),
            include_finished=is_flag_set(query, "all"),
            source="daemon",
        )
        return render_json(status)

    def render_harness(self, query: dict) -> Response:
        spec = require_query_value(query, "harness")
        settings = config.load_config(self.server.config_dir)
        harness_path = snapshot.select_harness_path(settings["harnesses"], spec)
        harness = snapshot.build_harness(harness_path, datetime.datetime.now(), include_finished=True)
        return render_json(harness)

    def render_cycle(self, query: dict) -> Response:
        spec = require_query_value(query, "harness")
        cycle_name = require_query_value(query, "cycle")
        settings = config.load_config(self.server.config_dir)
        harness_path = snapshot.select_harness_path(settings["harnesses"], spec)
        detail = snapshot.build_cycle_detail(harness_path, cycle_name, datetime.datetime.now())
        return render_json(detail)

    def log_request(self, code="-", size="-"):
        if int(code) >= HTTP_ERROR_STATUS_MIN:
            super().log_request(code, size)

    def log_message(self, format, *args):
        LOGGER.info("%s %s", self.address_string(), format % args)


# ---------- 명령 ----------

def raise_system_exit(signal_number, frame):
    raise SystemExit(0)


def run_daemon(config_dir: Path, port: Optional[int]) -> int:
    """포그라운드에서 서버를 돌린다. SIGTERM, SIGINT를 받으면 서버를 닫고 daemon.json을 지운다."""
    config.ensure_config_dir(config_dir)
    state = inspect_daemon(config_dir)
    if state.kind in (STATE_RUNNING, STATE_UNRESPONSIVE):
        print(f"이 설정 폴더의 데몬(pid {state.pid})이 이미 떠 있습니다: {config_dir}", file=sys.stderr)
        return 1
    settings = config.load_config(config_dir)
    max_bytes, backup_count = config.read_log_settings(settings)
    chosen_port = settings["port"] if port is None else port
    try:
        server = MonitorServer(chosen_port, config_dir)
    except OSError as error:
        print(f"{HOST}:{chosen_port}에서 서버를 열 수 없습니다: {error}", file=sys.stderr)
        return 1
    exit_code = 0
    try:
        open_daemon_log(config_dir, max_bytes, backup_count)
        # 시그널 처리기에서 server.shutdown()을 부르면 serve_forever와 서로 기다려 멈춘다.
        # SystemExit을 일으켜 serve_forever를 빠져나오고 finally에서 정리한다.
        signal.signal(signal.SIGTERM, raise_system_exit)
        signal.signal(signal.SIGINT, raise_system_exit)
        config.write_daemon_info(
            config_dir,
            {
                "pid": os.getpid(),
                "host": HOST,
                "port": server.port,
                "started_at": server.started_at,
                "config_dir": str(config_dir),
            },
        )
        LOGGER.info("데몬 시작: pid %s, %s", os.getpid(), daemon_url(server.port))
        server.serve_forever()
    except Exception:
        # fd 2를 /dev/null로 돌렸으므로 여기서 남기지 않으면 사라진다.
        LOGGER.exception("데몬이 예외로 멈췄습니다")
        exit_code = 1
    finally:
        server.server_close()
        remove_own_daemon_info(config_dir)
        LOGGER.info("데몬 끝: pid %s", os.getpid())
        close_daemon_log()
    return exit_code


def remove_own_daemon_info(config_dir: Path) -> None:
    """daemon.json이 이 프로세스의 것일 때만 지운다. 그 사이 다른 데몬이 쓴 파일은 남긴다."""
    try:
        info = config.read_daemon_info(config_dir)
    except ValueError:
        return
    if info is not None and info["pid"] == os.getpid():
        config.remove_daemon_info(config_dir)


def wait_until_ended(pid: int, timeout_seconds: float) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not is_process_alive(pid):
            return True
        time.sleep(POLL_INTERVAL_SECONDS)
    return not is_process_alive(pid)


def end_process(pid: int) -> None:
    """pid 하나에 SIGTERM을 보내고, 5초 안에 끝나지 않으면 SIGKILL을 보낸다.

    프로세스 그룹이 아니라 pid 하나에만 보낸다. 직접 띄운 `daemon run`은 셸과 같은 그룹에 있다.
    """
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    if wait_until_ended(pid, STOP_TIMEOUT_SECONDS):
        return
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    wait_until_ended(pid, KILL_TIMEOUT_SECONDS)


def read_log_tail(config_dir: Path) -> str:
    try:
        lines = config.daemon_log_path(config_dir).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-LOG_TAIL_LINE_COUNT:])


def wait_for_started_daemon(process: subprocess.Popen, config_dir: Path) -> Optional[dict]:
    """띄운 데몬이 daemon.json을 쓰고 `/api/health`에 응답하면 daemon.json의 값. 먼저 끝나거나 시간이 지나면 None."""
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return None
        try:
            info = config.read_daemon_info(config_dir)
        except ValueError:
            info = None
        if info is not None and info["pid"] == process.pid:
            health = fetch_health(info["port"], HEALTH_TIMEOUT_SECONDS)
            if health is not None and health.get("pid") == process.pid:
                return info
        time.sleep(POLL_INTERVAL_SECONDS)
    return None


def start_daemon(config_dir: Path, port: Optional[int]) -> int:
    """데몬을 백그라운드로 띄운다. 이미 응답하는 데몬이 있으면 그 주소를 알리고 끝낸다."""
    config.ensure_config_dir(config_dir)
    state = inspect_daemon(config_dir)
    if state.kind == STATE_RUNNING:
        print(f"이미 실행 중: pid {state.pid}, {daemon_url(state.info['port'])}")
        return 0
    if state.kind == STATE_UNRESPONSIVE:
        print(
            f"데몬(pid {state.pid})이 떠 있지만 응답하지 않습니다. 먼저 harness-monitor daemon stop을 실행합니다.",
            file=sys.stderr,
        )
        return 1
    if state.kind == STATE_STALE:
        config.remove_daemon_info(config_dir)

    command = [sys.executable, str(EXECUTABLE_PATH), "--config-dir", str(config_dir), "daemon", "run"]
    if port is not None:
        command += ["--port", str(port)]
    with open(config.daemon_log_path(config_dir), "a", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            command, start_new_session=True, stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT
        )
    info = wait_for_started_daemon(process, config_dir)
    if info is not None:
        print(f"데몬을 시작했습니다: pid {info['pid']}, {daemon_url(info['port'])}")
        return 0

    if process.poll() is None:
        end_process(process.pid)
    process.wait()
    print("데몬을 시작하지 못했습니다. daemon.log의 마지막 줄:", file=sys.stderr)
    print(read_log_tail(config_dir), file=sys.stderr)
    return 1


def stop_daemon(config_dir: Path) -> int:
    """데몬을 끝낸다. 응답하는 데몬과 응답하지 않는 이 설정 폴더의 데몬에만 시그널을 보낸다."""
    state = inspect_daemon(config_dir)
    if state.kind in (STATE_STOPPED, STATE_STALE):
        config.remove_daemon_info(config_dir)
        print("실행 중이 아님")
        return 0
    end_process(state.pid)
    config.remove_daemon_info(config_dir)
    if state.kind == STATE_UNRESPONSIVE:
        print(f"응답하지 않는 데몬(pid {state.pid})을 끝냈습니다.")
    else:
        print(f"데몬(pid {state.pid})을 끝냈습니다.")
    return 0


def print_daemon_status(config_dir: Path) -> int:
    """실행 중이면 0, 아니면 3."""
    state = inspect_daemon(config_dir)
    if state.kind == STATE_UNRESPONSIVE:
        print(f"응답하지 않음: pid {state.pid}. harness-monitor daemon stop으로 끝냅니다.")
        return 3
    if state.kind != STATE_RUNNING:
        print("실행 중이 아님")
        return 3
    try:
        harness_count = str(len(config.load_config(config_dir)["harnesses"]))
    except config.ConfigError as error:
        harness_count = f"알 수 없음 ({error})"
    print("실행 중")
    print(f"pid: {state.pid}")
    print(f"주소: {daemon_url(state.info['port'])}")
    print(f"시작 시각: {state.info.get('started_at', '-')}")
    print(f"설정 폴더: {config_dir}")
    print(f"등록한 하네스: {harness_count}개")
    return 0
