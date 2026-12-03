"""웹 대시보드: 대시보드 HTML(`/`)과 `/api/status`, `/api/harness`, `/api/cycle`을 제공하는 서비스.

API는 같은 설정 폴더의 데몬이 응답하면 데몬의 응답을, 아니면 하네스 파일을 직접 읽어 만든 값을 준다
(`data_source.load_status`, `load_harness_detail`, `load_cycle_detail`). `/api/status`의 `source`가 `"daemon"`
또는 `"local"`이다. 프로세스 관리와 HTTP 서버 기반은 `service.py`에 있다.
"""

from pathlib import Path
from typing import Callable, Dict, Optional

from developer_harness_monitor import data_source, service
from developer_harness_monitor.service import Response

DASHBOARD_PATH = Path(__file__).resolve().parent / "dashboard.html"


class WebRequestHandler(service.MonitorRequestHandler):
    def routes(self) -> Dict[str, Callable[[dict], Response]]:
        return {
            "/": self.render_dashboard,
            "/api/status": self.render_status,
            "/api/harness": self.render_harness,
            "/api/cycle": self.render_cycle,
        }

    def render_dashboard(self, query: dict) -> Response:
        return 200, service.HTML_CONTENT_TYPE, DASHBOARD_PATH.read_bytes()

    def render_status(self, query: dict) -> Response:
        status, _ = data_source.load_status(self.server.config_dir, service.is_flag_set(query, "all"))
        return service.render_json(status)

    def render_harness(self, query: dict) -> Response:
        spec = service.require_query_value(query, "harness")
        harness, _ = data_source.load_harness_detail(self.server.config_dir, spec)
        return service.render_json(harness)

    def render_cycle(self, query: dict) -> Response:
        spec = service.require_query_value(query, "harness")
        cycle_name = service.require_query_value(query, "cycle")
        detail, _ = data_source.load_cycle_detail(self.server.config_dir, spec, cycle_name)
        return service.render_json(detail)


def run_web(config_dir: Path, port: Optional[int]) -> int:
    return service.run_service(service.WEB, config_dir, port, WebRequestHandler)


def start_web(config_dir: Path, port: Optional[int]) -> int:
    return service.start_service(service.WEB, config_dir, port)


def stop_web(config_dir: Path) -> int:
    return service.stop_service(service.WEB, config_dir)


def print_web_status(config_dir: Path) -> int:
    return service.print_service_status(service.WEB, config_dir)
