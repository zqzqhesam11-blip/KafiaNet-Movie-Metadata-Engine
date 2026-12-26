# GTA SA Android 2.10 — Al-Sunaynah pilot integration

This pipeline exports the mapped Al-Sunaynah pilot as candidate assets for the reconstructed GTA SA Android 2.10 engine. GitHub Actions run [#15](https://github.com/zqzqhesam11-blip/KafiaNet-Movie-Metadata-Engine/actions/runs/51961076938) completed all build and static-validation stages successfully. This proves file serialization and static structure only; it does not prove Android runtime loading, visuals, collision behaviour or performance.

## Source coverage and geometry retained

The build re-fetches the configured OpenStreetMap area. The verified pilot contains **217 mapped building footprints and 24 road centre-lines**, which become 217 building mesh components, 16 tiled road components and 8 terrain tiles: 241 source components in total.

To fit the exact audited game data, the pipeline spatially combines those components into **7 streamed GTA model chunks** (snyc0001–snyc0007). The source building triangles, footprint outlines, source component metadata and face-material assignments are retained; the change is to model/streaming granularity, not footprint simplification. The largest chunk has 58,122 visual vertices and 19,374 visual faces. The maximum local COL3 half-span is 203.53 m, below the 245 m build limit.

Building locations and footprints follow OSM polygons. None of the 217 buildings has an explicit height or floor-level tag in the verified OSM extraction. Heights, floor counts and facade features remain estimates based on target-area references, not per-building photogrammetry. Road widths are inferred. The survey elevation datum is not stated, so survey values are used only as a relative terrain reference. This is a small pilot zone, not the complete Al-Sunaynah district.

## Pinned engine and exact OBB capacity

The export job checks out and verifies the pinned engine submodule at 3522df1564fa94741cebb7b71bcb704e87d20e52.

The user's APK was inspected as package com.rockstargames.gtasa, version name 2.10, version code 34. Both OBBs were verified byte-for-byte against the APK's embedded assets/obb0 and assets/obb1 payloads. The filenames contain marker 8; they are not an indication that the APK is a different game version.

The extracted DATA tree contained 58 IDE files, 14,832 unique stock model IDs, maximum stock ID 18,630, 13,983 regular OBJ definitions and 69 damageable OBJ definitions. The pinned engine reserves 8 regular atomic models internally and has capacity 14,000, leaving **9** regular model definitions for the new map. The final 7 chunks use IDs 18,631–18,637 and leave **2** regular atomic slots free:

13,983 stock + 8 engine reserve + 7 Al-Sunaynah = 13,998 / 14,000.

The damageable store remains within capacity (69 / 70; the new map adds no damageable OBJ models). The original OBB data has room for the new IMG (estimated 6 / 8 image table entries) and one IPL (estimated 54 / 256 IPL slots). Those IMG/IPL calculations do not include third-party mods installed outside the extracted OBB DATA tree.

The exact-data preflight used the extracted OBB DATA tree on the user's PC and the final chunk IDs/names. No conflicts were found among the 58 original OBB IDE files. Installed third-party mod IDE/IMG changes outside that tree have not been audited and must be checked before installation.

## Asset export and static validation

The Actions workflow performs these steps:
1. Extract OSM building footprints and road centre-lines for the configured pilot area.
2. Rebuild the approximate GLB scene and convert it into individual source building/road/terrain components.
3. Tile road and terrain meshes for COL3 signed-coordinate limits.
4. Consolidate all 241 source components into seven spatial streaming chunks using the exact audited atomic-model capacity.
5. Generate seven matching IDE definitions and seven IPL placements, with model IDs 18,631–18,637.
6. Export seven RenderWare DFF models and seven COL3 collision records using DragonFF pinned at d17450e7b694044b3c23232f3d5300f9d5e2732a.
7. Build a GTA SA IMG v2 (VER2) archive with seven DFF entries and verify each payload byte-for-byte.
8. Validate DFF signatures, COL3 signatures/record lengths/model IDs, IDE/IPL counts, combined collision records, model capacity, mesh limits and IMG directory/payloads.
9. Assemble the staging package and upload the complete source/export/package artifact.

The DFF exporter profile is DragonFF's GTA SA PC RenderWare 0x36003 profile. COL uses COL3. These are candidate GTA SA asset structures; Android runtime compatibility is still unverified. Materials currently use the exported face-colour/material assignments; no custom TXD texture atlas is included.

## Collision integration — keep WEAPONS.COL unchanged

The original extracted data/default.dat contains:

COLFILE 0 MODELS\COLL\WEAPONS.COL

The extracted models/coll/weapons.col was retained unchanged. It is 560 bytes and contains five COLL records: molotov, grenade, TearGas, missile and satchel.

The Android engine's LoadLevel code reads each COLFILE directive and separately calls CFileLoader::LoadCollisionFile at LEVEL_GENERIC. That loader accepts COLL, COL2 and COL3 record tags and resolves each record by its model name. It does not require replacing the stock weapon file with a combined archive.

The new MODELS/COLL/SUNAYNAH.COL contains seven COL3 records named snyc0001 through snyc0007, each with its matching model ID. Their names have no overlap with the five stock weapon collision names. The staging fragment therefore adds one new directive to the existing gta.dat:

COLFILE 0 MODELS\COLL\SUNAYNAH.COL

Do not delete, overwrite, rename or concatenate over the existing WEAPONS.COL or its default.dat directive. Both files are loaded additively under the pinned engine logic.

## Runtime registration order

The staging package contains:
- TEXDB/SUNAYNAH.IMG — IMG v2 archive with all seven DFF files.
- MODELS/COLL/SUNAYNAH.COL — seven matching COL3 collision records.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IDE — seven model definitions.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IPL — seven world placements.
- GTA.DAT.FRAGMENT.TXT — proposed registration lines.

Preserve this declaration order when merging the fragment into the existing data/gta.dat:
1. IMG MODELS\SUNAYNAH.IMG — the engine maps the MODELS path to TEXDB internally and registers the archive.
2. IDE DATA\MAPS\SUNAYNAH\SUNAYNAH.IDE — creates model-info entries.
3. COLFILE 0 MODELS\COLL\SUNAYNAH.COL — loads the new, additive collision records after the model-info entries exist.
4. IPL DATA\MAPS\SUNAYNAH\SUNAYNAH.IPL — creates world placements after the models and collision records are registered.

This is a staging fragment only. The workflow does not patch the original gta.dat, install files into a phone or emulator, or modify the user's APK/OBB.

## Install gate and remaining checks

Before installation, repeat the static audit against the actual test installation including any third-party mods. The current OBB-only preflight passes the model-ID, atomic-store, original IMG-table and IPL checks; third-party mod additions are not covered.

Then install only to a separate, backed-up copy. Keep the original OBB and APK unchanged. The next verification must launch the Android game and test map streaming, DFF visibility, COL3 collisions, road driving, memory use and frame time. No Android runtime test, APK build/signing or phone installation has been performed.

## Legal and distribution notes

The repository contains reconstructed engine source and newly generated geometry; it does not include Rockstar APK, OBB, textures, stock models, sounds or other proprietary game assets. Use only a copy of the game the user is entitled to use.

OpenStreetMap data is © OpenStreetMap contributors and licensed under ODbL. DragonFF is GPL-3.0; preserve its applicable license notices.
