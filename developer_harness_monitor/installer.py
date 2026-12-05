"""작업 트리의 실행 파일과 패키지를 다른 위치에 복사해 설치한다.

설치한 위치는 자기 폴더의 패키지만 쓰므로 원래 저장소가 바뀌거나 사라져도 상관없다. 설치 위치의
`INSTALLED.json`이 설치 표시이고, 어디서 어느 커밋을 설치했는지 담는다.
종료 코드: 성공 0, 설치할 수 없음 1.
"""

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

from developer_harness_monitor import service

PACKAGE_NAME = "developer_harness_monitor"
INSTALL_ENTRIES = (service.APP_NAME, PACKAGE_NAME, "README.md")
COPIED_PACKAGE_FILE_SUFFIX = ".py"
COPIED_PACKAGE_DATA_FILES = ("dashboard.html",)
INSTALLED_MARK_FILE = "INSTALLED.json"
DEFAULT_INSTALL_FOLDER = Path.home() / ".local" / "share" / service.APP_NAME
TEMPORARY_FOLDER_PREFIX = ".install-"
GIT_TIMEOUT_SECONDS = 10

EXIT_SUCCESS = 0
EXIT_CANNOT_INSTALL = 1


class InstallError(Exception):
    """설치할 수 없다. 메시지는 화면에 보여 줄 한국어 설명이다."""


def find_source_root() -> Path:
    """이 모듈이 있는 패키지의 부모 폴더. 복사할 실행 파일과 패키지가 있는 곳이다."""
    return Path(__file__).resolve().parent.parent


def run_git(source_root: Path, *git_args: str) -> Optional[str]:
    """`git -C <source_root> ...`의 출력. git이 없거나 실패하면 None."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(source_root), *git_args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def read_git_state(source_root: Path) -> dict:
    """`{"commit": HEAD 커밋 또는 None, "dirty": 커밋하지 않은 변경이 있는지 또는 None}`.

    `source_root`가 git 저장소의 최상위가 아니면(상위 폴더의 저장소에 속해 있거나 git이 없으면) 둘 다 None이다.
    """
    top_level = run_git(source_root, "rev-parse", "--show-toplevel")
    if top_level is None or Path(top_level).resolve() != source_root:
        return {"commit": None, "dirty": None}
    commit = run_git(source_root, "rev-parse", "HEAD")
    changes = run_git(source_root, "status", "--porcelain")
    return {"commit": commit, "dirty": None if changes is None else bool(changes)}


def is_inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def check_location(location: Path, source_root: Path) -> None:
    """설치 위치를 쓸 수 있는지 본다.

    예외: 원래 저장소 안이거나 원래 저장소를 품고 있으면, 폴더가 아니면, 비어 있지 않은데 설치 표시 파일이 없으면
    InstallError.
    """
    if is_inside(location, source_root) or is_inside(source_root, location):
        raise InstallError(f"설치 위치가 원래 저장소와 겹칩니다: {location}")
    if not location.exists():
        return
    if not location.is_dir():
        raise InstallError(f"설치 위치가 폴더가 아닙니다: {location}")
    is_installed_folder = (location / INSTALLED_MARK_FILE).is_file()
    if any(location.iterdir()) and not is_installed_folder:
        raise InstallError(
            f"설치 위치가 비어 있지 않고 {INSTALLED_MARK_FILE}도 없어 덮어쓰지 않습니다: {location}"
        )


def select_copied_files(folder: str, names: List[str]) -> List[str]:
    """`shutil.copytree`의 `ignore`. 패키지 폴더에서는 `.py`와 `dashboard.html` 말고는 복사하지 않는다."""
    ignored = []
    for name in names:
        path = Path(folder) / name
        if path.is_dir():
            if name == "__pycache__":
                ignored.append(name)
        elif not (name.endswith(COPIED_PACKAGE_FILE_SUFFIX) or name in COPIED_PACKAGE_DATA_FILES):
            ignored.append(name)
    return ignored


def copy_entries(source_root: Path, destination: Path) -> None:
    for entry in INSTALL_ENTRIES:
        source = source_root / entry
        if not source.exists():
            raise InstallError(f"복사할 파일이 없습니다: {source}")
        if source.is_dir():
            shutil.copytree(source, destination / entry, ignore=select_copied_files)
        else:
            shutil.copy2(source, destination / entry)
    (destination / service.APP_NAME).chmod(0o755)


def remove_entry(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def replace_installed_entries(staging_folder: Path, location: Path) -> None:
    """`staging_folder`의 파일로 `location`의 이전 설치 파일을 바꾼다."""
    for entry in (*INSTALL_ENTRIES, INSTALLED_MARK_FILE):
        remove_entry(location / entry)
        os.replace(staging_folder / entry, location / entry)


def install(source_root: Path, location: Path) -> dict:
    """`source_root`의 작업 트리를 `location`에 설치하고 `INSTALLED.json`에 쓴 값을 돌려준다.

    예외: 설치할 수 없으면 InstallError.
    """
    check_location(location, source_root)
    location.mkdir(parents=True, exist_ok=True)
    staging_folder = Path(tempfile.mkdtemp(prefix=TEMPORARY_FOLDER_PREFIX, dir=location))
    try:
        copy_entries(source_root, staging_folder)
        mark = {
            "source": str(source_root),
            **read_git_state(source_root),
            "installed_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        (staging_folder / INSTALLED_MARK_FILE).write_text(
            json.dumps(mark, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        replace_installed_entries(staging_folder, location)
    finally:
        shutil.rmtree(staging_folder, ignore_errors=True)
    return mark


def describe_commit(mark: dict) -> str:
    return mark["commit"] or "알 수 없음 (git 저장소가 아니거나 git이 없음)"


def keep_commit_text(value: object) -> Optional[str]:
    """비어 있지 않은 문자열이면 그 값, 아니면 None."""
    if isinstance(value, str) and value:
        return value
    return None


def keep_bool(value: object) -> Optional[bool]:
    """bool이면 그 값, 아니면 None. `"true"`나 `1`도 None이다."""
    if isinstance(value, bool):
        return value
    return None


def read_running_commit(root: Path) -> dict:
    """`{"commit": str 또는 None, "dirty": bool 또는 None}`. 두 키는 언제나 있다.

    `root/INSTALLED.json`이 있으면 그 값을, 없으면 `read_git_state(root)`를 쓴다.
    `INSTALLED.json`을 읽지 못하거나 객체가 아니면 둘 다 None이다. 예외를 내지 않는다.
    """
    mark_file = root / INSTALLED_MARK_FILE
    if mark_file.exists():
        try:
            state = json.loads(mark_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
    else:
        state = read_git_state(root)
    if not isinstance(state, dict):
        state = {}
    return {"commit": keep_commit_text(state.get("commit")), "dirty": keep_bool(state.get("dirty"))}


def describe_running_commit(state: dict) -> str:
    """`read_running_commit`이 돌려준 값을 화면에 보일 한 줄로 만든다."""
    line = describe_commit(state)
    if state["dirty"] is True:
        line += " (커밋하지 않은 변경 있음)"
    return line


def print_result(location: Path, mark: dict) -> None:
    executable = location / service.APP_NAME
    print(f"설치했습니다: {location}")
    print(f"커밋: {describe_commit(mark)}")
    if mark["dirty"]:
        print("경고: 커밋하지 않은 변경이 있는 작업 트리를 설치했습니다. 설치한 코드는 위 커밋과 다릅니다.")
    print("이미 띄운 데몬과 웹 대시보드는 다시 띄워야 설치한 코드로 돌아갑니다. 순서:")
    for command in ("web stop", "daemon stop", "daemon start", "web start"):
        print(f"  {executable} {command}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="install", description=f"{service.APP_NAME}를 작업 트리 밖의 위치에 복사해 설치한다."
    )
    parser.add_argument(
        "location",
        metavar="<위치>",
        nargs="?",
        default=str(DEFAULT_INSTALL_FOLDER),
        help=f"설치할 폴더. 없으면 {DEFAULT_INSTALL_FOLDER}",
    )
    args = parser.parse_args(argv)
    location = Path(os.path.expanduser(args.location)).resolve()
    try:
        mark = install(find_source_root(), location)
    except (InstallError, OSError) as error:
        print(f"오류: {error}", file=sys.stderr)
        return EXIT_CANNOT_INSTALL
    print_result(location, mark)
    return EXIT_SUCCESS
