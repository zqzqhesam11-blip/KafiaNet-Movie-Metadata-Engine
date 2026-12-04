from __future__ import annotations

import json
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
import tempfile
import zipfile
from types import SimpleNamespace

from engine.red_dead_pc_workspace import (
    RED_DEAD_PACKAGE,
    pull_installed_red_dead_apks,
)


def make_apk(path: Path) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("AndroidManifest.xml", b"synthetic-binary-xml")
        archive.writestr("classes.dex", b"dex")


class FakeAdbEngine:
    def __init__(self, remote_files: dict[str, Path], listing: list[str]) -> None:
        self.remote_files = remote_files
        self.listing = listing
        self.calls: list[list[str]] = []

    def _run(self, args: list[str], timeout: int = 15):
        self.calls.append(list(args))
        if args[-3:] == ["shell", "pm", "path", RED_DEAD_PACKAGE][-3:]:
            return SimpleNamespace(returncode=0, stdout="\n".join(self.listing), stderr="")
        if len(args) >= 4 and args[-3] == "pull":
            remote = args[-2]
            local = Path(args[-1])
            source = self.remote_files[remote]
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(source.read_bytes())
            return SimpleNamespace(returncode=0, stdout=f"{remote}: 1 file pulled", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="unexpected adb command")


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run() -> None:
    with tempfile.TemporaryDirectory(prefix="red_dead_pc_workspace_") as temp:
        root = Path(temp)
        remote_root = root / "remote"
        remote_root.mkdir()
        remote_paths = [
            "/data/app/pkg/base.apk",
            "/data/app/pkg/split_config.arm64_v8a.apk",
            "/data/app/pkg/split_config.xxhdpi.apk",
            "/data/app/pkg/split_config.en.apk",
            "/data/app/pkg/split_feature1.apk",
            "/data/app/pkg/split_feature2.apk",
        ]
        remote_files: dict[str, Path] = {}
        for index, remote in enumerate(remote_paths):
            source = remote_root / f"source_{index}.apk"
            make_apk(source)
            remote_files[remote] = source

        listing = [f"package:{path}" for path in remote_paths]
        engine = FakeAdbEngine(remote_files, listing)
        workspace = pull_installed_red_dead_apks(
            engine,
            "R58N",
            root / "pc-work",
        )
        expect(workspace.package_name == RED_DEAD_PACKAGE, f"wrong package: {workspace}")
        expect(Path(workspace.base_apk).name == "base.apk", f"base APK missing: {workspace}")
        expect(len(workspace.split_apks) == 5, f"expected 5 splits: {workspace}")
        expect(len(workspace.files) == 6, f"expected 6 APK artifacts: {workspace}")
        expect(workspace.total_bytes > 0, "workspace byte count is zero")

        manifest = json.loads(Path(workspace.manifest_path).read_text(encoding="utf-8"))
        expect(manifest["obb_copied"] is False, "OBB must not be copied")
        expect(manifest["game_data_copied"] is False, "game data must not be copied")
        expect(len(manifest["files"]) == 6, "manifest does not describe all six APKs")
        expect(not list(Path(workspace.workspace_dir).glob("*.obb")), "OBB file was unexpectedly pulled")

        # A non-empty destination must never be overwritten.
        occupied = root / "occupied"
        occupied.mkdir()
        sentinel = occupied / "keep.txt"
        sentinel.write_text("preserve", encoding="utf-8")
        before_calls = len(engine.calls)
        try:
            pull_installed_red_dead_apks(engine, "R58N", occupied)
        except ValueError as exc:
            expect("non-empty" in str(exc), f"unexpected non-empty workspace error: {exc}")
        else:
            raise AssertionError("Expected refusal to overwrite a non-empty workspace")
        expect(sentinel.read_text(encoding="utf-8") == "preserve", "existing workspace file was modified")
        expect(len(engine.calls) == before_calls, "ADB was called despite refusing a non-empty workspace")

        # A split-only set without a unique base must fail closed before pulling files.
        split_only = FakeAdbEngine(
            remote_files,
            [f"package:{remote_paths[1]}", f"package:{remote_paths[2]}"],
        )
        try:
            pull_installed_red_dead_apks(split_only, "R58N", root / "no-base")
        except RuntimeError as exc:
            expect("base.apk" in str(exc), f"unexpected no-base error: {exc}")
        else:
            raise AssertionError("Expected a unique base APK requirement")
        expect(not any(call[-3] == "pull" for call in split_only.calls if len(call) >= 3), "pulled APKs without base.apk")

    print("Red Dead PC workspace read-only pull simulation: PASS")


if __name__ == "__main__":
    run()
