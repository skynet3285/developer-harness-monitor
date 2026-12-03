"""`installer`가 설치한 위치를 지운다. 사용법은 README.md의 "지우기"에 있다.

지우기 전에 설정 폴더의 웹과 데몬을 끄고, 설치한 실행 파일을 가리키는 심볼릭 링크를 지운다. 설치 위치와 설정 폴더는
알려진 파일만 지우고, 그 밖의 파일이 있으면 폴더를 남긴다.
종료 코드: 성공 0, 지우지 못함 또는 지울 수 없는 위치 1.
"""

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Iterable, List, Optional

from developer_harness_monitor import config, installer, service

EXIT_SUCCESS = 0
EXIT_FAILED = 1

LINK_FOLDER_UNDER_HOME = Path(".local") / "bin"
PURGED_JSON_FILES = (config.CONFIG_FILE, service.DAEMON.info_file, service.WEB.info_file)
PURGED_LOG_FILES = (service.DAEMON.log_file, service.WEB.log_file)
KEEP_CONFIG_REASON = "등록한 하네스, 설정, 로그. 지우려면 --purge"


class UninstallError(Exception):
    """지울 수 없는 위치다. 메시지는 사람에게 보여 줄 한국어 설명이다."""


def check_location(location: Path, source_root: Path) -> None:
    """지워도 되는 설치 위치인지 본다.

    예외: 원래 저장소와 겹치면, 없거나 폴더가 아니면, 설치 표시 파일이 없으면 UninstallError.
    """
    if installer.is_inside(location, source_root) or installer.is_inside(source_root, location):
        raise UninstallError(f"위치가 원래 저장소와 겹칩니다: {location}")
    if not location.is_dir():
        raise UninstallError(f"위치가 폴더가 아니거나 없습니다: {location}")
    if not (location / installer.INSTALLED_MARK_FILE).is_file():
        raise UninstallError(f"{installer.INSTALLED_MARK_FILE}가 없어 설치한 위치로 보지 않습니다: {location}")


def stop_services(config_dir: Path) -> None:
    """설정 폴더의 웹, 데몬 순서로 실행 중이면 끈다."""
    for target in (service.WEB, service.DAEMON):
        state = service.inspect_service(target, config_dir)
        if state.kind in (service.STATE_RUNNING, service.STATE_UNRESPONSIVE):
            service.stop_service(target, config_dir)
        else:
            print(f"{target.label}: 실행 중이 아님")


def list_link_folders(path_variable: str, home: Path) -> List[Path]:
    """링크를 찾을 폴더들. `PATH`의 폴더와 `<home>/.local/bin`이고, 같은 폴더는 한 번만 담는다."""
    candidates = [Path(item) for item in path_variable.split(os.pathsep) if item]
    candidates.append(Path(home) / LINK_FOLDER_UNDER_HOME)
    folders = []
    seen_paths = set()
    for candidate in candidates:
        absolute_path = os.path.abspath(candidate)
        if absolute_path not in seen_paths:
            seen_paths.add(absolute_path)
            folders.append(Path(absolute_path))
    return folders


def find_links_to(executable: Path, folders: Iterable[Path]) -> List[Path]:
    """`folders` 바로 아래에서 `executable`을 가리키는 심볼릭 링크. 링크 이름은 따지지 않는다.

    읽을 수 없는 폴더와 풀 수 없는 링크는 건너뛴다.
    """
    links = []
    for folder in folders:
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink() and Path(entry.path).resolve() == executable:
                    links.append(Path(entry.path))
            except (OSError, RuntimeError):
                continue
    return links


def remove_install_location(location: Path) -> List[Path]:
    """설치한 항목만 지우고 `INSTALLED.json`을 마지막에 지운다. 남은 항목이 없으면 폴더도 지운다.

    돌려주는 값: 남은 항목들. 비어 있으면 폴더까지 지웠다는 뜻이다.
    예외: 지우지 못하면 OSError.
    """
    for entry in sorted(location.iterdir()):
        if entry.name in installer.INSTALL_ENTRIES or entry.name.startswith(installer.TEMPORARY_FOLDER_PREFIX):
            installer.remove_entry(entry)
    installer.remove_entry(location / installer.INSTALLED_MARK_FILE)
    return remove_folder_if_empty(location)


def remove_folder_if_empty(folder: Path) -> List[Path]:
    remaining = sorted(folder.iterdir())
    if not remaining:
        folder.rmdir()
    return remaining


# 예: daemon.log, web.log.1, web.log.12
ROTATED_LOG_PATTERN = re.compile(r"^(" + "|".join(re.escape(name) for name in PURGED_LOG_FILES) + r")(\.\d+)?$")
# 예: .config.json.k3j2x9.tmp, .daemon.json.ab12.tmp
TEMPORARY_JSON_PATTERN = re.compile(r"^\.(" + "|".join(re.escape(name) for name in PURGED_JSON_FILES) + r")\..*\.tmp$")


def is_known_config_file(name: str) -> bool:
    return (
        name in PURGED_JSON_FILES
        or ROTATED_LOG_PATTERN.match(name) is not None
        or TEMPORARY_JSON_PATTERN.match(name) is not None
    )


def purge_config_dir(config_dir: Path) -> List[Path]:
    """설정 폴더의 알려진 파일만 지우고, 남은 항목이 없으면 폴더도 지운다.

    돌려주는 값: 남은 항목들. 비어 있으면 폴더까지 지웠다는 뜻이다.
    예외: 지우지 못하면 OSError.
    """
    for entry in sorted(config_dir.iterdir()):
        if is_known_config_file(entry.name) and (entry.is_file() or entry.is_symlink()):
            entry.unlink()
    return remove_folder_if_empty(config_dir)


def report_removed(path: Path) -> None:
    print(f"지움: {path}")


def report_kept(path: Path, reason: str) -> None:
    print(f"남김: {path} ({reason})")


def report_failed(path: Path, error: OSError, failures: List[str]) -> None:
    print(f"지우지 못함: {path} ({error})", file=sys.stderr)
    failures.append(str(path))


def describe_remaining(remaining: List[Path]) -> str:
    return "다른 파일이 있음: " + ", ".join(path.name for path in remaining)


def remove_links(links: List[Path], failures: List[str]) -> None:
    for link in links:
        try:
            link.unlink()
        except OSError as error:
            report_failed(link, error, failures)
        else:
            report_removed(link)


def report_folder_result(folder: Path, remaining: List[Path]) -> None:
    if remaining:
        report_kept(folder, describe_remaining(remaining))
    else:
        report_removed(folder)


def uninstall_location(location: Path, failures: List[str]) -> None:
    try:
        remaining = remove_install_location(location)
    except OSError as error:
        report_failed(location, error, failures)
        return
    report_folder_result(location, remaining)


def handle_config_dir(config_dir: Path, should_purge: bool, failures: List[str]) -> None:
    if not config_dir.is_dir():
        print(f"설정 폴더 없음: {config_dir}")
        return
    if not should_purge:
        report_kept(config_dir, KEEP_CONFIG_REASON)
        return
    try:
        remaining = purge_config_dir(config_dir)
    except OSError as error:
        report_failed(config_dir, error, failures)
        return
    report_folder_result(config_dir, remaining)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="uninstall",
        description=f"`install`로 설치한 {service.APP_NAME}를 지운다. 설치 위치의 웹과 데몬을 먼저 끈다.",
    )
    parser.add_argument(
        "location",
        metavar="<위치>",
        nargs="?",
        default=str(installer.DEFAULT_INSTALL_FOLDER),
        help=f"설치한 폴더. 없으면 {installer.DEFAULT_INSTALL_FOLDER}",
    )
    parser.add_argument("--config-dir", metavar="<폴더>", help="설정 폴더. 없으면 환경 변수 DEVELOPER_HARNESS_MONITOR_HOME, 그것도 없으면 ~/.developer-harness-monitor")
    parser.add_argument("--purge", action="store_true", help="설정 폴더의 알려진 파일도 지운다")
    args = parser.parse_args(argv)

    location = Path(os.path.expanduser(args.location)).resolve()
    config_dir = config.resolve_config_dir(args.config_dir, os.environ, Path.home())
    try:
        check_location(location, installer.find_source_root())
    except UninstallError as error:
        print(f"오류: {error}", file=sys.stderr)
        return EXIT_FAILED

    failures: List[str] = []
    stop_services(config_dir)
    links = find_links_to(location / service.APP_NAME, list_link_folders(os.environ.get("PATH", ""), Path.home()))
    remove_links(links, failures)
    uninstall_location(location, failures)
    handle_config_dir(config_dir, args.purge, failures)
    return EXIT_FAILED if failures else EXIT_SUCCESS
