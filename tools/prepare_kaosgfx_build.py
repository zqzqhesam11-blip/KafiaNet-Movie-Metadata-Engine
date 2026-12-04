"""Make the pinned Ka0SGFX Android build script work with Android SDK on Windows."""
from __future__ import annotations

import argparse
from pathlib import Path


REPLACEMENTS = {
    'val buildToolsDir = "/opt/homebrew/share/android-commandlinetools/build-tools/36.0.0"':
        'val sdkRoot = System.getenv("ANDROID_HOME") ?: System.getenv("ANDROID_SDK_ROOT") ?: error("ANDROID_HOME is not set")\\n    val buildToolsDir = File(sdkRoot, "build-tools/36.0.0").absolutePath',
    'val androidJar = "/opt/homebrew/share/android-commandlinetools/platforms/android-36/android.jar"':
        'val androidJar = File(sdkRoot, "platforms/android-36/android.jar").absolutePath',
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, type=Path)
    args = parser.parse_args()

    gradle_file = args.repo / "bootstrap" / "build.gradle.kts"
    if not gradle_file.is_file():
        raise SystemExit(f"Ka0SGFX bootstrap Gradle file missing: {gradle_file}")

    original = gradle_file.read_text(encoding="utf-8")
    updated = original
    for old, new in REPLACEMENTS.items():
        if old in updated:
            updated = updated.replace(old, new, 1)
        elif new not in updated:
            raise SystemExit(
                "Pinned Ka0SGFX source changed; refusing an unreviewed build.gradle.kts patch."
            )
    if "/opt/homebrew/" in updated:
        raise SystemExit("A macOS-only Android SDK path remains in the Windows build file.")

    marker = 'val buildToolsDir = File(sdkRoot, "build-tools/36.0.0").absolutePath'
    if marker in updated and "D8 is missing" not in updated:
        updated = updated.replace(
            marker,
            marker + '\\n    require(File(buildToolsDir, "d8.bat").isFile || File(buildToolsDir, "d8").isFile) { "Android build-tools 36.0.0 D8 is missing" }',
            1,
        )
    gradle_file.write_text(updated, encoding="utf-8")
    print("KAOSGFX_WINDOWS_ANDROID_SDK_PATHS: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
