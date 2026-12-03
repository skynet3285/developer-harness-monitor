import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import support
from developer_harness_monitor import installer
from developer_harness_monitor.service import is_process_alive

SOURCE_ENTRIES = installer.INSTALL_ENTRIES + ("install",)
GIT_IDENTITY = ["-c", "user.name=tester", "-c", "user.email=tester@example.com"]
COMMAND_TIMEOUT_SECONDS = 30


def copy_source_entries(destination: Path) -> None:
    """저장소의 실행 파일, 패키지, 설치 파일을 `destination`에 복사한 가짜 원본."""
    destination.mkdir(parents=True)
    for entry in SOURCE_ENTRIES:
        source = support.REPOSITORY_ROOT / entry
        if source.is_dir():
            shutil.copytree(source, destination / entry, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(source, destination / entry)


class InstallTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.environment = dict(os.environ)
        self.environment["HOME"] = str(self.home)
        self.environment["PYTHONDONTWRITEBYTECODE"] = "1"
        self.environment["DEVELOPER_HARNESS_MONITOR_HOME"] = str(self.root / "config")
        self.source = self.root / "source"
        copy_source_entries(self.source)

    def run_command(self, *command) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(part) for part in command],
            env=self.environment,
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )

    def install_to(self, location) -> subprocess.CompletedProcess:
        return self.run_command(sys.executable, self.source / "install", location)

    def assert_installed(self, completed: subprocess.CompletedProcess) -> None:
        self.assertEqual(completed.returncode, 0, f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}")

    def read_mark(self, location) -> dict:
        return json.loads((Path(location) / installer.INSTALLED_MARK_FILE).read_text(encoding="utf-8"))


class InstalledFilesTest(InstallTestCase):
    def test_copies_only_listed_entries_and_package_sources(self):
        (self.source / "tests").mkdir()
        (self.source / "tests" / "test_x.py").write_text("", encoding="utf-8")
        (self.source / "developer_harness_monitor" / "__pycache__").mkdir()
        (self.source / "developer_harness_monitor" / "__pycache__" / "x.pyc").write_bytes(b"")
        (self.source / "developer_harness_monitor" / "notes.txt").write_text("복사하지 않음", encoding="utf-8")
        location = self.root / "installed"
        self.assert_installed(self.install_to(location))
        self.assertEqual(
            sorted(path.name for path in location.iterdir()),
            sorted([*installer.INSTALL_ENTRIES, installer.INSTALLED_MARK_FILE]),
        )
        package_files = sorted(path.name for path in (location / "developer_harness_monitor").iterdir())
        self.assertIn("dashboard.html", package_files)
        self.assertIn("installer.py", package_files)
        self.assertNotIn("__pycache__", package_files)
        self.assertNotIn("notes.txt", package_files)
        self.assertTrue(os.access(location / "developer-harness-monitor", os.X_OK))

    def test_mark_file_without_git(self):
        location = self.root / "installed"
        completed = self.install_to(location)
        self.assert_installed(completed)
        mark = self.read_mark(location)
        self.assertEqual(set(mark), {"source", "commit", "dirty", "installed_at"})
        self.assertEqual(mark["source"], str(self.source.resolve()))
        self.assertIsNone(mark["commit"])
        self.assertIsNone(mark["dirty"])
        self.assertIn(str(location), completed.stdout)
        for command in ("web stop", "daemon stop", "daemon start", "web start"):
            self.assertIn(command, completed.stdout)
        self.assertNotIn("경고", completed.stdout)

    def test_existing_empty_folder_is_used(self):
        location = self.root / "empty"
        location.mkdir()
        self.assert_installed(self.install_to(location))
        self.assertTrue((location / installer.INSTALLED_MARK_FILE).is_file())


@unittest.skipUnless(shutil.which("git"), "git이 없다")
class InstallGitStateTest(InstallTestCase):
    def run_git(self, *args: str) -> str:
        completed = self.run_command("git", "-C", self.source, *GIT_IDENTITY, *args)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def setUp(self):
        super().setUp()
        self.run_git("init", "-q")
        self.run_git("add", ".")
        self.run_git("commit", "-q", "-m", "원본")
        self.commit = self.run_git("rev-parse", "HEAD")

    def test_clean_tree_records_commit_without_warning(self):
        location = self.root / "installed"
        completed = self.install_to(location)
        self.assert_installed(completed)
        mark = self.read_mark(location)
        self.assertEqual((mark["commit"], mark["dirty"]), (self.commit, False))
        self.assertIn(self.commit, completed.stdout)
        self.assertNotIn("경고", completed.stdout)

    def test_uncommitted_changes_are_installed_with_warning(self):
        (self.source / "README.md").write_text("커밋하지 않은 내용", encoding="utf-8")
        location = self.root / "installed"
        completed = self.install_to(location)
        self.assert_installed(completed)
        self.assertEqual(self.read_mark(location)["dirty"], True)
        self.assertIn("경고", completed.stdout)
        self.assertEqual((location / "README.md").read_text(encoding="utf-8"), "커밋하지 않은 내용")


class InstallRefusalTest(InstallTestCase):
    def test_non_empty_folder_without_mark_is_not_overwritten(self):
        location = self.root / "occupied"
        location.mkdir()
        (location / "mine.txt").write_text("내 파일", encoding="utf-8")
        completed = self.install_to(location)
        self.assertEqual(completed.returncode, 1)
        self.assertIn("덮어쓰지 않습니다", completed.stderr)
        self.assertEqual([path.name for path in location.iterdir()], ["mine.txt"])

    def test_location_inside_source_repository(self):
        completed = self.install_to(self.source / "inside")
        self.assertEqual(completed.returncode, 1)
        self.assertFalse((self.source / "inside").exists())

    def test_location_that_holds_the_source_repository(self):
        completed = self.install_to(self.root)
        self.assertEqual(completed.returncode, 1)
        self.assertTrue((self.source / "install").is_file())

    def test_location_that_is_a_file(self):
        target = self.root / "file"
        target.write_text("x", encoding="utf-8")
        self.assertEqual(self.install_to(target).returncode, 1)


class ReinstallTest(InstallTestCase):
    def test_reinstall_replaces_files_and_keeps_other_content_out(self):
        location = self.root / "installed"
        self.assert_installed(self.install_to(location))
        stale_file = location / "developer_harness_monitor" / "stale.py"
        stale_file.write_text("옛 파일", encoding="utf-8")
        (self.source / "README.md").write_text("두 번째 설치", encoding="utf-8")
        self.assert_installed(self.install_to(location))
        self.assertFalse(stale_file.exists())
        self.assertEqual((location / "README.md").read_text(encoding="utf-8"), "두 번째 설치")
        self.assertEqual([path.name for path in location.iterdir() if path.name.startswith(".install-")], [])


class InstalledCopyRunsAloneTest(InstallTestCase):
    def setUp(self):
        super().setUp()
        self.location = self.root / "installed"
        self.assert_installed(self.install_to(self.location))
        self.config_dir = self.root / "config"
        self.addCleanup(self.stop_installed_daemon)
        self.daemon_pids = []

    def run_installed(self, *args: str) -> subprocess.CompletedProcess:
        return self.run_command(
            sys.executable, self.location / "developer-harness-monitor", "--config-dir", self.config_dir, *args
        )

    def stop_installed_daemon(self):
        try:
            self.run_installed("daemon", "stop")
        except subprocess.TimeoutExpired:
            pass
        for pid in self.daemon_pids:
            if is_process_alive(pid):
                support.kill_process_group(pid)

    def read_command_line(self, pid: int) -> list:
        return Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8").split("\0")

    def test_daemon_runs_from_install_location_after_source_is_deleted(self):
        harness = support.make_harness(self.root, name="펭귄", folder_name="harness")
        support.make_cycle(harness, "coupon")
        shutil.rmtree(self.source)
        self.assertEqual(self.run_installed("add", harness).returncode, 0)

        started = self.run_installed("daemon", "start", "--port", "0")
        info_file = self.config_dir / "daemon.json"
        if info_file.exists():
            self.daemon_pids.append(json.loads(info_file.read_text(encoding="utf-8"))["pid"])
        self.assertEqual(started.returncode, 0, started.stderr)
        info = json.loads(info_file.read_text(encoding="utf-8"))

        command_line = self.read_command_line(info["pid"])
        self.assertIn(str(self.location / "developer-harness-monitor"), command_line)
        self.assertFalse(any(str(self.source) in part for part in command_line))

        status = subprocess.run(
            [sys.executable, "-c", (
                "import json, sys, urllib.request;"
                "print(json.load(urllib.request.urlopen(sys.argv[1], timeout=5))['harnesses'][0]['label'])"
            ), f"http://127.0.0.1:{info['port']}/api/status"],
            capture_output=True, text=True, timeout=COMMAND_TIMEOUT_SECONDS,
        )
        self.assertEqual(status.stdout.strip(), "개발자 펭귄")
        self.assertEqual(self.run_installed("daemon", "stop").returncode, 0)
        deadline = time.time() + 5
        while is_process_alive(info["pid"]) and time.time() < deadline:
            time.sleep(0.1)
        self.assertFalse(is_process_alive(info["pid"]))


if __name__ == "__main__":
    unittest.main()
