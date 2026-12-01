"""Guard ADB one-shot commands against invalid inherited GUI stdin handles."""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

if os.name != "nt":
    print("ADB STDIN ISOLATION TEST: SKIPPED (Windows only)")
    raise SystemExit(0)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.adb_engine import ADBEngine


def main():
    engine = ADBEngine()
    engine.adb = "adb-stdin-test-double"

    expected = subprocess.CompletedProcess(
        ["adb-stdin-test-double", "devices"],
        0,
        "List of devices attached\\n",
        "",
    )

    with patch(
        "engine.adb_engine.subprocess.run",
        return_value=expected,
    ) as run:
        result = engine._run(["devices"], timeout=10)

    if result.returncode != 0:
        raise AssertionError(f"Mock ADB discovery failed: {result!r}")

    kwargs = run.call_args.kwargs
    if kwargs.get("stdin") is not subprocess.DEVNULL:
        raise AssertionError(
            "ADB discovery must use stdin=subprocess.DEVNULL; "
            "inheriting the GUI process stdin can raise WinError 6 "
            "after ConPTY teardown."
        )

    if kwargs.get("capture_output") is not True:
        raise AssertionError("ADB discovery stdout/stderr capture changed.")

    print("ADB DISCOVERY INVALID-PARENT-STDIN ISOLATION: PASS")


if __name__ == "__main__":
    main()
