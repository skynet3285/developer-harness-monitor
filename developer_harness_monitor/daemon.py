"""데몬: 하네스 상태를 JSON API로 제공하는 서비스.

경로는 `/api/health`, `/api/status`, `/api/harness`, `/api/cycle`이다. 대시보드(HTML)는 웹 서비스(`web.py`)가
제공한다. 프로세스 관리와 HTTP 서버 기반은 `service.py`에 있다.
"""

import datetime
from pathlib import Path
from typing import Callable, Dict, Optional

from developer_harness_monitor import config, service, snapshot
from developer_harness_monitor.service import Response


class DaemonRequestHandler(service.MonitorRequestHandler):
    def routes(self) -> Dict[str, Callable[[dict], Response]]:
        return {
            "/api/status": self.render_status,
            "/api/harness": self.render_harness,
            "/api/cycle": self.render_cycle,
        }

    def render_status(self, query: dict) -> Response:
        settings = config.load_config(self.server.config_dir)
        status = snapshot.build_status(
            settings["harnesses"],
            datetime.datetime.now(),
            include_finished=service.is_flag_set(query, "all"),
            source="daemon",
        )
        return service.render_json(status)

    def render_harness(self, query: dict) -> Response:
        spec = service.require_query_value(query, "harness")
        settings = config.load_config(self.server.config_dir)
        harness_path = snapshot.select_harness_path(settings["harnesses"], spec)
        harness = snapshot.build_registered_harness(settings["harnesses"], harness_path, datetime.datetime.now())
        return service.render_json(harness)

    def render_cycle(self, query: dict) -> Response:
        spec = service.require_query_value(query, "harness")
        cycle_name = service.require_query_value(query, "cycle")
        settings = config.load_config(self.server.config_dir)
        harness_path = snapshot.select_harness_path(settings["harnesses"], spec)
        label = snapshot.find_label(settings["harnesses"], harness_path)
        detail = snapshot.build_cycle_detail(harness_path, cycle_name, datetime.datetime.now(), label=label)
        return service.render_json(detail)


def run_daemon(config_dir: Path, port: Optional[int]) -> int:
    return service.run_service(service.DAEMON, config_dir, port, DaemonRequestHandler)


def start_daemon(config_dir: Path, port: Optional[int]) -> int:
    return service.start_service(service.DAEMON, config_dir, port)


def stop_daemon(config_dir: Path) -> int:
    return service.stop_service(service.DAEMON, config_dir)


def print_daemon_status(config_dir: Path) -> int:
    return service.print_service_status(service.DAEMON, config_dir)
