"""`python3 -m harness_monitor <명령>`으로 실행한다."""

import sys

from harness_monitor.cli import main

if __name__ == "__main__":
    sys.exit(main())
