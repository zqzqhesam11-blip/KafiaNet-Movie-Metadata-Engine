extends CharacterBody3D

const MAX_FORWARD_SPEED: float = 22.0
const MAX_REVERSE_SPEED: float = 7.0
const ACCELERATION: float = 10.5
const REVERSE_ACCELERATION: float = 7.0
const BRAKING_POWER: float = 25.0
const ROLLING_DRAG: float = 1.7
const STEERING_RATE: float = 1.25
const WHEEL_RADIUS: float = 0.37
const MAP_LIMIT: float = 247.0

var controlled: bool = false
var drive_input: Vector2 = Vector2.ZERO
var brake_pressed: bool = false
var current_speed: float = 0.0
var wheel_pivots: Array[Node3D] = []
var wheel_meshes: Array[MeshInstance3D] = []
var brake_lamps: Array[MeshInstance3D] = []
var _gravity: float = float(ProjectSettings.get_setting("physics/3d/default_gravity", 9.8))

func _ready() -> void:
	add_to_group("drivable")
	_build_vehicle()

func _build_vehicle() -> void:
	var collision := CollisionShape3D.new()
	var box_shape := BoxShape3D.new()
	box_shape.size = Vector3(1.92, 1.12, 4.15)
	collision.shape = box_shape
	collision.position.y = 0.72
	add_child(collision)

	var paint := _make_material(Color(0.57, 0.075, 0.045), 0.22)
	paint.metallic = 0.28
	var dark_paint := _make_material(Color(0.065, 0.075, 0.082), 0.52)
	var chrome := _make_material(Color(0.48, 0.53, 0.56), 0.24)
	chrome.metallic = 0.78
	var glass := _make_material(Color(0.045, 0.095, 0.12), 0.14)
	glass.metallic = 0.22
	glass.specular = 0.9
	var rubber := _make_material(Color(0.018, 0.020, 0.022), 0.95)
	var seat_material := _make_material(Color(0.075, 0.09, 0.095), 0.94)

	_add_box("Lower Chassis", Vector3(1.9, 0.58, 4.1), Vector3(0.0, 0.68, 0.0), paint)
	_add_box("Hood", Vector3(1.78, 0.30, 1.12), Vector3(0.0, 1.03, -1.27), paint, Vector3(0.035, 0.0, 0.0))
	_add_box("Rear Deck", Vector3(1.76, 0.28, 0.82), Vector3(0.0, 1.02, 1.48), paint)
	_add_box("Roof", Vector3(1.48, 0.18, 1.78), Vector3(0.0, 1.83, -0.12), paint)
	_add_box("Front Bumper", Vector3(1.94, 0.20, 0.20), Vector3(0.0, 0.47, -2.08), dark_paint)
	_add_box("Rear Bumper", Vector3(1.94, 0.20, 0.20), Vector3(0.0, 0.47, 2.08), dark_paint)
	_add_box("Front Grille", Vector3(0.72, 0.24, 0.055), Vector3(0.0, 0.82, -2.10), dark_paint)
	_add_box("Front Grille Chrome Bar", Vector3(0.62, 0.035, 0.025), Vector3(0.0, 0.83, -2.135), chrome)
	_add_box("Front Lower Intake", Vector3(0.92, 0.09, 0.035), Vector3(0.0, 0.61, -2.11), dark_paint)
	_add_box("Underbody", Vector3(1.62, 0.20, 3.5), Vector3(0.0, 0.34, 0.08), dark_paint)

	_add_box("Front Windshield", Vector3(1.35, 0.58, 0.055), Vector3(0.0, 1.48, -1.02), glass, Vector3(-0.34, 0.0, 0.0))
	_add_box("Rear Windshield", Vector3(1.30, 0.52, 0.05), Vector3(0.0, 1.48, 0.88), glass, Vector3(0.34, 0.0, 0.0))
	for side in [-1.0, 1.0]:
		_add_box("Front Door Glass", Vector3(0.055, 0.52, 0.78), Vector3(side * 0.748, 1.49, -0.42), glass)
		_add_box("Rear Door Glass", Vector3(0.055, 0.49, 0.62), Vector3(side * 0.748, 1.49, 0.42), glass)
		_add_box("A Pillar", Vector3(0.075, 0.67, 0.09), Vector3(side * 0.72, 1.49, -0.83), dark_paint, Vector3(0.30, 0.0, 0.0))
		_add_box("B Pillar", Vector3(0.07, 0.69, 0.08), Vector3(side * 0.765, 1.49, 0.02), dark_paint)
		_add_box("C Pillar", Vector3(0.08, 0.65, 0.09), Vector3(side * 0.72, 1.48, 0.77), dark_paint, Vector3(-0.28, 0.0, 0.0))
		_add_box("Door Skin", Vector3(0.09, 0.48, 1.05), Vector3(side * 0.92, 0.91, 0.08), paint)
		_add_box("Door Handle", Vector3(0.045, 0.045, 0.19), Vector3(side * 0.972, 1.10, -0.17), chrome)
		_add_box("Side Mirror Stem", Vector3(0.10, 0.07, 0.16), Vector3(side * 0.88, 1.48, -0.73), dark_paint)
		_add_box("Side Mirror", Vector3(0.18, 0.16, 0.24), Vector3(side * 0.97, 1.53, -0.75), paint)
		_add_box("Side Indicator", Vector3(0.05, 0.10, 0.17), Vector3(side * 0.975, 0.98, -1.46), chrome)

	_add_box("Dashboard", Vector3(1.28, 0.16, 0.35), Vector3(0.0, 1.19, -0.68), seat_material)
	_add_box("Front Seat Left", Vector3(0.43, 0.65, 0.44), Vector3(-0.40, 1.10, 0.25), seat_material)
	_add_box("Front Seat Right", Vector3(0.43, 0.65, 0.44), Vector3(0.40, 1.10, 0.25), seat_material)
	_add_box("Rear Bench", Vector3(1.15, 0.35, 0.35), Vector3(0.0, 0.96, 1.08), seat_material)

	var headlight_material := _make_material(Color(0.98, 0.88, 0.64), 0.18)
	headlight_material.emission_enabled = true
	headlight_material.emission = Color(0.38, 0.27, 0.12)
	var tail_material := _make_material(Color(0.74, 0.025, 0.015), 0.24)
	tail_material.emission_enabled = true
	tail_material.emission = Color(0.16, 0.006, 0.003)
	for side in [-0.65, 0.65]:
		_add_box("Headlamp Lens", Vector3(0.38, 0.18, 0.07), Vector3(side, 0.92, -2.12), headlight_material)
		_add_box("Fog Lamp", Vector3(0.19, 0.08, 0.05), Vector3(side * 1.25, 0.60, -2.12), headlight_material)
		var tail := _add_box("Tail Lamp", Vector3(0.34, 0.18, 0.06), Vector3(side, 0.91, 2.12), tail_material)
		brake_lamps.append(tail)
		_add_box("Rear Reflector", Vector3(0.24, 0.06, 0.035), Vector3(side, 0.65, 2.14), chrome)

	_add_box("Front License Plate", Vector3(0.48, 0.13, 0.035), Vector3(0.0, 0.57, -2.14), chrome)
	_add_box("Rear License Plate", Vector3(0.48, 0.13, 0.035), Vector3(0.0, 0.68, 2.14), chrome)
	_add_box("Rear Spoiler", Vector3(1.32, 0.07, 0.18), Vector3(0.0, 1.34, 1.91), dark_paint)

	for x in [-1.0, 1.0]:
		for z in [-1.35, 1.35]:
			var pivot := Node3D.new()
			pivot.position = Vector3(x, 0.43, z)
			add_child(pivot)
			var wheel := MeshInstance3D.new()
			var wheel_mesh := CylinderMesh.new()
			wheel_mesh.top_radius = WHEEL_RADIUS
			wheel_mesh.bottom_radius = WHEEL_RADIUS
			wheel_mesh.height = 0.30
			wheel.mesh = wheel_mesh
			wheel.rotation_degrees.z = 90.0
			wheel.material_override = rubber
			pivot.add_child(wheel)
			var hub := MeshInstance3D.new()
			var hub_mesh := CylinderMesh.new()
			hub_mesh.top_radius = 0.205
			hub_mesh.bottom_radius = 0.205
			hub_mesh.height = 0.315
			hub.mesh = hub_mesh
			hub.rotation_degrees.z = 90.0
			hub.material_override = chrome
			pivot.add_child(hub)
			var hub_cap := MeshInstance3D.new()
			var cap_mesh := CylinderMesh.new()
			cap_mesh.top_radius = 0.075
			cap_mesh.bottom_radius = 0.075
			cap_mesh.height = 0.325
			hub_cap.mesh = cap_mesh
			hub_cap.rotation_degrees.z = 90.0
			hub_cap.material_override = dark_paint
			pivot.add_child(hub_cap)
			wheel_pivots.append(pivot)
			wheel_meshes.append(wheel)

func _add_box(
	node_name: String, size: Vector3, position: Vector3, material: Material,
	rotation: Vector3 = Vector3.ZERO
) -> MeshInstance3D:
	var instance := MeshInstance3D.new()
	instance.name = node_name
	var mesh := BoxMesh.new()
	mesh.size = size
	instance.mesh = mesh
	instance.position = position
	instance.rotation = rotation
	instance.material_override = material
	add_child(instance)
	return instance

func _make_material(color: Color, roughness: float) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = roughness
	material.texture_filter = BaseMaterial3D.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS_ANISOTROPIC
	return material

func set_controlled(value: bool) -> void:
	controlled = value
	drive_input = Vector2.ZERO
	brake_pressed = false
	if not controlled:
		current_speed = 0.0

func set_drive_input(value: Vector2) -> void:
	drive_input = value.limit_length(1.0)

func set_brake(value: bool) -> void:
	brake_pressed = value

func _physics_process(delta: float) -> void:
	if controlled:
		_update_powertrain(delta)
	else:
		current_speed = move_toward(current_speed, 0.0, ROLLING_DRAG * delta)

	var steering_amount := drive_input.x if controlled else 0.0
	var steering_factor := clampf(absf(current_speed) / 4.5, 0.0, 1.0)
	rotation.y -= steering_amount * STEERING_RATE * steering_factor * delta * signf(current_speed if absf(current_speed) > 0.05 else 1.0)

	if not is_on_floor():
		velocity.y -= _gravity * delta
	else:
		velocity.y = 0.0

	var forward := -global_basis.z
	velocity.x = forward.x * current_speed
	velocity.z = forward.z * current_speed
	move_and_slide()
	_animate_wheels(delta)
	_update_brake_lamps()
	_clamp_to_play_area()

func _update_powertrain(delta: float) -> void:
	var throttle := -drive_input.y
	if brake_pressed:
		current_speed = move_toward(current_speed, 0.0, BRAKING_POWER * delta)
	elif absf(throttle) > 0.04:
		if throttle > 0.0:
			var target_forward := MAX_FORWARD_SPEED * throttle
			if current_speed < -0.5:
				current_speed = move_toward(current_speed, 0.0, BRAKING_POWER * delta)
			else:
				current_speed = move_toward(current_speed, target_forward, ACCELERATION * delta)
		else:
			var target_reverse := -MAX_REVERSE_SPEED * absf(throttle)
			if current_speed > 0.5:
				current_speed = move_toward(current_speed, 0.0, BRAKING_POWER * delta)
			else:
				current_speed = move_toward(current_speed, target_reverse, REVERSE_ACCELERATION * delta)
	else:
		current_speed = move_toward(current_speed, 0.0, ROLLING_DRAG * delta)

func _animate_wheels(delta: float) -> void:
	for index in range(wheel_meshes.size()):
		var wheel := wheel_meshes[index]
		wheel.rotation.x += current_speed * delta / WHEEL_RADIUS
		var pivot := wheel_pivots[index]
		if index < 2:
			pivot.rotation.y = drive_input.x * 0.38 if controlled else 0.0

func _update_brake_lamps() -> void:
	for lamp in brake_lamps:
		if is_instance_valid(lamp):
			var material := lamp.material_override as StandardMaterial3D
			if material != null:
				material.emission = Color(0.65, 0.015, 0.01) if brake_pressed else Color(0.12, 0.0, 0.0)

func _clamp_to_play_area() -> void:
	var horizontal := Vector2(global_position.x, global_position.z)
	if horizontal.length() > MAP_LIMIT:
		horizontal = horizontal.normalized() * MAP_LIMIT
		global_position.x = horizontal.x
		global_position.z = horizontal.y
		current_speed = 0.0
