extends StaticBody3D
## Detailed Sana'a/Al-Sunainah architecture generated over the real OSM footprint.

@export var building_data: Dictionary = {}

var _id: int = 0
var _levels: int = 3
var _height: float = 9.6
var _style: String = "stone"
var _base_color := Color(0.78, 0.72, 0.62)
var _glass_color := Color(0.035, 0.075, 0.105)

func _ready() -> void:
	_build()

func _build() -> void:
	_id = int(building_data.get("id", 0))
	_levels = clampi(int(building_data.get("levels", 3)), 1, 9)
	_height = clampf(float(building_data.get("height", float(_levels) * 3.1)), 3.2, 34.0)
	_style = _choose_style()
	_base_color = _choose_wall_color()
	_glass_color = Color(0.045, 0.095, 0.13) if (_id % 4 != 0) else Color(0.10, 0.16, 0.18)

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
	wall_material.set_shader_parameter("block_width", 0.82 if _style != "unfinished" else 1.05)
	wall_material.set_shader_parameter("block_height", 0.38 if _style != "unfinished" else 0.50)
	wall_material.set_shader_parameter("weathering", 0.20 if _style == "unfinished" else 0.12)
	wall_material.set_shader_parameter("base_roughness", 0.94 if _style == "unfinished" else 0.87)
	var trim_material := _material(_base_color.lightened(0.13), 0.82)
	var dark_material := _material(Color(0.105, 0.12, 0.125), 0.78)
	var glass_material := _material(_glass_color, 0.14)
	glass_material.metallic = 0.22
	glass_material.specular = 0.88
	glass_material.emission_enabled = true
	glass_material.emission = Color(0.008, 0.018, 0.025)
	var metal_material := _material(Color(0.22, 0.245, 0.25), 0.42)
	metal_material.metallic = 0.62
	var roof_material := _material(_base_color.darkened(0.12), 0.98)
	var accent_material := _material(_choose_accent_color(), 0.58)
	accent_material.metallic = 0.12

	var wall_tool := SurfaceTool.new()
	wall_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var trim_tool := SurfaceTool.new()
	trim_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var glass_tool := SurfaceTool.new()
	glass_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var metal_tool := SurfaceTool.new()
	metal_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var accent_tool := SurfaceTool.new()
	accent_tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var collision_faces := PackedVector3Array()

	_build_shell(polygon, roof_indices, wall_tool, collision_faces)
	_build_facades(polygon, trim_tool, glass_tool, metal_tool, accent_tool)
	_build_roof_parapet(polygon, trim_tool, collision_faces)
	_add_mesh_surface(wall_tool, wall_material, "Stone and Concrete Shell")
	_add_mesh_surface(trim_tool, trim_material, "Mouldings, Frames and Balconies")
	_add_mesh_surface(glass_tool, glass_material, "Recessed Windows and Storefronts")
	_add_mesh_surface(metal_tool, metal_material, "Metalwork and Shutters")
	_add_mesh_surface(accent_tool, accent_material, "Storefront Signs and Sun Awnings")

	if collision_faces.size() >= 9:
		var collision := CollisionShape3D.new()
		var shape := ConcavePolygonShape3D.new()
		shape.set_faces(collision_faces)
		collision.shape = shape
		add_child(collision)

	_add_rooftop_equipment(roof_material, metal_material)
	_add_landmark_sign()

func _choose_style() -> String:
	var poi: Dictionary = building_data.get("poi", {})
	var kind := String(poi.get("kind", ""))
	if kind in ["mall", "convenience", "bakery", "restaurant", "fast_food", "pharmacy", "mobile_phone", "bureau_de_change", "internet_cafe", "fuel", "photo", "dentist"] or not String(building_data.get("shop", "")).is_empty():
		return "commercial"
	if kind == "university" or kind == "school":
		return "institutional"
	if kind == "hospital" or kind == "clinic":
		return "medical"
	if kind == "hotel":
		return "hotel"
	var area := float(building_data.get("area_m2", 90.0))
	if area > 270.0:
		return "corner_tower" if _id % 3 == 0 else "stone"
	if _id % 7 == 0:
		return "unfinished"
	if _id % 5 == 0:
		return "ornate"
	return "stone"

func _choose_accent_color() -> Color:
	var palette: Array[Color] = [
		Color(0.34, 0.12, 0.075), Color(0.10, 0.22, 0.20),
		Color(0.12, 0.19, 0.31), Color(0.46, 0.27, 0.10),
		Color(0.31, 0.17, 0.14)
	]
	return palette[posmod(_id, palette.size())]

func _choose_wall_color() -> Color:
	var palette: Array[Color] = [
		Color(0.80, 0.75, 0.66),
		Color(0.75, 0.69, 0.58),
		Color(0.86, 0.82, 0.73),
		Color(0.69, 0.65, 0.57),
		Color(0.82, 0.78, 0.69),
		Color(0.73, 0.72, 0.67),
		Color(0.90, 0.85, 0.75)
	]
	if _style == "unfinished":
		return Color(0.59, 0.57, 0.52) if _id % 2 == 0 else Color(0.67, 0.62, 0.54)
	if _style == "commercial" or _style == "institutional":
		return Color(0.87, 0.82, 0.72)
	return palette[posmod(_id, palette.size())]

func _build_shell(
	polygon: PackedVector2Array,
	roof_indices: PackedInt32Array,
	tool: SurfaceTool,
	collision_faces: PackedVector3Array
) -> void:
	for index in range(polygon.size()):
		var p1 := polygon[index]
		var p2 := polygon[(index + 1) % polygon.size()]
		var a := Vector3(p1.x, 0.0, -p1.y)
		var b := Vector3(p2.x, 0.0, -p2.y)
		var top_a := Vector3(p1.x, _height, -p1.y)
		var top_b := Vector3(p2.x, _height, -p2.y)
		_append_triangle(tool, collision_faces, a, b, top_b)
		_append_triangle(tool, collision_faces, a, top_b, top_a)

	for index in range(0, roof_indices.size(), 3):
		var a2 := polygon[roof_indices[index]]
		var b2 := polygon[roof_indices[index + 1]]
		var c2 := polygon[roof_indices[index + 2]]
		_append_triangle(
			tool, collision_faces,
			Vector3(a2.x, _height, -a2.y),
			Vector3(b2.x, _height, -b2.y),
			Vector3(c2.x, _height, -c2.y)
		)

func _build_facades(
	polygon: PackedVector2Array,
	trim: SurfaceTool,
	glass: SurfaceTool,
	metal: SurfaceTool,
	accent: SurfaceTool
) -> void:
	var floor_height := _height / float(_levels)
	var is_shop := _style in ["commercial", "medical", "hotel"] or not String(building_data.get("shop", "")).is_empty()

	for edge_index in range(polygon.size()):
		var p1 := polygon[edge_index]
		var p2 := polygon[(edge_index + 1) % polygon.size()]
		var edge := Vector3(p2.x - p1.x, 0.0, -(p2.y - p1.y))
		var edge_length := edge.length()
		if edge_length < 2.6:
			continue
		var direction := edge.normalized()
		var outward := Vector3(-direction.z, 0.0, direction.x)
		_add_corner_pilaster(trim, p1, _height, outward, direction)

		_append_quad(
			trim,
			Vector3(p1.x, 0.42, -p1.y),
			Vector3(p2.x, 0.42, -p2.y),
			Vector3(p2.x, 0.63, -p2.y),
			Vector3(p1.x, 0.63, -p1.y),
			outward
		)
		for floor_index in range(1, _levels):
			var belt_y := float(floor_index) * floor_height
			_append_quad(
				trim,
				Vector3(p1.x, belt_y - 0.10, -p1.y) + outward * 0.025,
				Vector3(p2.x, belt_y - 0.10, -p2.y) + outward * 0.025,
				Vector3(p2.x, belt_y + 0.075, -p2.y) + outward * 0.025,
				Vector3(p1.x, belt_y + 0.075, -p1.y) + outward * 0.025,
				outward
			)

		var columns := clampi(int(edge_length / 3.45), 1, 9)
		var spacing := edge_length / float(columns)
		for floor_index in range(_levels):
			var floor_bottom := float(floor_index) * floor_height
			var is_ground_floor := floor_index == 0
			var window_height := minf(1.85, floor_height * (0.60 if is_ground_floor else 0.58))
			var window_y := floor_bottom + (floor_height * 0.50)
			if is_ground_floor:
				window_y = maxf(1.32, floor_height * 0.52)
				window_height = minf(2.1, floor_height * 0.72)
			if _style == "unfinished":
				window_height *= 0.78

			for column in range(columns):
				var along := spacing * (float(column) + 0.5)
				var center := Vector3(p1.x, window_y, -p1.y) + direction * along
				var width := minf(1.48, spacing * 0.60)
				if is_ground_floor and is_shop:
					width = minf(spacing * 0.82, 2.55)
				var arch := _style in ["ornate", "stone", "institutional"] and not is_ground_floor and (_id + floor_index + column) % 3 == 0
				var balcony := not is_ground_floor and _levels >= 3 and (_id + floor_index * 3 + column) % 4 == 0
				if _style == "commercial" and floor_index > 0:
					balcony = (_id + column) % 5 == 0
				_add_window(trim, glass, metal, accent, center, direction, outward, width, window_height, arch, balcony, is_ground_floor and is_shop)

				if column == 0:
					var pier_center := Vector3(p1.x, window_y, -p1.y) + direction * (spacing * 0.08)
					_append_quad(
						trim,
						pier_center - direction * 0.055 - Vector3.UP * (window_height * 0.63),
						pier_center + direction * 0.055 - Vector3.UP * (window_height * 0.63),
						pier_center + direction * 0.055 + Vector3.UP * (window_height * 0.63),
						pier_center - direction * 0.055 + Vector3.UP * (window_height * 0.63),
						outward
					)

		var top_a := Vector3(p1.x, _height - 0.10, -p1.y) + outward * 0.04
		var top_b := Vector3(p2.x, _height - 0.10, -p2.y) + outward * 0.04
		_append_quad(trim, top_a, top_b, top_b + Vector3.UP * 0.20, top_a + Vector3.UP * 0.20, outward)

func _add_window(
	trim: SurfaceTool,
	glass: SurfaceTool,
	metal: SurfaceTool,
	accent: SurfaceTool,
	center: Vector3,
	direction: Vector3,
	outward: Vector3,
	width: float,
	height: float,
	arched: bool,
	balcony: bool,
	shop_front: bool
) -> void:
	var half_width := width * 0.5
	var half_height := height * 0.5
	var inset := outward * 0.075
	var left_bottom := center - direction * half_width - Vector3.UP * half_height
	var right_bottom := center + direction * half_width - Vector3.UP * half_height
	var right_top := center + direction * half_width + Vector3.UP * half_height
	var left_top := center - direction * half_width + Vector3.UP * half_height
	_append_quad(glass, left_bottom + inset, right_bottom + inset, right_top + inset, left_top + inset, outward)

	var frame := 0.105 if not shop_front else 0.13
	_append_quad(trim, left_bottom - direction * frame - Vector3.UP * frame, left_bottom + direction * frame - Vector3.UP * frame, left_top + direction * frame + Vector3.UP * frame, left_top - direction * frame + Vector3.UP * frame, outward)
	_append_quad(trim, right_bottom - direction * frame - Vector3.UP * frame, right_bottom + direction * frame - Vector3.UP * frame, right_top + direction * frame + Vector3.UP * frame, right_top - direction * frame + Vector3.UP * frame, outward)
	_append_quad(trim, left_top - Vector3.UP * frame, right_top - Vector3.UP * frame, right_top + Vector3.UP * frame, left_top + Vector3.UP * frame, outward)
	_append_quad(trim, left_bottom - Vector3.UP * (frame * 1.15), right_bottom - Vector3.UP * (frame * 1.15), right_bottom + Vector3.UP * frame * 0.15, left_bottom + Vector3.UP * frame * 0.15, outward)

	_append_quad(
		trim,
		center - direction * 0.035 - Vector3.UP * half_height * 0.90 + inset,
		center + direction * 0.035 - Vector3.UP * half_height * 0.90 + inset,
		center + direction * 0.035 + Vector3.UP * half_height * 0.90 + inset,
		center - direction * 0.035 + Vector3.UP * half_height * 0.90 + inset,
		outward
	)
	_append_quad(
		trim,
		center - direction * half_width * 0.88 + Vector3.UP * 0.02 + inset,
		center + direction * half_width * 0.88 + Vector3.UP * 0.02 + inset,
		center + direction * half_width * 0.88 - Vector3.UP * 0.08 + inset,
		center - direction * half_width * 0.88 - Vector3.UP * 0.08 + inset,
		outward
	)

	if arched:
		_add_arch_stones(trim, center, direction, outward, half_width, half_height, frame)

	if shop_front:
		for slat in range(1, 7):
			var y := -half_height + float(slat) * height / 7.0
			var a := center - direction * (half_width * 0.88) + Vector3.UP * y + inset * 1.12
			var b := center + direction * (half_width * 0.88) + Vector3.UP * y + inset * 1.12
			_append_quad(metal, a, b, b + Vector3.UP * 0.025, a + Vector3.UP * 0.025, outward)

	if shop_front:
		var sign_left := center - direction * (half_width + 0.10) + Vector3.UP * (half_height + 0.18) + inset * 1.65
		var sign_right := center + direction * (half_width + 0.10) + Vector3.UP * (half_height + 0.18) + inset * 1.65
		_append_quad(accent, sign_left - Vector3.UP * 0.15, sign_right - Vector3.UP * 0.15, sign_right + Vector3.UP * 0.18, sign_left + Vector3.UP * 0.18, outward)
		var awning_left := center - direction * (half_width + 0.12) + Vector3.UP * (half_height + 0.02)
		var awning_right := center + direction * (half_width + 0.12) + Vector3.UP * (half_height + 0.02)
		_append_quad(accent, awning_left, awning_right, awning_right + outward * 0.38 - Vector3.UP * 0.10, awning_left + outward * 0.38 - Vector3.UP * 0.10, Vector3.UP)
		for support_x in [-0.78, 0.78]:
			var support: Vector3 = center + direction * (float(support_x) * half_width) + outward * 0.34
			_append_quad(metal, support - direction * 0.025, support + direction * 0.025, support + direction * 0.025 - Vector3.UP * 0.36, support - direction * 0.025 - Vector3.UP * 0.36, outward)

	if balcony:
		_add_balcony(trim, metal, center, direction, outward, width, half_height)

func _add_arch_stones(
	tool: SurfaceTool,
	center: Vector3,
	direction: Vector3,
	outward: Vector3,
	half_width: float,
	half_height: float,
	frame: float
) -> void:
	var segments := 8
	for segment in range(segments):
		var a0 := PI * float(segment) / float(segments)
		var a1 := PI * float(segment + 1) / float(segments)
		var inner0 := center + direction * cos(a0) * half_width + Vector3.UP * (half_height * 0.67 + sin(a0) * half_width)
		var inner1 := center + direction * cos(a1) * half_width + Vector3.UP * (half_height * 0.67 + sin(a1) * half_width)
		var outer0 := center + direction * cos(a0) * (half_width + frame * 1.6) + Vector3.UP * (half_height * 0.67 + sin(a0) * (half_width + frame * 1.6))
		var outer1 := center + direction * cos(a1) * (half_width + frame * 1.6) + Vector3.UP * (half_height * 0.67 + sin(a1) * (half_width + frame * 1.6))
		_append_quad(tool, inner0 + outward * 0.018, inner1 + outward * 0.018, outer1 + outward * 0.018, outer0 + outward * 0.018, outward)

func _add_balcony(
	trim: SurfaceTool,
	metal: SurfaceTool,
	center: Vector3,
	direction: Vector3,
	outward: Vector3,
	width: float,
	half_height: float
) -> void:
	var base_y := center.y - half_height - 0.14
	var half := width * 0.62
	var back_left := center - direction * half + outward * 0.06 + Vector3.UP * base_y
	var back_right := center + direction * half + outward * 0.06 + Vector3.UP * base_y
	var front_left := center - direction * half + outward * 0.72 + Vector3.UP * base_y
	var front_right := center + direction * half + outward * 0.72 + Vector3.UP * base_y
	_append_quad(trim, back_left, front_left, front_right, back_right, Vector3.UP)
	_append_quad(trim, front_left, front_right, front_right - Vector3.UP * 0.14, front_left - Vector3.UP * 0.14, outward)
	var rail_bottom := front_left + Vector3.UP * 0.08
	var rail_top := rail_bottom + Vector3.UP * 0.92
	_append_quad(metal, rail_bottom, front_right + Vector3.UP * 0.08, front_right + Vector3.UP * 1.0, rail_top, outward)
	_append_quad(metal, rail_top, front_right + Vector3.UP * 1.0, front_right + Vector3.UP * 1.09, rail_top + Vector3.UP * 0.09, outward)
	for post in range(1, 5):
		var t := float(post) / 5.0
		var point := rail_bottom.lerp(front_right + Vector3.UP * 0.08, t)
		_append_quad(metal, point - direction * 0.025, point + direction * 0.025, point + direction * 0.025 + Vector3.UP * 0.9, point - direction * 0.025 + Vector3.UP * 0.9, outward)

func _add_corner_pilaster(
	tool: SurfaceTool,
	point: Vector2,
	height: float,
	outward: Vector3,
	direction: Vector3
) -> void:
	var base := Vector3(point.x, 0.65, -point.y)
	var top := Vector3(point.x, height - 0.18, -point.y)
	var offset := outward * 0.075
	var half := 0.12
	_append_quad(tool, base - direction * half + offset, base + direction * half + offset, top + direction * half + offset, top - direction * half + offset, outward)

func _build_roof_parapet(
	polygon: PackedVector2Array,
	trim: SurfaceTool,
	collision_faces: PackedVector3Array
) -> void:
	if _height < 5.5:
		return
	for index in range(polygon.size()):
		var a2 := polygon[index]
		var b2 := polygon[(index + 1) % polygon.size()]
		var a := Vector3(a2.x, _height, -a2.y)
		var b := Vector3(b2.x, _height, -b2.y)
		var top_a := a + Vector3.UP * 0.92
		var top_b := b + Vector3.UP * 0.92
		var normal := (b - a).cross(Vector3.UP).normalized()
		_append_quad(trim, a, b, top_b, top_a, normal)
		_append_quad(trim, top_a, top_b, top_b + Vector3.UP * 0.10, top_a + Vector3.UP * 0.10, normal)

func _add_rooftop_equipment(roof_material: Material, metal_material: Material) -> void:
	var area_m2 := float(building_data.get("area_m2", 90.0))
	if _levels < 3 and area_m2 < 65.0:
		return
	var center_data: Dictionary = building_data.get("center", {})
	var center := Vector2(float(center_data.get("x", 0.0)), float(center_data.get("y", 0.0)))
	var roof_y := _height + 0.94
	if _levels >= 3:
		var stair_head := MeshInstance3D.new()
		var stair_mesh := BoxMesh.new()
		stair_mesh.size = Vector3(2.8, 1.8, 2.4)
		stair_head.mesh = stair_mesh
		stair_head.position = Vector3(center.x - 1.6, roof_y + 0.9, -center.y + 1.1)
		stair_head.material_override = roof_material
		stair_head.visibility_range_end = 150.0
		stair_head.visibility_range_end_margin = 18.0
		stair_head.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
		add_child(stair_head)

	if area_m2 >= 90.0 and _id % 3 != 1:
		var tank := MeshInstance3D.new()
		var tank_mesh := CylinderMesh.new()
		tank_mesh.top_radius = 0.58
		tank_mesh.bottom_radius = 0.62
		tank_mesh.height = 1.35
		tank.mesh = tank_mesh
		tank.position = Vector3(center.x + 1.3, roof_y + 0.68, -center.y - 1.0)
		tank.material_override = metal_material
		tank.visibility_range_end = 155.0
		tank.visibility_range_end_margin = 18.0
		tank.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
		add_child(tank)
		for support_x in [-0.38, 0.38]:
			for support_z in [-0.38, 0.38]:
				var support := MeshInstance3D.new()
				var support_mesh := BoxMesh.new()
				support_mesh.size = Vector3(0.09, 0.46, 0.09)
				support.mesh = support_mesh
				support.position = tank.position + Vector3(support_x, -0.92, support_z)
				support.material_override = metal_material
				support.visibility_range_end = 155.0
				support.visibility_range_end_margin = 18.0
				support.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
				add_child(support)
		var tank_cap := MeshInstance3D.new()
		var cap_mesh := CylinderMesh.new()
		cap_mesh.top_radius = 0.42
		cap_mesh.bottom_radius = 0.58
		cap_mesh.height = 0.13
		tank_cap.mesh = cap_mesh
		tank_cap.position = tank.position + Vector3.UP * 0.72
		tank_cap.material_override = roof_material
		add_child(tank_cap)

	if area_m2 >= 150.0 and _id % 4 == 0:
		var solar_panel := MeshInstance3D.new()
		var panel_mesh := BoxMesh.new()
		panel_mesh.size = Vector3(1.6, 0.08, 0.9)
		solar_panel.mesh = panel_mesh
		solar_panel.position = Vector3(center.x + 2.2, roof_y + 0.28, -center.y + 1.5)
		solar_panel.rotation_degrees.x = -18.0
		solar_panel.material_override = _material(Color(0.055, 0.105, 0.16), 0.22)
		solar_panel.visibility_range_end = 150.0
		solar_panel.visibility_range_end_margin = 18.0
		solar_panel.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
		add_child(solar_panel)
		var cell_material := _material(Color(0.25, 0.37, 0.43), 0.30)
		cell_material.metallic = 0.55
		for cell_x in range(1, 5):
			var divider := MeshInstance3D.new()
			var divider_mesh := BoxMesh.new()
			divider_mesh.size = Vector3(0.018, 0.018, 0.82)
			divider.mesh = divider_mesh
			divider.position = solar_panel.position + Vector3(-0.8 + float(cell_x) * 0.32, 0.052, 0.0)
			divider.rotation = solar_panel.rotation
			divider.material_override = cell_material
			divider.visibility_range_end = 150.0
			divider.visibility_range_end_margin = 18.0
			divider.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
			add_child(divider)
		var panel_leg := MeshInstance3D.new()
		var panel_leg_mesh := BoxMesh.new()
		panel_leg_mesh.size = Vector3(0.10, 0.32, 0.10)
		panel_leg.mesh = panel_leg_mesh
		panel_leg.position = solar_panel.position - Vector3(0.0, 0.20, 0.0)
		panel_leg.rotation.x = -0.14
		panel_leg.material_override = metal_material
		panel_leg.visibility_range_end = 150.0
		panel_leg.visibility_range_end_margin = 18.0
		panel_leg.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
		add_child(panel_leg)

func _add_landmark_sign() -> void:
	var poi: Dictionary = building_data.get("poi", {})
	var name := String(poi.get("name", building_data.get("name", "")))
	if name.is_empty():
		return
	var center_data: Dictionary = building_data.get("center", {})
	var sign := Label3D.new()
	sign.name = "Real Place Name"
	sign.text = name
	sign.position = Vector3(float(center_data.get("x", 0.0)), _height + 2.4, -float(center_data.get("y", 0.0)))
	sign.font_size = 30
	sign.pixel_size = 0.009
	sign.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	sign.visibility_range_end = 150.0
	sign.visibility_range_end_margin = 18.0
	sign.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
	sign.modulate = Color(0.19, 0.12, 0.065)
	sign.outline_size = 5
	sign.outline_modulate = Color(0.9, 0.84, 0.71)
	add_child(sign)

func _append_quad(
	tool: SurfaceTool,
	a: Vector3,
	b: Vector3,
	c: Vector3,
	d: Vector3,
	normal: Vector3
) -> void:
	tool.set_normal(normal.normalized())
	tool.add_vertex(a)
	tool.add_vertex(b)
	tool.add_vertex(c)
	tool.add_vertex(a)
	tool.add_vertex(c)
	tool.add_vertex(d)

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
	if node_name == "Mouldings, Frames and Balconies" or node_name == "Recessed Windows and Storefronts" or node_name == "Metalwork and Shutters" or node_name == "Storefront Signs and Sun Awnings":
		instance.visibility_range_end = 190.0
		instance.visibility_range_end_margin = 22.0
		instance.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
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
