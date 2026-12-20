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
    FIFA_FC27_APK_NEW_INSTRUCTION_PREFIX,
    FIFA_FC27_APK_OLD_INSTRUCTION,
    FIFA_FC27_APK_PATCH_OFFSET,
    FIFA_FC27_DATA1_NAME,
    FIFA_FC27_DATA2_NAME,
    FIFA_FC27_FINAL_ROOT,
    FIFA_FC27_OBB_NAME,
    FifaFc27TreeStats,
    _dex_method_index,
    _dex_uses_files_dir,
    _is_dex_root_patched,
    _ensure_fifa_private_receiver_manifest,
    _fifa_files_dir_instruction,
    _tree_summary_matches,
    classify_fifa_fc27_device,
    patch_fifa_fc27_dex,
    resolve_fifa_fc27_sources,
)


def _write_uleb128(value: int) -> bytes:
    result = bytearray()
    number = int(value)
    while True:
        byte = number & 0x7F
        number >>= 7
        if number:
            result.append(byte | 0x80)
        else:
            result.append(byte)
            return bytes(result)


def _make_test_dex() -> bytes:
    # Minimal structurally valid DEX tables that include
    # Context.getFilesDir()Ljava/io/File; as method_id #0.
    dex = bytearray(112)
    dex[:8] = b"dex\n039\0"

    strings = [
        "Landroid/content/Context;",
        "getFilesDir",
        "Ljava/io/File;",
        "L",
    ]
    string_ids_off = len(dex)
    dex.extend(b"\0" * (4 * len(strings)))

    type_ids_off = len(dex)
    type_string_indices = (0, 2)
    for string_index in type_string_indices:
        dex.extend(struct.pack("<I", string_index))

    proto_ids_off = len(dex)
    dex.extend(struct.pack("<III", 3, 1, 0))

    method_ids_off = len(dex)
    dex.extend(struct.pack("<HHI", 0, 0, 1))

    for index, value in enumerate(strings):
        encoded = value.encode("utf-8")
        string_data_off = len(dex)
        struct.pack_into("<I", dex, string_ids_off + index * 4, string_data_off)
        dex.extend(_write_uleb128(len(value)))
        dex.extend(encoded)
        dex.append(0)

    struct.pack_into("<II", dex, 56, len(strings), string_ids_off)
    struct.pack_into("<II", dex, 64, len(type_string_indices), type_ids_off)
    struct.pack_into("<II", dex, 72, 1, proto_ids_off)
    struct.pack_into("<II", dex, 88, 1, method_ids_off)

    dex.extend(
        b"\0" * max(
            0,
            FIFA_FC27_APK_PATCH_OFFSET + len(FIFA_FC27_APK_OLD_INSTRUCTION) + 64 - len(dex),
        )
    )
    offset = FIFA_FC27_APK_PATCH_OFFSET
    dex[offset:offset + len(FIFA_FC27_APK_OLD_INSTRUCTION)] = (
        FIFA_FC27_APK_OLD_INSTRUCTION
    )

    struct.pack_into("<I", dex, 32, len(dex))
    struct.pack_into("<I", dex, 36, 112)
    struct.pack_into("<I", dex, 40, 0x12345678)
    struct.pack_into("<II", dex, 104, len(dex) - 112, 112)
    dex[12:32] = hashlib.sha1(dex[32:]).digest()
    dex[8:12] = struct.pack("<I", zlib.adler32(dex[12:]) & 0xFFFFFFFF)
    return bytes(dex)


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
        archive.writestr("classes.dex", _make_test_dex())
        archive.writestr("classes2.dex", b"dex\n039\0fixture-secondary-dex")
        archive.writestr("large-payload.bin", b"A" * (10 * 1024 * 1024))
    return apk


class FifaFc27AutoInstallSimulation(unittest.TestCase):
    def test_dex_patch_replaces_external_root_call_with_context_files_dir(self):
        original = _make_test_dex()
        expected = bytes.fromhex("6e 10 00 00 08 00")
        self.assertEqual(FIFA_FC27_APK_NEW_INSTRUCTION_PREFIX, bytes.fromhex("6e 10"))
        self.assertEqual(_fifa_files_dir_instruction(original), expected)
        self.assertEqual(
            _dex_method_index(
                original,
                class_descriptor="Landroid/content/Context;",
                method_name="getFilesDir",
                return_descriptor="Ljava/io/File;",
            ),
            0,
        )

        patched = patch_fifa_fc27_dex(original)
        offset = FIFA_FC27_APK_PATCH_OFFSET
        self.assertNotEqual(original, patched)
        self.assertEqual(
            original[offset:offset + len(FIFA_FC27_APK_OLD_INSTRUCTION)],
            FIFA_FC27_APK_OLD_INSTRUCTION,
        )
        self.assertEqual(patched[offset:offset + len(expected)], expected)
        self.assertTrue(_dex_uses_files_dir(patched))
        self.assertEqual(original[:8], patched[:8])
        self.assertEqual(original[32:offset], patched[32:offset])
        self.assertNotEqual(original[8:32], patched[8:32])
        self.assertEqual(
            original[offset + len(FIFA_FC27_APK_OLD_INSTRUCTION):],
            patched[offset + len(expected):],
        )
        self.assertEqual(patched[12:32], hashlib.sha1(patched[32:]).digest())
        self.assertEqual(
            struct.unpack("<I", patched[8:12])[0],
            zlib.adler32(patched[12:]) & 0xFFFFFFFF,
        )

    def test_dex_patch_rejects_unrecognised_apk_build(self):
        original = bytearray(_make_test_dex())
        original[FIFA_FC27_APK_PATCH_OFFSET] ^= 0x01
        with self.assertRaisesRegex(ValueError, "لا تطابق"):
            patch_fifa_fc27_dex(bytes(original))

    def test_dex_patch_rejects_dex_without_context_get_files_dir_reference(self):
        original = bytearray(_make_test_dex())
        # method_id name_idx points at the File descriptor rather than getFilesDir.
        method_offset = struct.unpack_from("<I", original, 92)[0]
        struct.pack_into("<I", original, method_offset + 4, 2)
        with self.assertRaisesRegex(ValueError, "method_id"):
            patch_fifa_fc27_dex(bytes(original))

    def test_dex_patch_is_idempotent_for_already_patched_source(self):
        once = patch_fifa_fc27_dex(_make_test_dex())
        twice = patch_fifa_fc27_dex(once)
        self.assertEqual(once, twice)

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

    def test_installed_apk_verification_requires_receiver_dex_with_valid_magic(self):
        with tempfile.TemporaryDirectory() as temporary:
            apk = Path(temporary) / "patched.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("classes.dex", patch_fifa_fc27_dex(_make_test_dex()))
                archive.writestr("classes2.dex", b"dex\nsecondary")
                archive.writestr("classes3.dex", b"dex\nreceiver")
            self.assertTrue(_is_dex_root_patched(apk))

            bad_apk = Path(temporary) / "bad-receiver.apk"
            with zipfile.ZipFile(bad_apk, "w") as archive:
                archive.writestr("classes.dex", patch_fifa_fc27_dex(_make_test_dex()))
                archive.writestr("classes3.dex", b"not-a-dex")
            self.assertFalse(_is_dex_root_patched(bad_apk))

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
