extends Node3D

const PLAYER_SCRIPT := preload("res://scripts/player.gd")
const CAR_SCRIPT := preload("res://scripts/car.gd")
const HUD_SCRIPT := preload("res://scripts/mobile_hud.gd")
const BUILDING_SCRIPT := preload("res://scripts/building_model.gd")
const MAP_RADIUS: float = 300.0

var _rng := RandomNumberGenerator.new()
var _map_features: Dictionary = {}
var _has_osm_map := false
var _runtime_road_mesh_surfaces := 0
var _runtime_road_vertices := 0
var _runtime_building_nodes := 0
var _runtime_building_nodes_with_mesh := 0
var _runtime_building_mesh_surfaces := 0
var _runtime_map_status := "جاري فحص الخريطة"

func _ready() -> void:
	_rng.seed = 26122026
	_load_map_features()
	_create_environment()
	_create_ground()
	_create_roads()
	_create_buildings()
	_create_university_marker()
	_create_poi_markers()
	_create_boundary()
	_spawn_player_and_car()
	_audit_runtime_geometry()
	_spawn_hud()

func _load_map_features() -> void:
	var path := "res://data/map_features.json"
	if not FileAccess.file_exists(path):
		push_warning("OSM map data missing. Run tools/fetch_osm_map.py before exporting.")
		return
	var file := FileAccess.open(path, FileAccess.READ)
	if file == null:
		push_error("Cannot open res://data/map_features.json")
		return
	var parsed: Variant = JSON.parse_string(file.get_as_text())
	if not (parsed is Dictionary):
		push_error("OSM map data is not a JSON object.")
		return
	_map_features = parsed
	var roads: Array = _map_features.get("roads", [])
	var buildings: Array = _map_features.get("buildings", [])
	_has_osm_map = roads.size() > 0 and buildings.size() > 0
	if not _has_osm_map:
		push_error("OSM map data must contain at least one road and one building.")
	else:
		print(
			"Loaded OSM geometry: roads=", roads.size(),
			" buildings=", buildings.size(),
			" POIs=", _map_features.get("pois", []).size(),
			" | ", _map_features.get("attribution", "OpenStreetMap")
		)
		var evidence: Dictionary = _map_features.get("overture_enrichment", {})
		if not evidence.is_empty():
			print(
				"Building evidence: matches=", evidence.get("matched_buildings", 0),
				" measured heights=", evidence.get("height_enriched", 0),
				" mapped parts=", evidence.get("parts_attached", 0),
				" complete part groups=", evidence.get("parts_complete", 0)
			)
		var visual_coverage: Dictionary = _map_features.get("visual_coverage", {})
		if not visual_coverage.is_empty():
			print(
				"Street imagery coverage: frames=", visual_coverage.get("photo_count", 0),
				" buildings with candidate frames=", visual_coverage.get("buildings_with_candidate_frames", 0)
			)

func _create_environment() -> void:
	var world_environment := WorldEnvironment.new()
	var environment := Environment.new()
	var sky := Sky.new()
	var sky_material := ProceduralSkyMaterial.new()
	sky_material.sky_top_color = Color(0.12, 0.28, 0.48)
	sky_material.sky_horizon_color = Color(0.67, 0.77, 0.84)
	sky_material.sky_curve = 0.24
	sky_material.ground_bottom_color = Color(0.29, 0.27, 0.23)
	sky_material.ground_horizon_color = Color(0.66, 0.62, 0.54)
	sky_material.ground_curve = 0.18
	sky_material.sun_angle_max = 12.0
	sky_material.sun_curve = 0.12
	sky.sky_material = sky_material
	environment.background_mode = Environment.BG_SKY
	environment.sky = sky
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color(0.68, 0.72, 0.75)
	environment.ambient_light_energy = 0.64
	environment.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	environment.tonemap_exposure = 0.92
	environment.tonemap_white = 1.7
	environment.fog_enabled = true
	environment.fog_light_color = Color(0.69, 0.77, 0.82)
	environment.fog_density = 0.00065
	environment.fog_sky_affect = 0.22
	environment.glow_enabled = true
	environment.glow_intensity = 0.12
	environment.adjustment_enabled = true
	environment.adjustment_contrast = 1.06
	environment.adjustment_saturation = 1.04
	world_environment.environment = environment
	add_child(world_environment)

	var sun := DirectionalLight3D.new()
	sun.name = "Sana'a Daylight"
	sun.rotation_degrees = Vector3(-48.0, -32.0, 0.0)
	sun.light_color = Color(1.0, 0.95, 0.86)
	sun.light_energy = 0.94
	sun.shadow_enabled = true
	sun.directional_shadow_mode = DirectionalLight3D.SHADOW_PARALLEL_4_SPLITS
	sun.directional_shadow_max_distance = 175.0
	sun.directional_shadow_split_1 = 0.08
	sun.directional_shadow_split_2 = 0.19
	sun.directional_shadow_split_3 = 0.43
	sun.directional_shadow_blend_splits = true
	sun.shadow_bias = 0.035
	sun.shadow_normal_bias = 1.2
	sun.shadow_blur = 1.25
	add_child(sun)

func _create_ground() -> void:
	var ground := StaticBody3D.new()
	ground.name = "300m Circular Map Ground"
	var collision := CollisionShape3D.new()
	var cylinder_shape := CylinderShape3D.new()
	cylinder_shape.radius = MAP_RADIUS
	cylinder_shape.height = 1.0
	collision.shape = cylinder_shape
	collision.position.y = -0.5
	ground.add_child(collision)

	var ground_mesh := MeshInstance3D.new()
	var cylinder_mesh := CylinderMesh.new()
	cylinder_mesh.top_radius = MAP_RADIUS
	cylinder_mesh.bottom_radius = MAP_RADIUS
	cylinder_mesh.height = 1.0
	cylinder_mesh.radial_segments = 96
	ground_mesh.mesh = cylinder_mesh
	ground_mesh.position.y = -0.5
	var ground_material := _make_surface_material(Color(0.52, 0.47, 0.38), 0.98, 0)
	ground_mesh.material_override = ground_material
	ground.add_child(ground_mesh)
	add_child(ground)

func _create_roads() -> void:
	if not _has_osm_map:
		_create_preview_roads()
		return

	var asphalt_tool := SurfaceTool.new()
	asphalt_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var paved_tool := SurfaceTool.new()
	paved_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var unsealed_tool := SurfaceTool.new()
	unsealed_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var unknown_tool := SurfaceTool.new()
	unknown_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var metal_tool := SurfaceTool.new()
	metal_tool.begin(Mesh.PRIMITIVE_TRIANGLES)

	var roads: Array = _map_features.get("roads", [])
	var measured_widths := 0
	var estimated_widths := 0
	var tagged_asphalt := 0
	var unknown_surfaces := 0
	for road_variant in roads:
		var road: Dictionary = road_variant
		var width := clampf(float(road.get("width", 5.5)), 1.2, 18.0)
		if String(road.get("width_source", "")) == "osm_width":
			measured_widths += 1
		else:
			estimated_widths += 1
		var surface := String(road.get("surface", "unknown")).to_lower()
		var road_tool: SurfaceTool = unknown_tool
		match surface:
			"asphalt":
				road_tool = asphalt_tool
				tagged_asphalt += 1
			"paved", "concrete", "paving_stones", "sett", "cobblestone", "bricks":
				road_tool = paved_tool
			"unpaved", "ground", "dirt", "earth", "gravel", "fine_gravel", "compacted", "sand":
				road_tool = unsealed_tool
			"metal":
				road_tool = metal_tool
			_:
				road_tool = unknown_tool
				unknown_surfaces += 1

		var fragments: Array = road.get("segments", [])
		for fragment_variant in fragments:
			var fragment: Array = fragment_variant
			if fragment.size() < 2:
				continue
			for index in range(fragment.size() - 1):
				var a_data: Dictionary = fragment[index]
				var b_data: Dictionary = fragment[index + 1]
				var a := Vector3(float(a_data.get("x", 0.0)), 0.065, -float(a_data.get("y", 0.0)))
				var b := Vector3(float(b_data.get("x", 0.0)), 0.065, -float(b_data.get("y", 0.0)))
				var segment := b - a
				var length := Vector2(segment.x, segment.z).length()
				if length < 0.8:
					continue
				var direction := Vector3(segment.x, 0.0, segment.z).normalized()
				var side := Vector3(-direction.z, 0.0, direction.x)
				_append_strip(road_tool, a, b, side, width)

	_commit_surface(asphalt_tool, _make_surface_material(Color(0.105, 0.112, 0.118), 0.98, 1), "OSM roads tagged asphalt; width may be estimated")
	_commit_surface(paved_tool, _make_surface_material(Color(0.46, 0.45, 0.41), 0.98, 2), "OSM roads tagged paved or concrete; width may be estimated")
	_commit_surface(unsealed_tool, _make_surface_material(Color(0.48, 0.42, 0.34), 0.99, 0), "OSM roads tagged unsealed; width may be estimated")
	_commit_surface(unknown_tool, _make_surface_material(Color(0.43, 0.40, 0.35), 0.99, 0), "Road surface unknown; neutral placeholder")
	var metal_material := _make_material(Color(0.34, 0.36, 0.36), 0.82)
	metal_material.metallic = 0.28
	_commit_surface(metal_tool, metal_material, "OSM roads tagged metal")

	print(
		"Road evidence: total=", roads.size(),
		" explicit widths=", measured_widths,
		" highway-class width estimates=", estimated_widths,
		" explicitly asphalt=", tagged_asphalt,
		" unknown surface tags=", unknown_surfaces,
		" | sidewalks and lane markings omitted unless separately surveyed"
	)

func _append_strip(
	tool: SurfaceTool, a: Vector3, b: Vector3, side: Vector3,
	width: float, offset: float = 0.0
) -> void:
	var half := width * 0.5
	var center_offset := side * offset
	var left_a := a + center_offset - side * half
	var right_a := a + center_offset + side * half
	var left_b := b + center_offset - side * half
	var right_b := b + center_offset + side * half
	_append_flat_quad(tool, left_a, right_a, right_b, left_b, Vector3.UP)

func _append_flat_quad(
	tool: SurfaceTool, a: Vector3, b: Vector3, c: Vector3, d: Vector3, normal: Vector3
) -> void:
	tool.set_normal(normal)
	tool.add_vertex(a)
	tool.add_vertex(b)
	tool.add_vertex(c)
	tool.add_vertex(a)
	tool.add_vertex(c)
	tool.add_vertex(d)

func _commit_surface(tool: SurfaceTool, material: Material, node_name: String) -> void:
	var mesh := tool.commit()
	if mesh == null or mesh.get_surface_count() == 0:
		return
	for surface_index in range(mesh.get_surface_count()):
		var arrays: Array = mesh.surface_get_arrays(surface_index)
		if arrays.size() > Mesh.ARRAY_VERTEX:
			var vertices: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
			_runtime_road_vertices += vertices.size()
	_runtime_road_mesh_surfaces += mesh.get_surface_count()
	var instance := MeshInstance3D.new()
	instance.name = node_name
	instance.mesh = mesh
	instance.material_override = material
	instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(instance)

func _create_preview_roads() -> void:
	# Editor-only visual fallback. The Android build workflow fails unless OSM data is fetched.
	var asphalt := _make_material(Color(0.12, 0.13, 0.14), 0.98)
	for offset in range(-3, 4):
		var position := float(offset) * 65.0
		_add_box(self, Vector3(520.0, 0.08, 8.0), Vector3(0.0, 0.04, position), asphalt)
		_add_box(self, Vector3(8.0, 0.08, 520.0), Vector3(position, 0.04, 0.0), asphalt)

func _create_buildings() -> void:
	if not _has_osm_map:
		_create_preview_buildings()
		return
	var buildings: Array = _map_features.get("buildings", [])
	for building_variant in buildings:
		_create_osm_building(building_variant as Dictionary)

func _create_osm_building(building: Dictionary) -> void:
	var model := StaticBody3D.new()
	model.name = "Al-Sunainah Building %s" % str(building.get("id", 0))
	model.set_script(BUILDING_SCRIPT)
	model.set("building_data", building)
	add_child(model)
	_runtime_building_nodes += 1
	var model_surfaces := 0
	var has_visible_mesh := false
	for child in model.get_children():
		if child is MeshInstance3D:
			var mesh_instance := child as MeshInstance3D
			if mesh_instance.visible and mesh_instance.mesh != null:
				var bounds := mesh_instance.mesh.get_aabb()
				if bounds.size.length_squared() > 0.0001:
					has_visible_mesh = true
					model_surfaces += mesh_instance.mesh.get_surface_count()
	_runtime_building_mesh_surfaces += model_surfaces
	if has_visible_mesh:
		_runtime_building_nodes_with_mesh += 1

func _create_preview_buildings() -> void:
	var material := _make_material(Color(0.78, 0.72, 0.62), 0.94)
	for ix in range(-3, 3):
		for iz in range(-3, 3):
			var x := (float(ix) + 0.5) * 65.0
			var z := (float(iz) + 0.5) * 65.0
			if Vector2(x, z).length() > 225.0 or Vector2(x, z).length() < 42.0:
				continue
			_add_box(self, Vector3(13.0, 7.0, 12.0), Vector3(x, 3.5, z), material)

func _create_university_marker() -> void:
	var marker_material := _make_material(Color(0.88, 0.63, 0.20), 0.45)
	marker_material.emission_enabled = true
	marker_material.emission = Color(0.18, 0.09, 0.015)
	_add_box(self, Vector3(5.5, 0.18, 1.1), Vector3(0.0, 0.12, -7.0), marker_material)
	var label := Label3D.new()
	label.name = "Al Nasser University Map Anchor"
	label.text = "جامعة الناصر"
	label.position = Vector3(0.0, 3.0, -8.0)
	label.font_size = 54
	label.pixel_size = 0.010
	label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	label.modulate = Color(0.12, 0.14, 0.17)
	label.outline_size = 8
	label.outline_modulate = Color(0.90, 0.85, 0.75)
	add_child(label)

func _create_poi_markers() -> void:
	var pois: Array = _map_features.get("pois", [])
	var shown := 0
	for poi_variant in pois:
		if shown >= 42:
			break
		var poi: Dictionary = poi_variant
		var name := String(poi.get("name", ""))
		if name.is_empty() or name == "POI":
			continue
		var east := float(poi.get("x", 0.0))
		var north := float(poi.get("y", 0.0))
		if Vector2(east, north).length() > MAP_RADIUS:
			continue
		var marker := MeshInstance3D.new()
		var marker_mesh := CylinderMesh.new()
		marker_mesh.top_radius = 0.55
		marker_mesh.bottom_radius = 0.75
		marker_mesh.height = 0.20
		marker.mesh = marker_mesh
		marker.position = Vector3(east, 0.13, -north)
		marker.material_override = _make_material(Color(0.88, 0.54, 0.18), 0.5)
		add_child(marker)
		var label := Label3D.new()
		label.text = name
		label.position = Vector3(east, 2.0, -north)
		label.font_size = 26
		label.pixel_size = 0.009
		label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
		label.modulate = Color(0.12, 0.13, 0.15)
		label.outline_size = 6
		label.outline_modulate = Color(0.92, 0.87, 0.77)
		label.visibility_range_end = 125.0
		label.visibility_range_end_margin = 16.0
		label.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
		add_child(label)
		shown += 1

func _create_boundary() -> void:
	var boundary := MeshInstance3D.new()
	boundary.name = "300m Map Boundary"
	var ring := TorusMesh.new()
	ring.inner_radius = MAP_RADIUS - 0.55
	ring.outer_radius = MAP_RADIUS
	ring.rings = 8
	ring.ring_segments = 160
	boundary.mesh = ring
	boundary.position.y = 0.10
	var material := StandardMaterial3D.new()
	material.albedo_color = Color(0.92, 0.67, 0.20, 0.78)
	material.emission_enabled = true
	material.emission = Color(0.25, 0.12, 0.015)
	material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	boundary.material_override = material
	add_child(boundary)

func _spawn_player_and_car() -> void:
	var spawn: Dictionary = _map_features.get("spawn", {})
	var player_spawn: Dictionary = spawn.get("player", {"x": 20.0, "y": 30.0})
	var car_spawn: Dictionary = spawn.get("car", {"x": 26.0, "y": 30.0})
	var heading := float(spawn.get("heading_rad", 0.0))

	print(
		"Safe spawn: player=", player_spawn,
		" car=", car_spawn,
		" clearance=", spawn.get("player_clearance_m", "fallback"),
		" source=", spawn.get("source", "unknown")
	)

	var player := CharacterBody3D.new()
	player.name = "Player"
	player.set_script(PLAYER_SCRIPT)
	player.set("initial_heading", heading)
	player.position = Vector3(
		float(player_spawn.get("x", 20.0)),
		0.05,
		-float(player_spawn.get("y", 30.0))
	)
	add_child(player)

	var car := CharacterBody3D.new()
	car.name = "StarterCar"
	car.set_script(CAR_SCRIPT)
	car.position = Vector3(
		float(car_spawn.get("x", 26.0)),
		0.05,
		-float(car_spawn.get("y", 30.0))
	)
	car.rotation.y = heading
	add_child(car)


func _audit_runtime_geometry() -> void:
	var failures: Array[String] = []
	var roads: Array = _map_features.get("roads", [])
	var buildings: Array = _map_features.get("buildings", [])
	var spawn: Dictionary = _map_features.get("spawn", {})
	var player_spawn: Dictionary = spawn.get("player", {})
	var player_point := Vector2(
		float(player_spawn.get("x", 20.0)),
		float(player_spawn.get("y", 30.0))
	)
	var nearby_buildings := 0
	var nearest_building_center := 1.0e20
	for building_variant in buildings:
		var building: Dictionary = building_variant
		var center: Dictionary = building.get("center", {})
		var center_point := Vector2(
			float(center.get("x", 0.0)),
			float(center.get("y", 0.0))
		)
		var center_distance := center_point.distance_to(player_point)
		nearest_building_center = minf(nearest_building_center, center_distance)
		if center_distance <= 250.0:
			nearby_buildings += 1

	var nearby_road_segments := 0
	var nearest_road_distance := 1.0e20
	for road_variant in roads:
		var road: Dictionary = road_variant
		var fragments: Array = road.get("segments", [])
		for fragment_variant in fragments:
			var fragment: Array = fragment_variant
			for index in range(fragment.size() - 1):
				var a_data: Dictionary = fragment[index]
				var b_data: Dictionary = fragment[index + 1]
				var a := Vector2(float(a_data.get("x", 0.0)), float(a_data.get("y", 0.0)))
				var b := Vector2(float(b_data.get("x", 0.0)), float(b_data.get("y", 0.0)))
				var segment_distance := _point_segment_distance(player_point, a, b)
				nearest_road_distance = minf(nearest_road_distance, segment_distance)
				if segment_distance <= 250.0:
					nearby_road_segments += 1

	if not _has_osm_map:
		failures.append("OSM map file missing or contains empty road/building arrays")
	if String(_map_features.get("units", "")).find("x=east") < 0:
		failures.append("map coordinate metadata does not declare local east/north metres")
	if String(_map_features.get("units", "")).find("Godot world z=-y") < 0:
		failures.append("map coordinate metadata does not declare Godot z=-north conversion")
	if roads.is_empty() or _runtime_road_mesh_surfaces == 0 or _runtime_road_vertices < 60:
		failures.append("OSM roads did not produce visible mesh surfaces")
	if buildings.is_empty() or _runtime_building_nodes < 10:
		failures.append("OSM building nodes were not instantiated")
	if _runtime_building_nodes_with_mesh < 10 or _runtime_building_mesh_surfaces < 20:
		failures.append("OSM building footprints did not produce visible mesh surfaces")
	if nearby_buildings < 20:
		failures.append("fewer than 20 building footprints are within 250m of player spawn")
	if nearby_road_segments < 10:
		failures.append("fewer than 10 road segments are within 250m of player spawn")
	if nearest_road_distance > 20.0:
		failures.append("nearest OSM road is more than 20m from player spawn")
	if nearest_building_center > 35.0:
		failures.append("nearest OSM building center is more than 35m from player spawn")

	_runtime_map_status = "الطرق: %d | المباني: %d/%d" % [
		_runtime_road_mesh_surfaces,
		_runtime_building_nodes_with_mesh,
		buildings.size()
	]
	var summary := (
		"roads=%d road_mesh_surfaces=%d road_vertices=%d "
		+ "road_segments_250m=%d buildings=%d building_nodes=%d "
		+ "building_nodes_with_mesh=%d building_mesh_surfaces=%d "
		+ "buildings_250m=%d nearest_road_m=%.2f nearest_building_center_m=%.2f "
		+ "player_spawn=(%.3f,%.3f)"
	) % [
		roads.size(), _runtime_road_mesh_surfaces, _runtime_road_vertices,
		nearby_road_segments, buildings.size(), _runtime_building_nodes,
		_runtime_building_nodes_with_mesh, _runtime_building_mesh_surfaces,
		nearby_buildings, nearest_road_distance, nearest_building_center,
		player_point.x, player_point.y
	]
	if failures.is_empty():
		print("MAP_RUNTIME_OK | ", summary)
	else:
		_runtime_map_status = "خطأ في عرض الخريطة"
		var failure_text := PackedStringArray(failures).join("; ")
		push_error("MAP_RUNTIME_FAIL | " + failure_text + " | " + summary)
		if DisplayServer.get_name() == "headless":
			get_tree().quit(71)
		else:
			print("MAP_RUNTIME_FAIL | ", failure_text, " | ", summary)


func _point_segment_distance(point: Vector2, a: Vector2, b: Vector2) -> float:
	var segment := b - a
	var length_squared := segment.length_squared()
	if length_squared < 0.0001:
		return point.distance_to(a)
	var t := clampf((point - a).dot(segment) / length_squared, 0.0, 1.0)
	return point.distance_to(a + segment * t)

func _spawn_hud() -> void:
	var canvas := CanvasLayer.new()
	canvas.name = "MobileHUD"
	var hud := Control.new()
	hud.set_script(HUD_SCRIPT)
	hud.set("map_status", _runtime_map_status)
	hud.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	canvas.add_child(hud)
	add_child(canvas)

func _add_box(
	parent: Node3D, size: Vector3, position: Vector3, material: Material,
	rotation_y: float = 0.0
) -> void:
	var instance := MeshInstance3D.new()
	var box := BoxMesh.new()
	box.size = size
	instance.mesh = box
	instance.position = position
	instance.rotation.y = rotation_y
	instance.material_override = material
	parent.add_child(instance)

func _make_surface_material(color: Color, roughness_value: float, surface_kind: int) -> ShaderMaterial:
	var material := ShaderMaterial.new()
	material.shader = load("res://shaders/sanaa_ground.gdshader") as Shader
	material.set_shader_parameter("base_tint", color)
	material.set_shader_parameter("base_roughness", roughness_value)
	material.set_shader_parameter("surface_kind", surface_kind)
	return material

func _make_material(color: Color, roughness_value: float) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = roughness_value
	return material
