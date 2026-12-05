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

SOURCE_ENTRIES = installer.INSTALL_ENTRIES + ("install", "uninstall")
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
        self.path_folder = self.root / "bin"
        self.path_folder.mkdir()
        self.environment["PATH"] = str(self.path_folder)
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

    def run_version(self, folder) -> subprocess.CompletedProcess:
        return self.run_command(sys.executable, Path(folder) / "developer-harness-monitor", "--version")

    def install_to(self, location) -> subprocess.CompletedProcess:
        return self.run_command(sys.executable, self.source / "install", location)

    def uninstall_from(self, location, *options) -> subprocess.CompletedProcess:
        return self.run_command(sys.executable, self.source / "uninstall", *options, location)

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
        self.environment["PATH"] += os.pathsep + str(Path(shutil.which("git")).parent)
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


DIRTY_SUFFIX = " (커밋하지 않은 변경 있음)"
UNKNOWN_PREFIX = "알 수 없음 ("


class RunningCommitTest(InstallTestCase):
    def write_mark(self, location, content: str) -> None:
        (Path(location) / installer.INSTALLED_MARK_FILE).write_text(content, encoding="utf-8")

    def assert_unknown_line(self, completed: subprocess.CompletedProcess) -> None:
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(completed.stdout.startswith(UNKNOWN_PREFIX), completed.stdout)
        self.assertEqual(len(completed.stdout.splitlines()), 1)
        self.assertNotIn("Traceback", completed.stderr)

    def install_with_mark(self, mark_content: str) -> Path:
        location = self.root / "installed"
        self.assert_installed(self.install_to(location))
        self.write_mark(location, mark_content)
        return location

    def test_source_that_is_not_a_git_repository(self):
        self.assert_unknown_line(self.run_version(self.source))

    def test_unreadable_marks_give_unknown_commit(self):
        marks = {
            "broken json": "{not json",
            "not an object": "[1, 2]",
            "commit is null": '{"commit": null, "dirty": false}',
            "commit key missing": '{"dirty": false}',
            "commit is a number": '{"commit": 123, "dirty": false}',
            "commit is a list": '{"commit": ["abc"], "dirty": false}',
        }
        location = self.root / "installed"
        self.assert_installed(self.install_to(location))
        for case, content in marks.items():
            with self.subTest(case):
                self.write_mark(location, content)
                self.assert_unknown_line(self.run_version(location))
                state = installer.read_running_commit(location)
                self.assertIsNone(state["commit"])

    def test_dirty_that_is_not_a_bool_adds_no_change_notice(self):
        for dirty in ('"true"', "1"):
            with self.subTest(dirty):
                location = self.install_with_mark(f'{{"commit": "abc123", "dirty": {dirty}}}')
                completed = self.run_version(location)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(completed.stdout, "abc123\n")
                self.assertIsNone(installer.read_running_commit(location)["dirty"])
                shutil.rmtree(location)

    def test_read_running_commit_from_mark(self):
        location = self.install_with_mark('{"commit": "abc123", "dirty": true}')
        self.assertEqual(installer.read_running_commit(location), {"commit": "abc123", "dirty": True})
        self.assertEqual(installer.describe_running_commit({"commit": "abc123", "dirty": True}), "abc123" + DIRTY_SUFFIX)
        self.assertEqual(installer.describe_running_commit({"commit": "abc123", "dirty": False}), "abc123")


@unittest.skipUnless(shutil.which("git"), "git이 없다")
class RunningCommitGitTest(InstallTestCase):
    def run_git(self, *args: str) -> str:
        completed = self.run_command("git", "-C", self.source, *GIT_IDENTITY, *args)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def setUp(self):
        super().setUp()
        self.environment["PATH"] += os.pathsep + str(Path(shutil.which("git")).parent)
        self.run_git("init", "-q")
        self.run_git("add", ".")
        self.run_git("commit", "-q", "-m", "원본")
        self.commit = self.run_git("rev-parse", "HEAD")

    def test_source_run_prints_head_commit(self):
        completed = self.run_version(self.source)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, self.commit + "\n")

    def test_installed_copy_keeps_commit_from_install_time(self):
        location = self.root / "installed"
        self.assert_installed(self.install_to(location))
        (self.source / "new.txt").write_text("새 파일", encoding="utf-8")
        self.run_git("add", ".")
        self.run_git("commit", "-q", "-m", "두 번째")
        self.assertNotEqual(self.run_git("rev-parse", "HEAD"), self.commit)
        completed = self.run_version(location)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, self.commit + "\n")

    def test_source_run_with_uncommitted_changes(self):
        (self.source / "README.md").write_text("커밋하지 않은 내용", encoding="utf-8")
        completed = self.run_version(self.source)
        self.assertEqual(completed.stdout, self.commit + DIRTY_SUFFIX + "\n")

    def test_installed_copy_of_dirty_tree(self):
        (self.source / "README.md").write_text("커밋하지 않은 내용", encoding="utf-8")
        location = self.root / "installed"
        self.assert_installed(self.install_to(location))
        completed = self.run_version(location)
        self.assertEqual(completed.stdout, self.commit + DIRTY_SUFFIX + "\n")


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


def list_tree(folder: Path) -> list:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*"))


def write_known_config_files(config_dir: Path, *names: str) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        (config_dir / name).write_text("{}", encoding="utf-8")


class UninstallAfterInstallTest(InstallTestCase):
    def test_default_location_is_removed_and_config_is_kept(self):
        default_location = self.home / ".local" / "share" / "developer-harness-monitor"
        self.assert_installed(self.run_command(sys.executable, self.source / "install"))
        self.assertTrue(default_location.is_dir())
        config_dir = self.root / "config"
        harness = support.make_harness(self.root, name="펭귄", folder_name="harness")
        added = self.run_command(
            sys.executable, default_location / "developer-harness-monitor", "--config-dir", config_dir, "add", harness
        )
        self.assertEqual(added.returncode, 0, added.stderr)
        write_known_config_files(config_dir, "daemon.log")

        completed = self.run_command(sys.executable, self.source / "uninstall")

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertFalse(default_location.exists())
        self.assertTrue((config_dir / "config.json").is_file())
        self.assertTrue((config_dir / "daemon.log").is_file())
        self.assertIn(f"지움: {default_location}", completed.stdout)
        self.assertIn(f"남김: {config_dir}", completed.stdout)

    def test_user_file_keeps_the_folder(self):
        location = self.root / "installed"
        self.assert_installed(self.install_to(location))
        (location / "mine.txt").write_text("내 파일", encoding="utf-8")

        completed = self.uninstall_from(location)

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual([path.name for path in location.iterdir()], ["mine.txt"])
        self.assertIn(f"남김: {location}", completed.stdout)
        self.assertIn("mine.txt", completed.stdout)

    def test_interrupted_install_folder_is_removed(self):
        location = self.root / "installed"
        self.assert_installed(self.install_to(location))
        (location / ".install-abc123").mkdir()
        (location / ".install-abc123" / "x").write_text("", encoding="utf-8")

        self.assertEqual(self.uninstall_from(location).returncode, 0)
        self.assertFalse(location.exists())


class UninstallRefusalTest(InstallTestCase):
    def assert_refused(self, location, *options) -> None:
        before = list_tree(self.root)
        completed = self.uninstall_from(location, *options)
        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertIn("오류:", completed.stderr)
        self.assertEqual(list_tree(self.root), before)

    def test_non_empty_folder_without_mark(self):
        location = self.root / "occupied"
        location.mkdir()
        (location / "mine.txt").write_text("내 파일", encoding="utf-8")
        self.assert_refused(location)

    def test_empty_folder(self):
        location = self.root / "empty"
        location.mkdir()
        self.assert_refused(location)

    def test_missing_path(self):
        self.assert_refused(self.root / "missing")

    def test_regular_file(self):
        target = self.root / "file"
        target.write_text("x", encoding="utf-8")
        self.assert_refused(target)

    def test_source_repository_itself(self):
        (self.source / installer.INSTALLED_MARK_FILE).write_text("{}", encoding="utf-8")
        self.assert_refused(self.source)

    def test_folder_that_holds_the_source_repository(self):
        (self.root / installer.INSTALLED_MARK_FILE).write_text("{}", encoding="utf-8")
        self.assert_refused(self.root)

    def test_refusal_with_purge_keeps_config(self):
        write_known_config_files(self.root / "config", "config.json")
        self.assert_refused(self.root / "missing", "--purge")


class UninstallPurgeTest(InstallTestCase):
    def setUp(self):
        super().setUp()
        self.location = self.root / "installed"
        self.assert_installed(self.install_to(self.location))
        self.config_dir = self.root / "config"

    def test_known_files_and_folder_are_removed(self):
        write_known_config_files(
            self.config_dir, "config.json", "daemon.log", "daemon.log.1", "web.log", ".config.json.k3j2.tmp"
        )
        completed = self.uninstall_from(self.location, "--purge")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertFalse(self.config_dir.exists())
        self.assertIn(f"지움: {self.config_dir}", completed.stdout)

    def test_unknown_files_keep_the_folder(self):
        write_known_config_files(self.config_dir, "config.json", "web.log.2", "notes.txt", "daemon.log.bak")
        completed = self.uninstall_from(self.location, "--purge")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(sorted(path.name for path in self.config_dir.iterdir()), ["daemon.log.bak", "notes.txt"])
        self.assertIn(f"남김: {self.config_dir}", completed.stdout)

    def test_missing_config_dir_is_reported(self):
        completed = self.uninstall_from(self.location, "--purge")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn(f"설정 폴더 없음: {self.config_dir}", completed.stdout)


class UninstallStopsServicesTest(InstallTestCase):
    def setUp(self):
        super().setUp()
        self.location = self.root / "installed"
        self.assert_installed(self.install_to(self.location))
        self.config_dir = self.root / "config"
        self.service_pids = []
        self.addCleanup(self.kill_services)

    def kill_services(self):
        self.collect_service_pids()
        for pid in self.service_pids:
            if is_process_alive(pid):
                support.kill_process_group(pid)

    def collect_service_pids(self):
        for info_name in ("daemon.json", "web.json"):
            info_file = self.config_dir / info_name
            if info_file.exists():
                pid = json.loads(info_file.read_text(encoding="utf-8"))["pid"]
                if pid not in self.service_pids:
                    self.service_pids.append(pid)

    def start_services(self):
        executable = self.location / "developer-harness-monitor"
        for command in ("daemon", "web"):
            started = self.run_command(
                sys.executable, executable, "--config-dir", self.config_dir, command, "start", "--port", "0"
            )
            self.collect_service_pids()
            self.assertEqual(started.returncode, 0, started.stderr)
        self.assertEqual(len(self.service_pids), 2)

    def test_services_stop_only_when_uninstall_proceeds(self):
        self.start_services()
        unmarked_folder = self.root / "unmarked"
        unmarked_folder.mkdir()

        refused = self.uninstall_from(unmarked_folder, "--config-dir", self.config_dir)
        self.assertEqual(refused.returncode, 1)
        for pid in self.service_pids:
            self.assertTrue(is_process_alive(pid))

        completed = self.uninstall_from(self.location, "--config-dir", self.config_dir)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        deadline = time.time() + 5
        while any(is_process_alive(pid) for pid in self.service_pids) and time.time() < deadline:
            time.sleep(0.1)
        for pid in self.service_pids:
            self.assertFalse(is_process_alive(pid))
        self.assertFalse((self.config_dir / "daemon.json").exists())
        self.assertFalse((self.config_dir / "web.json").exists())

    def test_stopped_services_are_reported(self):
        completed = self.uninstall_from(self.location, "--config-dir", self.config_dir)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("데몬: 실행 중이 아님", completed.stdout)
        self.assertIn("웹 대시보드: 실행 중이 아님", completed.stdout)


class UninstallLinksTest(InstallTestCase):
    def setUp(self):
        super().setUp()
        self.location = self.root / "installed"
        self.assert_installed(self.install_to(self.location))
        self.executable = self.location / "developer-harness-monitor"

    def test_only_links_to_the_installed_executable_are_removed(self):
        other_target = self.root / "other"
        other_target.write_text("x", encoding="utf-8")
        same_name_link = self.path_folder / "developer-harness-monitor"
        renamed_link = self.path_folder / "dhm"
        other_link = self.path_folder / "other-link"
        regular_file = self.path_folder / "regular"
        same_name_link.symlink_to(self.executable)
        renamed_link.symlink_to(self.executable)
        other_link.symlink_to(other_target)
        regular_file.write_text("x", encoding="utf-8")
        local_bin = self.home / ".local" / "bin"
        local_bin.mkdir(parents=True)
        home_link = local_bin / "developer-harness-monitor"
        home_link.symlink_to(self.executable)

        completed = self.uninstall_from(self.location)

        self.assertEqual(completed.returncode, 0, completed.stderr)
        for removed in (same_name_link, renamed_link, home_link):
            self.assertFalse(removed.is_symlink())
            self.assertIn(f"지움: {removed}", completed.stdout)
        self.assertTrue(other_link.is_symlink())
        self.assertTrue(regular_file.is_file())
        self.assertTrue(other_target.is_file())

    def test_unreadable_and_missing_path_folders_are_skipped(self):
        self.environment["PATH"] = os.pathsep.join(
            ["", str(self.root / "missing"), str(self.path_folder), str(self.path_folder)]
        )
        link = self.path_folder / "dhm"
        link.symlink_to(self.executable)
        completed = self.uninstall_from(self.location)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertFalse(link.is_symlink())
        self.assertEqual(completed.stdout.count(f"지움: {link}"), 1)


if __name__ == "__main__":
    unittest.main()
