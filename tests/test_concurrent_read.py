import datetime
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

import support
from developer_harness_monitor import snapshot

RUN_SECONDS = 2.0
JOIN_TIMEOUT_SECONDS = 5.0
LINES_PER_ROTATION = 25
LOG_BACKUP_COUNT = 3
SPLIT_WORD = "한글로 쓴 설명"


class ActivityWriter(threading.Thread):
    """하네스 훅(`cycle-activity.py`)처럼 `activity.log`에 한글이 든 줄을 계속 쓰고 `.1`~`.3`으로 돌린다.

    줄 하나를 한글 글자의 바이트 가운데에서 둘로 나눠 두 번에 쓰고 그 사이에 `flush`해서, 읽는 쪽이 글자
    가운데에서 잘린 줄을 볼 수 있게 한다.
    """

    def __init__(self, log_path: Path):
        super().__init__(daemon=True)
        self.log_path = log_path
        self.stop_requested = threading.Event()
        self.written_line_count = 0
        self.failure = None

    def run(self):
        try:
            self.write_until_stopped()
        except Exception as error:
            self.failure = error

    def write_until_stopped(self):
        log_file = open(self.log_path, "ab")
        try:
            while not self.stop_requested.is_set():
                self.write_split_line(log_file)
                self.written_line_count += 1
                if self.written_line_count % LINES_PER_ROTATION == 0:
                    log_file.close()
                    self.rotate_log()
                    log_file = open(self.log_path, "ab")
        finally:
            log_file.close()

    def write_split_line(self, log_file) -> None:
        entry = support.activity_entry(
            datetime.datetime.now(), "tool", agent="design-agent", agent_id="a1", tool="Read",
            target="보고서.md", description=SPLIT_WORD,
        )
        line = json.dumps(entry, ensure_ascii=False).encode("utf-8")
        cut_index = line.index(SPLIT_WORD.encode("utf-8")) + 1
        log_file.write(line[:cut_index])
        log_file.flush()
        time.sleep(0.0005)
        log_file.write(line[cut_index:] + b"\n")
        log_file.flush()

    def rotate_log(self) -> None:
        for number in range(LOG_BACKUP_COUNT, 1, -1):
            older = Path(f"{self.log_path}.{number - 1}")
            if older.exists():
                os.replace(older, f"{self.log_path}.{number}")
        os.replace(self.log_path, f"{self.log_path}.1")


class ConcurrentReadTest(unittest.TestCase):
    def test_reading_while_hook_writes_has_no_exception_or_cycle_error(self):
        with tempfile.TemporaryDirectory() as root:
            harness = support.make_harness(root, name="펭귄")
            cycle = support.make_cycle(harness, "coupon", activity=[])
            writer = ActivityWriter(cycle / "activity.log")
            writer.start()
            read_count = 0
            started_at = time.monotonic()
            try:
                while time.monotonic() - started_at < RUN_SECONDS:
                    status = snapshot.build_status([str(harness)], datetime.datetime.now(), True, "local")
                    read_count += 1
                    for found_cycle in status["harnesses"][0]["cycles"]:
                        self.assertIsNone(found_cycle["error"])
                    self.assertIsNone(status["harnesses"][0]["error"])
            finally:
                writer.stop_requested.set()
                writer.join(JOIN_TIMEOUT_SECONDS)
            self.assertFalse(writer.is_alive())
            self.assertIsNone(writer.failure)
            self.assertGreater(read_count, 0)
            self.assertGreater(writer.written_line_count, 0)

    def test_split_line_is_skipped_and_complete_lines_remain(self):
        with tempfile.TemporaryDirectory() as root:
            harness = support.make_harness(root, name="펭귄")
            cycle = support.make_cycle(harness, "coupon", activity=[])
            log_path = cycle / "activity.log"
            entry = support.activity_entry(datetime.datetime.now(), "tool", tool="Read", target="x", description=SPLIT_WORD)
            line = json.dumps(entry, ensure_ascii=False).encode("utf-8")
            cut_index = line.index(SPLIT_WORD.encode("utf-8")) + 1
            log_path.write_bytes(line + b"\n" + line[:cut_index])
            value = snapshot.build_cycle(cycle, datetime.datetime.now())
            self.assertIsNone(value["error"])
            self.assertEqual(value["current_action"]["description"], SPLIT_WORD)


if __name__ == "__main__":
    unittest.main()
