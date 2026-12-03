"""웹 대시보드: 대시보드 HTML(`/`)과 `/api/status`를 제공하는 서비스.

`/api/status`는 같은 설정 폴더의 데몬이 응답하면 데몬의 응답을, 아니면 하네스 파일을 직접 읽어 만든 값을 준다
(`data_source.load_status`). 응답의 `source`가 `"daemon"` 또는 `"local"`이다. 프로세스 관리와 HTTP 서버 기반은
`service.py`에 있다.
"""

from pathlib import Path
from typing import Callable, Dict, Optional

from harness_monitor import data_source, service
from harness_monitor.service import Response

DASHBOARD_PATH = Path(__file__).resolve().parent / "dashboard.html"


class WebRequestHandler(service.MonitorRequestHandler):
    def routes(self) -> Dict[str, Callable[[dict], Response]]:
        return {"/": self.render_dashboard, "/api/status": self.render_status}

    def render_dashboard(self, query: dict) -> Response:
        return 200, service.HTML_CONTENT_TYPE, DASHBOARD_PATH.read_bytes()

    def render_status(self, query: dict) -> Response:
        status, _ = data_source.load_status(self.server.config_dir, service.is_flag_set(query, "all"))
        return service.render_json(status)


def run_web(config_dir: Path, port: Optional[int]) -> int:
    return service.run_service(service.WEB, config_dir, port, WebRequestHandler)


def start_web(config_dir: Path, port: Optional[int]) -> int:
    return service.start_service(service.WEB, config_dir, port)


def stop_web(config_dir: Path) -> int:
    return service.stop_service(service.WEB, config_dir)


def print_web_status(config_dir: Path) -> int:
    return service.print_service_status(service.WEB, config_dir)
