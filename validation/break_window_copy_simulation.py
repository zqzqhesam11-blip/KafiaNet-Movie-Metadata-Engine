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
    assert ADBEngine._native_progress_wait_percent(0) == -1
    assert ADBEngine._native_progress_wait_percent(27) == 27
    assert ADBEngine._native_progress_wait_percent(100) == 99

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
        (episode_folder / "episode.srt").write_text("subtitle", encoding="utf-8")
        folder_sources, folder_destination = ADBEngine._adb_source_plan(
            episode_folder, "/sdcard/كافية نت/Season 1 Episode 3"
        )
        assert set(folder_sources) == {
            str(episode_folder / "episode.mkv"),
            str(episode_folder / "episode.srt"),
        }
        assert folder_destination == "/sdcard/كافية نت/Season 1 Episode 3"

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
