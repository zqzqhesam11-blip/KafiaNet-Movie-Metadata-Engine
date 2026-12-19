"""Regression tests for CN PlayHub's FIFA 16 MOD FC 27 V2.2 installer."""
from __future__ import annotations

import hashlib
import struct
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.fifa_fc27_auto_install import (
    FIFA_FC27_APK_NEW_INSTRUCTION,
    FIFA_FC27_APK_OLD_INSTRUCTION,
    FIFA_FC27_APK_PATCH_OFFSET,
    FIFA_FC27_DATA1_NAME,
    FIFA_FC27_DATA2_NAME,
    FIFA_FC27_OBB_NAME,
    FifaFc27TreeStats,
    _tree_summary_matches,
    classify_fifa_fc27_device,
    patch_fifa_fc27_dex,
    resolve_fifa_fc27_sources,
)


def _make_test_dex() -> bytes:
    size = FIFA_FC27_APK_PATCH_OFFSET + len(FIFA_FC27_APK_OLD_INSTRUCTION) + 64
    dex = bytearray(size)
    dex[:8] = b"dex\n039\0"
    offset = FIFA_FC27_APK_PATCH_OFFSET
    dex[offset:offset + len(FIFA_FC27_APK_OLD_INSTRUCTION)] = (
        FIFA_FC27_APK_OLD_INSTRUCTION
    )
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
        archive.writestr("large-payload.bin", b"A" * (10 * 1024 * 1024))
    return apk


class FifaFc27AutoInstallSimulation(unittest.TestCase):
    def test_dex_patch_changes_only_external_storage_root_call(self):
        self.assertEqual(
            FIFA_FC27_APK_NEW_INSTRUCTION,
            bytes.fromhex("6e 20 82 01 08 00"),
        )
        original = _make_test_dex()
        patched = patch_fifa_fc27_dex(original)
        offset = FIFA_FC27_APK_PATCH_OFFSET

        self.assertNotEqual(original, patched)
        self.assertEqual(
            original[offset:offset + len(FIFA_FC27_APK_OLD_INSTRUCTION)],
            FIFA_FC27_APK_OLD_INSTRUCTION,
        )
        self.assertEqual(
            patched[offset:offset + len(FIFA_FC27_APK_NEW_INSTRUCTION)],
            FIFA_FC27_APK_NEW_INSTRUCTION,
        )
        # DEX bytes 8:32 hold the checksum and signature, which must be
        # recomputed after modifying the instruction. All other pre-patch
        # code bytes must remain exactly the same.
        self.assertEqual(original[:8], patched[:8])
        self.assertEqual(original[32:offset], patched[32:offset])
        self.assertNotEqual(original[8:32], patched[8:32])
        self.assertEqual(
            original[offset + len(FIFA_FC27_APK_OLD_INSTRUCTION):],
            patched[offset + len(FIFA_FC27_APK_NEW_INSTRUCTION):],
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

    def test_dex_patch_is_idempotent_for_already_patched_source(self):
        once = patch_fifa_fc27_dex(_make_test_dex())
        twice = patch_fifa_fc27_dex(once)
        self.assertEqual(once, twice)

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
        # du reports allocated blocks, which can exceed the logical byte total.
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

    def test_device_rejects_insufficient_storage(self):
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
