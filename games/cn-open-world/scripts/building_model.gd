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
	else:
		# The OSM footprint is known, but no height is available for this building.
		# Keep a low footprint pad instead of inventing a storey count.
		_height = 0.35
	_base_height = 0.0

	var has_recorded_material := (
		not String(building_data.get("overture_facade_color", "")).is_empty()
		or not String(building_data.get("overture_facade_material", "")).is_empty()
		or not String((building_data.get("tags", {}) as Dictionary).get("building:colour", "")).is_empty()
		or not String((building_data.get("tags", {}) as Dictionary).get("building:material", "")).is_empty()
	)
	if _height_verified or use_measured_parts or has_recorded_material:
		_base_color = _choose_wall_color()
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

	if collision_faces.size() >= 9:
		var collision := CollisionShape3D.new()
		var shape := ConcavePolygonShape3D.new()
		shape.set_faces(collision_faces)
		collision.shape = shape
		add_child(collision)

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
