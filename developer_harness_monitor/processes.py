"""activity.log에 기록된 프로세스가 살아 있는 Claude Code인지 확인한다.

규칙은 하네스 `cycle`의 `is_claude_running()`과 같다. 좀비 프로세스는 따로 다루지 않는다.
데몬 자신의 프로세스 확인(`daemon.is_process_alive`)은 좀비를 끝난 것으로 보므로 이 모듈과 다르다.
"""

import os
from pathlib import Path
from typing import Callable

CLAUDE_COMMAND_KEYWORD = "claude"
PROC_ROOT = Path("/proc")
COMMAND_NAME_FILE = "comm"


def is_claude_command(command_name: str) -> bool:
    """`/proc/<pid>/comm`의 내용이 Claude Code의 것이면 True."""
    return CLAUDE_COMMAND_KEYWORD in command_name


def is_claude_running(
    pid: int,
    proc_root: Path = PROC_ROOT,
    is_claude_command: Callable[[str], bool] = is_claude_command,
) -> bool:
    """pid의 프로세스가 살아 있고 Claude Code이면 True.

    - 다른 사용자의 프로세스(`PermissionError`)는 살아 있는 Claude Code로 본다.
    - `<proc_root>/<pid>/comm`이 없으면(`/proc`이 없는 운영체제) 살아 있는지만 본다.
    - `comm`을 읽지 못하면(읽는 사이 프로세스가 끝남) False.
    - `proc_root`와 `is_claude_command`는 테스트에서 바꿔 끼우는 자리다.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    command_name_path = Path(proc_root) / str(pid) / COMMAND_NAME_FILE
    if not command_name_path.exists():
        return True
    try:
        command_name = command_name_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return is_claude_command(command_name)
