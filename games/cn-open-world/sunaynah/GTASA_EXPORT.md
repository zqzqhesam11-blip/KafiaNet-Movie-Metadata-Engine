# GTA SA RenderWare export - Al-Sunaynah pilot

This guide documents the first conversion path from the Al-Sunaynah mapped-footprint pilot into candidate GTA San Andreas world assets. It does not claim that the assets have already been loaded by the Android game.

## Current source coverage

The workflow re-fetches the configured OSM area and builds the current pilot from source data on every run. The latest verified map extraction contained 217 mapped building footprints and 24 OSM road centre-lines. The 3D builder turns the mapped footprints into separate building models, with shared road and survey-interpolated terrain meshes.

Building plan geometry comes from the corresponding OSM polygon. Estimated heights, floor counts and facade details come from the existing 3D pilot and local architectural context, not from individual photogrammetry. Road carriageway and sidewalk widths are inferred. Published survey control elevations have no stated vertical datum and are therefore used only as a relative surface reference.

## Exported model format

The model source pipeline creates one model per mapped building, then spatially tiles the larger shared road and terrain meshes to fit the GTA COL3 compressed vertex range. The latest local test produced:
- 217 separate building models.
- 16 road and sidewalk network tiles.
- 8 terrain tiles.
- 241 total models with matching definitions in the IDE file and placements in the IPL file.
- Separate DFF RenderWare model files and COL3 collision records per model.

The road/terrain tile counts are a test result for the currently extracted area and can change if the OSM geometry or coverage changes. Tiling uses 160m face-centroid buckets, recentres each tile locally and checks that every coordinate remains inside a conservative signed 16-bit / 1/128m COL3 encoding margin.

The provisional model IDs for the latest test:
- Building models: 60000 through 60216.
- Road tiles: 60300 through 60315.
- Terrain tiles: 60400 through 60407.

The source coordinate system is UTM zone 38N (EPSG:32638). Local game axes are X=east, Y=north, Z=up. The local origin is easting 411100 metres and northing 1698070 metres. The vertical reference is relative to the mean published UNOPS/PWP survey control elevation; the source does not state a vertical datum.

## DFF and COL export details

The workflow pins the DragonFF exporter at commit d17450e7b694044b3c23232f3d5300f9d5e2732a. It serializes DFF models using DragonFF's GTA San Andreas PC RenderWare 0x36003 profile and collision meshes as COL3. These are candidate GTA SA asset formats; successful serialization does not prove compatibility with the reconstructed Android 2.10 runtime.

Each building gets a separate DFF/COL pair, while roads and terrain are tiled into separate pairs for local collision coordinates and independent placement. Material assignment currently uses diffuse face colours. There is no bespoke TXD texture atlas or per-building photo-based material set yet.

DragonFF is GPL-3.0. Its original license and notices remain with the pinned source. OpenStreetMap data is © OpenStreetMap contributors and licensed under ODbL; attribution and ODbL obligations must be preserved for any redistributed derived database.

## Staging package layout

The workflow assembles:
- models/*.dff - individual model files.
- models/coll/SUNAYNAH.COL - concatenated COL3 collision records.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IDE - model definitions.
- DATA/MAPS/SUNAYNAH/SUNAYNAH.IPL - object placements.
- DATA/MAPS/SUNAYNAH/GTA.DAT.FRAGMENT.TXT - proposed registration entries.

The DFF files are loose staging outputs. Stock GTA SA does not automatically load arbitrary loose DFF files from this directory; the models still need to be inserted into the relevant IMG archive or supplied by a compatible model loader. The IDE/IPL and COLFILE lines must be reviewed and manually registered in the installed game's data/gta.dat after taking a backup.

## Mandatory checks before any installation

1. Run tools/sunaynah/check_gtasa_stock_ids.py against the exact installed game's data directory. The CI workflow cannot perform this check because the user's original game data is not stored in this repository.
2. Resolve every reported model-ID conflict before installation. Never assume the provisional range is unused by a modded game.
3. Confirm the required Android 2.10 streaming path and model format with the reconstructed engine source and a backed-up, user-owned copy of the game.
4. Verify rendering, collision, draw distance, model streaming and device performance on an Android ARM64 device.

## What this workflow does not do

- It does not modify or replace the user's installed game.
- It does not build or sign an APK.
- It does not package proprietary Rockstar game assets.
- It does not modify main.
- It does not claim that the PC DFF profile is Android-runtime validated.
- It does not create exact building facades: individual facade photos, measured heights and roof surveys are not available for the 217 mapped buildings.
