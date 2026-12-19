"""Central Android storage-layout resolver for official and KafiaNet-patched games.

Private game payloads are received by code running inside the target package;
the Windows process never writes directly to protected app data.
"""
from __future__ import annotations

from dataclasses import dataclass
import re


_PACKAGE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$")

GTA_IV_PACKAGE = "com.kafianet.libertyrecomp"
GTA_IV_VERSION_NAME = "0.5.9.3-KafiaNet.2"
FIFA_FC27_PACKAGE = "com.ea.gp.fifaworld1"


@dataclass(frozen=True)
class AndroidGameStorageLayout:
    package_id: str
    mode: str
    app_external_root: str
    app_files_root: str
    app_private_root: str
    data_root: str
    obb_root: str
    stage_parent: str = ""
    stage_root: str = ""
    final_root: str = ""
    protected_files_root: str = ""
    installer_managed: bool = False


def detect_android_storage_mode(
    package_id: str,
    version_name: str = "",
    *,
    fifa_root_patched: bool = False,
) -> str:
    """Classify known private builds explicitly; never guess a mismatched private package."""
    package = str(package_id or "").strip()
    version = str(version_name or "").strip()
    if package == GTA_IV_PACKAGE:
        return (
            "gta_iv_private"
            if version in {"0.5.9.3-KafiaNet.1", GTA_IV_VERSION_NAME}
            else "unsupported_private"
        )
    if package == FIFA_FC27_PACKAGE and bool(fifa_root_patched):
        return "fifa_fc27_private"
    return "official"


def resolve_android_game_storage_layout(
    package_id: str,
    mode: str = "official",
) -> AndroidGameStorageLayout:
    """Return the paths a specific installed app is expected to read.

    official:
      Android/data/<package> and Android/obb/<package>.

    fifa_fc27_private:
      DATA and OBB are received directly under Context.getFilesDir()/AndUnpr.

    gta_iv_private:
      ISO/TU8 are received by the app into Context.getFilesDir()/install; the
      app's own installer extracts the final game under Context.getFilesDir().
    """
    package = str(package_id or "").strip()
    selected_mode = str(mode or "official").strip().casefold()
    if not _PACKAGE_ID_RE.fullmatch(package):
        raise ValueError("Android Package ID غير صالح: " + package)

    app_external_root = "/sdcard/Android/data/" + package
    app_files_root = app_external_root + "/files"
    app_private_root = "/data/user/0/" + package + "/files"

    if selected_mode in {"official", "official_external", "android_data_obb"}:
        return AndroidGameStorageLayout(
            package_id=package,
            mode="official",
            app_external_root=app_external_root,
            app_files_root=app_files_root,
            app_private_root=app_private_root,
            data_root=app_external_root,
            obb_root="/sdcard/Android/obb/" + package,
        )

    if selected_mode in {"fifa_fc27_private", "app_private_andunpr"}:
        if package != FIFA_FC27_PACKAGE:
            raise ValueError("مسار FC 27 الخاص لا يطابق Package ID المثبت.")
        final_root = app_private_root + "/AndUnpr"
        return AndroidGameStorageLayout(
            package_id=package,
            mode="fifa_fc27_private",
            app_external_root=app_external_root,
            app_files_root=app_files_root,
            app_private_root=app_private_root,
            data_root=final_root + "/data",
            obb_root=final_root + "/obb",
            stage_parent="",
            stage_root="",
            final_root=final_root,
            protected_files_root=app_private_root,
        )

    if selected_mode in {"gta_iv_private", "private_installer"}:
        if package != GTA_IV_PACKAGE:
            raise ValueError("مسار GTA IV المحمي لا يطابق Package ID المثبت.")
        protected_files_root = app_private_root
        final_root = protected_files_root + "/LibertyRecomp/game"
        private_install_root = protected_files_root + "/install"
        return AndroidGameStorageLayout(
            package_id=package,
            mode="gta_iv_private",
            app_external_root=app_external_root,
            app_files_root=app_files_root,
            app_private_root=app_private_root,
            data_root="",
            obb_root="",
            stage_parent=private_install_root,
            stage_root=private_install_root,
            final_root=final_root,
            protected_files_root=protected_files_root,
            installer_managed=True,
        )

    raise ValueError("نمط تخزين Android غير معروف: " + selected_mode)


def parse_installed_package_identity(pm_path_output: str, dumpsys_output: str) -> dict[str, str]:
    """Parse read-only Package Manager evidence without guessing an install."""
    pm_text = str(pm_path_output or "")
    paths = [
        line.strip()[len("package:"):]
        for line in pm_text.splitlines()
        if line.strip().startswith("package:")
    ]
    dump = str(dumpsys_output or "")
    version_match = re.search(r"\bversionName=([^\s]+)", dump)
    data_match = re.search(r"\bdataDir=([^\s]+)", dump)
    return {
        "installed": "true" if paths else "false",
        "base_apk_path": paths[0] if paths else "",
        "version_name": version_match.group(1) if version_match else "",
        "data_dir": data_match.group(1) if data_match else "",
    }
