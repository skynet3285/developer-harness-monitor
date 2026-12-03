"""데이터 읽기: 같은 설정 폴더의 데몬 API를 먼저 쓰고, 꺼져 있거나 실패하면 하네스 파일을 직접 읽는다.

CLI(`ps`, `show`, `watch`)와 웹 서버(`/api/status`)가 함께 쓴다. 각 `load_*`는 (값, 받은 데몬의 포트)를 돌려주며,
직접 읽었으면 포트는 None이다.
"""

import datetime
import http.client
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional, Tuple
from urllib.parse import urlencode

from harness_monitor import config, service, snapshot

API_TIMEOUT_SECONDS = 5.0
LOCAL_SOURCE_LINE = "데몬이 꺼져 있어 하네스 파일을 직접 읽음"


class DaemonUnavailableError(Exception):
    """데몬 API 호출이 실패했다. 하네스 파일을 직접 읽는 쪽으로 넘어간다."""


def find_running_daemon_port(config_dir: Path) -> Optional[int]:
    state = service.inspect_service(service.DAEMON, config_dir)
    if state.kind != service.STATE_RUNNING:
        return None
    return state.info["port"]


def request_daemon(port: int, api_path: str) -> dict:
    """데몬 API의 JSON 응답.

    예외: 404이면 snapshot.NotFoundError, 409이면 snapshot.AmbiguousError(데몬의 설명을 그대로 담는다).
    그 밖의 실패는 DaemonUnavailableError.
    """
    url = service.service_url(port) + api_path.lstrip("/")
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
    return f"데몬 {service.service_url(daemon_port)} 에서 받음"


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
