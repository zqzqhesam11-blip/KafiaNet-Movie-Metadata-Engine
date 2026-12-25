extends Node3D

const PLAYER_SCRIPT := preload("res://scripts/player.gd")
const CAR_SCRIPT := preload("res://scripts/car.gd")
const HUD_SCRIPT := preload("res://scripts/mobile_hud.gd")
const MAP_RADIUS: float = 250.0
const ROAD_SPACING: float = 70.0
const WORLD_SEED: int = 26122026

var _rng := RandomNumberGenerator.new()

func _ready() -> void:
	_rng.seed = WORLD_SEED
	_create_environment()
	_create_ground()
	_create_roads()
	_create_central_landmark()
	_create_city_blocks()
	_create_poi_markers()
	_create_boundary()
	_spawn_player_and_car()
	_spawn_hud()

func _create_environment() -> void:
	var world_environment := WorldEnvironment.new()
	var environment := Environment.new()
	environment.background_mode = Environment.BG_COLOR
	environment.background_color = Color(0.53, 0.69, 0.79)
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color(0.75, 0.77, 0.8)
	environment.ambient_light_energy = 0.72
	world_environment.environment = environment
	add_child(world_environment)

	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-48.0, -28.0, 0.0)
	sun.light_energy = 1.15
	sun.shadow_enabled = true
	add_child(sun)

func _create_ground() -> void:
	var ground_body := StaticBody3D.new()
	ground_body.name = "Ground"
	var shape := CollisionShape3D.new()
	var box := BoxShape3D.new()
	box.size = Vector3(520.0, 1.0, 520.0)
	shape.shape = box
	shape.position.y = -0.5
	ground_body.add_child(shape)

	var mesh := MeshInstance3D.new()
	var plane := BoxMesh.new()
	plane.size = box.size
	mesh.mesh = plane
	mesh.position.y = -0.5
	var material := StandardMaterial3D.new()
	material.albedo_color = Color(0.69, 0.64, 0.53)
	material.roughness = 1.0
	mesh.material_override = material
	ground_body.add_child(mesh)
	add_child(ground_body)

func _create_roads() -> void:
	var asphalt := _material(Color(0.16, 0.17, 0.18), 0.96)
	var line_material := _material(Color(0.88, 0.84, 0.67), 0.9)
	for index in range(-3, 4):
		var lane_offset := float(index) * ROAD_SPACING
		_add_box(self, Vector3(520.0, 0.10, 10.0), Vector3(0.0, 0.03, lane_offset), asphalt)
		_add_box(self, Vector3(10.0, 0.10, 520.0), Vector3(lane_offset, 0.031, 0.0), asphalt)

		for dash in range(-12, 13):
			var along := float(dash) * 20.0
			_add_box(self, Vector3(4.0, 0.025, 0.22), Vector3(along, 0.095, lane_offset), line_material)
			_add_box(self, Vector3(0.22, 0.025, 4.0), Vector3(lane_offset, 0.096, along), line_material)

func _create_central_landmark() -> void:
	var campus_material := _material(Color(0.78, 0.75, 0.65), 0.88)
	var university_material := _material(Color(0.84, 0.82, 0.75), 0.78)
	var glass_material := _material(Color(0.16, 0.32, 0.40), 0.34)
	_add_box(self, Vector3(58.0, 0.12, 48.0), Vector3(0.0, 0.12, 0.0), campus_material)
	_add_building("Al-Nasser University — Main Block", 0.0, -2.0, 43.0, 25.0, 13.0, university_material, true)
	_add_box(self, Vector3(35.0, 4.5, 1.0), Vector3(0.0, 2.8, 13.0), glass_material)
	_add_building("Campus Annex", -19.0, 14.0, 12.0, 10.0, 5.0, university_material, false)

	var sign := Label3D.new()
	sign.text = "جامعة الناصر"
	sign.position = Vector3(0.0, 8.5, -15.0)
	sign.font_size = 54
	sign.pixel_size = 0.012
	sign.modulate = Color(0.12, 0.16, 0.20)
	add_child(sign)

func _create_city_blocks() -> void:
	var palette: Array[Color] = [
		Color(0.76, 0.68, 0.56),
		Color(0.82, 0.77, 0.67),
		Color(0.68, 0.65, 0.58),
		Color(0.88, 0.82, 0.69),
		Color(0.72, 0.73, 0.69)
	]
	for ix in range(-3, 3):
		for iz in range(-3, 3):
			var center_x := (float(ix) + 0.5) * ROAD_SPACING
			var center_z := (float(iz) + 0.5) * ROAD_SPACING
			if absf(center_x) < 50.0 and absf(center_z) < 50.0:
				continue
			var building_count := _rng.randi_range(2, 3)
			for building_index in range(building_count):
				var width := _rng.randf_range(10.0, 19.0)
				var depth := _rng.randf_range(10.0, 19.0)
				var x := center_x + _rng.randf_range(-17.0, 17.0)
				var z := center_z + _rng.randf_range(-17.0, 17.0)
				var height := _rng.randf_range(5.5, 15.0)
				var color := palette[_rng.randi_range(0, palette.size() - 1)]
				var is_shop := _rng.randf() < 0.24
				_add_building("Shop" if is_shop else "Residence", x, z, width, depth, height, _material(color, 0.9), is_shop)


func _create_poi_markers() -> void:
	# Coordinates are local offsets from OSM university node 6690293157.
	# X = east; negative Z = north.
	var pois: Array[Dictionary] = [
		{"name": "سوق السنينة", "east": 90.2, "north": 51.1, "color": Color(0.92, 0.55, 0.16)},
		{"name": "السنينة مول", "east": -136.3, "north": 61.1, "color": Color(0.22, 0.58, 0.82)},
		{"name": "مركز الفضل مول", "east": -207.2, "north": 88.9, "color": Color(0.25, 0.68, 0.48)}
	]
	for poi in pois:
		var east := float(poi["east"])
		var north := float(poi["north"])
		var marker := MeshInstance3D.new()
		var marker_mesh := CylinderMesh.new()
		marker_mesh.top_radius = 1.0
		marker_mesh.bottom_radius = 1.0
		marker_mesh.height = 0.16
		marker.mesh = marker_mesh
		marker.position = Vector3(east, 0.14, -north)
		marker.material_override = _material(poi["color"], 0.55)
		add_child(marker)

		var label := Label3D.new()
		label.text = String(poi["name"])
		label.position = Vector3(east, 2.8, -north)
		label.font_size = 30
		label.pixel_size = 0.012
		label.modulate = Color(0.12, 0.14, 0.16)
		add_child(label)

func _create_boundary() -> void:
	var boundary := MeshInstance3D.new()
	boundary.name = "250m Play Area Boundary"
	var ring := TorusMesh.new()
	ring.inner_radius = MAP_RADIUS - 0.7
	ring.outer_radius = MAP_RADIUS
	ring.rings = 8
	ring.ring_segments = 160
	boundary.mesh = ring
	boundary.position.y = 0.12
	var material := StandardMaterial3D.new()
	material.albedo_color = Color(0.95, 0.73, 0.22, 0.78)
	material.emission_enabled = true
	material.emission = Color(0.55, 0.31, 0.04)
	material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	boundary.material_override = material
	add_child(boundary)

func _spawn_player_and_car() -> void:
	var player := CharacterBody3D.new()
	player.name = "Player"
	player.set_script(PLAYER_SCRIPT)
	player.position = Vector3(6.0, 0.05, 21.0)
	add_child(player)

	var car := CharacterBody3D.new()
	car.name = "StarterCar"
	car.set_script(CAR_SCRIPT)
	car.position = Vector3(15.0, 0.05, 22.0)
	add_child(car)

func _spawn_hud() -> void:
	var canvas := CanvasLayer.new()
	canvas.name = "MobileHUD"
	var hud := Control.new()
	hud.set_script(HUD_SCRIPT)
	hud.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	canvas.add_child(hud)
	add_child(canvas)

func _add_building(building_name: String, x: float, z: float, width: float, depth: float, height: float, material: Material, add_shop_sign: bool) -> void:
	var building := StaticBody3D.new()
	building.name = building_name
	building.position = Vector3(x, height * 0.5, z)

	var collision := CollisionShape3D.new()
	var collision_box := BoxShape3D.new()
	collision_box.size = Vector3(width, height, depth)
	collision.shape = collision_box
	building.add_child(collision)

	var body_mesh := MeshInstance3D.new()
	var body_box := BoxMesh.new()
	body_box.size = collision_box.size
	body_mesh.mesh = body_box
	body_mesh.material_override = material
	building.add_child(body_mesh)

	var window_material := _material(Color(0.25, 0.38, 0.43), 0.3)
	var columns := maxi(2, int(width / 4.0))
	var rows := maxi(1, int(height / 3.0))
	for row in range(rows):
		for column in range(columns):
			var window := MeshInstance3D.new()
			var window_mesh := BoxMesh.new()
			window_mesh.size = Vector3(1.15, 0.85, 0.07)
			window.mesh = window_mesh
			var window_x := -width * 0.5 + (float(column) + 0.5) * width / float(columns)
			var window_y := 1.7 + float(row) * 2.6
			window.position = Vector3(window_x, window_y, -depth * 0.5 - 0.045)
			window.material_override = window_material
			building.add_child(window)

	if add_shop_sign:
		var shop_label := Label3D.new()
		shop_label.text = "محل"
		shop_label.font_size = 26
		shop_label.pixel_size = 0.009
		shop_label.position = Vector3(0.0, minf(height - 0.7, 3.2), -depth * 0.5 - 0.10)
		building.add_child(shop_label)

	add_child(building)

func _add_box(parent: Node3D, size: Vector3, position: Vector3, material: Material) -> void:
	var mesh_instance := MeshInstance3D.new()
	var box := BoxMesh.new()
	box.size = size
	mesh_instance.mesh = box
	mesh_instance.position = position
	mesh_instance.material_override = material
	parent.add_child(mesh_instance)

func _material(color: Color, roughness_value: float) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = roughness_value
	return material
