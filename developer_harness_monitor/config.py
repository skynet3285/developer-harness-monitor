"""설정 폴더: 위치 정하기, config.json과 서비스(데몬, 웹) 정보 파일 읽기와 쓰기.

설정 폴더 위치는 `--config-dir` 옵션 > 환경 변수 `DEVELOPER_HARNESS_MONITOR_HOME` > `~/.developer-harness-monitor` 순서로 정한다.
읽기만 하는 명령은 폴더를 만들지 않는다. 폴더가 없으면 빈 설정으로 본다.
"""

import json
import os
import tempfile
from pathlib import Path
from typing import Mapping, Optional, Tuple

DEFAULT_PORT = 8765
DEFAULT_WEB_PORT = 8766
DEFAULT_LOG_MAX_BYTES = 1024 * 1024
DEFAULT_LOG_BACKUP_COUNT = 3
CONFIG_DIR_ENVIRONMENT_VARIABLE = "DEVELOPER_HARNESS_MONITOR_HOME"
DEFAULT_CONFIG_FOLDER_NAME = ".developer-harness-monitor"
CONFIG_FILE = "config.json"


class ConfigError(Exception):
    """config.json을 읽을 수 없다. 메시지는 사람에게 보여 줄 한국어 설명이다."""


def default_config() -> dict:
    return {
        "port": DEFAULT_PORT,
        "web_port": DEFAULT_WEB_PORT,
        "harnesses": [],
        "log_max_bytes": DEFAULT_LOG_MAX_BYTES,
        "log_backup_count": DEFAULT_LOG_BACKUP_COUNT,
    }


def resolve_config_dir(option_value: Optional[str], environ: Mapping[str, str], home) -> Path:
    """설정 폴더의 절대 경로. 우선순위: `option_value` > `environ["DEVELOPER_HARNESS_MONITOR_HOME"]` > `<home>/.developer-harness-monitor`."""
    if option_value:
        chosen = Path(option_value)
    elif environ.get(CONFIG_DIR_ENVIRONMENT_VARIABLE):
        chosen = Path(environ[CONFIG_DIR_ENVIRONMENT_VARIABLE])
    else:
        chosen = Path(home) / DEFAULT_CONFIG_FOLDER_NAME
    return Path(os.path.abspath(chosen.expanduser()))


def ensure_config_dir(config_dir: Path) -> None:
    Path(config_dir).mkdir(parents=True, exist_ok=True)


def write_json_atomically(path: Path, value: dict) -> None:
    """임시 파일에 쓴 뒤 `os.replace`로 바꾼다. 다른 프로세스가 읽는 도중 잘린 파일을 보지 않게 하기 위해서다."""
    descriptor, temporary_path = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary_path, path)
    except BaseException:
        os.unlink(temporary_path)
        raise


def load_config(config_dir: Path) -> dict:
    """config.json의 값. 파일이 없으면 기본값이고, 없는 키는 기본값으로 채운다.

    `default_config()`에 없는 키는 버린다. 그래서 다음에 `save_config`로 쓸 때 파일에서 빠진다.

    예외: JSON으로 읽히지 않거나 객체가 아니면 ConfigError.
    """
    config_file = Path(config_dir) / CONFIG_FILE
    config = default_config()
    if not config_file.is_file():
        return config
    try:
        stored = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ConfigError(f"설정 파일을 읽을 수 없습니다: {config_file} ({error})")
    if not isinstance(stored, dict):
        raise ConfigError(f"설정 파일의 형식이 맞지 않습니다: {config_file}")
    known_values = {key: value for key, value in stored.items() if key in config}
    config.update(known_values)
    return config


def read_log_settings(settings: dict) -> Tuple[int, int]:
    """(log_max_bytes, log_backup_count). 둘 다 1 이상의 정수여야 한다(bool 제외). 아니면 ConfigError.

    `load_config`는 이 검사를 하지 않는다. 잘못된 로그 설정이 로그와 무관한 명령을 막지 않게 하기 위해서다.
    """
    values = []
    for key in ("log_max_bytes", "log_backup_count"):
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ConfigError(f"설정 {key}는 1 이상의 정수여야 합니다: {value!r}")
        values.append(value)
    return values[0], values[1]


def save_config(config_dir: Path, config: dict) -> None:
    ensure_config_dir(config_dir)
    write_json_atomically(Path(config_dir) / CONFIG_FILE, config)


def service_info_path(config_dir: Path, info_file: str) -> Path:
    return Path(config_dir) / info_file


def service_log_path(config_dir: Path, log_file: str) -> Path:
    return Path(config_dir) / log_file


def read_service_info(config_dir: Path, info_file: str) -> Optional[dict]:
    """`info_file`(daemon.json, web.json)의 값. 파일이 없으면 None.

    예외: JSON으로 읽히지 않거나 `pid`, `port`가 정수가 아니면 ValueError.
    """
    info_path = service_info_path(config_dir, info_file)
    try:
        text = info_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    info = json.loads(text)
    if not isinstance(info, dict) or not isinstance(info.get("pid"), int) or not isinstance(info.get("port"), int):
        raise ValueError(f"{info_file}의 형식이 맞지 않습니다: {info_path}")
    return info


def write_service_info(config_dir: Path, info_file: str, info: dict) -> None:
    write_json_atomically(service_info_path(config_dir, info_file), info)


def remove_service_info(config_dir: Path, info_file: str) -> None:
    try:
        service_info_path(config_dir, info_file).unlink()
    except FileNotFoundError:
        pass
