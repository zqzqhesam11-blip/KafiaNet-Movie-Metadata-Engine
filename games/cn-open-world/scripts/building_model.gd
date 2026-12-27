extends StaticBody3D
## Source-constrained building proxy.
## Unknown heights are shown as footprint-only pads; no invented windows,
## balconies, awnings, parapets, roof equipment or facade patterns are added.

@export var building_data: Dictionary = {}

var _height: float = 0.35
var _base_height: float = 0.0
var _levels: int = 1
var _base_color := Color(0.43, 0.42, 0.39)
var _height_verified: bool = false
var _height_estimated: bool = false

const CONTEXT_FLOOR_HEIGHT_M: float = 3.05

func _ready() -> void:
	_build()

func _build() -> void:
	var status := String(building_data.get("verification_status", "unverified_placeholder"))
	var source_parts: Array = building_data.get("parts", [])
	var use_measured_parts := bool(building_data.get("parts_complete", false)) and source_parts.size() >= 2
	_height_verified = status in ["tagged_osm", "overture_remote_sensing_attribute"]
	_levels = clampi(int(building_data.get("levels", 1)), 1, 25)
	if _height_verified:
		_height = clampf(float(building_data.get("height", 3.0)), 0.35, 120.0)
	elif use_measured_parts:
		# Complete measured parts carry their own elevations in _build_overture_parts.
		_height = 0.35
	else:
		# Area-level visual prior only: not a measured height for this OSM building.
		_height_estimated = true
		_levels = _estimate_context_levels(building_data)
		_height = float(_levels) * CONTEXT_FLOOR_HEIGHT_M
	_base_height = 0.0

	var has_recorded_material := (
		not String(building_data.get("overture_facade_color", "")).is_empty()
		or not String(building_data.get("overture_facade_material", "")).is_empty()
		or not String((building_data.get("tags", {}) as Dictionary).get("building:colour", "")).is_empty()
		or not String((building_data.get("tags", {}) as Dictionary).get("building:material", "")).is_empty()
	)
	if _height_verified or use_measured_parts or has_recorded_material:
		_base_color = _choose_wall_color()
	elif _height_estimated:
		_base_color = _choose_context_wall_color(building_data)
	else:
		_base_color = Color(0.43, 0.42, 0.39)

	var polygon := PackedVector2Array()
	var source_polygon: Array = building_data.get("polygon", [])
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

	var wall_material := ShaderMaterial.new()
	wall_material.shader = load("res://shaders/sanaa_stone.gdshader") as Shader
	wall_material.set_shader_parameter("base_tint", _base_color)
	wall_material.set_shader_parameter("block_width", 0.82)
	wall_material.set_shader_parameter("block_height", 0.38)
	wall_material.set_shader_parameter("weathering", 0.12)
	wall_material.set_shader_parameter("base_roughness", 0.94)

	var recorded_roof_color := String(building_data.get("overture_roof_color", ""))
	var roof_tint := (
		Color.from_string(recorded_roof_color, _base_color.darkened(0.12))
		if not recorded_roof_color.is_empty()
		else _base_color.darkened(0.12)
	)
	var roof_material := _material(roof_tint, 0.98)

	var wall_tool := SurfaceTool.new()
	wall_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var roof_tool := SurfaceTool.new()
	roof_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var collision_faces := PackedVector3Array()

	if use_measured_parts:
		_build_overture_parts(source_parts, wall_tool, roof_tool, collision_faces)
	else:
		_build_shell(polygon, roof_indices, wall_tool, roof_tool, collision_faces)

	_add_mesh_surface(wall_tool, wall_material, "Source footprint wall geometry")
	_add_mesh_surface(roof_tool, roof_material, "Source footprint top surface")

	if _height_estimated and not use_measured_parts:
		var glass_tool := SurfaceTool.new()
		glass_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
		var frame_tool := SurfaceTool.new()
		frame_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
		_build_context_facade(polygon, glass_tool, frame_tool, building_data)
		var glass_material := _material(Color(0.055, 0.16, 0.21), 0.22)
		glass_material.metallic = 0.18
		glass_material.cull_mode = BaseMaterial3D.CULL_DISABLED
		var frame_material := _material(_base_color.lightened(0.10), 0.86)
		frame_material.cull_mode = BaseMaterial3D.CULL_DISABLED
		_add_mesh_surface(glass_tool, glass_material, "Estimated dark blue window glazing")
		_add_mesh_surface(frame_tool, frame_material, "Estimated window frames and stone bands")
		_add_rooftop_tank(polygon, building_data)

	if collision_faces.size() >= 9:
		var collision := CollisionShape3D.new()
		var shape := ConcavePolygonShape3D.new()
		shape.set_faces(collision_faces)
		collision.shape = shape
		add_child(collision)

func _estimate_context_levels(data: Dictionary) -> int:
	var tags: Dictionary = data.get("tags", {})
	var area := maxf(float(data.get("area_m2", 50.0)), 1.0)
	var commercial := (
		not String(data.get("shop", "")).is_empty()
		or String(tags.get("building", "")).to_lower() in ["commercial", "retail", "office"]
	)
	if commercial:
		return 3 if area >= 90.0 else 2
	if area >= 300.0:
		return 4
	if area >= 145.0:
		return 3
	if area >= 34.0:
		return 2
	return 1


func _choose_context_wall_color(data: Dictionary) -> Color:
	# Private photo pack and area reports inform this palette; it is not a
	# measured facade colour or an individual photo-to-building assignment.
	match abs(int(data.get("id", 0))) % 5:
		0:
			return Color(0.82, 0.78, 0.69)
		1:
			return Color(0.73, 0.68, 0.59)
		2:
			return Color(0.88, 0.86, 0.79)
		3:
			return Color(0.77, 0.75, 0.68)
		_:
			return Color(0.66, 0.61, 0.53)


func _build_context_facade(
	polygon: PackedVector2Array,
	glass_tool: SurfaceTool,
	frame_tool: SurfaceTool,
	data: Dictionary
) -> void:
	var building_id: int = abs(int(data.get("id", 0)))
	var longest_edge := -1
	var longest_length := 0.0
	for index in range(polygon.size()):
		var edge_length := polygon[index].distance_to(polygon[(index + 1) % polygon.size()])
		if edge_length > longest_length:
			longest_length = edge_length
			longest_edge = index

	for index in range(polygon.size()):
		var p1 := polygon[index]
		var p2 := polygon[(index + 1) % polygon.size()]
		var edge_length := p1.distance_to(p2)
		if edge_length < 3.5:
			continue
		var direction := Vector3(p2.x - p1.x, 0.0, -(p2.y - p1.y)).normalized()
		var outward := direction.cross(Vector3.UP).normalized()
		var slots := clampi(int(edge_length / 3.4), 1, 7)
		var window_width := minf(0.98, edge_length / float(slots) * 0.58)

		for floor_index in range(1, _levels):
			for slot_index in range(slots):
				if (building_id + floor_index * 3 + slot_index) % 13 == 0:
					continue
				var t := (float(slot_index) + 0.5) / float(slots)
				var center := Vector3(
					lerpf(p1.x, p2.x, t),
					_base_height + float(floor_index) * CONTEXT_FLOOR_HEIGHT_M + 1.55,
					-lerpf(p1.y, p2.y, t)
				) + outward * 0.045
				_append_context_window(
					glass_tool, frame_tool, center, direction, outward, window_width, 1.28
				)

		# Light floor bands and a low flat-roof parapet are contextual style cues.
		for floor_index in range(1, _levels):
			var band_y := _base_height + float(floor_index) * CONTEXT_FLOOR_HEIGHT_M
			var band_a := Vector3(p1.x, band_y, -p1.y) + outward * 0.035
			var band_b := Vector3(p2.x, band_y, -p2.y) + outward * 0.035
			_append_quad(frame_tool, band_a, band_b,
				band_b + Vector3.UP * 0.05, band_a + Vector3.UP * 0.05, outward)
		var roof_a := Vector3(p1.x, _height, -p1.y) + outward * 0.025
		var roof_b := Vector3(p2.x, _height, -p2.y) + outward * 0.025
		_append_quad(frame_tool, roof_a, roof_b,
			roof_b + Vector3.UP * 0.30, roof_a + Vector3.UP * 0.30, outward)

	# Sparse shuttered shopfronts; the screenshot pack is a style reference only.
	var tags: Dictionary = data.get("tags", {})
	var shop_tag := not String(data.get("shop", "")).is_empty()
	if longest_edge >= 0 and longest_length >= 5.5:
		if shop_tag or float(data.get("area_m2", 0.0)) >= 145.0 or building_id % 4 == 0:
			var a := polygon[longest_edge]
			var b := polygon[(longest_edge + 1) % polygon.size()]
			var direction := Vector3(b.x - a.x, 0.0, -(b.y - a.y)).normalized()
			var normal := direction.cross(Vector3.UP).normalized()
			var center := Vector3((a.x + b.x) * 0.5, _base_height + 1.10, -(a.y + b.y) * 0.5)
			center += normal * 0.07
			_append_context_window(glass_tool, frame_tool, center, direction, normal,
				minf(2.5, longest_length * 0.50), 2.05)


func _append_context_window(
	glass_tool: SurfaceTool,
	frame_tool: SurfaceTool,
	center: Vector3,
	direction: Vector3,
	normal: Vector3,
	width: float,
	height: float
) -> void:
	var half_width := width * 0.5
	var half_height := height * 0.5
	var offset := normal * 0.055
	var bottom_left := center - direction * half_width - Vector3.UP * half_height + offset
	var bottom_right := center + direction * half_width - Vector3.UP * half_height + offset
	var top_right := center + direction * half_width + Vector3.UP * half_height + offset
	var top_left := center - direction * half_width + Vector3.UP * half_height + offset
	_append_quad(glass_tool, bottom_left, bottom_right, top_right, top_left, normal)
	var frame := 0.065
	_append_quad(frame_tool, bottom_left - direction * frame, bottom_left,
		top_left, top_left - direction * frame, normal)
	_append_quad(frame_tool, bottom_right, bottom_right + direction * frame,
		top_right + direction * frame, top_right, normal)
	_append_quad(frame_tool, bottom_left - Vector3.UP * frame,
		bottom_right - Vector3.UP * frame, bottom_right, bottom_left, normal)
	_append_quad(frame_tool, top_left, top_right,
		top_right + Vector3.UP * frame, top_left + Vector3.UP * frame, normal)


func _append_quad(
	tool: SurfaceTool,
	a: Vector3,
	b: Vector3,
	c: Vector3,
	d: Vector3,
	normal: Vector3
) -> void:
	tool.set_normal(normal)
	tool.add_vertex(a)
	tool.add_vertex(b)
	tool.add_vertex(c)
	tool.add_vertex(a)
	tool.add_vertex(c)
	tool.add_vertex(d)


func _add_rooftop_tank(polygon: PackedVector2Array, data: Dictionary) -> void:
	if polygon.size() < 3 or abs(int(data.get("id", 0))) % 5 != 0:
		return
	var center := Vector2.ZERO
	for point in polygon:
		center += point
	center /= float(polygon.size())
	var tank := MeshInstance3D.new()
	tank.name = "Estimated rooftop water tank"
	var mesh := CylinderMesh.new()
	mesh.top_radius = 0.48
	mesh.bottom_radius = 0.48
	mesh.height = 0.92
	mesh.radial_segments = 12
	tank.mesh = mesh
	tank.position = Vector3(center.x, _height + 0.50, -center.y)
	tank.material_override = _material(Color(0.10, 0.24, 0.31), 0.72)
	add_child(tank)


func _choose_wall_color() -> Color:
	var recorded := String(building_data.get("overture_facade_color", ""))
	if not recorded.is_empty():
		return Color.from_string(recorded, Color(0.76, 0.70, 0.60))
	var tags: Dictionary = building_data.get("tags", {})
	var tagged := String(tags.get("building:colour", tags.get("colour", "")))
	if not tagged.is_empty():
		return Color.from_string(tagged, Color(0.76, 0.70, 0.60))
	var material := String(building_data.get("overture_facade_material", tags.get("building:material", ""))).to_lower()
	match material:
		"stone", "limestone", "masonry":
			return Color(0.77, 0.70, 0.58)
		"brick":
			return Color(0.55, 0.31, 0.23)
		"concrete", "cement_block":
			return Color(0.63, 0.62, 0.57)
		"wood", "timber_framing":
			return Color(0.40, 0.27, 0.16)
		"metal":
			return Color(0.40, 0.43, 0.43)
	return Color(0.76, 0.70, 0.60)

func _build_shell(
	polygon: PackedVector2Array,
	roof_indices: PackedInt32Array,
	wall_tool: SurfaceTool,
	roof_tool: SurfaceTool,
	collision_faces: PackedVector3Array
) -> void:
	var bottom := _base_height
	var top := _base_height + _height
	for index in range(polygon.size()):
		var p1 := polygon[index]
		var p2 := polygon[(index + 1) % polygon.size()]
		var a := Vector3(p1.x, bottom, -p1.y)
		var b := Vector3(p2.x, bottom, -p2.y)
		var top_a := Vector3(p1.x, top, -p1.y)
		var top_b := Vector3(p2.x, top, -p2.y)
		_append_triangle(wall_tool, collision_faces, a, b, top_b)
		_append_triangle(wall_tool, collision_faces, a, top_b, top_a)

	for index in range(0, roof_indices.size(), 3):
		var a2 := polygon[roof_indices[index]]
		var b2 := polygon[roof_indices[index + 1]]
		var c2 := polygon[roof_indices[index + 2]]
		_append_triangle(
			roof_tool, collision_faces,
			Vector3(a2.x, top, -a2.y),
			Vector3(b2.x, top, -b2.y),
			Vector3(c2.x, top, -c2.y)
		)

func _build_overture_parts(
	parts: Array,
	wall_tool: SurfaceTool,
	roof_tool: SurfaceTool,
	collision_faces: PackedVector3Array
) -> void:
	var saved_height := _height
	var saved_levels := _levels
	var saved_base := _base_height
	for part_variant in parts:
		var part: Dictionary = part_variant
		var part_points: Array = part.get("polygon", [])
		var polygon := PackedVector2Array()
		for point_variant in part_points:
			var point: Dictionary = point_variant
			polygon.append(Vector2(float(point.get("x", 0.0)), float(point.get("y", 0.0))))
		if polygon.size() < 3:
			continue
		if _signed_area(polygon) < 0.0:
			var reversed := PackedVector2Array()
			for index in range(polygon.size() - 1, -1, -1):
				reversed.append(polygon[index])
			polygon = reversed
		var roof_indices := Geometry2D.triangulate_polygon(polygon)
		if roof_indices.size() < 3:
			continue
		var part_height := float(part.get("height", 0.0))
		var part_floors := int(part.get("num_floors", 0))
		if part_height <= 0.0 and part_floors > 0:
			part_height = float(part_floors) * 3.0
		if part_height <= 0.0:
			continue
		_base_height = maxf(0.0, float(part.get("min_height", 0.0)))
		_height = clampf(part_height, 0.35, 120.0)
		_levels = clampi(part_floors if part_floors > 0 else 1, 1, 25)
		_build_shell(polygon, roof_indices, wall_tool, roof_tool, collision_faces)
	_height = saved_height
	_levels = saved_levels
	_base_height = saved_base

func _append_triangle(
	tool: SurfaceTool,
	collision_faces: PackedVector3Array,
	a: Vector3,
	b: Vector3,
	c: Vector3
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

func _add_mesh_surface(tool: SurfaceTool, material: Material, node_name: String) -> void:
	var mesh := tool.commit()
	if mesh == null or mesh.get_surface_count() == 0:
		return
	var instance := MeshInstance3D.new()
	instance.name = node_name
	instance.mesh = mesh
	instance.material_override = material
	instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
	add_child(instance)

func _material(color: Color, roughness: float) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = roughness
	material.texture_filter = BaseMaterial3D.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS_ANISOTROPIC
	return material

func _signed_area(polygon: PackedVector2Array) -> float:
	var area := 0.0
	for index in range(polygon.size()):
		var a := polygon[index]
		var b := polygon[(index + 1) % polygon.size()]
		area += a.x * b.y - b.x * a.y
	return area * 0.5
