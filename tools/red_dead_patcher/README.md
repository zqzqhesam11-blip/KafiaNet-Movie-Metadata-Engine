# Red Dead desktop APK patcher

This is a Windows-hosted JVM CLI around the pinned Ka0SGFX APK patcher. It
modifies the base APK and re-signs every split on the PC. The Android device
only receives the patched APK splits and the selected graphics-driver archive;
it does not unpack or rebuild APK files on the phone.

## Sources and licensing

- APK bootstrap, native bridge and patch algorithm: Ka0SGFX commit
  \`ab87e9567254bd1f35d28bada8ba30b50e655bd4\`, AGPL-3.0. The source is pinned
  as \`third_party/Ka0SGFX\`; preserve its LICENSE and provide the corresponding
  source and modifications with distributed derived binaries.
- Vulkan driver: compiled in CI from the official Mesa repository
  \`https://gitlab.freedesktop.org/mesa/mesa.git\`, not downloaded as a
  community prebuilt binary. The build manifest records the exact Mesa commit,
  version, target API/ABI, archive size and SHA-256. Mesa's LICENSE and
  per-component \`licenses/\` directory are bundled beside the driver.
- Official Android build procedure: Mesa's Android/NDK documentation uses
  Meson cross-compilation and the Freedreno Vulkan driver with KGSL for Android.

## Target support policy

The first integrated profile is deliberately limited to:
- Qualcomm Adreno 640 (Snapdragon 855 / SM8150 family)
- ARM64 / \`arm64-v8a\`
- Android API 31 or newer
- KGSL kernel interface

Other GPUs, Android versions and kernel interfaces are rejected until a
separate build profile and real-device validation exist. This is not a claim
that all Adreno devices or all phones are compatible.

## Build

The Windows CI pipeline:
1. Builds Mesa Turnip from the official Mesa source using Android NDK 27.2,
   Meson and the KGSL backend, then packages the binary and license notices.
2. Checks out the pinned Ka0SGFX source and its exact nested source revisions.
3. Builds the Ka0SGFX Android bootstrap/native bridge and the desktop patcher.
4. Bundles a private Java runtime and the patcher into the Windows app.

The JAR requires \`KAFIANET_REDDEAD_KEYSTORE\`,
\`KAFIANET_REDDEAD_KEYSTORE_PASSWORD\`, and optionally
\`KAFIANET_REDDEAD_KEYSTORE_ALIAS\` in its process environment.

The desktop app provisions a persistent local PKCS#12 key protected by the
current Windows account's DPAPI. It must not silently replace an existing
keystore: the same local key is required for future updates of the patched app.

## Safety

- Only package \`com.netflix.NGP.Kamo\` is accepted by this Red Dead path.
- Every input APK is signature-verified and package-ID checked before patching.
- The output base and all splits are verified after signing and checked for one
  shared signing-certificate fingerprint.
- The tool never uninstalls the existing game. If Android reports
  \`INSTALL_FAILED_UPDATE_INCOMPATIBLE\`, it stops and preserves the installed
  game and its data.
- The initial GPU allowlist is Adreno 640 only. Driver installation is blocked
  for unknown models, unsupported APIs and non-ARM64 devices.
