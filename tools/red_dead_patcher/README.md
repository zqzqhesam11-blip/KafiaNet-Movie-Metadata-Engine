# Red Dead desktop APK patcher

This is a Windows-hosted JVM CLI around the pinned Ka0SGFX APK patcher. It
modifies the base APK and re-signs every split on the PC. It does not unpack or
rebuild APK files on the Android device.

## Source and licensing

The patch/bootstrap/native bridge source is the third_party/Ka0SGFX submodule
at commit ab87e9567254bd1f35d28bada8ba30b50e655bd4, licensed AGPL-3.0.
This project keeps the upstream source pin and its license notice. Any
distributed derived patcher/native artifacts must be accompanied by the
corresponding source and AGPL notices. Do not replace the upstream signing
key with its example keystore; this CLI uses a local machine key.

## Build

1. Check out submodules recursively.
2. Install JDK 21, Android SDK platform/build-tools 36.0.0, NDK
   27.2.12479018, and CMake 3.31.6.
3. Run python tools/prepare_kaosgfx_build.py --repo third_party/Ka0SGFX.
4. Run gradle -p third_party/Ka0SGFX :patcher:assembleRelease.
5. Run gradle -p tools/red_dead_patcher jar.

The jar requires KAFIANET_REDDEAD_KEYSTORE,
KAFIANET_REDDEAD_KEYSTORE_PASSWORD, and optionally
KAFIANET_REDDEAD_KEYSTORE_ALIAS in its process environment.

The desktop app provisions a persistent local PKCS#12 key protected by the
current Windows account's DPAPI. It must not silently replace an existing
keystore: the same local key is required for future updates of the patched app.

## Safety

- Only com.netflix.NGP.Kamo is accepted by this Red Dead path.
- Every input APK is signature-verified and package-ID checked before patching.
- The output base and all splits are verified after signing and checked for one
  shared signing-certificate fingerprint.
- The tool never uninstalls the existing game. A signature mismatch is a hard
  stop; Android only permits an in-place update when signing certificates
  match (or a valid signing lineage exists).
- The initial integrated driver catalog intentionally supports only the
  Adreno 640 / A6xx Standard Android zip pinned in the Python module. Other
  GPUs are rejected until independently verified.
