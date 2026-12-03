import unittest

from developer_harness_monitor import service
from developer_harness_monitor.service import DAEMON, WEB, is_monitor_service_command


class IsMonitorServiceCommandTest(unittest.TestCase):
    CONFIG_DIR = "/tmp/monitor-config"

    def test_daemon_run_started_by_start(self):
        command = ["python3", "/x/developer-harness-monitor", "--config-dir", self.CONFIG_DIR, "daemon", "run", "--port", "0"]
        self.assertTrue(is_monitor_service_command(DAEMON, command, self.CONFIG_DIR))

    def test_web_run_started_by_start(self):
        command = ["python3", "/x/developer-harness-monitor", "--config-dir", self.CONFIG_DIR, "web", "run", "--port", "0"]
        self.assertTrue(is_monitor_service_command(WEB, command, self.CONFIG_DIR))

    def test_web_run_is_not_daemon_run_and_the_reverse(self):
        daemon_command = ["python3", "/x/developer-harness-monitor", "--config-dir", self.CONFIG_DIR, "daemon", "run"]
        web_command = ["python3", "/x/developer-harness-monitor", "--config-dir", self.CONFIG_DIR, "web", "run"]
        self.assertFalse(is_monitor_service_command(WEB, daemon_command, self.CONFIG_DIR))
        self.assertFalse(is_monitor_service_command(DAEMON, web_command, self.CONFIG_DIR))

    def test_module_run_without_config_dir(self):
        command = ["python3", "-m", "developer_harness_monitor", "daemon", "run"]
        self.assertTrue(is_monitor_service_command(DAEMON, command, self.CONFIG_DIR))

    def test_other_command(self):
        command = ["python3", "/x/developer-harness-monitor", "--config-dir", self.CONFIG_DIR, "daemon", "status"]
        self.assertFalse(is_monitor_service_command(DAEMON, command, self.CONFIG_DIR))
        web_command = ["python3", "/x/developer-harness-monitor", "--config-dir", self.CONFIG_DIR, "web", "stop"]
        self.assertFalse(is_monitor_service_command(WEB, web_command, self.CONFIG_DIR))

    def test_other_program(self):
        self.assertFalse(is_monitor_service_command(DAEMON, ["python3", "/x/server.py", "daemon", "run"], self.CONFIG_DIR))

    def test_other_config_dir(self):
        command = ["python3", "/x/developer-harness-monitor", "--config-dir", "/tmp/other", "daemon", "run"]
        self.assertFalse(is_monitor_service_command(DAEMON, command, self.CONFIG_DIR))


class ParticleTest(unittest.TestCase):
    def test_particles_follow_final_consonant(self):
        self.assertEqual((service.object_particle("데몬"), service.subject_particle("데몬")), ("을", "이"))
        self.assertEqual((service.object_particle("웹 대시보드"), service.subject_particle("웹 대시보드")), ("를", "가"))


if __name__ == "__main__":
    unittest.main()
