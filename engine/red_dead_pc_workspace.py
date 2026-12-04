"""PC-side, read-only acquisition of an installed Red Dead APK split set.

Only package APK files are pulled from the device.  Game OBB files, Android/data,
private app data, and the existing package installation are never touched.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any


RED_DEAD_PACKAGE = "com.netflix.NGP.Kamo"
_REMOTE_APK_RE = re.compile(r"^package:(/.+\.apk)$", re.IGNORECASE)


@dataclass(frozen=True)
class PulledApk:
    remote_path: str
    local_path: str
    size_bytes: int
    sha256: str
    is_base: bool


@dataclass(frozen=True)
class RedDeadPcWorkspace:
    serial: str
    package_name: str
    workspace_dir: str
    base_apk: str
    split_apks: tuple[str, ...]
    files: tuple[PulledApk, ...]
    total_bytes: int
    manifest_path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "serial": self.serial,
            "package_name": self.package_name,
            "workspace_dir": self.workspace_dir,
            "base_apk": self.base_apk,
            "split_apks": list(self.split_apks),
            "files": [
                {
                    "remote_path": f.remote_path,
                    "local_path": f.local_path,
                    "size_bytes": f.size_bytes,
                    "sha256": f.sha256,
                    "is_base": f.is_base,
                }
                for f in self.files
            ],
            "total_bytes": self.total_bytes,
            "manifest_path": self.manifest_path,
        }


def _output(result: Any) -> str:
    stdout = str(getattr(result, "stdout", "") or "").strip()
    stderr = str(getattr(result, "stderr", "") or "").strip()
    return stdout or stderr


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_apk(path: Path) -> None:
    if not path.is_file() or path.stat().st_size <= 0:
        raise ValueError(f"APK is missing or empty: {path}")
    try:
        with zipfile.ZipFile(path, "r") as archive:
            if "AndroidManifest.xml" not in archive.namelist():
                raise ValueError(f"APK has no AndroidManifest.xml: {path.name}")
            bad_member = archive.testzip()
            if bad_member:
                raise ValueError(f"APK ZIP integrity check failed: {path.name}:{bad_member}")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid APK archive {path.name}: {exc}") from exc


def list_verified_installed_red_dead_apks(workspace_dir: str | Path) -> tuple[str, ...]:
    """Return the verified base/split files captured by pull_installed_red_dead_apks."""
    work = Path(workspace_dir).expanduser().resolve(strict=True)
    manifest_path = work / "source_manifest.json"
    if not manifest_path.is_file():
        raise ValueError("Red Dead workspace has no source manifest.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("package_name") != RED_DEAD_PACKAGE:
        raise ValueError("Red Dead workspace package id does not match.")
    entries = manifest.get("files")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Red Dead source manifest has no APK entries.")
    base = [item for item in entries if bool(item.get("is_base"))]
    if len(base) != 1:
        raise ValueError("Red Dead workspace must contain exactly one base APK.")
    ordered = base + [item for item in entries if item not in base]
    result: list[str] = []
    for index, item in enumerate(ordered):
        name = str(item.get("local_file") or "")
        if not name or Path(name).name != name or "/" in name or "\\" in name:
            raise ValueError(f"Unsafe APK filename in Red Dead manifest: {name!r}")
        local = (work / name).resolve(strict=True)
        if local.parent != work or not local.is_file():
            raise ValueError(f"Red Dead APK is missing or outside the workspace: {name}")
        _validate_apk(local)
        expected = str(item.get("sha256") or "").lower()
        if len(expected) != 64 or _sha256(local) != expected:
            raise ValueError(f"Red Dead APK SHA-256 verification failed: {name}")
        result.append(str(local))
    if Path(result[0]).name != "base.apk":
        raise ValueError("Red Dead source manifest base APK is not base.apk.")
    return tuple(result)


def pull_installed_red_dead_apks(
    engine: Any,
    serial: str,
    workspace_dir: str | Path,
    *,
    package_name: str = RED_DEAD_PACKAGE,
    max_total_bytes: int = 12 * 1024 * 1024 * 1024,
) -> RedDeadPcWorkspace:
    """Pull the installed base/split APKs to PC; do not change the device."""
    serial = str(serial or "").strip()
    package_name = str(package_name or "").strip()
    if not serial:
        raise ValueError("Android device serial is required.")
    if package_name != RED_DEAD_PACKAGE:
        raise ValueError("This read-only acquisition path is restricted to Red Dead Redemption.")
    if max_total_bytes <= 0:
        raise ValueError("max_total_bytes must be positive.")

    work = Path(workspace_dir).expanduser().resolve()
    if work.exists() and any(work.iterdir()):
        raise ValueError(f"Refusing to overwrite a non-empty Red Dead workspace: {work}")
    work.mkdir(parents=True, exist_ok=True)

    # pm path is read-only.  It returns one package: path per base/split APK.
    listing = engine._run(
        ["-s", serial, "shell", "pm", "path", package_name],
        timeout=30,
    )
    if getattr(listing, "returncode", 1) != 0:
        raise RuntimeError("تعذر قراءة مسارات APK المثبتة: " + (_output(listing) or "pm path failed"))

    remote_paths: list[str] = []
    for line in str(getattr(listing, "stdout", "") or "").splitlines():
        match = _REMOTE_APK_RE.match(line.strip())
        if match:
            remote = match.group(1)
            if not remote.startswith("/data/app/") or ".." in Path(remote).parts:
                raise RuntimeError(f"Unexpected installed APK path returned by Android: {remote}")
            if remote not in remote_paths:
                remote_paths.append(remote)

    if not remote_paths:
        raise RuntimeError(
            f"لم يتم العثور على ملفات APK مثبتة للحزمة {package_name}. "
            "ثبت اللعبة أولًا أو اختر ملفات APK الأصلية الموجودة على الكمبيوتر."
        )
    if len(remote_paths) > 32:
        raise RuntimeError(f"Red Dead returned an unexpected number of APK splits: {len(remote_paths)}")

    base_candidates = [
        item for item in remote_paths
        if Path(item).name.casefold() in ("base.apk", "base-master.apk")
    ]
    if len(base_candidates) != 1:
        raise RuntimeError(
            "لم يتم تحديد base.apk واحد بوضوح من ملفات اللعبة المثبتة؛ "
            "أوقفت السحب بدل جمع splits غير مؤكدة."
        )

    ordered_paths = base_candidates + [item for item in remote_paths if item not in base_candidates]
    pulled: list[PulledApk] = []
    created_files: list[Path] = []
    total_bytes = 0

    try:
        for index, remote in enumerate(ordered_paths):
            is_base = index == 0
            filename = "base.apk" if is_base else f"split_{index:02d}_{Path(remote).name}"
            local = work / filename
            result = engine._run(
                ["-s", serial, "pull", remote, str(local)],
                timeout=3600,
            )
            if getattr(result, "returncode", 1) != 0 or not local.is_file():
                detail = _output(result)
                raise RuntimeError(
                    f"تعذر سحب {Path(remote).name} إلى الكمبيوتر: {detail or 'adb pull failed'}"
                )

            created_files.append(local)
            _validate_apk(local)
            size = local.stat().st_size
            total_bytes += size
            if total_bytes > max_total_bytes:
                raise RuntimeError(
                    f"إجمالي ملفات APK تجاوز الحد الآمن ({max_total_bytes} bytes)، "
                    "أوقفت العملية دون لمس ملفات اللعبة على الهاتف."
                )
            pulled.append(
                PulledApk(
                    remote_path=remote,
                    local_path=str(local),
                    size_bytes=size,
                    sha256=_sha256(local),
                    is_base=is_base,
                )
            )

        manifest_path = work / "source_manifest.json"
        manifest = {
            "schema_version": 1,
            "source": "installed_android_package_read_only_pull",
            "package_name": package_name,
            "device_serial": serial,
            "base_apk": "base.apk",
            "split_apks": [Path(item.local_path).name for item in pulled if not item.is_base],
            "obb_copied": False,
            "game_data_copied": False,
            "files": [
                {
                    "remote_path": item.remote_path,
                    "local_file": Path(item.local_path).name,
                    "size_bytes": item.size_bytes,
                    "sha256": item.sha256,
                    "is_base": item.is_base,
                }
                for item in pulled
            ],
        }
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        return RedDeadPcWorkspace(
            serial=serial,
            package_name=package_name,
            workspace_dir=str(work),
            base_apk=str(work / "base.apk"),
            split_apks=tuple(item.local_path for item in pulled if not item.is_base),
            files=tuple(pulled),
            total_bytes=total_bytes,
            manifest_path=str(manifest_path),
        )
    except Exception:
        for local in created_files:
            try:
                local.unlink(missing_ok=True)
            except OSError:
                pass
        raise
