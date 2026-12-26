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

The initial ARM64 CI build failed because the legacy NDK r15c sysroot did not expose the API 24 architecture-specific `asm/types.h` header to the Windows-hosted Clang compiler running under Wine.

A reviewable patch is kept at:

`games/cn-open-world/patches/gtasa-android-matching-arm64-platform-headers.patch`

The workflow stages only the NDK r15c API 24 ARM64 `asm` header directory into a checkout-local build directory, then applies the patch to add that relative include directory to the temporary upstream `tools/cc.sh` ARM64 flags. This avoids relying on the compiler to resolve a `/nix/store` path for this architecture-only header directory. The patch is applied only to the temporary submodule checkout; it does not alter game logic, change the pinned upstream commit, or commit changes into the submodule.

The earlier direct `/nix/store` include-path attempt still failed at `asm/types.h`. The checkout-local `asm` staging approach is the current CI fix under verification and is not marked successful until the ARM64 build and byte-comparison check pass.

## Integration status in KafiaNet

The submodule is pinned and registered as a dependency. The existing Godot prototype has **not** been replaced yet, and this import alone does not produce a standalone GTA SA APK. The current task is to verify the reconstructed ARM64 native library, then study the game-world/streaming interfaces needed to add the Al-Sunainah map and package a legal Android build. Original Rockstar assets must come from a copy the user is entitled to use.

## License and attribution

The upstream project is GPL-3.0. Keep its LICENSE, copyright notices, and commit history/provenance intact when initializing or updating the submodule. Any distributed derivative must comply with the applicable license terms. See the upstream repository for its complete license and per-dependency notices.
