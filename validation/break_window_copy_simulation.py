"""Regression tests for the Break Window media-to-phone copy path."""
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app_qml import AppController
from engine.adb_engine import ADBEngine


def main():
    validate_name = AppController._validate_break_folder_name
    destination = AppController._break_phone_destination

    assert validate_name("مسلسل - الموسم 1 - الحلقة 03") == "مسلسل - الموسم 1 - الحلقة 03"
    assert destination("Movie 2026") == "/sdcard/كافية نت/Movie 2026"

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

        try:
            AppController._break_copy_drop_plan([
                str(batch_parent / "Film 1"),
                str(movie_file),
            ], "Film 1")
        except ValueError:
            pass
        else:
            raise AssertionError("A file destination must not collide with a dropped folder.")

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
        _is_insufficient_storage_failure=AppController._is_insufficient_storage_failure,
    )
    summary = AppController._build_transfer_summary(fake)
    assert summary["completed"] == 1, summary
    assert summary["completedToday"] == 1, summary
    assert summary["totalCopies"] == 1, summary

    print("BREAK WINDOW MEDIA COPY SIMULATION: PASS")


if __name__ == "__main__":
    main()
