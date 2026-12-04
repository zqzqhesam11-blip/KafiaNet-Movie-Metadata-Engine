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
            dex_names = [
                name for name in archive.namelist()
                if name == "classes.dex" or (
                    name.startswith("classes") and name.endswith(".dex")
                    and name[7:-4].isdigit()
                )
            ]
            dex_names.sort(
                key=lambda name: 1 if name == "classes.dex" else int(name[7:-4])
            )
            if not dex_names or dex_names[0] != "classes.dex":
                raise RuntimeError("Staging APK has no primary classes.dex.")
            for dex_name in dex_names:
                dex = archive.read(dex_name)
                if not dex.startswith(b"dex\n") or len(dex) < 112:
                    raise RuntimeError(f"Staging APK contains an invalid DEX file: {dex_name}")
                (out_dir / dex_name).write_bytes(dex)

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
    for dex_path in sorted(out_dir.glob("classes*.dex")):
        print(dex_path.name, dex_path.stat().st_size)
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
