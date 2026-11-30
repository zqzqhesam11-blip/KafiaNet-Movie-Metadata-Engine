"""Verify that a hidden ConPTY forwards native Windows console progress writes."""

import os
import re
import sys
from pathlib import Path

if os.name != "nt":
    print("ADB CONPTY PROGRESS TEST: SKIPPED (Windows only)")
    raise SystemExit(0)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CHILD = ROOT / "validation" / "adb_console_progress_child.py"

from engine.adb_engine import ADBEngine, _AdbPtyProcess


def main():

    process = _AdbPtyProcess.spawn(
        [sys.executable, str(CHILD)],
        cwd=str(ROOT),
    )
    chunks = []
    try:
        while True:
            chunk = process.stdout.read1(4096)
            if not chunk:
                break
            chunks.append(chunk)
        return_code = process.wait()
    finally:
        process.close()

    output = b"".join(chunks).decode("utf-8", errors="replace")
    if return_code != 0:
        raise AssertionError(
            f"Native console child failed ({return_code}); output={output!r}"
        )

    parsed = []
    pending = ""
    # Feed arbitrary PTY chunks exactly as the production drain loop does.
    cut_points = (1, 5, 17, 31, 48, 73, len(output))
    start = 0
    for stop in cut_points:
        chunk = output[start:stop]
        start = stop
        if not chunk:
            continue
        pending += chunk
        fragments = ADBEngine._split_adb_output_fragments(pending)
        pending = fragments.pop()
        for line in fragments:
            overall, _path, _file_percent = ADBEngine._parse_adb_progress_details(line)
            if overall is not None:
                parsed.append(overall)
    if pending:
        overall, _path, _file_percent = ADBEngine._parse_adb_progress_details(pending)
        if overall is not None:
            parsed.append(overall)

    expected = (7, 43, 91)
    missing = [value for value in expected if value not in parsed]
    if missing:
        raise AssertionError(
            "ConPTY did not expose all in-place console progress updates. "
            f"missing={missing}; parsed={parsed}; output={output!r}"
        )

    if "PTY_NATIVE_PROGRESS_COMPLETE" not in output:
        raise AssertionError("ConPTY completion marker was not drained.")

    print("ADB CONPTY NATIVE SCREEN-BUFFER PROGRESS: PASS")
    print("Captured native progress percentages:", parsed)


if __name__ == "__main__":
    main()
