"""Extract and validate the Red Dead bootstrap DEX/native payload from its staging APK."""
from __future__ import annotations

import argparse
from pathlib import Path, PurePosixPath
import shutil
import zipfile

REQUIRED = {
    "libkafianet_red_dead_bridge.so",
    "libbytehook.so",
    "libshadowhook.so",
    "libhook_impl.so",
    "libmain_hook.so",
}


def _is_aarch64_elf(data: bytes) -> bool:
    return (
        len(data) >= 20
        and data[:4] == b"\x7fELF"
        and data[4] == 2
        and data[5] == 1
        and int.from_bytes(data[18:20], "little") == 183
    )


def export(apk: Path, out_dir: Path) -> None:
    if not apk.is_file():
        raise FileNotFoundError(apk)
    out_dir.mkdir(parents=True, exist_ok=True)
    native_dir = out_dir / "lib" / "arm64-v8a"
    native_dir.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(apk, "r") as archive:
            dex = archive.read("classes.dex")
            if not dex.startswith(b"dex\n") or len(dex) < 112:
                raise RuntimeError("Staging APK has no valid classes.dex.")
            (out_dir / "classes.dex").write_bytes(dex)

            copied: set[str] = set()
            for info in archive.infolist():
                if info.is_dir():
                    continue
                member = PurePosixPath(info.filename)
                if len(member.parts) != 3 or member.parts[0] != "lib" or member.parts[1] != "arm64-v8a":
                    continue
                name = member.name
                if not name.endswith(".so"):
                    continue
                if name in copied:
                    raise RuntimeError(f"Duplicate native library in bootstrap APK: {name}")
                data = archive.read(info)
                if not _is_aarch64_elf(data):
                    raise RuntimeError(f"Bootstrap native library is not a 64-bit AArch64 ELF: {name}")
                (native_dir / name).write_bytes(data)
                copied.add(name)
    except zipfile.BadZipFile as exc:
        raise RuntimeError("Red Dead bootstrap build output is not a valid APK ZIP.") from exc

    missing = sorted(REQUIRED - copied)
    if missing:
        raise RuntimeError("Bootstrap APK is missing required native libraries: " + ", ".join(missing))
    print("Red Dead bootstrap export verified.")
    print("DEX bytes:", (out_dir / "classes.dex").stat().st_size)
    for name in sorted(copied):
        print(name, (native_dir / name).stat().st_size)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apk", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    export(args.apk, args.out)


if __name__ == "__main__":
    main()
