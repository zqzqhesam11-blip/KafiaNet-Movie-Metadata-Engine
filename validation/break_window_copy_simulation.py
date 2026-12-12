"""Regression tests for the Break Window media-to-phone copy path."""
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app_qml import AppController
from engine.adb_engine import ADBEngine
from engine.transfer_engine import TransferEngine


def main():
    validate_name = AppController._validate_break_folder_name
    destination = AppController._break_phone_destination

    assert validate_name("مسلسل - الموسم 1 - الحلقة 03") == "مسلسل - الموسم 1 - الحلقة 03"
    assert destination("Movie 2026") == "/sdcard/كافية نت/Movie 2026"

    generic_names = (
        "الموسم الثالث", "الموسم 3", "الجزء الثالث", "الجزء 3",
        "Season 3", "season 3", "Season - 1", "Season-1",
        "S3", "s3", "S 3", "S1", "s1", "3",
        "مترجم", "مدبلج", "ترجمة", "دبلجة", "Translated", "Dubbed", "Subbed",
    )
    for generic in generic_names:
        assert AppController._is_generic_break_parent_name(generic), generic

    meaningful_names = (
        "المدينة البعيدة الموسم الثالث",
        "المدينة البعيدة مترجم",
        "Series S3 Special",
        "Season 3 Complete",
    )
    for meaningful in meaningful_names:
        assert not AppController._is_generic_break_parent_name(meaningful), meaningful

    # Sequential items are weighted by bytes, not by their item count.
    assert AppController._weighted_copy_progress_percent([900, 100], 0, 50) == 45
    assert AppController._weighted_copy_progress_percent([900, 100], 1, 50) == 95
    assert AppController._weighted_copy_progress_percent([1, 3], 1, 0) == 25
    assert AppController._weighted_copy_progress_percent([0, 0], 0, 50) == -1

    for invalid in ("", ".", "..", "../escape", r"..\escape", "bad/name", "bad\\name", "bad:name"):
        try:
            validate_name(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Unsafe Break Window folder name accepted: {invalid!r}")

    with tempfile.TemporaryDirectory(prefix="kafianet_break_window_") as temporary:
        root = Path(temporary)
        path_cases = (
            (
                root / "المدينة البعيدة مترجم" / "المدينة البعيدة الموسم الثالث" / "3.mp4",
                "المدينة البعيدة الموسم الثالث",
            ),
            (
                root / "المدينة البعيدة مترجم" / "الموسم الثالث" / "3.mp4",
                "المدينة البعيدة مترجم",
            ),
            (
                root / "المدينة البعيدة" / "مدبلج" / "Season 3" / "episode.mp4",
                "المدينة البعيدة",
            ),
            (root / "Series" / "Season 3" / "S3" / "episode.mp4", "Series"),
            (root / "Series" / "season 3" / "s3" / "episode.mp4", "Series"),
            (root / "Series" / "Part 3" / "3.mkv", "Series"),
            (root / "Series" / "S1" / "episode.mkv", "Series"),
            (root / "Series" / "s1" / "episode.mkv", "Series"),
            (root / "Series" / "Season 1" / "episode.mkv", "Series"),
            (root / "Series" / "Season - 1" / "episode.mkv", "Series"),
        )
        for source_path, expected in path_cases:
            source_path.parent.mkdir(parents=True, exist_ok=True)
            assert AppController._suggest_break_folder_name(source_path) == expected, str(source_path)

        season_directories = [
            root / "Series" / "S1",
            root / "Series" / "Season - 1",
        ]
        for season_directory in season_directories:
            season_directory.mkdir(parents=True, exist_ok=True)
            (season_directory / "episode.mkv").write_bytes(b"episode")
        season_folder_plan = AppController._break_copy_batch_plan(
            [str(item) for item in season_directories]
        )
        assert [item["folder_name"] for item in season_folder_plan] == [
            "Series", "Series"
        ], season_folder_plan
        assert [item["destination"] for item in season_folder_plan] == [
            "/sdcard/كافية نت/Series",
            "/sdcard/كافية نت/Series",
        ], season_folder_plan
        top_level_season = root / "S1"
        top_level_season.mkdir()
        # The temporary directory and its ancestors are test-harness
        # infrastructure, not media-series names. Treat the complete path
        # above this selected top-level season as the source-root boundary.
        fixture_ancestor_names = {root.name, *(parent.name for parent in root.parents)}
        is_generic_parent = AppController._is_generic_break_parent_name
        with patch.object(
            AppController,
            "_is_generic_break_parent_name",
            side_effect=lambda value: (
                str(value) in fixture_ancestor_names or is_generic_parent(value)
            ),
        ):
            assert AppController._suggest_break_folder_name(top_level_season) == "ملفات مختارة"

        movie_file = root / "Film 2026.mkv"
        movie_file.write_bytes(b"media")
        file_sources, file_destination = ADBEngine._adb_source_plan(
            movie_file, "/sdcard/كافية نت/Film 2026"
        )
        assert file_sources == [str(movie_file)]
        assert file_destination == "/sdcard/كافية نت/Film 2026"

        episode_folder = root / "Episode Source"
        episode_folder.mkdir()
        (episode_folder / "episode.mkv").write_bytes(b"video")
        trailer_file = root / "trailer.mp4"
        trailer_file.write_bytes(b"trailer")
        file_plan = AppController._break_copy_file_batch_plan([
            str(movie_file),
            str(trailer_file),
        ], "Selected Media")
        # Multiple loose files from different series folders must not inherit
        # the first file's target folder; each group follows its own source.
        karama_source = (
            root / "2026" / "(2026) الكرامة" / "(2026) الكرامة" / "3.mp4"
        )
        coffee_source = (
            root / "2026" / "(2026) قهوة مالحة" / "(2026) قهوة مالحة" / "4.mp4"
        )
        karama_source.parent.mkdir(parents=True)
        coffee_source.parent.mkdir(parents=True)
        karama_source.write_bytes(b"episode-3")
        coffee_source.write_bytes(b"episode-4")
        source_based_file_plan = AppController._break_copy_file_batch_plan(
            [str(karama_source), str(coffee_source)], ""
        )
        assert [item["folder_name"] for item in source_based_file_plan] == [
            "(2026) الكرامة", "(2026) قهوة مالحة"
        ], source_based_file_plan
        assert [item["destination"] for item in source_based_file_plan] == [
            "/sdcard/كافية نت/(2026) الكرامة",
            "/sdcard/كافية نت/(2026) قهوة مالحة",
        ], source_based_file_plan

        source_based_drop = AppController._break_copy_drop_plan(
            [str(karama_source), str(coffee_source)], ""
        )
        assert [item["folder_name"] for item in source_based_drop] == [
            "(2026) الكرامة", "(2026) قهوة مالحة"
        ], source_based_drop

        same_source_second_file = karama_source.parent / "5.mp4"
        same_source_second_file.write_bytes(b"episode-5")
        same_source_plan = AppController._break_copy_file_batch_plan(
            [str(karama_source), str(same_source_second_file)], ""
        )
        assert [item["folder_name"] for item in same_source_plan] == [
            "(2026) الكرامة", "(2026) الكرامة"
        ]
        assert len({item["destination"] for item in same_source_plan}) == 1

        duplicate_name_dir = root / "Duplicate Name"
        duplicate_name_dir.mkdir()
        duplicate_name_a = duplicate_name_dir / "a" / "same.mp4"
        duplicate_name_b = duplicate_name_dir / "b" / "same.mp4"
        duplicate_name_a.parent.mkdir()
        duplicate_name_b.parent.mkdir()
        duplicate_name_a.write_bytes(b"first")
        duplicate_name_b.write_bytes(b"second")
        duplicate_name_plan = AppController._break_copy_file_batch_plan(
            [str(duplicate_name_a), str(duplicate_name_b)], "Duplicate Target"
        )
        assert len(duplicate_name_plan) == 2
        assert duplicate_name_plan[0]["destination"] == duplicate_name_plan[1]["destination"]

        # Explicitly entered shared folder names remain supported.
        explicit_multi_source_plan = AppController._break_copy_file_batch_plan(
            [str(karama_source), str(coffee_source)], "ملفات مجمعة"
        )
        assert {item["folder_name"] for item in explicit_multi_source_plan} == {
            "ملفات مجمعة"
        }
        assert [Path(item["source"]).name for item in file_plan] == [
            "Film 2026.mkv", "trailer.mp4"
        ]
        assert all(
            item["destination"] == "/sdcard/كافية نت/Selected Media"
            for item in file_plan
        )
        (episode_folder / "episode.srt").write_text("subtitle", encoding="utf-8")
        folder_sources, folder_destination = ADBEngine._adb_source_plan(
            episode_folder, "/sdcard/كافية نت/Season 1 Episode 3"
        )
        assert set(folder_sources) == {
            str(episode_folder / "episode.mkv"),
            str(episode_folder / "episode.srt"),
        }
        assert folder_destination == "/sdcard/كافية نت/Season 1 Episode 3"

        # Multiple selected sibling folders retain their own names and receive
        # independent destinations beneath the Arabic KafiaNet directory.
        batch_parent = root / "Movies 2026"
        batch_parent.mkdir()
        for folder_name in ("Film 1", "Film 2", "Episode 03"):
            item = batch_parent / folder_name
            item.mkdir()
            (item / (folder_name + ".mkv")).write_bytes(b"media")
        batch_plan = AppController._break_copy_batch_plan([
            str(batch_parent / "Film 1"),
            str(batch_parent / "Film 2"),
            str(batch_parent / "Episode 03"),
        ])
        mixed_plan = AppController._break_copy_drop_plan([
            str(batch_parent / "Film 1"),
            str(movie_file),
            str(batch_parent / "Film 2"),
            str(trailer_file),
        ], "Dropped Files")

        # Simulate a second removable drive while preserving the production
        # guard against copying a source into the same physical drive.
        usb_root = root / "USB"
        usb_root.mkdir()
        # Windows may return the parent temp directory through an 8.3 alias
        # (RUNNER~1); compare destinations against the canonical resolved path.
        usb_root = usb_root.resolve(strict=True)
        import os
        original_splitdrive = os.path.splitdrive
        resolved_usb_root = str(usb_root.resolve(strict=True)).casefold().rstrip("\\\\/")
        def fake_splitdrive(path):
            value = str(path).casefold().rstrip("\\\\/")
            if value == resolved_usb_root or value.startswith(
                resolved_usb_root + os.sep.casefold()
            ):
                return ("U:", str(path))
            return original_splitdrive(path)
        os.path.splitdrive = fake_splitdrive
        try:
            usb_plan = AppController._break_usb_copy_plan(mixed_plan, usb_root)
        finally:
            os.path.splitdrive = original_splitdrive

        assert [Path(item["source"]).name for item in usb_plan] == [
            "Film 1", "Film 2026.mkv", "Film 2", "trailer.mp4"
        ]
        assert [
            Path(item["destination"]).relative_to(usb_root).as_posix()
            for item in usb_plan
        ] == [
            "CN PlayHub/Film 1",
            "CN PlayHub/Dropped Files/Film 2026.mkv",
            "CN PlayHub/Film 2",
            "CN PlayHub/Dropped Files/trailer.mp4",
        ]
        for item in usb_plan:
            usb_engine = TransferEngine()
            usb_engine._run(item["source"], item["destination"])
            assert usb_engine.copy_stats["copied_files"] > 0
        assert (usb_root / "CN PlayHub" / "Film 1" / "Film 1.mkv").read_bytes() == b"media"
        assert (usb_root / "CN PlayHub" / "Dropped Files" / "Film 2026.mkv").read_bytes() == b"media"

        selection_probe = SimpleNamespace(
            _device_info={
                "PHONE-BUSY": {"type": "android", "serial": "PHONE-BUSY"},
                "PHONE-IDLE": {"type": "android", "serial": "PHONE-IDLE"},
                "USB-IDLE": {"type": "usb_storage"},
            },
            _active_operations={"PHONE-BUSY": {"completed": False}},
            _busy_deselected_device_keys=set(),
            _device_identity_key=AppController._device_identity_key,
            selected_devices=["PHONE-BUSY"],
            selected_device="PHONE-BUSY",
        )
        # Unchecking a phone during an active transfer records its stable identity.
        AppController.setADBDeviceSelection(
            selection_probe, ["PHONE-IDLE", "USB-IDLE"]
        )
        assert selection_probe.selected_devices == ["PHONE-IDLE", "USB-IDLE"]
        assert "serial:phone-busy" in selection_probe._busy_deselected_device_keys
        # A refresh/request that still contains the busy phone must not reselect it.
        AppController.setADBDeviceSelection(
            selection_probe, ["PHONE-BUSY", "PHONE-IDLE", "USB-IDLE"]
        )
        assert selection_probe.selected_devices == ["PHONE-IDLE", "USB-IDLE"]
        assert selection_probe.selected_device == "PHONE-IDLE"
        # Once the transfer completes, the phone can be selected normally again.
        selection_probe._active_operations["PHONE-BUSY"]["completed"] = True
        AppController.setADBDeviceSelection(
            selection_probe, ["PHONE-BUSY", "PHONE-IDLE"]
        )
        assert selection_probe.selected_devices == ["PHONE-BUSY", "PHONE-IDLE"]

        break_qml = (ROOT / "qml" / "pages" / "BreakWindow.qml").read_text(encoding="utf-8")
        main_qml = (ROOT / "qml" / "main.qml").read_text(encoding="utf-8")
        assert "function undoLastSelection()" in break_qml
        assert "function clearSelection()" in break_qml
        assert "function inferredLooseFileFolderName(paths)" in break_qml
        assert "root.folderNameCustomized = text.trim().length > 0" in break_qml
        assert 'text: "↶ رجوع (آخر عنصر)"' in break_qml
        assert 'text: "مسح الكل"' in break_qml
        assert "enabled: !Boolean(modelData.busy) || checked" in main_qml
        assert "id: breakDevicePopup" in main_qml
        assert 'selectedSerials: window.selectedBreakSerials' in main_qml
        assert 'devices: window.breakDevices' in main_qml
        assert 'model: window.adbDevices' in main_qml
        assert 'String(device.type || "") === "wifi_receiver"' in break_qml
        assert "Return Wi-Fi receivers and removable USB volumes, never ADB phones." in (
            ROOT / "app_qml.py"
        ).read_text(encoding="utf-8")

        # Separate Explorer drops accumulate in order and retain earlier folders.
        first_drop = AppController._inspect_break_media_drop_paths([
            str(batch_parent / "Film 1")
        ])
        second_drop = AppController._inspect_break_media_drop_paths([
            str(batch_parent / "Film 2"),
            str(movie_file),
        ], first_drop["paths"])
        # The inspector deliberately returns resolved, canonical paths. On
        # Windows this can expand a short TEMP path (for example RUNNER~1),
        # so compare against the same resolved representation as the API.
        expected_film_1 = str((batch_parent / "Film 1").resolve(strict=True))
        expected_film_2 = str((batch_parent / "Film 2").resolve(strict=True))
        expected_movie = str(movie_file.resolve(strict=True))
        expected_merged_paths = [
            expected_film_1,
            expected_film_2,
            expected_movie,
        ]
        assert second_drop["paths"] == expected_merged_paths, second_drop
        assert second_drop["folders"] == [
            expected_film_1,
            expected_film_2,
        ], second_drop
        assert second_drop["files"] == [expected_movie], second_drop
        assert first_drop["addedCount"] == 1
        assert second_drop["addedCount"] == 2
        assert second_drop["duplicateCount"] == 0

        repeated_drop = AppController._inspect_break_media_drop_paths([
            str(batch_parent / "Film 1"),
            str(movie_file),
        ], second_drop["paths"])
        assert repeated_drop["paths"] == second_drop["paths"]
        assert repeated_drop["addedCount"] == 0
        assert repeated_drop["duplicateCount"] == 2
        assert [Path(item["source"]).name for item in mixed_plan] == [
            "Film 1", "Film 2026.mkv", "Film 2", "trailer.mp4"
        ]
        assert mixed_plan[0]["destination"] == "/sdcard/كافية نت/Film 1"
        assert mixed_plan[2]["destination"] == "/sdcard/كافية نت/Film 2"
        assert mixed_plan[1]["destination"] == "/sdcard/كافية نت/Dropped Files"
        assert mixed_plan[3]["destination"] == "/sdcard/كافية نت/Dropped Files"

        merged_folder_and_file = AppController._break_copy_drop_plan([
            str(batch_parent / "Film 1"),
            str(movie_file),
        ], "Film 1")
        assert merged_folder_and_file[0]["folder_name"] == merged_folder_and_file[1]["folder_name"]

        assert [item["folder_name"] for item in batch_plan] == [
            "Film 1", "Film 2", "Episode 03"
        ]
        assert [item["destination"] for item in batch_plan] == [
            "/sdcard/كافية نت/Film 1",
            "/sdcard/كافية نت/Film 2",
            "/sdcard/كافية نت/Episode 03",
        ]
        for item in batch_plan:
            planned_sources, planned_destination = ADBEngine._adb_source_plan(
                Path(item["source"]), item["destination"]
            )
            assert planned_sources == [item["source"]]
            assert planned_destination == "/sdcard/كافية نت"

        try:
            AppController._break_copy_batch_plan([
                str(batch_parent / "Film 1"),
                str(batch_parent / "Film 1"),
            ])
        except ValueError:
            pass
        else:
            raise AssertionError("Duplicate selected folders must be rejected.")

        try:
            AppController._break_copy_file_batch_plan([
                str(movie_file),
                str(movie_file),
            ], "Selected Media")
        except ValueError:
            pass
        else:
            raise AssertionError("Duplicate selected files must be rejected.")

        try:
            AppController._break_copy_batch_plan([
                str(batch_parent / "Film 1"),
                str(movie_file),
            ])
        except ValueError:
            pass
        else:
            raise AssertionError("A file must not be accepted as a batch folder.")

        mapped_progress_file = ADBEngine._local_file_for_remote_progress(
            episode_folder,
            "/sdcard/كافية نت/Episode Source",
            "/storage/emulated/0/كافية نت/Episode Source/episode.mkv",
        )
        assert mapped_progress_file == (episode_folder / "episode.mkv").resolve()

        same_name_sources, same_name_destination = ADBEngine._adb_source_plan(
            episode_folder, "/sdcard/كافية نت/Episode Source"
        )
        assert same_name_sources == [str(episode_folder)]
        assert same_name_destination == "/sdcard/كافية نت"

        command = ADBEngine._synced_push_command(
            "adb", "DEVICE-1", [movie_file], "/sdcard/كافية نت/Film 2026"
        )
        assert "--sync" in command
        assert command[-1] == "/sdcard/كافية نت/Film 2026"

        spaced_destination = "/sdcard/كافية نت/Season 1 Episode 3"
        apostrophe_destination = "/sdcard/كافية نت/John's Episode"
        assert ADBEngine._shell_quote(spaced_destination) == (
            "'/sdcard/كافية نت/Season 1 Episode 3'"
        )
        assert ADBEngine._shell_quote(apostrophe_destination) == (
            "'/sdcard/كافية نت/John'\\''s Episode'"
        )

        # ADB must receive the complete shell command as ONE argument.
        # Splitting it into "sh", "-c", "mkdir", "-p", path makes mkdir see no path.
        mkdir_argv = ADBEngine._adb_mkdir_command(
            "adb", "DEVICE-1", spaced_destination
        )
        assert mkdir_argv == [
            "adb",
            "-s",
            "DEVICE-1",
            "shell",
            "mkdir -p '/sdcard/كافية نت/Season 1 Episode 3'",
        ]
        assert "sh" not in mkdir_argv
        apostrophe_mkdir_argv = ADBEngine._adb_mkdir_command(
            "adb", "DEVICE-1", apostrophe_destination
        )
        assert apostrophe_mkdir_argv[-1] == (
            "mkdir -p '/sdcard/كافية نت/John'\\''s Episode'"
        )

    today = datetime.now().astimezone().isoformat(timespec="seconds")
    fake = SimpleNamespace(
        _transfer_history=[
            {
                "id": "ordinary-copy",
                "kind": "نسخ",
                "status": "اكتمل",
                "target_type": "android",
                "serial": "PHONE-1",
                "game": "PUBG Mobile",
                "units": 1,
                "date": today,
            },
            {
                "id": "break-copy",
                "kind": "نسخ نافذة الاستراحة",
                "status": "اكتمل",
                "target_type": "android",
                "serial": "PHONE-1",
                "game": "Movie 2026",
                "units": 1,
                "date": today,
                "billing_value": 0,
            },
        ],
        _copy_entry_units=AppController._copy_entry_units,
        _is_game_or_card_history_entry=AppController._is_game_or_card_history_entry,
        _is_insufficient_storage_failure=AppController._is_insufficient_storage_failure,
    )
    summary = AppController._build_transfer_summary(fake)
    assert summary["completed"] == 1, summary
    assert summary["completedToday"] == 1, summary
    assert summary["totalCopies"] == 1, summary

    assert AppController._is_wifi_receiver_insufficient_storage_failure(
        "INSUFFICIENT_STORAGE: Not enough free space"
    )
    assert AppController._is_wifi_receiver_insufficient_storage_failure(
        "No space left on device (ENOSPC)"
    )
    assert not AppController._is_wifi_receiver_insufficient_storage_failure(
        "[WinError 6] The handle is invalid"
    )
    assert "def retryBreakCopy(self, serial)" in (
        ROOT.joinpath("app_qml.py").read_text(encoding="utf-8")
    )

    print("BREAK WINDOW MEDIA COPY SIMULATION: PASS")


if __name__ == "__main__":
    main()
