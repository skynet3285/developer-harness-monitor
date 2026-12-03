import unittest
from pathlib import Path

import support
from developer_harness_monitor import processes

HAS_PROC = Path("/proc/self/comm").exists()


def accept_any_command(command_name: str) -> bool:
    return True


class IsClaudeRunningTest(support.MonitorTestCase):
    @unittest.skipUnless(HAS_PROC, "/proc/<pid>/comm이 있는 운영체제에서만 프로세스 이름을 본다")
    def test_living_process_that_is_not_claude(self):
        pid = self.spawn_sleeper()
        self.assertFalse(processes.is_claude_running(pid))
        self.assertTrue(processes.is_claude_running(pid, is_claude_command=accept_any_command))

    @unittest.skipUnless(HAS_PROC, "/proc/<pid>/comm이 있는 운영체제에서만 프로세스 이름을 본다")
    def test_living_process_named_claude(self):
        pid = self.spawn_sleeper("claude")
        self.assertEqual(Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip(), "claude")
        self.assertTrue(processes.is_claude_running(pid))

    def test_ended_process(self):
        self.assertFalse(processes.is_claude_running(self.find_ended_pid()))

    def test_without_proc_checks_only_liveness(self):
        empty_proc_root = self.root / "no-proc"
        empty_proc_root.mkdir()
        living_pid = self.spawn_sleeper()
        self.assertTrue(processes.is_claude_running(living_pid, proc_root=empty_proc_root))
        self.assertFalse(processes.is_claude_running(self.find_ended_pid(), proc_root=empty_proc_root))


class IsClaudeCommandTest(unittest.TestCase):
    def test_contains_claude(self):
        self.assertTrue(processes.is_claude_command("claude\n"))
        self.assertFalse(processes.is_claude_command("python3\n"))


if __name__ == "__main__":
    unittest.main()
