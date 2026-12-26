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

## GTA SA integration is a later step

This data is not yet converted into the GTA SA RenderWare world format and is not yet present in the game's live world. After extraction, footprints must be reconciled with the survey aerial; verified building meshes, collision, roads, terrain slopes and streaming sectors must then be generated for the native engine. No Rockstar proprietary assets are bundled by this branch.

## First verified extraction run (26 December 2026)

GitHub Actions run [#1](https://github.com/zqzqhesam11-blip/KafiaNet-Movie-Metadata-Engine/actions/runs/51944366506) completed successfully and uploaded artifact sunaynah-osm-map-1 (SHA-256: dee79d4593d8ac0d69238ad19dc33b32f788f1eee8845aa79406967ec0aa7e79). The extraction returned:

- 217 actual mapped building footprint polygons.
- 24 road centre-line features: 23 tagged residential and one tagged primary; the one named road is شارع الستين.
- 0 of the 217 buildings have an explicit height tag.
- 0 of the 217 buildings have a building:levels tag.
- 0 road features have an explicit width tag.

All 217 buildings are tagged only as building=yes in the returned OSM records. Consequently, this dataset currently supports real footprint/block placement, but it does not contain per-building floor counts, heights, facade materials, window/door patterns or roof forms. It is not honest to extrude these into supposedly exact 3D buildings. The original source geometry and full tag inventory are preserved in the downloadable workflow artifact.

Artifact: [download sunaynah-osm-map-1.zip](https://github.com/zqzqhesam11-blip/KafiaNet-Movie-Metadata-Engine/actions/runs/51944366506)
