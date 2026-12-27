# Al-Sunaynah — measured map and real-building evidence

This branch establishes a survey-backed pilot for reconstructing actual Al-Sunaynah streets and buildings in the GTA-style Android project. It is not yet a complete or exact 3D copy of the neighborhood.

## Verified pilot location

UNOPS / PWP's Yemen Integrated Urban Services Emergency Project II ESMP No. 1 (dated 12 March 2023) identifies subproject 01-4-13411 as rehabilitation of the sewer network on the branching street from Al-Siteen Road toward Al-Fateh Mosque in Al-Sunaynah, Ma'een district. The project schedule reports 90 manholes and 1,350 metres of network.

The ESMP publishes the site coordinate 15°21'27.83" N, 44°10'19.11" E (15.35773056, 44.171975) and 12 survey/control rows in UTM. They are preserved as individual source rows in survey_control_points.geojson. The source repeats the label CP7; those source rows are not silently merged or renamed.

Primary source: [World Bank / UNOPS — YIUSEP-II ESMP No. 1 (12 March 2023)](https://documents1.worldbank.org/curated/en/099233003122341318/pdf/P17579104f2eb7010be0804673b19e918b.pdf). See the project list for 01-4-13411, the site coordinate table, the UTM survey schedule, the aerial project plan, and the photos labelled Project 1.

The ESMP's general neighborhood description says most houses in the intervention neighborhoods are two floors, predominantly brick with cement mortar and plaster, with some stone-plastered front elevations. This is contextual architectural evidence only. It does not prove that every individual building has two floors or a particular facade.

An official public road-project description also refers to Al-Sunaynah Street 36 as a 1,700-metre route from Al-Siteen Road toward Street 24 / Street 60. That is a separate broader road reference, not a substitute for the 01-4-13411 project survey: [Execution Unit project description](https://www.exudras.com/projects/مشروع-شق-الشوارع-الرئيسية-بمنطقة-السنينة).

## What is included in this first data layer

- area.json: a small acquisition envelope around the documented Al-Fateh Mosque branch project. This is a pilot bounding box, not an official boundary of all Al-Sunaynah.
- survey_control_points.geojson: published survey coordinates and elevations converted from UTM zone 38N (EPSG:32638) to WGS84 longitude/latitude. The source does not identify the vertical datum, so published elevations are retained with an explicit unknown datum.
- facade_observations.template.json: per-building photographic and measurement record, keyed by exact OSM way/relation ID.
- tools/sunaynah/extract_osm.py: downloads mapped footprints, building parts and road centre-lines in small Overpass tiles, retaining OSM source IDs and tags.

OSM attribution: © OpenStreetMap contributors. OSM data is licensed under the Open Database License (ODbL). Preserve attribution and review ODbL obligations before redistribution of derived databases.

## Run the OSM extraction

From the repository root:

    python tools/sunaynah/extract_osm.py --config games/cn-open-world/sunaynah/area.json --output-dir build/sunaynah

The output includes source.osm.json, buildings.geojson, roads.geojson, building_inventory.csv and quality_report.json. The GitHub Actions workflow runs the same process and uploads these files as a build artifact.

## Accuracy contract

1. Building footprint geometry is taken from mapped OSM geometry, not drawn as a guessed rectangle.
2. A measured height is retained only when the source has an explicit height tag. building:levels is stored separately and never silently converted into an exact height.
3. Missing floors, heights, roof forms, materials, colours, windows, entrances and facade features remain unknown.
4. A facade can be labelled photo_verified only after an image is matched to a specific OSM building ID and its viewing direction/location is documented.
5. The aerial plan and neighborhood-level ESMP description are used to validate the block arrangement and local character, not to claim exact hidden facade detail.
6. The survey elevations are published values with unspecified vertical datum. They are not an authoritative terrain surface until the survey datum is confirmed.

## What 'exactly identical' still requires

Public maps can provide real road alignments and many building footprints, and this ESMP provides a site aerial plan plus a limited set of photographs. They do not provide a current photographic survey of every facade. Exact matching of each building requires identifiable street-level views from multiple directions (or photogrammetry / LiDAR), plus height measurements. Until then, the project must visibly distinguish mapped footprint, explicitly tagged height and photo-verified facade.

## GTA SA integration status — staging assets generated

The pilot has now been exported into a GTA SA Android 2.10 staging package on the existing project branch. GitHub Actions run [#15](https://github.com/zqzqhesam11-blip/KafiaNet-Movie-Metadata-Engine/actions/runs/51961076938) completed successfully.

The export keeps all 217 OSM building footprint meshes and the road/terrain source geometry as 241 source components, but consolidates them into seven spatial streaming models to fit the audited Android engine atomic-model store. The final package contains seven DFF models, seven COL3 records, seven IDE definitions, seven IPL placements and one IMG v2 archive. It uses model IDs 18631–18637. The exact OBB DATA preflight passed: 13,983 stock regular OBJ entries + 8 engine reservations + 7 map chunks = 13,998 / 14,000, leaving two regular atomic slots free.

The existing WEAPONS.COL file and its default.dat directive are preserved unchanged. The new map collision is a separate additive COLFILE in gta.dat, with seven unique snyc0001–snyc0007 record names.

This is still a staging asset package, not an APK or live game install. Third-party mods outside the extracted OBB DATA tree have not been audited, and Android startup/rendering/collision/streaming/performance tests remain to be done. No Rockstar proprietary assets are bundled by this branch.

Full export notes: [GTASA_EXPORT.md](GTASA_EXPORT.md).

## First verified extraction run (26 December 2026)

GitHub Actions run [#1](https://github.com/zqzqhesam11-blip/KafiaNet-Movie-Metadata-Engine/actions/runs/51944366506) completed successfully and uploaded artifact sunaynah-osm-map-1 (SHA-256: dee79d4593d8ac0d69238ad19dc33b32f788f1eee8845aa79406967ec0aa7e79). The extraction returned:

- 217 actual mapped building footprint polygons.
- 24 road centre-line features: 23 tagged residential and one tagged primary; the one named road is شارع الستين.
- 0 of the 217 buildings have an explicit height tag.
- 0 of the 217 buildings have a building:levels tag.
- 0 road features have an explicit width tag.

All 217 buildings are tagged only as building=yes in the returned OSM records. Consequently, this dataset currently supports real footprint/block placement, but it does not contain per-building floor counts, heights, facade materials, window/door patterns or roof forms. It is not honest to extrude these into supposedly exact 3D buildings. The original source geometry and full tag inventory are preserved in the downloadable workflow artifact.

Artifact: [download sunaynah-osm-map-1.zip](https://github.com/zqzqhesam11-blip/KafiaNet-Movie-Metadata-Engine/actions/runs/51944366506)

## Approximate 3D pilot generated (26 December 2026)

The first full 3D generation completed successfully in GitHub Actions run #3: https://github.com/zqzqhesam11-blip/KafiaNet-Movie-Metadata-Engine/actions/runs/51947622406 . It re-extracted the map and generated a glTF 2.0 binary scene.

Verified output from that run:

- 217 building meshes, each keyed to its original OSM way ID.
- 24 mapped road centre-lines, rendered with inferred carriageway and sidewalk widths.
- 186 buildings assigned an estimated two floors, 27 an estimated three floors, and 4 an estimated single floor.
- 82,973 mesh faces across the 217 buildings, road/sidewalk mesh and interpolated terrain.
- 0 mapped building height tags. All building heights and facade details remain estimates.

Download the exact CI artifact: sunaynah-3d-pilot-3.zip at https://github.com/zqzqhesam11-blip/KafiaNet-Movie-Metadata-Engine/actions/runs/51947622406 . The archive contains models/sunaynah_scene_approx.glb, models/building_manifest.json, the 3D quality report, the OSM GeoJSON geometry, and the building inventory. Artifact SHA-256: c6c932fc9784395aed97b64067b17c7d11a14452e3c62ab47b522c9d8ace066e.

## Visual approximation rules used

- Existing OSM polygons are kept at their mapped metre-scale coordinates; buildings are not replaced by generic rectangles.
- The ESMP's local two-storey housing description is the baseline. Only small footprints or large / primary-frontage plots receive alternate estimated floor counts.
- Facades use the target-area photo cues: pale plaster/concrete walls, a stone-look lower band, rectangular barred windows, some shop shutters and balconies, flat roofs and partial rooftop water tanks.
- Published survey control elevations are used only for relative terrain grading because their vertical datum is not stated.
- The 20 m primary-road width, 4.5 m residential-road width and sidewalk widths are estimates because no road-width tags were supplied by OSM.

These models are intentionally labelled approximate. Windows and doors are visual overlay geometry rather than individually photo-measured openings. The scene is not the entire Al-Sunaynah neighborhood, and it has not yet been converted to GTA RenderWare DFF / IDE / IPL or loaded into the reconstructed native GTA SA engine. The current CI output is a 3D asset prototype, not an installable APK.


## GPS-independent placement from the user's own photographs

A camera GPS tag is not mandatory. A private image may be spatially registered by manual visual correspondence against the mapped OSM geometry:

1. Choose at least four distinct, unmistakable landmarks visible in one frame (for example, a building corner, a unique shopfront corner, or a road junction).
2. Record each landmark's horizontal pixel coordinate in the image and its local east/north coordinate on the OSM map. A building centroid can be used only as a coarse anchor; a mapped corner or surveyed point is preferable.
3. Run tools/solve_visual_camera_pose.py. The solver searches the map area for camera east/north/heading and reports per-anchor angular residuals.
4. Only fit_status=accepted is eligible for building-view matching. Acceptance requires at least four distinct anchors, a spread across the frame and map, RMS angular error no greater than 2.5 degrees, and maximum error no greater than 5 degrees. Three-anchor solutions remain provisional and are not used to assign buildings.
5. Transfer the accepted pose fields and pose_evidence into a private frame registry record, then run tools/audit_local_visual_sources.py against the OSM map. Its existing distance/FOV gate links only mapped buildings that could actually fall inside that camera view.

Example observation structure (replace every placeholder with measurements; the values below are intentionally null and are not a runnable calibration):

    {
      "camera": {
        "frame_id": "private-frame-001",
        "image_width": 3840,
        "image_height": 2160,
        "horizontal_fov_degrees": 80.0,
        "search_radius_m": 325
      },
      "anchors": [
        {"id": "left-corner", "osm_ref": "way/OSM_ID_A", "map_point": {"x": null, "y": null}, "pixel_x": null},
        {"id": "shop-corner", "osm_ref": "way/OSM_ID_B", "map_point": {"x": null, "y": null}, "pixel_x": null},
        {"id": "junction", "osm_ref": "node/OSM_ID_C", "map_point": {"x": null, "y": null}, "pixel_x": null},
        {"id": "right-corner", "osm_ref": "way/OSM_ID_D", "map_point": {"x": null, "y": null}, "pixel_x": null}
      ]
    }

The derived latitude/longitude is a local-map resection result, not GPS metadata. A weak fit is rejected rather than forced onto the nearest building. Keep original images private; this repository stores the solver and evidence rules, not the user's photos, faces, or private file paths. Camera placement is only the first stage: exact facade dimensions and textures still require image measurement and source-rights review.


## User-supplied street screenshots — reviewed 27 December 2026

The private archive `555.rar` contains seven JPG screenshots. The original image files are deliberately not stored in this public repository or embedded in the APK. One screenshot shows a media player with a video frame; it is not the original MP4.

The images show a paved, dense commercial street; a pale multi-storey tower with a narrow blue/green glazed strip and stacked hotel/shop signs; a nearby beige/stone-clad facade with repeated arched blue-framed windows; overhead utility cables; ground-floor shops; passenger vehicles, motorcycles and small three-wheel utility vehicles. A visible `AL-NASSER` sign is a locality clue only.

The screenshots have no GPS camera coordinates or verified heading/FOV. Their tower and arched facade are **not yet assigned to any OSM building ID**. Filename times are screenshot times, not proven original capture times.

For the playable Godot world, missing-height OSM buildings now receive **contextual visual estimates**: one to four floors based on footprint/use classes, cream/beige local palette, blue-toned upper windows, pale floor bands, sparse ground-floor shopfronts and occasional roof water tanks. These are clearly separate from tagged or remote-sensing heights. OSM footprint locations remain source geometry; estimated floor counts and facade details are not measured facts. Building-specific photo geometry still requires accepted camera resection and an unambiguous OSM footprint match.

The source audit accepts private user-upload records without requiring or inventing a public URL; such records cannot contain public frame assets or building assignments.
