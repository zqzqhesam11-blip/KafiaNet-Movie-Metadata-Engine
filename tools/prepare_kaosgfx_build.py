"""Adapt the pinned upstream Android bootstrap Gradle task for Windows SDK tools."""
from __future__ import annotations

import argparse
from pathlib import Path


def replace_once(text: str, old: str, new: str, label: str) -> str:
    if old in text:
        return text.replace(old, new, 1)
    if new in text:
        return text
    raise SystemExit(f"Pinned Ka0SGFX source changed; refusing an unreviewed patch: {label}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, type=Path)
    args = parser.parse_args()

    gradle_file = args.repo / "bootstrap" / "build.gradle.kts"
    if not gradle_file.is_file():
        raise SystemExit(f"Ka0SGFX bootstrap Gradle file missing: {gradle_file}")

    content = gradle_file.read_text(encoding="utf-8")
    content = replace_once(
        content,
        'val buildToolsDir = "/opt/homebrew/share/android-commandlinetools/build-tools/36.0.0"',
        'val sdkRoot = System.getenv("ANDROID_HOME") ?: System.getenv("ANDROID_SDK_ROOT") ?: error("ANDROID_HOME is not set")\n'
        '    val buildToolsDir = File(sdkRoot, "build-tools/36.0.0").absolutePath',
        "Android SDK build-tools path",
    )
    content = replace_once(
        content,
        'val d8Path = "$buildToolsDir/d8"',
        'val d8Path = if (System.getProperty("os.name").lowercase().contains("windows")) '
        '"$buildToolsDir/d8.bat" else "$buildToolsDir/d8"',
        "D8 executable path",
    )
    content = replace_once(
        content,
        'val androidJar = "/opt/homebrew/share/android-commandlinetools/platforms/android-36/android.jar"',
        'val androidJar = File(sdkRoot, "platforms/android-36/android.jar").absolutePath',
        "Android platform android.jar path",
    )
    content = replace_once(
        content,
        'val process = ProcessBuilder(args).inheritIO().start()',
        'val command = if (System.getProperty("os.name").lowercase().contains("windows")) '
        'listOf("cmd", "/c") + args else args\n'
        '        val process = ProcessBuilder(command).inheritIO().start()',
        "Windows batch execution",
    )

    if "/opt/homebrew/" in content:
        raise SystemExit("A macOS-only Android SDK path remains in the Windows bootstrap build.")
    required = (
        'File(sdkRoot, "build-tools/36.0.0").absolutePath',
        '"$buildToolsDir/d8.bat"',
        'File(sdkRoot, "platforms/android-36/android.jar").absolutePath',
        'listOf("cmd", "/c") + args',
    )
    for marker in required:
        if marker not in content:
            raise SystemExit(f"Windows SDK patch verification failed: {marker}")

    gradle_file.write_text(content, encoding="utf-8")
    print("KAOSGFX_WINDOWS_ANDROID_SDK_PATHS: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
