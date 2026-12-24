"""Regression tests for preserving FIFA FC 27 shared storage and skipping .nomedia."""
from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.fifa_fc27_auto_install import (
    FIFA_FC27_DATA1_NAME,
    FIFA_FC27_DATA2_NAME,
    FIFA_FC27_PRIVATE_ROOT,
    FIFA_FC27_FINAL_ROOT,
    FIFA_FC27_OBB_NAME,
    FIFA_FC27_GAME_NAME,
    FIFA_FC27_RECEIVER_ROOT,
    _apk_has_fifa_receiver_dex,
    _fifa_fc27_smali_is_patched,
    _patch_fifa_fc27_smali,
    _fifa_fc27_receiver_manifest_is_patched,
    _patch_fifa_fc27_receiver_manifest,
    _verify_fifa_fc27_smali_patch,
    _verify_fifa_fc27_receiver_manifest,
    _backup_stale_fifa_fc27_output,
    _create_fifa_transfer_archives,
    classify_fifa_fc27_device,
    resolve_fifa_fc27_sources,
)



def _make_original_root_smali_fixture(root: Path) -> Path:
    package = root / "smali" / "com" / "fastman92" / "main_activity_launcher"
    package.mkdir(parents=True)
    (package / "AlteredContext.smali").write_text(
        ".class public Lcom/fastman92/main_activity_launcher/AlteredContext;\n"
        ".super Landroid/content/ContextWrapper;\n"
        "\n"
        ".method public getFilesDir()Ljava/io/File;\n"
        "    .locals 1\n"
        "    .line 42\n"
        "    const/4 v0, 0x0\n"
        "    invoke-virtual {p0, v0}, "
        "Lcom/fastman92/main_activity_launcher/AlteredContext;"
        "->getExternalFilesDir(Ljava/lang/String;)Ljava/io/File;\n"
        "    move-result-object v0\n"
        "    return-object v0\n"
        ".end method\n",
        encoding="utf-8",
    )
    (package / "SettingsLoader.smali").write_text(
        ".class public Lcom/fastman92/main_activity_launcher/SettingsLoader;\n"
        ".method public static InitializeSettings(Landroid/content/Context;Z)V\n"
        "    .locals 8\n"
        "    .line 451\n"
        "    invoke-static {}, Landroid/os/Environment;"
        "->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v1\n"
        "    invoke-virtual {p0}, Landroid/content/Context;->getFilesDir()Ljava/io/File;\n"
        "    move-result-object v5\n"
        "    return-void\n"
        ".end method\n"
        "\n"
        ".method private static CheckIfDirectoryExists(ZLjava/io/File;ZZ)V\n"
        "    .locals 9\n"
        "    .line 750\n"
        "    if-eqz p2, :cond_0\n"
        "    .line 751\n"
        "    const-string v2, \"Android\"\n"
        "    :cond_0\n"
        "    new-instance v0, Ljava/io/File;\n"
        "    invoke-virtual {p1}, Ljava/io/File;->getAbsolutePath()Ljava/lang/String;\n"
        "    move-result-object v1\n"
        "    const/4 v2, 0x0\n"
        "    invoke-static {v1, v2}, Lcom/fastman92/main_activity_launcher/Functions;->getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;\n"
        "    move-result-object v1\n"
        "    invoke-direct {v0, v1}, Ljava/io/File;-><init>(Ljava/lang/String;)V\n"
        "    return-void\n"
        ".end method\n",
        encoding="utf-8",
    )
    (package / "Functions.smali").write_text(
        ".class public Lcom/fastman92/main_activity_launcher/Functions;\n"
        ".method public static getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;\n"
        "    .locals 4\n"
        "    .line 125\n"
        "    sget-object v0, Lcom/fastman92/main_activity_launcher/Functions;->getPathToSDcardFromAndroidDir_pattern:Ljava/util/regex/Pattern;\n"
        "    invoke-virtual {v0, p0}, Ljava/util/regex/Pattern;->matcher(Ljava/lang/CharSequence;)Ljava/util/regex/Matcher;\n"
        "    move-result-object v0\n"
        "    sget-object v3, Lcom/fastman92/main_activity_launcher/Settings;->AndroidDirectory:Ljava/lang/String;\n"
        "    return-object v0\n"
        ".end method\n"
        ".method static getAPKExpansionFiles(Landroid/content/Context;II)[Ljava/lang/String;\n"
        "    .locals 7\n"
        "    invoke-static {}, Landroid/os/Environment;->getExternalStorageState()Ljava/lang/String;\n"
        "    move-result-object v0\n"
        "    invoke-static {}, Landroid/os/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v1\n"
        "    sget-object v2, Lcom/fastman92/main_activity_launcher/Settings;->OBB_PATH_PREFIX:Ljava/lang/String;\n"
        "    const/4 v3, 0x0\n"
        "    return-object v3\n"
        ".end method\n",
        encoding="utf-8",
    )
    (package / "Environment.smali").write_text(
        ".class public Lcom/fastman92/main_activity_launcher/Environment;\n"
        ".method public static getExternalStorageDirectory()Ljava/io/File;\n"
        "    .locals 2\n"
        "    .line 103\n"
        "    sget-object v0, Lcom/fastman92/main_activity_launcher/Settings;->ExternalStorageDirectory:Ljava/lang/String;\n"
        "    if-eqz v0, :cond_0\n"
        "    new-instance v0, Ljava/io/File;\n"
        "    sget-object v1, Lcom/fastman92/main_activity_launcher/Settings;->ExternalStorageDirectory:Ljava/lang/String;\n"
        "    invoke-direct {v0, v1}, Ljava/io/File;-><init>(Ljava/lang/String;)V\n"
        "    return-object v0\n"
        "    :cond_0\n"
        "    const/4 v0, 0x0\n"
        "    return-object v0\n"
        ".end method\n",
        encoding="utf-8",
    )

    fifa_dir = root / "smali" / "com" / "ea" / "gp" / "fifaworld"
    fifa_dir.mkdir(parents=True)
    (fifa_dir / "fifa.smali").write_text(
        ".class public Lcom/ea/gp/fifaworld/fifa;\n"
        ".field protected static myContext:Landroid/content/Context;\n"
        ".method public static GetPrimaryExternalStorageDirectoryRoot()Ljava/lang/String;\n"
        "    .locals 1\n"
        "    .line 373\n"
        "    invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v0\n"
        "    invoke-virtual {v0}, Ljava/io/File;->getAbsolutePath()Ljava/lang/String;\n"
        "    move-result-object v0\n"
        "    return-object v0\n"
        ".end method\n"
        ".method appHasLocalData()Z\n"
        "    .locals 5\n"
        "    .line 228\n"
        "    invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v3\n"
        "    invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v4\n"
        "    const/4 v0, 0x0\n"
        "    return v0\n"
        ".end method\n"
        ".method expansionFilesDelivered()Z\n"
        "    .locals 9\n"
        "    .line 200\n"
        "    invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v8\n"
        "    const/4 v0, 0x0\n"
        "    return v0\n"
        ".end method\n",
        encoding="utf-8",
    )

    helpers_dir = (
        root / "smali" / "com" / "google" / "android" / "vending"
        / "expansion" / "downloader"
    )
    helpers_dir.mkdir(parents=True)
    (helpers_dir / "Helpers.smali").write_text(
        ".class public Lcom/google/android/vending/expansion/downloader/Helpers;\n"
        ".method public static getFilesystemRoot(Ljava/lang/String;)Ljava/io/File;\n"
        "    .locals 3\n"
        "    .line 71\n"
        "    invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v0\n"
        "    return-object v0\n"
        ".end method\n"
        ".method public static getSaveFilePath(Landroid/content/Context;)Ljava/lang/String;\n"
        "    .locals 2\n"
        "    .line 220\n"
        "    invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v0\n"
        "    return-object v0\n"
        ".end method\n"
        ".method public static isFilenameValid(Ljava/lang/String;)Z\n"
        "    .locals 2\n"
        "    .line 111\n"
        "    invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v1\n"
        "    const/4 v0, 0x1\n"
        "    return v0\n"
        ".end method\n",
        encoding="utf-8",
    )

    ea_root = root / "smali" / "com" / "ea"
    eamio = ea_root / "EAMIO"
    eaio = ea_root / "EAIO"
    rwfilesystem = ea_root / "rwfilesystem"
    for directory in (eamio, eaio, rwfilesystem):
        directory.mkdir(parents=True)

    (eamio / "StorageDirectory.smali").write_text(
        ".class public Lcom/ea/EAMIO/StorageDirectory;\n"
        ".field public static sActivity:Landroid/app/Activity;\n"
        ".method public static GetInternalStorageDirectory()Ljava/lang/String;\n"
        "    .locals 1\n"
        "    sget-object v0, Lcom/ea/EAMIO/StorageDirectory;->sActivity:Landroid/app/Activity;\n"
        "    invoke-virtual {v0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;\n"
        "    move-result-object v0\n"
        "    invoke-virtual {v0}, Ljava/io/File;->getAbsolutePath()Ljava/lang/String;\n"
        "    move-result-object v0\n"
        "    return-object v0\n"
        ".end method\n"
        ".method public static GetPrimaryExternalStorageDirectory()Ljava/lang/String;\n"
        "    .locals 1\n"
        "    invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v0\n"
        "    invoke-virtual {v0}, Ljava/io/File;->getAbsolutePath()Ljava/lang/String;\n"
        "    move-result-object v0\n"
        "    return-object v0\n"
        ".end method\n",
        encoding="utf-8",
    )
    (eaio / "EAIO.smali").write_text(
        ".class public Lcom/ea/EAIO/EAIO;\n"
        ".method public static Startup(Landroid/app/Activity;)V\n"
        "    .locals 4\n"
        "    invoke-static {}, Landroid/os/Environment;->getDataDirectory()Ljava/io/File;\n"
        "    move-result-object v0\n"
        "    invoke-virtual {p0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;\n"
        "    move-result-object v1\n"
        "    invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v2\n"
        "    return-void\n"
        ".end method\n",
        encoding="utf-8",
    )
    (rwfilesystem / "rwfilesystem.smali").write_text(
        ".class public Lcom/ea/rwfilesystem/rwfilesystem;\n"
        ".method public static Startup(Landroid/app/Activity;)V\n"
        "    .locals 5\n"
        "    invoke-static {}, Landroid/os/Environment;->getDataDirectory()Ljava/io/File;\n"
        "    move-result-object v0\n"
        "    invoke-virtual {p0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;\n"
        "    move-result-object v1\n"
        "    invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v2\n"
        "    return-void\n"
        ".end method\n",
        encoding="utf-8",
    )
    return root



def _make_fc27_source(root: Path) -> Path:
    data1 = root / FIFA_FC27_DATA1_NAME
    (data1 / "data").mkdir(parents=True)
    (data1 / "files").mkdir()
    (data1 / "data" / "fixture.bin").write_bytes(b"DATA1")
    (data1 / "files" / "fixture.bin").write_bytes(b"FILES1")

    data2 = root / FIFA_FC27_DATA2_NAME
    (data2 / "data" / "sceneassets").mkdir(parents=True)
    (data2 / "data" / "sceneassets" / "fixture.rx3").write_bytes(b"RX3DATA")

    obb = root / "obb" / FIFA_FC27_OBB_NAME
    obb.mkdir(parents=True)
    (obb / "main.13.com.ea.gp.fifaworld.obb").write_bytes(b"MAINOBB")
    (obb / "patch.26.com.ea.gp.fifaworld.obb").write_bytes(b"PATCHOBB")

    apk = root / "FC_27_MOBILE.apk"
    with zipfile.ZipFile(apk, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("AndroidManifest.xml", b"fixture-manifest")
        archive.writestr("classes.dex", b"dex\\n039\\x00fixture-main-dex")
        archive.writestr("classes2.dex", b"dex\n039\0fixture-secondary-dex")
        archive.writestr("large-payload.bin", b"A" * (10 * 1024 * 1024))
    return apk


class _FakeSignal:
    def emit(self, *args, **kwargs):
        pass


class _FakeProgressEngine:
    progressChanged = _FakeSignal()
    statusChanged = _FakeSignal()


class _FakePromotionAdb:
    def __init__(self):
        self.calls = []

    def run(self, arguments, timeout=30):
        self.calls.append(list(arguments))
        if arguments[:3] == ["shell", "ls", "-ld"]:
            return type("Result", (), {
                "returncode": 0,
                "stdout": "drwx------ u0_a123 u0_a123 4096 /data/user/0/com.ea.gp.fifaworld1/files/AndUnpr",
                "stderr": "",
            })()
        return type("Result", (), {
            "returncode": 0,
            "stdout": "ok",
            "stderr": "",
        })()


class FifaFc27AutoInstallSimulation(unittest.TestCase):
    def test_stale_fifa_companion_is_preserved_before_rebuild(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "FC_27_MOBILE_ANDUNPR_BATCH_abcd1234.apk"
            first_bytes = b"obsolete patched APK"
            output.write_bytes(first_bytes)

            first_backup = _backup_stale_fifa_fc27_output(output)
            self.assertFalse(output.exists())
            self.assertEqual(first_backup.read_bytes(), first_bytes)
            self.assertIn("_PREVIOUS_", first_backup.name)

            second_bytes = b"another obsolete patched APK"
            output.write_bytes(second_bytes)
            second_backup = _backup_stale_fifa_fc27_output(output)
            self.assertFalse(output.exists())
            self.assertEqual(second_backup.read_bytes(), second_bytes)
            self.assertNotEqual(first_backup, second_backup)
            self.assertEqual(first_backup.read_bytes(), first_bytes)


    def test_fifa_smali_patch_only_skips_nomedia_and_keeps_original_shared_roots(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_original_root_smali_fixture(Path(temporary))
            package = root / "smali" / "com" / "fastman92" / "main_activity_launcher"
            paths = {
                "altered": package / "AlteredContext.smali",
                "settings": package / "SettingsLoader.smali",
                "functions": package / "Functions.smali",
                "environment": package / "Environment.smali",
                "fifa": root / "smali" / "com" / "ea" / "gp" / "fifaworld" / "fifa.smali",
                "helpers": root / "smali" / "com" / "google" / "android" / "vending" / "expansion" / "downloader" / "Helpers.smali",
            }
            before = {key: path.read_bytes() for key, path in paths.items()}

            _patch_fifa_fc27_smali(root)

            after = {key: path.read_bytes() for key, path in paths.items()}
            self.assertTrue(_fifa_fc27_smali_is_patched(root))
            self.assertEqual(
                {key for key in after if after[key] != before[key]},
                {"settings"},
            )
            for key in ("altered", "functions", "environment", "fifa", "helpers"):
                self.assertEqual(after[key], before[key], f"{key} must retain the original shared AndUnpr behavior")

            settings = paths["settings"].read_text(encoding="utf-8")
            self.assertIn('const-string v0, "AndUnpr"', settings)
            self.assertIn(
                "sget-object v1, Lcom/fastman92/main_activity_launcher/Settings;"
                "->AndroidDirectory:Ljava/lang/String;",
                settings,
            )
            self.assertIn(
                "invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
                settings,
            )
            self.assertIn("if-nez v0, :cond_0", settings)
            self.assertIn(
                "invoke-static {}, Landroid/os/Environment;"
                "->getExternalStorageDirectory()Ljava/io/File;",
                settings,
            )
            self.assertRegex(
                settings,
                r"const/4 v2, 0x0\s+invoke-static \{v1, v2\}, "
                r"Lcom/fastman92/main_activity_launcher/Functions;->getPathToAndroidUnprotectedDir",
            )
            self.assertNotRegex(
                settings,
                r"const/4 v2, 0x1\s+invoke-static \{v1, v2\}, "
                r"Lcom/fastman92/main_activity_launcher/Functions;->getPathToAndroidUnprotectedDir",
            )

            functions = paths["functions"].read_text(encoding="utf-8")
            self.assertNotIn(":cond_cnph_private_context_base", functions)
            self.assertNotIn("ContextWrapper;->getBaseContext()", functions)
            self.assertIn("getPathToSDcardFromAndroidDir_pattern", functions)
            environment = paths["environment"].read_text(encoding="utf-8")
            self.assertNotIn(":cond_cnph_environment_shared_root", environment)
            self.assertNotIn("getPathToAndroidUnprotectedDir", environment)
            self.assertIn("Settings;->ExternalStorageDirectory:Ljava/lang/String;", environment)

            patched_snapshot = {key: path.read_bytes() for key, path in paths.items()}
            _patch_fifa_fc27_smali(root)
            self.assertEqual(
                patched_snapshot,
                {key: path.read_bytes() for key, path in paths.items()},
                "re-running the .nomedia patch must be idempotent",
            )


    def test_patch_rejects_changed_shared_root_before_modifying_nomedia(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_original_root_smali_fixture(Path(temporary))
            settings_path = (
                root / "smali" / "com" / "fastman92"
                / "main_activity_launcher" / "SettingsLoader.smali"
            )
            original = settings_path.read_text(encoding="utf-8")
            old = (
                "    const/4 v2, 0x0\n"
                "    invoke-static {v1, v2}, "
                "Lcom/fastman92/main_activity_launcher/Functions;"
                "->getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;\n"
            )
            new = old.replace("const/4 v2, 0x0", "const/4 v2, 0x2")
            if original.count(old) != 1:
                raise AssertionError("fixture must contain exactly one original shared-root lookup")
            settings_path.write_text(original.replace(old, new, 1), encoding="utf-8")
            changed = settings_path.read_bytes()
            with self.assertRaisesRegex(ValueError, "original shared-root path"):
                _patch_fifa_fc27_smali(root)
            self.assertEqual(settings_path.read_bytes(), changed)
            self.assertNotIn('const-string v0, "AndUnpr"', settings_path.read_text(encoding="utf-8"))


    def test_patch_rejects_private_altered_context_redirect(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_original_root_smali_fixture(Path(temporary))
            altered_path = (
                root / "smali" / "com" / "fastman92"
                / "main_activity_launcher" / "AlteredContext.smali"
            )
            original = altered_path.read_text(encoding="utf-8")
            changed = original.replace(
                "invoke-virtual {p0, v0}, "
                "Lcom/fastman92/main_activity_launcher/AlteredContext;"
                "->getExternalFilesDir(Ljava/lang/String;)Ljava/io/File;",
                "invoke-super {p0}, Landroid/content/ContextWrapper;->getFilesDir()Ljava/io/File;",
            )
            if changed == original:
                raise AssertionError("fixture must contain the original external-files call")
            altered_path.write_text(changed, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "original external-files root"):
                _patch_fifa_fc27_smali(root)


    def test_patch_rejects_eaio_private_root_helper(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_original_root_smali_fixture(Path(temporary))
            eaio_path = root / "smali" / "com" / "ea" / "EAIO" / "EAIO.smali"
            original = eaio_path.read_text(encoding="utf-8")
            changed = original.replace(
                "invoke-virtual {p0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;",
                "invoke-static {p0}, Lcom/ea/EAMIO/StorageDirectory;"
                "->GetPrivateStorageDirectory(Landroid/app/Activity;)Ljava/io/File;",
            )
            if changed == original:
                raise AssertionError("fixture must contain the original EAIO filesDir call")
            eaio_path.write_text(changed, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Unexpected EA private-root call"):
                _patch_fifa_fc27_smali(root)


    def test_fifa_andunpr_keeps_the_original_shared_root(self):
        self.assertEqual(FIFA_FC27_PRIVATE_ROOT, "AndUnpr")
        self.assertEqual(FIFA_FC27_RECEIVER_ROOT, "shared:AndUnpr")
        self.assertEqual(FIFA_FC27_FINAL_ROOT, "/storage/emulated/0/AndUnpr")
        self.assertEqual(FIFA_FC27_GAME_NAME, "FIFA (FC Mobile)")
        source = (ROOT / "engine" / "fifa_fc27_auto_install.py").read_text(encoding="utf-8")
        self.assertIn('FIFA_FC27_RECEIVER_ROOT = "shared:AndUnpr"', source)
        self.assertIn('FIFA_FC27_FINAL_ROOT = "/storage/emulated/0/AndUnpr"', source)
        self.assertNotIn("/data/user/0/com.ea.gp.fifaworld1/files/AndUnpr", source)


    def test_fifa_waits_for_android_storage_permission_before_archives(self):
        source = (ROOT / "engine" / "fifa_fc27_auto_install.py").read_text(encoding="utf-8")
        install_flow = source.split("def run_fifa_fc27_private_install(", 1)[1]
        permission_gate = source.split(
            "def _fifa_fc27_storage_permission_granted(", 1
        )[1].split("def _send_fifa_fc27_archives_to_shared_root(", 1)[0]
        sender = source.split("def _send_fifa_fc27_archives_to_shared_root(", 1)[1].split(
            "def run_fifa_fc27_private_install(", 1
        )[0]

        self.assertIn("_ensure_fifa_storage_permission(adb, engine)", install_flow)
        self.assertLess(
            install_flow.index("_ensure_fifa_storage_permission(adb, engine)"),
            install_flow.index("_send_fifa_fc27_archives_to_shared_root(adb, engine, current_sources)"),
        )
        self.assertIn('"pm", "check-permission"', permission_gate)
        self.assertIn("android.permission.WRITE_EXTERNAL_STORAGE", permission_gate)
        self.assertIn('"shell", "monkey"', permission_gate)
        self.assertIn("FIFA_FC27_PERMISSION_WAIT_SECONDS", permission_gate)
        self.assertIn('"shell", "am", "force-stop"', permission_gate)
        self.assertLess(sender.index("health = transfer.start()"), sender.index("transfer.upload_files("))
        self.assertIn('FIFA_FC27_FINAL_ROOT', sender)


    def test_fifa_uses_stored_archives_then_starts_the_phone_unpacker(self):
        source = (ROOT / "engine" / "fifa_fc27_auto_install.py").read_text(encoding="utf-8")
        sender = source.split("def _send_fifa_fc27_archives_to_shared_root(", 1)[1].split(
            "def run_fifa_fc27_private_install(", 1
        )[0]
        self.assertIn('FIFA_FC27_RECEIVER_ROOT = "shared:AndUnpr"', source)
        self.assertIn("shared_root=FIFA_FC27_FINAL_ROOT", sender)
        self.assertIn("transfer.upload_files(", sender)
        self.assertIn("transfer.begin_archive_extraction(archive_id)", sender)
        self.assertLess(sender.index("transfer.upload_files("), sender.index("transfer.begin_archive_extraction(archive_id)"))
        self.assertIn("compression=zipfile.ZIP_STORED", source)
        self.assertIn("FIFA_FC27_ARCHIVE_MAX_BYTES = 1024 * 1024 * 1024", source)
        self.assertNotIn("transfer.upload_trees(", sender)
        self.assertNotIn("private_root=FIFA_FC27_PRIVATE_ROOT", sender)


    def test_fifa_engine_has_no_classes3_rejection_or_backup_promotion(self):
        engine_source = (
            ROOT / "engine" / "fifa_fc27_auto_install.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("classes3.dex", engine_source)
        self.assertNotIn("CNPlayHub-Backup", engine_source)
        self.assertNotIn("_rollback_failed_fifa_promotion", engine_source)

    def test_fifa_receiver_manifest_preserves_gameplay_storage_permissions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = root / "AndroidManifest.xml"
            manifest.write_text(
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android" '
                'package="com.ea.gp.fifaworld1"><uses-sdk android:targetSdkVersion="27"/>'
                '<application android:requestLegacyExternalStorage="true"/></manifest>',
                encoding="utf-8",
            )
            _patch_fifa_fc27_receiver_manifest(root)
            self.assertTrue(_fifa_fc27_receiver_manifest_is_patched(root))
            parsed = ET.parse(manifest).getroot()
            android_ns = "{http://schemas.android.com/apk/res/android}"
            app = parsed.find("application")
            root_meta = next(
                node for node in app.findall("meta-data")
                if node.get(android_ns + "name") == "com.kafianet.privategame.ROOT"
            )
            self.assertEqual(root_meta.get(android_ns + "value"), "shared:AndUnpr")
            self.assertEqual(app.get(android_ns + "requestLegacyExternalStorage"), "true")
            self.assertTrue(app.find("activity") is not None)
            self.assertTrue(app.find("service") is not None)
            permissions = {
                node.get(android_ns + "name") for node in parsed.findall("uses-permission")
            }
            self.assertIn("android.permission.INTERNET", permissions)
            self.assertIn("android.permission.WRITE_EXTERNAL_STORAGE", permissions)
            self.assertIn("android.permission.READ_EXTERNAL_STORAGE", permissions)
            self.assertEqual(parsed.find("uses-sdk").get(android_ns + "targetSdkVersion"), "27")


    def test_fifa_archive_transfer_replaces_files_without_prechecking_targets(self):
        source = (ROOT / "engine" / "fifa_fc27_auto_install.py").read_text(encoding="utf-8")
        receiver = (
            ROOT / "android" / "private-game-receiver" / "src" / "main" / "java"
            / "com" / "kafianet" / "privategame" / "PrivateGameReceiverService.java"
        ).read_text(encoding="utf-8")
        self.assertEqual(FIFA_FC27_RECEIVER_ROOT, "shared:AndUnpr")
        self.assertEqual(FIFA_FC27_FINAL_ROOT, "/storage/emulated/0/AndUnpr")
        self.assertIn("transfer.upload_files(", source)
        self.assertIn("transfer.begin_archive_extraction(archive_id)", source)
        self.assertIn("new FileOutputStream(destination, false)", receiver)
        self.assertIn("if (!archive.delete())", receiver)
        self.assertIn('"/archives/unpack/start"', receiver)
        self.assertNotIn("getFD().sync()", receiver)
        self.assertNotIn("tarfile", source)
        self.assertNotIn("toybox", source)


    def test_fifa_receiver_dex_is_embedded_and_checked(self):
        source = (ROOT / "engine" / "fifa_fc27_auto_install.py").read_text(encoding="utf-8")
        self.assertIn("_find_fifa_fc27_receiver_dex", source)
        self.assertIn("_next_fifa_receiver_dex_name", source)
        self.assertIn("_apk_has_fifa_receiver_dex", source)
        self.assertIn("rebuilt.writestr(receiver_dex_name, receiver_dex_bytes)", source)
        self.assertNotIn("CNPlayHub-Backup", source)
        self.assertNotIn("_rollback_failed_fifa_promotion", source)

    def test_stale_fifa_receiver_dex_is_rejected_by_exact_byte_comparison(self):
        current = b"CURRENT-DEX:PrivateGameReceiverService:PrivateGameControlActivity"
        old = b"OLD-DEX:PrivateGameReceiverService:PrivateGameControlActivity"
        with tempfile.TemporaryDirectory() as temporary:
            apk = Path(temporary) / "fifa.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("classes3.dex", old)
            with zipfile.ZipFile(apk, "a") as archive:
                archive.writestr("classes4.dex", current)
            with zipfile.ZipFile(apk, "r") as archive:
                self.assertFalse(
                    _apk_has_fifa_receiver_dex(archive, current),
                    "A current receiver must not coexist with a stale duplicate receiver DEX.",
                )
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("classes3.dex", current)
            with zipfile.ZipFile(apk, "r") as archive:
                self.assertTrue(_apk_has_fifa_receiver_dex(archive, current))


    def test_fifa_fast_source_resolver_does_not_walk_file_trees(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_fc27_source(root)
            with patch(
                "engine.fifa_fc27_auto_install._safe_tree_stats",
                side_effect=AssertionError("full source tree scan was called"),
            ):
                sources = resolve_fifa_fc27_sources(root, fast_transfer=True)
            self.assertTrue(sources.fast_transfer)
            self.assertEqual(sources.total_files, 0)
            self.assertEqual(sources.total_bytes, 0)
            self.assertEqual(Path(sources.data1.path).name, FIFA_FC27_DATA1_NAME)
            self.assertEqual(Path(sources.data2.path).name, FIFA_FC27_DATA2_NAME)
            self.assertEqual(Path(sources.obb.path).name, FIFA_FC27_OBB_NAME)


    def test_stored_archives_keep_each_large_file_whole_without_compression(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_fc27_source(root)
            large_payload = b"one-large-file-that-is-never-split"
            large_source = root / FIFA_FC27_DATA1_NAME / "files" / "large-original.bin"
            large_source.write_bytes(large_payload)
            sources = resolve_fifa_fc27_sources(root)
            archive_dir = root / "archive-output"

            archives = _create_fifa_transfer_archives(
                sources,
                archive_dir,
                archive_max_bytes=8,
            )
            self.assertGreater(len(archives), 1)

            found_large_file = False
            for archive_path in archives:
                with zipfile.ZipFile(archive_path, "r") as archive:
                    self.assertTrue(all(
                        item.compress_type == zipfile.ZIP_STORED
                        for item in archive.infolist()
                    ))
                    manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
                    self.assertEqual(manifest["format"], "CNPH_FC27_STORED_ARCHIVE_V1")
                    for entry in manifest["entries"]:
                        if entry["path"].endswith("/large-original.bin"):
                            found_large_file = True
                            payload_entry = archive.getinfo(entry["payload"])
                            self.assertEqual(payload_entry.file_size, len(large_payload))
                            self.assertEqual(archive.read(entry["payload"]), large_payload)
                            self.assertEqual(
                                len(manifest["entries"]),
                                1,
                                "an oversized source file remains whole in its own archive",
                            )
            self.assertTrue(found_large_file)

    def test_fifa_archive_cache_reuses_and_rebuilds_from_source_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_fc27_source(root)
            sources = resolve_fifa_fc27_sources(root)
            large_source = Path(sources.data1.path) / "files" / "large-original.bin"
            large_source.write_bytes(b"original-source-payload")
            sources = resolve_fifa_fc27_sources(root)
            archive_dir = root / "archive"

            first_status = {}
            first_archives = _create_fifa_transfer_archives(
                sources, archive_dir, archive_max_bytes=8, cache_status=first_status
            )
            self.assertFalse(first_status["reused"])
            self.assertTrue((archive_dir / ".cnph_fc27_archive_cache.json").is_file())
            first_mtimes = [item.stat().st_mtime_ns for item in first_archives]

            second_status = {}
            with patch(
                "engine.fifa_fc27_auto_install.shutil.copyfileobj",
                side_effect=AssertionError("valid cached archives must not be rebuilt"),
            ):
                second_archives = _create_fifa_transfer_archives(
                    sources, archive_dir, archive_max_bytes=8, cache_status=second_status
                )
            self.assertTrue(second_status["reused"])
            self.assertEqual(first_archives, second_archives)
            self.assertEqual(first_mtimes, [item.stat().st_mtime_ns for item in second_archives])

            (archive_dir / first_archives[0].name).unlink()
            missing_status = {}
            repaired_archives = _create_fifa_transfer_archives(
                sources, archive_dir, archive_max_bytes=8, cache_status=missing_status
            )
            self.assertFalse(missing_status["reused"])
            self.assertEqual(len(first_archives), len(repaired_archives))
            self.assertTrue(all(item.is_file() for item in repaired_archives))

            large_source.write_bytes(b"updated-source-payload")
            changed_sources = resolve_fifa_fc27_sources(root)
            changed_status = {}
            rebuilt_archives = _create_fifa_transfer_archives(
                changed_sources, archive_dir, archive_max_bytes=8, cache_status=changed_status
            )
            self.assertFalse(changed_status["reused"])
            self.assertTrue(rebuilt_archives)
            found_updated_payload = False
            for archive_path in rebuilt_archives:
                with zipfile.ZipFile(archive_path, "r") as archive:
                    manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
                    for entry in manifest["entries"]:
                        if entry["path"].endswith("/large-original.bin"):
                            self.assertEqual(
                                archive.read(entry["payload"]),
                                b"updated-source-payload",
                            )
                            found_updated_payload = True
            self.assertTrue(found_updated_payload)


    def test_receiver_archive_filename_filter_uses_single_literal_dot_escape(self):
        receiver = (
            ROOT / "android" / "private-game-receiver" / "src" / "main" / "java"
            / "com" / "kafianet" / "privategame" / "PrivateGameReceiverService.java"
        ).read_text(encoding="utf-8")
        self.assertIn(r'name.matches("archive-[0-9]{6}\\.zip")', receiver)
        self.assertNotIn(r'name.matches("archive-[0-9]{6}\\\\.zip")', receiver)


    def test_source_discovery_matches_data1_data2_and_obb_layout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            apk = _make_fc27_source(root)
            sources = resolve_fifa_fc27_sources(root)
            self.assertEqual(Path(sources.apk_path), apk.resolve())
            self.assertEqual(Path(sources.data1.path).name, FIFA_FC27_DATA1_NAME)
            self.assertEqual(Path(sources.data2.path).name, FIFA_FC27_DATA2_NAME)
            self.assertEqual(Path(sources.obb.path).name, FIFA_FC27_OBB_NAME)
            self.assertEqual(sources.data1.file_count, 2)
            self.assertEqual(sources.data2.file_count, 1)
            self.assertEqual(sources.obb.file_count, 2)
            self.assertEqual(sources.total_files, 5)
            self.assertEqual(sources.total_bytes, 5 + 6 + 7 + 7 + 8)

    def test_source_discovery_rejects_missing_data2_sceneassets(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_fc27_source(root)
            sceneassets = root / FIFA_FC27_DATA2_NAME / "data" / "sceneassets"
            (sceneassets / "fixture.rx3").unlink()
            sceneassets.rmdir()
            with self.assertRaisesRegex(ValueError, "sceneassets"):
                resolve_fifa_fc27_sources(root)

    def test_source_discovery_rejects_missing_main_or_patch_obb(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_fc27_source(root)
            (root / "obb" / FIFA_FC27_OBB_NAME / "patch.26.com.ea.gp.fifaworld.obb").unlink()
            with self.assertRaisesRegex(ValueError, "patch"):
                resolve_fifa_fc27_sources(root)

    def test_device_requires_armeabi_v7a_compatibility(self):
        with self.assertRaisesRegex(ValueError, "armeabi-v7a"):
            classify_fifa_fc27_device(
                serial="arm64-only",
                model="arm64-only",
                android_api=31,
                abi_list=("arm64-v8a",),
                free_bytes=8 * 1024**3,
                required_bytes=4 * 1024**3,
            )

    def test_arm64_device_with_32_bit_compat_abi_is_supported(self):
        profile = classify_fifa_fc27_device(
            serial="note10-plus",
            model="SM-N975U",
            android_api=31,
            abi_list=("arm64-v8a", "armeabi-v7a", "armeabi"),
            free_bytes=8 * 1024**3,
            required_bytes=4 * 1024**3,
        )
        self.assertEqual(profile.model, "SM-N975U")
        self.assertIn("armeabi-v7a", profile.abi_list)

    def test_device_rejects_android_below_minimum_api(self):
        with self.assertRaisesRegex(ValueError, "Android API"):
            classify_fifa_fc27_device(
                serial="old-android",
                model="old",
                android_api=18,
                abi_list=("armeabi-v7a",),
                free_bytes=8 * 1024**3,
                required_bytes=4 * 1024**3,
            )

    def test_device_rejects_insufficient_private_storage(self):
        with self.assertRaisesRegex(ValueError, "مساحة الهاتف غير كافية"):
            classify_fifa_fc27_device(
                serial="low-storage",
                model="low-storage",
                android_api=31,
                abi_list=("armeabi-v7a",),
                free_bytes=3 * 1024**3,
                required_bytes=4 * 1024**3,
            )


    def test_fifa_verifier_rejects_a_partial_private_root_redirect(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_original_root_smali_fixture(Path(temporary))
            _patch_fifa_fc27_smali(root)
            functions = (
                root / "smali" / "com" / "fastman92"
                / "main_activity_launcher" / "Functions.smali"
            )
            original = functions.read_text(encoding="utf-8")
            anchor = "    .line 125\n"
            injected = (
                "    .line 125\n"
                '    const-string v0, "AndUnpr"\n'
                "    sget-object v1, Lcom/fastman92/main_activity_launcher/Settings;->AndroidDirectory:Ljava/lang/String;\n"
            )
            self.assertEqual(original.count(anchor), 1)
            functions.write_text(original.replace(anchor, injected, 1), encoding="utf-8")
            with self.assertRaisesRegex(
                ValueError, "FIFA must retain the original shared external AndUnpr root"
            ):
                _verify_fifa_fc27_smali_patch(root)

    def test_fifa_shared_roots_remain_unchanged_after_repeated_nomedia_patching(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_original_root_smali_fixture(Path(temporary))
            paths = [
                root / "smali" / "com" / "fastman92" / "main_activity_launcher" / name
                for name in ("Functions.smali", "Environment.smali")
            ]
            _patch_fifa_fc27_smali(root)
            first = [path.read_bytes() for path in paths]
            _patch_fifa_fc27_smali(root)
            self.assertEqual(first, [path.read_bytes() for path in paths])
            self.assertNotIn(":cond_cnph_private_context_base", paths[0].read_text(encoding="utf-8"))
            self.assertNotIn(":cond_cnph_environment_shared_root", paths[1].read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)