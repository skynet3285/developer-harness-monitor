"""테스트 도우미: 가짜 하네스 만들기, 격리한 설정 폴더로 CLI 실행, 데몬과 띄운 프로세스 정리.

테스트는 저장소 루트에서 `python3 -m unittest discover -s tests`로 실행한다.
"""

import datetime
import json
import os
import pty
import select
import signal
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from developer_harness_monitor.service import is_process_alive

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
EXECUTABLE = REPOSITORY_ROOT / "developer-harness-monitor"

CLI_TIMEOUT_SECONDS = 20
HTTP_TIMEOUT_SECONDS = 5
SLEEPER_SECONDS = 600
PTY_READ_SIZE = 4096
EVENTS_WITHOUT_DETAIL = ("tool", "blocked")

DEFAULT_POSITION = {
    "작업": "설계",
    "작업 단계": "-",
    "회차": "1",
    "버전": "v1",
    "피드백": "0",
    "진행": "작성 중",
}
DEFAULT_OPTIONS = {
    "시작일": "2026-12-03",
    "대상 저장소": "workspace/shop-backend",
    "브랜치": "feature/coupon",
    "시작 커밋": "5f3a08c1a98bafac1f1ebc3df413ac25eaac52ee",
    "설계 검토": "자동",
    "결과 검토": "반자동",
    "검사 명령": "python3 -m unittest discover -s tests",
}
DEFAULT_HISTORY = [("12-03 01:42", "-", "-", "시작", "./cycle", "./cycle start")]


def make_harness(root, name: Optional[str] = None, folder_name: str = "harness") -> Path:
    """가짜 하네스 폴더. `name`이 있으면 `./init`과 같은 형식의 harness.local.json을 쓴다. `cycles/`는 항상 만든다."""
    harness = Path(root) / folder_name
    (harness / "cycles").mkdir(parents=True)
    if name is not None:
        (harness / "harness.local.json").write_text(
            json.dumps({"name": name}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return harness


def activity_entry(
    time: datetime.datetime,
    event: str,
    agent: str = "개발자",
    agent_id: Optional[str] = None,
    tool: Optional[str] = None,
    target: Optional[str] = None,
    detail: Optional[str] = None,
    pid=None,
    session_id: str = "session-1",
    description=None,
    report=None,
) -> dict:
    """cycle-activity.py 훅이 activity.log에 쓰는 것과 같은 항목.

    - `tool`, `blocked`가 아닌 이벤트는 `detail` 키를 늘 가진다(값이 없으면 null).
    - `description`, `report`가 None이면 키를 넣지 않는다(훅은 값이 없으면 키를 뺀다). 잘못된 값은 그대로 넣는다.
    - `pid`가 None이면 `pid` 키를 넣지 않는다. 프로세스 ID가 없는 옛 형식의 기록이다.
      잘못된 값(문자열, 0 등)은 그대로 넣는다.
    """
    entry = {"time": time.isoformat(timespec="seconds"), "session_id": session_id}
    if pid is not None:
        entry["pid"] = pid
    entry.update({"agent_id": agent_id, "agent": agent, "event": event})
    if tool is not None:
        entry["tool"] = tool
    if target is not None:
        entry["target"] = target
    if event not in EVENTS_WITHOUT_DETAIL:
        entry["detail"] = detail
    if description is not None:
        entry["description"] = description
    if report is not None:
        entry["report"] = report
    return entry


def format_record(cycle_name: str, position: Dict[str, str], options: Dict[str, str], history) -> str:
    """`./cycle start`가 만들고 개발자가 갱신하는 record.md와 같은 글."""
    option_lines = "".join(f"- {key}: {value}\n" for key, value in options.items())
    position_line = " / ".join(f"{key}: {value}" for key, value in position.items())
    history_rows = "".join("| " + " | ".join(row) + " |\n" for row in history)
    return (
        f"# {cycle_name}\n\n"
        f"## 옵션\n{option_lines}\n"
        f"## 현재 위치\n- {position_line}\n\n"
        "## 이력\n"
        "| 시각 | 작업 | 버전 | 일 | 누가 | 내용 |\n"
        "|---|---|---|---|---|---|\n"
        f"{history_rows}"
    )


def write_activity_file(path, activity: list) -> None:
    lines = [line if isinstance(line, str) else json.dumps(line, ensure_ascii=False) for line in activity]
    Path(path).write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def make_cycle(
    harness,
    cycle_name: str,
    position: Optional[Dict[str, str]] = None,
    options: Optional[Dict[str, str]] = None,
    history=None,
    activity: Optional[list] = None,
    rotated_activity: Optional[Dict[int, list]] = None,
    conversation_id: Optional[str] = None,
    requirement: Optional[str] = None,
    record_modified_at: Optional[datetime.datetime] = None,
) -> Path:
    """가짜 사이클 폴더.

    - `position`: 현재 위치에서 기본값(`DEFAULT_POSITION`)과 다른 칸만 준다.
    - `activity`: activity.log의 줄. dict는 JSON 한 줄로, 문자열은 그대로 쓴다(깨진 줄 시험용). None이면 파일이 없다.
    - `rotated_activity`: 돌린 파일(`activity.log.<번호>`, 번호는 1~3)의 줄. `activity`와 같은 형식이다.
    - `record_modified_at`: record.md의 수정 시각을 이 시각으로 돌린다.
    """
    folder = Path(harness) / "cycles" / cycle_name
    folder.mkdir(parents=True)
    record_text = format_record(
        cycle_name,
        {**DEFAULT_POSITION, **(position or {})},
        DEFAULT_OPTIONS if options is None else options,
        DEFAULT_HISTORY if history is None else history,
    )
    (folder / "record.md").write_text(record_text, encoding="utf-8")
    if activity is not None:
        write_activity_file(folder / "activity.log", activity)
    for number, rotated_lines in (rotated_activity or {}).items():
        write_activity_file(folder / f"activity.log.{number}", rotated_lines)
    if conversation_id is not None:
        (folder / "session").write_text(conversation_id + "\n", encoding="utf-8")
    if requirement is not None:
        (folder / "brief.md").write_text(
            f"# 브리프: {cycle_name}\n\n## 요구사항\n\n{requirement}\n\n## 옵션\n- 대상 저장소: workspace/shop-backend\n",
            encoding="utf-8",
        )
    if record_modified_at is not None:
        set_modified_at(folder / "record.md", record_modified_at)
    return folder


# 하네스 `cycle`의 `started_at()`과 같은 입력과 기대값. 기대값이 None이면 `cycle`은 record.md 수정 시각을 쓴다.
# (시작일 옵션, 이력 줄의 시각들, 기대 시작 시각)
STARTED_AT_CASES = [
    ("2026-12-03", ["12-03 01:42"], datetime.datetime(2026, 12, 3, 1, 42)),
    ("2026-12-31", ["12-31 23:50", "01-01 00:10"], datetime.datetime(2026, 12, 31, 23, 50)),
    ("2026-12-03", [], None),
    ("", ["12-03 01:42"], None),
    ("abcd-12-03", ["12-03 01:42"], None),
    ("2026-02-30", ["02-30 01:42"], None),
    ("2026-12-03", ["13-40 01:42"], None),
]


def format_history_time(moment: datetime.datetime) -> str:
    """하네스 `cycle`이 이력에 쓰는 시각 "MM-DD HH:MM"."""
    return moment.strftime("%m-%d %H:%M")


def make_timed_cycle(
    harness,
    cycle_name: str,
    started_at: datetime.datetime,
    state: str = "작성 중",
    ended_at: Optional[datetime.datetime] = None,
    **cycle_options,
) -> Path:
    """시작 시각이 `started_at`인 사이클. "시작일" 옵션과 이력 첫 줄이 그 시각이다.

    `ended_at`이 있으면 이력 마지막 줄을 그 시각으로 쓴다. 이력의 시각에는 연도가 없다.
    """
    options = {**DEFAULT_OPTIONS, "시작일": started_at.strftime("%Y-%m-%d")}
    history = [(format_history_time(started_at), "-", "-", "시작", "./cycle", "./cycle start")]
    if ended_at is not None:
        history.append((format_history_time(ended_at), "-", "-", "중지" if state == "중지" else "완료", "개발자", "끝"))
    return make_cycle(
        harness, cycle_name, position={**cycle_options.pop("position", {}), "진행": state}, options=options,
        history=history, **cycle_options,
    )


class TimelineFixture:
    """하네스 기준 보기 테스트용 하네스 세 개.

    - `penguin_a`, `penguin_b`: 이름이 같은 `펭귄`(폴더 이름 `penguin-a`, `penguin-b`). 둘 다 이름이 `coupon`인
      진행 중 사이클이 있다.
    - `bear`: 이름이 `곰`.
    - 사이클마다 시작 시각이 다르고, 진행 중, 완료, 중지가 있다. `penguin_a`에는 해를 넘긴 이력(`new-year`)과
      이력 시각이 없어 record.md 수정 시각을 쓰는 사이클(`no-history`)이 있다.
    """

    NOW = datetime.datetime(2026, 12, 3, 18, 0, 0)
    NO_HISTORY_MODIFIED_AT = datetime.datetime(2026, 11, 20, 8, 0, 0)

    def __init__(self, root):
        self.root = Path(root)
        self.penguin_a = make_harness(self.root, name="펭귄", folder_name="penguin-a")
        self.penguin_b = make_harness(self.root, name="펭귄", folder_name="penguin-b")
        self.bear = make_harness(self.root, name="곰", folder_name="bear")
        self.fill_penguin_a()
        self.fill_penguin_b()
        self.fill_bear()

    @property
    def paths(self) -> List[str]:
        return [str(self.penguin_a), str(self.penguin_b), str(self.bear)]

    def fill_penguin_a(self) -> None:
        make_timed_cycle(
            self.penguin_a, "coupon", datetime.datetime(2026, 12, 3, 15, 40), requirement="쿠폰 정액 할인을 만든다.",
            activity=[activity_entry(self.NOW - datetime.timedelta(minutes=1), "tool", tool="Read", target="brief.md")],
        )
        make_timed_cycle(
            self.penguin_a, "done-a", datetime.datetime(2026, 12, 2, 9, 10), "완료", datetime.datetime(2026, 12, 2, 11, 2),
            position={"피드백": "1"}, requirement="완료한 일",
        )
        make_timed_cycle(
            self.penguin_a, "stopped-a", datetime.datetime(2026, 12, 1, 10, 0), "중지", datetime.datetime(2026, 12, 1, 10, 45),
        )
        make_timed_cycle(
            self.penguin_a, "new-year", datetime.datetime(2025, 12, 31, 23, 50), "완료", datetime.datetime(2026, 1, 1, 0, 20),
        )
        make_cycle(
            self.penguin_a, "no-history", position={"진행": "완료"}, history=[],
            record_modified_at=self.NO_HISTORY_MODIFIED_AT,
        )

    def fill_penguin_b(self) -> None:
        make_timed_cycle(self.penguin_b, "coupon", datetime.datetime(2026, 12, 3, 9, 0), requirement="다른 하네스의 쿠폰")
        make_timed_cycle(
            self.penguin_b, "done-b", datetime.datetime(2026, 12, 2, 14, 0), "완료", datetime.datetime(2026, 12, 2, 15, 30),
        )

    def fill_bear(self) -> None:
        make_timed_cycle(self.bear, "bear-work", datetime.datetime(2026, 12, 3, 12, 0))
        make_timed_cycle(
            self.bear, "bear-stop", datetime.datetime(2026, 12, 1, 18, 0), "중지", datetime.datetime(2026, 12, 1, 18, 20),
        )


def make_timeline_fixture(root) -> TimelineFixture:
    """`TimelineFixture`를 `root` 아래에 만든다."""
    return TimelineFixture(root)


def set_modified_at(path, moment: datetime.datetime) -> None:
    timestamp = moment.timestamp()
    os.utime(path, (timestamp, timestamp))


def collect_file_states(root) -> Dict[str, Tuple[bytes, int]]:
    """`root` 아래 모든 파일의 경로 → (내용 바이트, st_mtime_ns). 명령 실행 전후를 비교해 파일이 바뀌지 않았는지 본다."""
    states = {}
    for path in sorted(Path(root).rglob("*")):
        if path.is_file():
            states[str(path)] = (path.read_bytes(), path.stat().st_mtime_ns)
    return states


class MonitorTestCase(unittest.TestCase):
    """임시 폴더 안에서 CLI와 데몬을 돌리는 테스트.

    자식 프로세스의 `HOME`과 `DEVELOPER_HARNESS_MONITOR_HOME`을 임시 폴더로 두고 `--config-dir`도 넘겨,
    코드에 실수가 있어도 사용자 홈의 `~/.developer-harness-monitor`에 닿지 않게 한다.
    """

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.config_dir = self.root / "config"
        self.harnesses_root = self.root / "harnesses"
        self.home.mkdir()
        self.harnesses_root.mkdir()
        self.environment = dict(os.environ)
        self.environment["HOME"] = str(self.home)
        self.environment["DEVELOPER_HARNESS_MONITOR_HOME"] = str(self.config_dir)
        self.daemon_pids: List[int] = []
        self.web_pids: List[int] = []
        self.spawned_processes: List[subprocess.Popen] = []

    def run_cli(self, *args: str, columns: Optional[int] = None, cwd=None) -> subprocess.CompletedProcess:
        environment = dict(self.environment)
        if columns is not None:
            environment["COLUMNS"] = str(columns)
        command = [sys.executable, str(EXECUTABLE), "--config-dir", str(self.config_dir), *args]
        return subprocess.run(
            command, env=environment, cwd=cwd, capture_output=True, text=True, timeout=CLI_TIMEOUT_SECONDS
        )

    def run_cli_in_terminal(self, *args: str, columns: int) -> subprocess.CompletedProcess:
        """stdout을 가상 터미널(pty)에 연결하고 `COLUMNS=<columns>`로 CLI를 실행한다. 줄 끝은 `\n`으로 돌려준다."""
        environment = dict(self.environment)
        environment["COLUMNS"] = str(columns)
        command = [sys.executable, str(EXECUTABLE), "--config-dir", str(self.config_dir), *args]
        master_fd, slave_fd = pty.openpty()
        try:
            process = self.spawn(
                command, env=environment, stdin=subprocess.DEVNULL, stdout=slave_fd, stderr=subprocess.PIPE
            )
            os.close(slave_fd)
            slave_fd = None
            output = read_until_closed(master_fd, CLI_TIMEOUT_SECONDS)
            stderr = process.communicate(timeout=CLI_TIMEOUT_SECONDS)[1].decode("utf-8", errors="replace")
        finally:
            if slave_fd is not None:
                os.close(slave_fd)
            os.close(master_fd)
        stdout = output.decode("utf-8", errors="replace").replace("\r\n", "\n")
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)

    def read_registered_harnesses(self) -> List[str]:
        return json.loads((self.config_dir / "config.json").read_text(encoding="utf-8"))["harnesses"]

    def assert_succeeded(self, completed: subprocess.CompletedProcess) -> None:
        self.assertEqual(completed.returncode, 0, f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}")

    def spawn(self, command: List[str], **popen_options) -> subprocess.Popen:
        """테스트가 직접 띄우는 프로세스. 테스트가 끝나면 kill하고 wait한다."""
        process = subprocess.Popen(command, **popen_options)
        self.spawned_processes.append(process)
        self.addCleanup(self.kill_spawned_process, process)
        return process

    @staticmethod
    def kill_spawned_process(process: subprocess.Popen) -> None:
        if process.poll() is None:
            process.kill()
        process.wait()

    def spawn_sleeper(self, command_name: Optional[str] = None) -> int:
        """잠자는 Python 프로세스를 띄우고 pid를 돌려준다.

        `command_name`이 있으면 그 이름의 심볼릭 링크로 실행한다. Linux에서 `/proc/<pid>/comm`은 실행한 경로의
        파일 이름이므로, `claude`로 띄우면 하네스가 Claude Code로 보는 프로세스가 된다.
        """
        executable = sys.executable
        if command_name is not None:
            link_folder = self.root / "bin"
            link_folder.mkdir(exist_ok=True)
            link = link_folder / command_name
            if not link.exists():
                link.symlink_to(sys.executable)
            executable = str(link)
        command = [executable, "-c", f"import time; time.sleep({SLEEPER_SECONDS})"]
        process = self.spawn(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return process.pid

    def find_ended_pid(self) -> int:
        """바로 끝나는 프로세스를 띄워 거둔 뒤 그 pid를 돌려준다. 끝난 프로세스의 pid다."""
        process = self.spawn([sys.executable, "-c", "pass"])
        process.wait()
        return process.pid

    def read_daemon_info(self) -> Optional[dict]:
        daemon_file = self.config_dir / "daemon.json"
        if not daemon_file.exists():
            return None
        return json.loads(daemon_file.read_text(encoding="utf-8"))

    def read_web_info(self) -> Optional[dict]:
        web_file = self.config_dir / "web.json"
        if not web_file.exists():
            return None
        return json.loads(web_file.read_text(encoding="utf-8"))

    def write_log_settings(self, max_bytes, backup_count) -> None:
        """config.json의 로그 설정을 검사 없이 그대로 쓴다. 나머지 키는 지킨다."""
        config_file = self.config_dir / "config.json"
        stored = json.loads(config_file.read_text(encoding="utf-8")) if config_file.exists() else {}
        stored.update({"log_max_bytes": max_bytes, "log_backup_count": backup_count})
        config_file.parent.mkdir(parents=True, exist_ok=True)
        config_file.write_text(json.dumps(stored), encoding="utf-8")

    def read_daemon_log(self, suffix: str = "") -> str:
        """`daemon.log<suffix>`의 내용. 파일이 없으면 빈 문자열."""
        log_file = self.config_dir / f"daemon.log{suffix}"
        return log_file.read_text(encoding="utf-8") if log_file.exists() else ""

    def start_daemon(self) -> int:
        """`daemon start --port 0`으로 데몬을 띄우고 포트를 돌려준다. 정리는 시작보다 먼저 등록한다."""
        self.addCleanup(self.stop_daemons)
        completed = self.run_cli("daemon", "start", "--port", "0")
        info = self.read_daemon_info()
        if info is not None:
            self.daemon_pids.append(info["pid"])
        self.assert_succeeded(completed)
        self.assertIsNotNone(info)
        return info["port"]

    def stop_daemons(self) -> None:
        """`daemon stop`을 실행하고, 그래도 남은 데몬은 프로세스 그룹째 SIGKILL로 끝낸다."""
        try:
            self.run_cli("daemon", "stop")
        except subprocess.TimeoutExpired:
            pass
        for pid in self.daemon_pids:
            if is_process_alive(pid):
                kill_process_group(pid)

    def start_web(self) -> int:
        """`web start --port 0`으로 웹 대시보드를 띄우고 포트를 돌려준다. 정리는 시작보다 먼저 등록한다."""
        self.addCleanup(self.stop_webs)
        completed = self.run_cli("web", "start", "--port", "0")
        info = self.read_web_info()
        if info is not None:
            self.web_pids.append(info["pid"])
        self.assert_succeeded(completed)
        self.assertIsNotNone(info)
        return info["port"]

    def stop_webs(self) -> None:
        """`web stop`을 실행하고, 그래도 남은 웹은 프로세스 그룹째 SIGKILL로 끝낸다."""
        try:
            self.run_cli("web", "stop")
        except subprocess.TimeoutExpired:
            pass
        for pid in self.web_pids:
            if is_process_alive(pid):
                kill_process_group(pid)

    def http_get(self, port: int, path: str) -> Tuple[int, str, bytes]:
        """(상태 코드, Content-Type, 본문)."""
        url = f"http://127.0.0.1:{port}{path}"
        try:
            with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_SECONDS) as response:
                return response.status, response.headers.get("Content-Type", ""), response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers.get("Content-Type", ""), error.read()

    def http_get_json(self, port: int, path: str) -> Tuple[int, dict]:
        status, _, body = self.http_get(port, path)
        return status, json.loads(body.decode("utf-8"))


def read_until_closed(file_descriptor: int, timeout_seconds: float) -> bytes:
    """pty 마스터에서 상대가 닫을 때까지(Linux는 EIO, macOS는 빈 바이트) 읽는다.

    예외: `timeout_seconds` 동안 아무것도 오지 않으면 TimeoutError.
    """
    chunks = []
    while True:
        readable, _, _ = select.select([file_descriptor], [], [], timeout_seconds)
        if not readable:
            raise TimeoutError("가상 터미널에서 출력을 기다리다 시간이 지났다")
        try:
            chunk = os.read(file_descriptor, PTY_READ_SIZE)
        except OSError:
            break
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def kill_process_group(pid: int) -> None:
    """데몬은 `start_new_session`으로 떠 프로세스 그룹 ID가 pid와 같다. 그룹이 아니면 pid 하나에 보낸다."""
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
