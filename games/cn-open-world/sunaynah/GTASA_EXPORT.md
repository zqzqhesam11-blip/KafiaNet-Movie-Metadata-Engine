# GTA SA Android 2.10 - Al-Sunaynah pilot integration

This pipeline exports the mapped Al-Sunaynah pilot as a candidate set of assets for the reconstructed GTA SA Android 2.10 engine. A successful Actions run proves file serialization and static structure only. It does not prove Android runtime loading, visuals, collision or performance.

## Source coverage and current geometry

The workflow re-fetches the configured OpenStreetMap area for every build. The previous verified source extraction contained 217 mapped building footprints and 24 mapped road centre-lines. The generated pilot represents the buildings as separate meshes and subdivides the road and terrain meshes into local tiles for COL3 compressed-coordinate limits. Exact tile counts are reported by each run and may change when map data changes.

Building locations and footprints follow the OSM polygons. The current build has no explicit OSM height or floor-level tag for the 217 buildings; height, floor count and facade features therefore remain estimates based on target-area references, not individual photogrammetry. Road widths are inferred. Survey elevation controls are used as a relative terrain reference because their vertical datum is not stated. This is a small pilot zone, not the complete Al-Sunaynah district.

## Pinned engine constraints

The export job checks out the engine submodule and verifies exact commit 3522df1564fa94741cebb7b71bcb704e87d20e52.

The pinned source defines:
- Model-info IDs below RESOURCE_ID_TXD and NUM_MODEL_INFOS: valid object-model range 0-19999.
- A fixed regular atomic-model store and a separate damageable-atomic store.
- A fixed 8-entry IMG file table.
- Fixed IPL and collision-store slot capacities.
- The generic collision slot is the route used by the Android LoadLevel code for an added COLFILE directive.

The model-ID allocator reads the pinned ModelIds.h and reserves all stock IDs it finds, then chooses the first contiguous available block below the engine limit. The generated manifest and engine report record the chosen range and source checks. This only protects against stock IDs represented by the pinned source. Installed mod IDE files are not in the repository and must still be audited.

## Asset export pipeline

The Actions workflow performs these steps in order:
1. Extract OSM building footprints and road centre-lines for the configured test area.
2. Rebuild the approximate GLB scene with separate buildings, roads and survey-interpolated terrain.
3. Convert each building and shared meshes into model source meshes, then spatially tile roads and terrain.
4. Read model limits and stock model IDs from the pinned Android engine source and allocate a contiguous free ID block.
5. Generate IDE model definitions and IPL placements with matching IDs.
6. Export each model as a RenderWare DFF and COL3 collision record using DragonFF pinned at d17450e7b694044b3c23232f3d5300f9d5e2732a.
7. Patch each COL3 header model ID to match the corresponding IDE/DFF model ID.
8. Build an IMG v2 archive (VER2) with DFF entries, then validate directory entries and payload bytes.
9. Validate model IDs, DFF signatures, COL3 signatures/lengths/IDs, combined COL records and IDE/IPL rows before assembling the package.

The DFF exporter profile is DragonFF's GTA SA PC RenderWare 0x36003 profile. COL uses COL3. These are candidate GTA SA asset structures; Android runtime compatibility is still unverified. Materials currently use the exported face-colour/material setup. No custom TXD texture atlas is included.

## Runtime registration order

The staging package contains:
- TEXDB/SUNAYNAH.IMG - the IMG v2 archive with all DFF files.
- MODELS/COLL/SUNAYNAH.COL - concatenated COL3 records with matching model IDs.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IDE - object model definitions.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IPL - object placements.
- GTA.DAT.FRAGMENT.TXT - proposed lines to merge into the installed game's existing data/gta.dat.

Preserve this declaration order in gta.dat:
1. IMG MODELS\SUNAYNAH.IMG - the engine rewrites the MODELS path to TEXDB internally and registers the IMG archive.
2. IDE DATA\MAPS\SUNAYNAH\SUNAYNAH.IDE - creates model-info entries and maps their DFF stream names.
3. COLFILE 0 MODELS\COLL\SUNAYNAH.COL - loads collision into the generic collision slot after model-info entries exist.
4. IPL DATA\MAPS\SUNAYNAH\SUNAYNAH.IPL - creates world placements after models and collision are registered.

This is a staging fragment only. The workflow does not patch the original gta.dat, install files into a phone or emulator, or modify the user's game.

## Exact-game audit required before installation

Run tools/sunaynah/check_gtasa_install.py against the extracted DATA tree from the user's own GTA SA Android 2.10 OBB, together with the same pinned engine checkout, the generated IDE and the generated model manifest. The audit checks:
- ID conflicts with all IDE model entries found in that extracted game tree, including installed mod IDE files.
- The regular atomic-model store count plus internal engine reservations and the 241 additional regular objs models.
- The separate damageable atomic-model store capacity.
- The fixed IMG table occupancy calculated from the engine's two built-in images and IMG directives in default.dat/gta.dat.
- Existing IPL declarations plus the generic IPL slot.

If the audit reports blocked, do not register this pack. An available IMG slot is mandatory; the current workflow does not expand the engine's fixed eight-slot table or merge this archive into a stock IMG. The collision directive uses the generic slot and must not be treated as a new collision slot per model.

This audit is a static file check. It does not launch Android or verify streaming, model visibility, collision behaviour, frame time, memory use or vehicle driving. Those checks require the exact user-owned APK/OBB and a backed-up test installation.

## Legal and distribution notes

The repository contains reconstructed engine source and newly generated geometry; it does not contain or redistribute Rockstar APK, OBB, textures, models, sounds or other proprietary game assets. Use only a copy of the game the user is entitled to use.

OpenStreetMap data is © OpenStreetMap contributors and licensed under ODbL. DragonFF is GPL-3.0; preserve its license notices when redistributing the exporter or derivative source.

## Explicitly not completed

- No complete district-wide OSM capture.
- No exact per-building photo-based facade reconstruction or measured roof heights.
- No custom TXD texture atlas.
- No user OBB/installed-mod ID audit until the user provides/extracts the exact game DATA.
- No confirmed spare IMG/IPL/atomic capacity in the user's installed game.
- No Android runtime load test.
- No APK build or signing.
