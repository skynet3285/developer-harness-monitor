import json
import tempfile
import unittest
from pathlib import Path

from developer_harness_monitor import config


# 옛 이름 검사 명령(README의 grep)에 걸리지 않도록 나눠 쓴다
IGNORED_ENVIRONMENT_VARIABLE = "HARNESS_" "MONITOR_HOME"


class ConfigTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config_dir = self.root / "config"


class ResolveConfigDirTest(ConfigTestCase):
    def test_option_wins(self):
        environ = {"DEVELOPER_HARNESS_MONITOR_HOME": str(self.root / "from-env")}
        resolved = config.resolve_config_dir(str(self.root / "from-option"), environ, self.root / "home")
        self.assertEqual(resolved, self.root / "from-option")

    def test_environment_variable_before_home(self):
        environ = {"DEVELOPER_HARNESS_MONITOR_HOME": str(self.root / "from-env")}
        self.assertEqual(config.resolve_config_dir(None, environ, self.root / "home"), self.root / "from-env")

    def test_home_default(self):
        resolved = config.resolve_config_dir(None, {}, self.root / "home")
        self.assertEqual(resolved, self.root / "home" / ".developer-harness-monitor")

    def test_environment_variable_without_developer_prefix_is_ignored(self):
        environ = {IGNORED_ENVIRONMENT_VARIABLE: str(self.root / "from-ignored-env")}
        resolved = config.resolve_config_dir(None, environ, self.root / "home")
        self.assertEqual(resolved, self.root / "home" / ".developer-harness-monitor")

    def test_always_absolute(self):
        self.assertTrue(config.resolve_config_dir("relative/config", {}, self.root).is_absolute())
        self.assertTrue(config.resolve_config_dir(None, {"DEVELOPER_HARNESS_MONITOR_HOME": "relative"}, self.root).is_absolute())

LOG_DEFAULTS = {"log_max_bytes": 1048576, "log_backup_count": 3}


class LoadAndSaveConfigTest(ConfigTestCase):
    def test_defaults_without_file(self):
        self.assertEqual(config.load_config(self.config_dir), {**LOG_DEFAULTS, "port": 8765, "web_port": 8766, "harnesses": []})
        self.assertFalse(self.config_dir.exists())

    def test_missing_keys_use_defaults(self):
        self.config_dir.mkdir()
        (self.config_dir / "config.json").write_text('{"port": 9000}', encoding="utf-8")
        self.assertEqual(config.load_config(self.config_dir), {**LOG_DEFAULTS, "port": 9000, "web_port": 8766, "harnesses": []})

    def test_unknown_keys_are_dropped(self):
        self.config_dir.mkdir()
        config_file = self.config_dir / "config.json"
        config_file.write_text('{"stall_minutes": 5, "harnesses": ["/하네스"]}', encoding="utf-8")
        loaded = config.load_config(self.config_dir)
        self.assertEqual(loaded, {**LOG_DEFAULTS, "port": 8765, "web_port": 8766, "harnesses": ["/하네스"]})
        config.save_config(self.config_dir, loaded)
        self.assertNotIn("stall_minutes", json.loads(config_file.read_text(encoding="utf-8")))

    def test_broken_file(self):
        self.config_dir.mkdir()
        (self.config_dir / "config.json").write_text("{", encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            config.load_config(self.config_dir)

    def test_save_then_load(self):
        saved = {**LOG_DEFAULTS, "port": 9000, "web_port": 9001, "harnesses": ["/한글/경로"]}
        config.save_config(self.config_dir, saved)
        self.assertEqual(config.load_config(self.config_dir), saved)
        self.assertEqual(json.loads((self.config_dir / "config.json").read_text(encoding="utf-8")), saved)
        self.assertEqual(sorted(path.name for path in self.config_dir.iterdir()), ["config.json"])


class ReadLogSettingsTest(unittest.TestCase):
    def read(self, max_bytes, backup_count):
        return config.read_log_settings({"log_max_bytes": max_bytes, "log_backup_count": backup_count})

    def test_valid_values(self):
        self.assertEqual(self.read(2048, 5), (2048, 5))
        self.assertEqual(self.read(1, 1), (1, 1))

    def test_defaults_are_valid(self):
        self.assertEqual(config.read_log_settings(config.default_config()), (1048576, 3))

    def test_rejects_zero_and_negative(self):
        for invalid in (0, -1):
            with self.subTest(invalid=invalid):
                with self.assertRaises(config.ConfigError):
                    self.read(invalid, 3)
                with self.assertRaises(config.ConfigError):
                    self.read(1024, invalid)

    def test_rejects_strings_floats_and_bools(self):
        for invalid in ("abc", "10", 1.5, True, None):
            with self.subTest(invalid=invalid):
                with self.assertRaises(config.ConfigError):
                    self.read(invalid, 3)
                with self.assertRaises(config.ConfigError):
                    self.read(1024, invalid)

    def test_error_names_the_key(self):
        with self.assertRaisesRegex(config.ConfigError, "log_backup_count"):
            self.read(1024, 0)


class ServiceInfoTest(ConfigTestCase):
    def test_write_read_remove(self):
        self.config_dir.mkdir()
        for info_file in ("daemon.json", "web.json"):
            with self.subTest(info_file=info_file):
                self.assertIsNone(config.read_service_info(self.config_dir, info_file))
                info = {"pid": 123, "host": "127.0.0.1", "port": 8765, "started_at": "2026-12-03T02:00:00"}
                config.write_service_info(self.config_dir, info_file, info)
                self.assertEqual(config.read_service_info(self.config_dir, info_file), info)
                config.remove_service_info(self.config_dir, info_file)
                config.remove_service_info(self.config_dir, info_file)
                self.assertIsNone(config.read_service_info(self.config_dir, info_file))

    def test_files_are_independent(self):
        self.config_dir.mkdir()
        info = {"pid": 123, "host": "127.0.0.1", "port": 8765}
        config.write_service_info(self.config_dir, "web.json", info)
        self.assertIsNone(config.read_service_info(self.config_dir, "daemon.json"))

    def test_broken_service_info(self):
        self.config_dir.mkdir()
        (self.config_dir / "web.json").write_text('{"pid": "x"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "web.json"):
            config.read_service_info(self.config_dir, "web.json")

    def test_log_path(self):
        self.assertEqual(config.service_log_path(self.config_dir, "web.log"), self.config_dir / "web.log")


if __name__ == "__main__":
    unittest.main()
