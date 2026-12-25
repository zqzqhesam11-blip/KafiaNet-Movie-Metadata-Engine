extends Node3D

const PLAYER_SCRIPT := preload("res://scripts/player.gd")
const CAR_SCRIPT := preload("res://scripts/car.gd")
const HUD_SCRIPT := preload("res://scripts/mobile_hud.gd")
const MAP_RADIUS: float = 250.0

var _rng := RandomNumberGenerator.new()
var _map_features: Dictionary = {}
var _has_osm_map := false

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

func _create_environment() -> void:
	var world_environment := WorldEnvironment.new()
	var environment := Environment.new()
	environment.background_mode = Environment.BG_COLOR
	environment.background_color = Color(0.61, 0.73, 0.80)
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color(0.82, 0.79, 0.72)
	environment.ambient_light_energy = 0.82
	environment.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	environment.fog_enabled = true
	environment.fog_light_color = Color(0.68, 0.75, 0.78)
	environment.fog_density = 0.0018
	world_environment.environment = environment
	add_child(world_environment)

	var sun := DirectionalLight3D.new()
	sun.name = "Sana'a Daylight"
	sun.rotation_degrees = Vector3(-48.0, -32.0, 0.0)
	sun.light_color = Color(1.0, 0.91, 0.77)
	sun.light_energy = 1.05
	sun.shadow_enabled = true
	add_child(sun)

func _create_ground() -> void:
	var ground := StaticBody3D.new()
	ground.name = "250m Circular Map Ground"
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
	var ground_material := StandardMaterial3D.new()
	ground_material.albedo_color = Color(0.67, 0.62, 0.51)
	ground_material.roughness = 1.0
	ground_mesh.material_override = ground_material
	ground.add_child(ground_mesh)
	add_child(ground)

func _create_roads() -> void:
	if not _has_osm_map:
		_create_preview_roads()
		return

	var road_tool := SurfaceTool.new()
	road_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var sidewalk_tool := SurfaceTool.new()
	sidewalk_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var marking_tool := SurfaceTool.new()
	marking_tool.begin(Mesh.PRIMITIVE_TRIANGLES)

	var roads: Array = _map_features.get("roads", [])
	for road_variant in roads:
		var road: Dictionary = road_variant
		var width := clampf(float(road.get("width", 5.5)), 1.2, 18.0)
		var highway := String(road.get("highway", "residential"))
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
				if highway not in ["footway", "path", "steps", "cycleway", "pedestrian"]:
					_append_strip(sidewalk_tool, a, b, side, 1.1, width * 0.5 + 0.68)
					_append_strip(sidewalk_tool, a, b, side, 1.1, -width * 0.5 - 0.68)
					if highway in ["primary", "secondary", "tertiary", "trunk"]:
						_append_center_dashes(marking_tool, a, b, side, length)

	_commit_surface(road_tool, _make_material(Color(0.105, 0.115, 0.12), 0.98), "OSM Asphalt Network")
	_commit_surface(sidewalk_tool, _make_material(Color(0.55, 0.53, 0.48), 0.94), "Roadside Walkways")
	_commit_surface(marking_tool, _make_material(Color(0.91, 0.82, 0.58), 0.82), "Road Markings")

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

func _append_center_dashes(
	tool: SurfaceTool, a: Vector3, b: Vector3, side: Vector3, length: float
) -> void:
	var direction := (b - a).normalized()
	var distance_along := 0.0
	while distance_along < length:
		var dash_length := minf(3.2, length - distance_along)
		if dash_length > 1.0:
			var start := a + direction * distance_along
			var finish := start + direction * dash_length
			var half_line := side * 0.075
			_append_flat_quad(
				tool,
				start - half_line + Vector3.UP * 0.018,
				start + half_line + Vector3.UP * 0.018,
				finish + half_line + Vector3.UP * 0.018,
				finish - half_line + Vector3.UP * 0.018,
				Vector3.UP
			)
		distance_along += 8.0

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
	var polygon := PackedVector2Array()
	var source_polygon: Array = building.get("polygon", [])
	for point_variant in source_polygon:
		var point: Dictionary = point_variant
		polygon.append(Vector2(float(point.get("x", 0.0)), float(point.get("y", 0.0))))
	if polygon.size() < 3:
		return

	if _signed_area(polygon) < 0.0:
		var reversed := PackedVector2Array()
		for index in range(polygon.size() - 1, -1, -1):
			reversed.append(polygon[index])
		polygon = reversed

	var roof_indices := Geometry2D.triangulate_polygon(polygon)
	if roof_indices.size() < 3:
		return

	var height := clampf(float(building.get("height", 7.5)), 3.0, 75.0)
	var building_id := int(building.get("id", 0))
	var palette: Array[Color] = [
		Color(0.76, 0.69, 0.57), Color(0.83, 0.78, 0.67),
		Color(0.70, 0.67, 0.60), Color(0.88, 0.82, 0.70),
		Color(0.72, 0.73, 0.70), Color(0.78, 0.75, 0.67)
	]
	var base_color: Color = palette[abs(building_id) % palette.size()]
	var wall_material := _make_material(base_color, 0.92)
	wall_material.cull_mode = BaseMaterial3D.CULL_DISABLED
	var glass_material := _make_material(Color(0.12, 0.25, 0.31), 0.30)
	glass_material.metallic = 0.12
	glass_material.cull_mode = BaseMaterial3D.CULL_DISABLED

	var mesh_tool := SurfaceTool.new()
	mesh_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var collision_faces := PackedVector3Array()

	# Extruded walls from each real OSM footprint edge.
	for index in range(polygon.size()):
		var p1 := polygon[index]
		var p2 := polygon[(index + 1) % polygon.size()]
		var bottom_a := Vector3(p1.x, 0.0, -p1.y)
		var bottom_b := Vector3(p2.x, 0.0, -p2.y)
		var top_a := Vector3(p1.x, height, -p1.y)
		var top_b := Vector3(p2.x, height, -p2.y)
		_append_building_triangle(mesh_tool, collision_faces, bottom_a, bottom_b, top_b)
		_append_building_triangle(mesh_tool, collision_faces, bottom_a, top_b, top_a)

	# Triangulated rooftop matching the footprint (not a rectangular placeholder).
	for index in range(0, roof_indices.size(), 3):
		var a := polygon[roof_indices[index]]
		var b := polygon[roof_indices[index + 1]]
		var c := polygon[roof_indices[index + 2]]
		_append_building_triangle(
			mesh_tool, collision_faces,
			Vector3(a.x, height, -a.y),
			Vector3(b.x, height, -b.y),
			Vector3(c.x, height, -c.y)
		)

	mesh_tool.generate_normals()
	var building_mesh := mesh_tool.commit()
	if building_mesh == null or collision_faces.size() < 9:
		return

	var body := StaticBody3D.new()
	body.name = "OSM Building %s" % building_id
	var collider := CollisionShape3D.new()
	var concave := ConcavePolygonShape3D.new()
	concave.set_faces(collision_faces)
	collider.shape = concave
	body.add_child(collider)

	var mesh_instance := MeshInstance3D.new()
	mesh_instance.mesh = building_mesh
	mesh_instance.material_override = wall_material
	body.add_child(mesh_instance)

	# A light window pattern gives the extruded footprints a readable urban scale.
	var window_tool := SurfaceTool.new()
	window_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var has_windows := false
	for index in range(polygon.size()):
		var p1 := polygon[index]
		var p2 := polygon[(index + 1) % polygon.size()]
		var edge := Vector3(p2.x - p1.x, 0.0, -(p2.y - p1.y))
		var edge_length := edge.length()
		if edge_length < 5.0:
			continue
		var direction := edge.normalized()
		var outward := Vector3(-direction.z, 0.0, direction.x)
		var columns := clampi(int(edge_length / 4.0), 1, 7)
		var floors := clampi(int((height - 1.0) / 3.2), 1, 5)
		for floor_index in range(floors):
			for column in range(columns):
				var along := edge_length * (float(column) + 0.5) / float(columns)
				var center := Vector3(p1.x, 1.55 + float(floor_index) * 3.0, -p1.y)
				center += direction * along + outward * 0.045
				var half_width := minf(0.62, edge_length / float(columns) * 0.22)
				var half_height := 0.62
				var left_bottom := center - direction * half_width - Vector3.UP * half_height
				var right_bottom := center + direction * half_width - Vector3.UP * half_height
				var right_top := center + direction * half_width + Vector3.UP * half_height
				var left_top := center - direction * half_width + Vector3.UP * half_height
				_append_flat_quad(window_tool, left_bottom, right_bottom, right_top, left_top, outward)
				has_windows = true
	if has_windows:
		var windows := MeshInstance3D.new()
		windows.name = "Facade Windows"
		windows.mesh = window_tool.commit()
		windows.material_override = glass_material
		windows.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		body.add_child(windows)

	var building_name := String(building.get("name", ""))
	var shop_kind := String(building.get("shop", ""))
	if not building_name.is_empty() or not shop_kind.is_empty():
		var center_data: Dictionary = building.get("center", {})
		var label := Label3D.new()
		label.text = building_name if not building_name.is_empty() else shop_kind
		label.position = Vector3(
			float(center_data.get("x", 0.0)),
			height + 1.0,
			-float(center_data.get("y", 0.0))
		)
		label.font_size = 22
		label.pixel_size = 0.010
		label.modulate = Color(0.12, 0.13, 0.14)
		body.add_child(label)

	add_child(body)

func _append_building_triangle(
	tool: SurfaceTool, collision_faces: PackedVector3Array,
	a: Vector3, b: Vector3, c: Vector3
) -> void:
	var normal := (b - a).cross(c - a).normalized()
	if normal.length_squared() < 0.5:
		return
	tool.set_normal(normal)
	tool.add_vertex(a)
	tool.add_vertex(b)
	tool.add_vertex(c)
	collision_faces.append(a)
	collision_faces.append(b)
	collision_faces.append(c)

func _signed_area(polygon: PackedVector2Array) -> float:
	var area := 0.0
	for index in range(polygon.size()):
		var a := polygon[index]
		var b := polygon[(index + 1) % polygon.size()]
		area += a.x * b.y - b.x * a.y
	return area * 0.5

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
	label.font_size = 48
	label.pixel_size = 0.012
	label.modulate = Color(0.12, 0.14, 0.17)
	add_child(label)

func _create_poi_markers() -> void:
	var pois: Array = _map_features.get("pois", [])
	var shown := 0
	for poi_variant in pois:
		if shown >= 60:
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
		label.font_size = 22
		label.pixel_size = 0.010
		label.modulate = Color(0.12, 0.13, 0.15)
		add_child(label)
		shown += 1

func _create_boundary() -> void:
	var boundary := MeshInstance3D.new()
	boundary.name = "250m Map Boundary"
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
	var player_spawn: Dictionary = spawn.get("player", {"x": 5.0, "y": 4.0})
	var car_spawn: Dictionary = spawn.get("car", {"x": 11.0, "y": 4.0})

	var player := CharacterBody3D.new()
	player.name = "Player"
	player.set_script(PLAYER_SCRIPT)
	player.position = Vector3(
		float(player_spawn.get("x", 5.0)),
		0.05,
		-float(player_spawn.get("y", 4.0))
	)
	add_child(player)

	var car := CharacterBody3D.new()
	car.name = "StarterCar"
	car.set_script(CAR_SCRIPT)
	car.position = Vector3(
		float(car_spawn.get("x", 11.0)),
		0.05,
		-float(car_spawn.get("y", 4.0))
	)
	add_child(car)

func _spawn_hud() -> void:
	var canvas := CanvasLayer.new()
	canvas.name = "MobileHUD"
	var hud := Control.new()
	hud.set_script(HUD_SCRIPT)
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

func _make_material(color: Color, roughness_value: float) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = roughness_value
	return material
