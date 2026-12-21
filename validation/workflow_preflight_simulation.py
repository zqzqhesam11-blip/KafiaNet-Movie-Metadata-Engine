"""Regression guard for the PowerShell pre-build file list and workflow triggers."""
from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "build-self-contained-installer.yml"


def main() -> None:
    if not WORKFLOW.is_file():
        raise AssertionError(f"Workflow file is missing: {WORKFLOW}")

    source = WORKFLOW.read_text(encoding="utf-8")
    start_marker = "$required = @("
    start = source.find(start_marker)
    if start < 0:
        raise AssertionError("PowerShell $required array was not found in the workflow.")

    start = source.find("\n", start)
    end = source.find("\n          )", start)
    if start < 0 or end < 0:
        raise AssertionError("PowerShell $required array has no matching closing line.")

    entries = [line.strip() for line in source[start:end].splitlines() if line.strip()]
    if not entries:
        raise AssertionError("PowerShell $required array is empty.")

    for index, entry in enumerate(entries):
        if not (entry.startswith("'") and entry.endswith(("'", "',"))):
            raise AssertionError(f"Malformed $required item at position {index + 1}: {entry!r}")
        if entry.endswith("',") and index == len(entries) - 1:
            raise AssertionError("The final $required item must not have a trailing comma.")
        if not entry.endswith("',") and index != len(entries) - 1:
            raise AssertionError(f"Non-final $required item has no separator comma: {entry!r}")

    paths_line = "      - '.github/workflows/build-self-contained-installer.yml'"
    excluded_line = "      - '!.github/workflows/build-self-contained-installer.yml'"
    if paths_line not in source:
        raise AssertionError("Workflow file is missing from the positive push path filters.")
    if excluded_line in source:
        raise AssertionError("Workflow file is still excluded from push path filters.")

    print(f"PASS: validated {len(entries)} PowerShell required-file entries and workflow push filters.")


if __name__ == "__main__":
    main()
