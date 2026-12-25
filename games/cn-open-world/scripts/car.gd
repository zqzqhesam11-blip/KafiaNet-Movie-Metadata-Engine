extends CharacterBody3D

const MAX_SPEED: float = 19.0
const REVERSE_SPEED: float = 7.0
const ACCELERATION: float = 13.0
const BRAKING: float = 20.0
const STEERING_RATE: float = 1.45

var controlled: bool = false
var drive_input: Vector2 = Vector2.ZERO
var current_speed: float = 0.0
var _gravity: float = float(ProjectSettings.get_setting("physics/3d/default_gravity", 9.8))

func _ready() -> void:
	add_to_group("drivable")
	_build_vehicle()

func _build_vehicle() -> void:
	var collision := CollisionShape3D.new()
	var box_shape := BoxShape3D.new()
	box_shape.size = Vector3(1.9, 1.15, 3.9)
	collision.shape = box_shape
	collision.position.y = 0.72
	add_child(collision)

	var chassis := MeshInstance3D.new()
	var chassis_mesh := BoxMesh.new()
	chassis_mesh.size = Vector3(1.9, 0.8, 3.9)
	chassis.mesh = chassis_mesh
	chassis.position.y = 0.78
	var paint := StandardMaterial3D.new()
	paint.albedo_color = Color(0.72, 0.12, 0.08)
	paint.metallic = 0.35
	paint.roughness = 0.32
	chassis.material_override = paint
	add_child(chassis)

	var cabin := MeshInstance3D.new()
	var cabin_mesh := BoxMesh.new()
	cabin_mesh.size = Vector3(1.55, 0.72, 1.8)
	cabin.mesh = cabin_mesh
	cabin.position = Vector3(0.0, 1.48, -0.15)
	var glass := StandardMaterial3D.new()
	glass.albedo_color = Color(0.12, 0.22, 0.28, 0.8)
	glass.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	cabin.material_override = glass
	add_child(cabin)

	var wheel_material := StandardMaterial3D.new()
	wheel_material.albedo_color = Color(0.035, 0.035, 0.04)
	for x in [-0.98, 0.98]:
		for z in [-1.25, 1.25]:
			var wheel := MeshInstance3D.new()
			var wheel_mesh := CylinderMesh.new()
			wheel_mesh.top_radius = 0.38
			wheel_mesh.bottom_radius = 0.38
			wheel_mesh.height = 0.24
			wheel.mesh = wheel_mesh
			wheel.position = Vector3(x, 0.42, z)
			wheel.rotation_degrees.z = 90.0
			wheel.material_override = wheel_material
			add_child(wheel)

func set_controlled(value: bool) -> void:
	controlled = value
	drive_input = Vector2.ZERO
	if not controlled:
		current_speed = 0.0

func set_drive_input(value: Vector2) -> void:
	drive_input = value.limit_length(1.0)

func _physics_process(delta: float) -> void:
	if controlled:
		var throttle := -drive_input.y
		var target_speed := MAX_SPEED if throttle > 0.0 else -REVERSE_SPEED
		if absf(throttle) < 0.05:
			current_speed = move_toward(current_speed, 0.0, BRAKING * delta)
		else:
			current_speed = move_toward(current_speed, target_speed * absf(throttle), ACCELERATION * delta)

		var steering_factor := clampf(absf(current_speed) / 4.0, 0.0, 1.0)
		rotation.y -= drive_input.x * STEERING_RATE * steering_factor * delta * signf(current_speed)
	else:
		current_speed = move_toward(current_speed, 0.0, BRAKING * delta)

	if not is_on_floor():
		velocity.y -= _gravity * delta
	else:
		velocity.y = 0.0

	var forward := -global_basis.z
	velocity.x = forward.x * current_speed
	velocity.z = forward.z * current_speed
	move_and_slide()
	_clamp_to_play_area()

func _clamp_to_play_area() -> void:
	var horizontal := Vector2(global_position.x, global_position.z)
	if horizontal.length() > 248.0:
		horizontal = horizontal.normalized() * 248.0
		global_position.x = horizontal.x
		global_position.z = horizontal.y
		current_speed = 0.0
