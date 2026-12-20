"""Regression tests for direct protected-storage ingestion of FIFA FC 27."""
from __future__ import annotations

import hashlib
import struct
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.fifa_fc27_auto_install import (
    FIFA_FC27_DATA1_NAME,
    FIFA_FC27_DATA2_NAME,
    FIFA_FC27_FINAL_ROOT,
    FIFA_FC27_OBB_NAME,
    FifaFc27TreeStats,
    _apk_has_private_receiver,
    _fifa_fc27_smali_is_patched,
    _patch_fifa_fc27_smali,
    _ensure_fifa_private_receiver_manifest,
    _tree_summary_matches,
    classify_fifa_fc27_device,
    resolve_fifa_fc27_sources,
)



def _make_private_root_smali_fixture(root: Path) -> Path:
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
        ".method public static CheckIfDirectoryExists(ZLjava/io/File;ZZ)V\n"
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
        ".method public static getLegacyRoot()Ljava/io/File;\n"
        "    .locals 1\n"
        "    invoke-static {}, Landroid/os/Environment;"
        "->getExternalStorageDirectory()Ljava/io/File;\n"
        "    move-result-object v0\n"
        "    return-object v0\n"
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


class FifaFc27AutoInstallSimulation(unittest.TestCase):
    def test_private_root_and_andunpr_nomedia_patches_change_only_required_methods(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_private_root_smali_fixture(Path(temporary))
            package = root / "smali" / "com" / "fastman92" / "main_activity_launcher"
            ea_root = root / "smali" / "com" / "ea"
            storage_path = ea_root / "EAMIO" / "StorageDirectory.smali"
            eaio_path = ea_root / "EAIO" / "EAIO.smali"
            rwfilesystem_path = ea_root / "rwfilesystem" / "rwfilesystem.smali"
            functions_before = (package / "Functions.smali").read_text(encoding="utf-8")
            primary_external_before = (
                "invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;"
                "->getExternalStorageDirectory()Ljava/io/File;"
            )

            _patch_fifa_fc27_smali(root)

            altered = (package / "AlteredContext.smali").read_text(encoding="utf-8")
            settings = (package / "SettingsLoader.smali").read_text(encoding="utf-8")
            storage = storage_path.read_text(encoding="utf-8")
            eaio = eaio_path.read_text(encoding="utf-8")
            rwfilesystem = rwfilesystem_path.read_text(encoding="utf-8")
            self.assertTrue(_fifa_fc27_smali_is_patched(root))
            self.assertIn(
                "invoke-super {p0}, "
                "Landroid/content/ContextWrapper;->getFilesDir()Ljava/io/File;",
                altered,
            )
            self.assertNotIn(
                "getExternalFilesDir(Ljava/lang/String;)Ljava/io/File;",
                altered,
            )
            self.assertIn(
                "invoke-virtual {p0}, "
                "Landroid/content/Context;->getFilesDir()Ljava/io/File;",
                settings,
            )
            self.assertNotIn(
                "invoke-static {}, Landroid/os/Environment;"
                "->getExternalStorageDirectory()Ljava/io/File;",
                settings,
            )
            self.assertIn('const-string v0, "AndUnpr"', settings)
            self.assertIn(
                "sget-object v1, "
                "Lcom/fastman92/main_activity_launcher/Settings;"
                "->AndroidDirectory:Ljava/lang/String;",
                settings,
            )
            self.assertIn(
                "invoke-virtual {v0, v1}, "
                "Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
                settings,
            )
            self.assertIn("if-nez v0, :cond_0", settings)
            self.assertIn(
                ".method public static CheckIfDirectoryExists(ZLjava/io/File;ZZ)V",
                settings,
            )
            self.assertRegex(
                settings,
                r"const/4 v2, 0x1\s+invoke-static \{v1, v2\}, "
                r"Lcom/fastman92/main_activity_launcher/Functions;->getPathToAndroidUnprotectedDir",
            )
            self.assertNotRegex(
                settings,
                r"const/4 v2, 0x0\s+invoke-static \{v1, v2\}, "
                r"Lcom/fastman92/main_activity_launcher/Functions;->getPathToAndroidUnprotectedDir",
            )
            self.assertIn(
                ".method public static GetPrivateStorageDirectory(Landroid/app/Activity;)Ljava/io/File;",
                storage,
            )
            self.assertIn('const-string v2, "AndUnpr"', storage)
            self.assertIn("invoke-virtual {v1}, Ljava/io/File;->mkdirs()Z", storage)
            self.assertIn(
                "invoke-static {v0}, Lcom/ea/EAMIO/StorageDirectory;"
                "->GetPrivateStorageDirectory(Landroid/app/Activity;)Ljava/io/File;",
                storage,
            )
            self.assertIn(primary_external_before, storage)
            native_private_root_call = (
                "invoke-static {p0}, Lcom/ea/EAMIO/StorageDirectory;"
                "->GetPrivateStorageDirectory(Landroid/app/Activity;)Ljava/io/File;"
            )
            self.assertIn(native_private_root_call, eaio)
            self.assertNotIn(
                "invoke-virtual {p0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;",
                eaio,
            )
            self.assertIn(
                "invoke-virtual {p0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;",
                rwfilesystem,
            )
            self.assertNotIn(native_private_root_call, rwfilesystem)
            self.assertEqual(
                (package / "Functions.smali").read_text(encoding="utf-8"),
                functions_before,
            )


    def test_private_root_smali_patch_rejects_unrecognised_andunpr_creation_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_private_root_smali_fixture(Path(temporary))
            settings_path = (
                root / "smali" / "com" / "fastman92"
                / "main_activity_launcher" / "SettingsLoader.smali"
            )
            text = settings_path.read_text(encoding="utf-8")
            old = (
                "    const/4 v2, 0x0\n"
                "    invoke-static {v1, v2}, "
                "Lcom/fastman92/main_activity_launcher/Functions;"
                "->getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;\n"
            )
            new = old.replace("const/4 v2, 0x0", "const/4 v2, 0x2")
            if text.count(old) != 1:
                raise AssertionError("fixture does not contain exactly one original AndUnpr root lookup")
            settings_path.write_text(text.replace(old, new, 1), encoding="utf-8")
            self.assertFalse(_fifa_fc27_smali_is_patched(root))
            with self.assertRaisesRegex(ValueError, "AndUnpr root lookup changed or is duplicated"):
                _patch_fifa_fc27_smali(root)


    def test_private_root_smali_patch_keeps_rwfilesystem_marker_base(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_private_root_smali_fixture(Path(temporary))
            rwfilesystem_path = (
                root / "smali" / "com" / "ea" / "rwfilesystem" / "rwfilesystem.smali"
            )
            before = rwfilesystem_path.read_bytes()
            _patch_fifa_fc27_smali(root)
            after = rwfilesystem_path.read_bytes()
            self.assertEqual(before, after)
            self.assertTrue(_fifa_fc27_smali_is_patched(root))

    def test_private_root_smali_patch_rejects_rwfilesystem_private_marker_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_private_root_smali_fixture(Path(temporary))
            rwfilesystem_path = (
                root / "smali" / "com" / "ea" / "rwfilesystem" / "rwfilesystem.smali"
            )
            text = rwfilesystem_path.read_text(encoding="utf-8")
            old = (
                "    invoke-virtual {p0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;\n"
                "    move-result-object v1\n"
            )
            new = (
                "    invoke-static {p0}, Lcom/ea/EAMIO/StorageDirectory;"
                "->GetPrivateStorageDirectory(Landroid/app/Activity;)Ljava/io/File;\n"
                "    move-result-object v1\n"
            )
            if text.count(old) != 1:
                raise AssertionError("rwfilesystem fixture must have one original filesDir base")
            rwfilesystem_path.write_text(text.replace(old, new, 1), encoding="utf-8")
            self.assertFalse(_fifa_fc27_smali_is_patched(root))
            with self.assertRaisesRegex(ValueError, "rwfilesystem.Startup must keep"):
                _patch_fifa_fc27_smali(root)

    def test_private_root_smali_patch_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_private_root_smali_fixture(Path(temporary))
            _patch_fifa_fc27_smali(root)
            package = root / "smali" / "com" / "fastman92" / "main_activity_launcher"
            paths = (
                package / "AlteredContext.smali",
                package / "SettingsLoader.smali",
                root / "smali" / "com" / "ea" / "EAMIO" / "StorageDirectory.smali",
                root / "smali" / "com" / "ea" / "EAIO" / "EAIO.smali",
                root / "smali" / "com" / "ea" / "rwfilesystem" / "rwfilesystem.smali",
            )
            first = {str(path): path.read_bytes() for path in paths}
            _patch_fifa_fc27_smali(root)
            second = {str(path): path.read_bytes() for path in paths}
            self.assertEqual(first, second)

    def test_private_root_smali_patch_rejects_unrecognised_override(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_private_root_smali_fixture(Path(temporary))
            altered_path = (
                root / "smali" / "com" / "fastman92"
                / "main_activity_launcher" / "AlteredContext.smali"
            )
            text = altered_path.read_text(encoding="utf-8").replace(
                "const/4 v0, 0x0",
                "const/4 v0, 0x1",
            )
            altered_path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "no longer matches"):
                _patch_fifa_fc27_smali(root)

    def test_private_root_smali_patch_rejects_unrecognised_ea_native_root_register(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_private_root_smali_fixture(Path(temporary))
            eaio_path = root / "smali" / "com" / "ea" / "EAIO" / "EAIO.smali"
            text = eaio_path.read_text(encoding="utf-8").replace(
                "    move-result-object v1\n",
                "    move-result-object v2\n",
                1,
            )
            eaio_path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "no longer feeds v1"):
                _patch_fifa_fc27_smali(root)

    def test_private_root_smali_patch_rejects_modified_ea_private_helper(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_private_root_smali_fixture(Path(temporary))
            _patch_fifa_fc27_smali(root)
            storage_path = root / "smali" / "com" / "ea" / "EAMIO" / "StorageDirectory.smali"
            text = storage_path.read_text(encoding="utf-8").replace(
                'const-string v2, "AndUnpr"',
                'const-string v2, "Android"',
                1,
            )
            storage_path.write_text(text, encoding="utf-8")
            self.assertFalse(_fifa_fc27_smali_is_patched(root))
            with self.assertRaisesRegex(ValueError, "helper differs"):
                _patch_fifa_fc27_smali(root)

    def test_private_root_smali_patch_rejects_duplicate_settings_root_call(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = _make_private_root_smali_fixture(Path(temporary))
            settings_path = (
                root / "smali" / "com" / "fastman92"
                / "main_activity_launcher" / "SettingsLoader.smali"
            )
            text = settings_path.read_text(encoding="utf-8")
            call = (
                "invoke-static {}, Landroid/os/Environment;"
                "->getExternalStorageDirectory()Ljava/io/File;"
            )
            text = text.replace(
                "    move-result-object v1\n",
                "    invoke-static {}, Landroid/os/Environment;"
                "->getExternalStorageDirectory()Ljava/io/File;\n"
                "    move-result-object v1\n",
                1,
            )
            settings_path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "call count"):
                _patch_fifa_fc27_smali(root)

    def test_fifa_manifest_editor_rejects_binary_axml_with_actionable_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "AndroidManifest.xml"
            manifest.write_bytes(bytes.fromhex("03 00 08 00 18 5b 00 00"))
            with self.assertRaisesRegex(ValueError, "بصيغته الثنائية"):
                _ensure_fifa_private_receiver_manifest(manifest)

    def test_fifa_manifest_embeds_private_receiver_inside_target_package(self):
        android_ns = "http://schemas.android.com/apk/res/android"
        with tempfile.TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "AndroidManifest.xml"
            manifest.write_text(
                '<?xml version="1.0" encoding="utf-8"?>'
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android" '
                'package="com.ea.gp.fifaworld1">'
                '<uses-sdk android:minSdkVersion="19" android:targetSdkVersion="27"/>'
                '<application android:name="com.fastman92.main_activity_launcher.Application"/>'
                '</manifest>',
                encoding="utf-8",
            )
            _ensure_fifa_private_receiver_manifest(manifest)
            tree = ET.parse(manifest)
            root = tree.getroot()
            app = root.find("application")
            self.assertIsNotNone(app)
            permissions = {
                node.attrib.get("{" + android_ns + "}name")
                for node in root.findall("uses-permission")
            }
            self.assertIn("android.permission.INTERNET", permissions)
            self.assertIn("android.permission.FOREGROUND_SERVICE", permissions)
            self.assertIn("android.permission.FOREGROUND_SERVICE_DATA_SYNC", permissions)
            metadata = next(
                node for node in app.findall("meta-data")
                if node.attrib.get("{" + android_ns + "}name")
                == "com.kafianet.privategame.ROOT"
            )
            self.assertEqual(metadata.attrib.get("{" + android_ns + "}value"), "AndUnpr")
            activity = next(
                node for node in app.findall("activity")
                if node.attrib.get("{" + android_ns + "}name")
                == "com.kafianet.privategame.PrivateGameControlActivity"
            )
            self.assertEqual(activity.attrib.get("{" + android_ns + "}exported"), "true")
            self.assertEqual(
                activity.attrib.get("{" + android_ns + "}permission"),
                "android.permission.DUMP",
            )
            service = next(
                node for node in app.findall("service")
                if node.attrib.get("{" + android_ns + "}name")
                == "com.kafianet.privategame.PrivateGameReceiverService"
            )
            self.assertEqual(service.attrib.get("{" + android_ns + "}exported"), "false")
            self.assertEqual(
                service.attrib.get("{" + android_ns + "}foregroundServiceType"), "dataSync"
            )

    def test_apk_private_receiver_validation_requires_valid_classes3_dex(self):
        with tempfile.TemporaryDirectory() as temporary:
            apk = Path(temporary) / "patched.apk"
            receiver = b"dex\n" + (b"receiver" * 700)
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("AndroidManifest.xml", b"<manifest/>")
                archive.writestr("classes.dex", b"dex\nbase")
                archive.writestr("classes3.dex", receiver)
            self.assertTrue(_apk_has_private_receiver(apk, receiver))

            bad_apk = Path(temporary) / "bad-receiver.apk"
            with zipfile.ZipFile(bad_apk, "w") as archive:
                archive.writestr("AndroidManifest.xml", b"<manifest/>")
                archive.writestr("classes.dex", b"dex\nbase")
                archive.writestr("classes3.dex", b"not-a-dex")
            self.assertFalse(_apk_has_private_receiver(bad_apk))

    def test_fifa_final_layout_is_internal_and_not_external_android_data(self):
        self.assertEqual(
            FIFA_FC27_FINAL_ROOT,
            "/data/user/0/com.ea.gp.fifaworld1/files/AndUnpr",
        )
        self.assertNotIn("/sdcard/Android/data/", FIFA_FC27_FINAL_ROOT)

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

    def test_partial_remote_tree_is_never_accepted_at_ninety_percent(self):
        expected = FifaFc27TreeStats(
            path="source",
            file_count=100,
            total_bytes=10_000,
        )
        self.assertFalse(_tree_summary_matches((100, 9_500), expected))
        self.assertFalse(_tree_summary_matches((99, 10_500), expected))
        self.assertTrue(_tree_summary_matches((100, 10_000), expected))
        self.assertTrue(_tree_summary_matches((100, 10_240), expected))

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
