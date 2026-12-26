# GTA San Andreas Android 2.10 — native engine source

This branch tracks the public reconstruction project for the original GTA San Andreas Android 2.10 native game library.

## Imported upstream source

- Repository: https://github.com/Almamu/gtasa-android-matching
- Pinned upstream commit: `3522df1564fa94741cebb7b71bcb704e87d20e52`
- Local path: `third_party/gtasa-android-matching` (Git submodule)
- Upstream license: GNU GPL-3.0; vendored third-party components retain their own licenses.

The upstream project reconstructs `libGTASA.so` from C++ source and has an ARM64 build target. Its README states that the library build does not need the copyrighted game files: it uses the reconstructed source, debug information/symbols and build inputs committed in that upstream repository.

## Important distinction: engine source vs. the complete game

This import is **not** a redistribution of the GTA San Andreas APK, OBBs, maps, models, textures, audio, or other Rockstar assets. Those files are not present in the upstream repository and must not be copied from an unauthorized source.

For running or comparing against the original Android game, the upstream README asks the developer to provide their own legitimate GTA SA Android 2.10 files, including:

- `gtasa-v2.10.apk`
- `main.8.com.rockstargames.gtasa.obb`
- `patch.8.com.rockstargames.gtasa.obb`

## ARM64 CI compatibility patch

The first ARM64 CI attempt reached compilation but failed because the legacy NDK r15c sysroot search path did not include the API 24 architecture-specific headers, producing `fatal error: 'asm/types.h' file not found`.

The parent repository keeps a small, reviewable patch at:

`games/cn-open-world/patches/gtasa-android-matching-arm64-platform-headers.patch`

The workflow applies this patch only to its temporary submodule checkout. It adds the NDK r15c API 24 ARM64 platform include directory to the upstream `tools/cc.sh` ARM64 flags. It does not alter game logic, change the pinned upstream commit, or commit changes into the submodule.

## Integration status in KafiaNet

The submodule is pinned and registered as a dependency. The existing Godot prototype has **not** been replaced yet, and this import alone does not produce a standalone GTA SA APK. The current task is to verify the reconstructed ARM64 native library, then study the game-world/streaming interfaces needed to add the Al-Sunainah map and package a legal Android build. Original Rockstar assets must come from a copy the user is entitled to use.

## License and attribution

The upstream project is GPL-3.0. Keep its LICENSE, copyright notices, and commit history/provenance intact when initializing or updating the submodule. Any distributed derivative must comply with the applicable license terms. See the upstream repository for its complete license and per-dependency notices.
