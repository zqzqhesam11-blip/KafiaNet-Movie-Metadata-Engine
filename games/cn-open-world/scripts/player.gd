extends CharacterBody3D

const WALK_SPEED: float = 5.2
const RUN_SPEED: float = 8.8
const JUMP_VELOCITY: float = 5.0
const WALK_ACCELERATION: float = 22.0
const LOOK_SENSITIVITY: float = 0.0032
const MAP_LIMIT: float = 247.5

var camera_pivot: Node3D
var visual_root: Node3D
var camera: Camera3D
var camera_yaw: float = 0.0
var initial_heading: float = 0.0
var camera_pitch: float = -0.22
var current_vehicle: CharacterBody3D = null
var left_arm_pivot: Node3D
var right_arm_pivot: Node3D
var left_leg_pivot: Node3D
var right_leg_pivot: Node3D
var _walk_phase: float = 0.0
var _gravity: float = float(ProjectSettings.get_setting("physics/3d/default_gravity", 9.8))

func _ready() -> void:
	camera_yaw = initial_heading
	_ensure_input_actions()
	_build_character()
	_build_camera()
	camera_pivot.rotation.y = camera_yaw
	visual_root.rotation.y = initial_heading
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE

func _build_character() -> void:
	var collision := CollisionShape3D.new()
	var capsule := CapsuleShape3D.new()
	capsule.radius = 0.34
	capsule.height = 1.82
	collision.shape = capsule
	collision.position.y = 0.91
	add_child(collision)

	visual_root = Node3D.new()
	visual_root.name = "PlayerVisual"
	add_child(visual_root)

	var shirt := _make_character_material(Color(0.075, 0.19, 0.31), 0.78)
	var shirt_trim := _make_character_material(Color(0.16, 0.29, 0.39), 0.72)
	var trousers := _make_character_material(Color(0.52, 0.43, 0.31), 0.88)
	var skin := _make_character_material(Color(0.62, 0.42, 0.30), 0.86)
	var hair := _make_character_material(Color(0.075, 0.055, 0.045), 0.92)
	var shoes := _make_character_material(Color(0.085, 0.09, 0.095), 0.94)

	_add_capsule(visual_root, "Torso", 0.285, 0.88, Vector3(0.0, 1.22, 0.0), shirt)
	_add_box(visual_root, "Shoulder Line", Vector3(0.62, 0.22, 0.31), Vector3(0.0, 1.55, 0.0), shirt)
	_add_box(visual_root, "Waist Belt", Vector3(0.49, 0.075, 0.30), Vector3(0.0, 0.82, 0.0), hair)
	_add_box(visual_root, "Shirt Collar", Vector3(0.20, 0.11, 0.12), Vector3(0.0, 1.67, -0.015), shirt_trim)
	_add_capsule(visual_root, "Neck", 0.105, 0.20, Vector3(0.0, 1.77, 0.0), skin)

	var head := MeshInstance3D.new()
	var head_mesh := SphereMesh.new()
	head_mesh.radius = 0.205
	head_mesh.height = 0.41
	head_mesh.radial_segments = 24
	head_mesh.rings = 16
	head.mesh = head_mesh
	head.position = Vector3(0.0, 1.98, 0.0)
	head.material_override = skin
	visual_root.add_child(head)
	var hair_cap := MeshInstance3D.new()
	var hair_mesh := SphereMesh.new()
	hair_mesh.radius = 0.207
	hair_mesh.height = 0.22
	hair_mesh.radial_segments = 20
	hair_mesh.rings = 8
	hair_cap.mesh = hair_mesh
	hair_cap.position = Vector3(0.0, 2.105, 0.018)
	hair_cap.material_override = hair
	visual_root.add_child(hair_cap)
	var eye_material := _make_character_material(Color(0.035, 0.045, 0.05), 0.35)
	for eye_x in [-0.073, 0.073]:
		var eye := MeshInstance3D.new()
		var eye_mesh := SphereMesh.new()
		eye_mesh.radius = 0.026
		eye_mesh.height = 0.052
		eye.mesh = eye_mesh
		eye.position = Vector3(eye_x, 2.005, -0.184)
		eye.material_override = eye_material
		visual_root.add_child(eye)
	_add_sphere(visual_root, "Nose", 0.038, Vector3(0.0, 1.94, -0.202), skin)

	left_arm_pivot = _make_arm(Vector3(-0.34, 1.48, 0.0), shirt, skin, "Left")
	right_arm_pivot = _make_arm(Vector3(0.34, 1.48, 0.0), shirt, skin, "Right")
	left_leg_pivot = _make_leg(Vector3(-0.145, 0.72, 0.0), trousers, shoes, "Left")
	right_leg_pivot = _make_leg(Vector3(0.145, 0.72, 0.0), trousers, shoes, "Right")

func _make_arm(pivot_position: Vector3, sleeve_material: Material, skin_material: Material, side: String) -> Node3D:
	var pivot := Node3D.new()
	pivot.name = side + " Arm Pivot"
	pivot.position = pivot_position
	visual_root.add_child(pivot)
	_add_capsule(pivot, side + " Sleeve", 0.105, 0.64, Vector3(0.0, -0.31, 0.0), sleeve_material)
	_add_capsule(pivot, side + " Hand", 0.078, 0.19, Vector3(0.0, -0.67, -0.005), skin_material)
	return pivot

func _make_leg(pivot_position: Vector3, leg_material: Material, shoe_material: Material, side: String) -> Node3D:
	var pivot := Node3D.new()
	pivot.name = side + " Leg Pivot"
	pivot.position = pivot_position
	visual_root.add_child(pivot)
	_add_capsule(pivot, side + " Trousers", 0.125, 0.70, Vector3(0.0, -0.34, 0.0), leg_material)
	_add_box(pivot, side + " Shoe", Vector3(0.24, 0.15, 0.36), Vector3(0.0, -0.72, -0.055), shoe_material)
	return pivot

func _add_capsule(parent: Node3D, node_name: String, radius: float, height: float, position: Vector3, material: Material) -> MeshInstance3D:
	var instance := MeshInstance3D.new()
	instance.name = node_name
	var mesh := CapsuleMesh.new()
	mesh.radius = radius
	mesh.height = height
	mesh.radial_segments = 16
	mesh.rings = 8
	instance.mesh = mesh
	instance.position = position
	instance.material_override = material
	parent.add_child(instance)
	return instance

func _add_sphere(parent: Node3D, node_name: String, radius: float, position: Vector3, material: Material) -> MeshInstance3D:
	var instance := MeshInstance3D.new()
	instance.name = node_name
	var mesh := SphereMesh.new()
	mesh.radius = radius
	mesh.height = radius * 2.0
	mesh.radial_segments = 16
	mesh.rings = 8
	instance.mesh = mesh
	instance.position = position
	instance.material_override = material
	parent.add_child(instance)
	return instance

func _add_box(parent: Node3D, node_name: String, size: Vector3, position: Vector3, material: Material) -> MeshInstance3D:
	var instance := MeshInstance3D.new()
	instance.name = node_name
	var mesh := BoxMesh.new()
	mesh.size = size
	instance.mesh = mesh
	instance.position = position
	instance.material_override = material
	parent.add_child(instance)
	return instance

func _make_character_material(color: Color, roughness: float) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = roughness
	material.metallic = 0.0
	return material

func _animate_character(delta: float) -> void:
	var horizontal_speed := Vector2(velocity.x, velocity.z).length()
	var intensity := clampf(horizontal_speed / RUN_SPEED, 0.0, 1.0)
	if intensity > 0.04:
		_walk_phase += delta * lerpf(5.0, 10.0, intensity)
	var swing := sin(_walk_phase) * 0.52 * intensity
	if left_leg_pivot != null:
		left_leg_pivot.rotation.x = move_toward(left_leg_pivot.rotation.x, swing, delta * 9.0)
	if right_leg_pivot != null:
		right_leg_pivot.rotation.x = move_toward(right_leg_pivot.rotation.x, -swing, delta * 9.0)
	if left_arm_pivot != null:
		left_arm_pivot.rotation.x = move_toward(left_arm_pivot.rotation.x, -swing * 0.78, delta * 9.0)
	if right_arm_pivot != null:
		right_arm_pivot.rotation.x = move_toward(right_arm_pivot.rotation.x, swing * 0.78, delta * 9.0)

func _build_camera() -> void:
	camera_pivot = Node3D.new()
	camera_pivot.name = "ThirdPersonCameraPivot"
	camera_pivot.position = Vector3(0.0, 1.42, 0.0)
	add_child(camera_pivot)

	camera = Camera3D.new()
	camera.name = "FollowCamera"
	camera.position = Vector3(0.0, 3.05, 7.25)
	camera.rotation_degrees.x = -18.0
	camera.current = true
	camera.fov = 68.0
	camera.near = 0.06
	camera.far = 420.0
	camera_pivot.add_child(camera)

func _physics_process(delta: float) -> void:
	var axes := _movement_axes()
	if current_vehicle != null:
		if not is_instance_valid(current_vehicle):
			_exit_vehicle()
			return
		if Input.is_action_just_pressed("interact"):
			_exit_vehicle()
			return
		current_vehicle.call("set_drive_input", axes)
		current_vehicle.call("set_brake", Input.is_action_pressed("brake"))
		global_position = current_vehicle.global_position + Vector3(0.0, 0.84, 0.0)
		camera_pivot.rotation.y = current_vehicle.rotation.y + camera_yaw
		return

	if Input.is_action_just_pressed("interact"):
		_try_enter_vehicle()

	if not is_on_floor():
		velocity.y -= _gravity * delta
	elif Input.is_action_just_pressed("jump"):
		velocity.y = JUMP_VELOCITY

	var move_direction := camera_pivot.global_basis * Vector3(axes.x, 0.0, axes.y)
	move_direction.y = 0.0
	move_direction = move_direction.normalized()
	var target_speed := RUN_SPEED if Input.is_action_pressed("run") else WALK_SPEED

	if move_direction.length_squared() > 0.001:
		velocity.x = move_toward(velocity.x, move_direction.x * target_speed, WALK_ACCELERATION * delta)
		velocity.z = move_toward(velocity.z, move_direction.z * target_speed, WALK_ACCELERATION * delta)
		visual_root.rotation.y = atan2(-move_direction.x, -move_direction.z)
	else:
		velocity.x = move_toward(velocity.x, 0.0, WALK_ACCELERATION * 1.35 * delta)
		velocity.z = move_toward(velocity.z, 0.0, WALK_ACCELERATION * 1.35 * delta)

	move_and_slide()
	_clamp_to_play_area()
	_animate_character(delta)

func _movement_axes() -> Vector2:
	var x := Input.get_action_strength("move_right") - Input.get_action_strength("move_left")
	var y := Input.get_action_strength("move_back") - Input.get_action_strength("move_forward")
	return Vector2(x, y).limit_length(1.0)

func _unhandled_input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_RIGHT:
		Input.mouse_mode = Input.MOUSE_MODE_CAPTURED if event.pressed else Input.MOUSE_MODE_VISIBLE
	elif event is InputEventMouseMotion and Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
		_rotate_camera(event.relative)
	elif event is InputEventScreenDrag:
		var viewport_width := get_viewport().get_visible_rect().size.x
		if event.position.x > viewport_width * 0.36:
			_rotate_camera(event.relative)

func _rotate_camera(relative: Vector2) -> void:
	camera_yaw -= relative.x * LOOK_SENSITIVITY
	camera_pitch = clampf(camera_pitch - relative.y * LOOK_SENSITIVITY, -0.72, 0.16)
	camera_pivot.rotation.y = camera_yaw
	camera.rotation.x = camera_pitch

func _try_enter_vehicle() -> void:
	var nearest: Node3D = null
	var nearest_distance := 4.8
	for candidate in get_tree().get_nodes_in_group("drivable"):
		if not is_instance_valid(candidate):
			continue
		var distance := global_position.distance_to(candidate.global_position)
		if distance < nearest_distance:
			nearest = candidate
			nearest_distance = distance
	if nearest == null:
		return

	current_vehicle = nearest as CharacterBody3D
	current_vehicle.call("set_controlled", true)
	collision_layer = 0
	collision_mask = 0
	visual_root.visible = false
	velocity = Vector3.ZERO
	camera.fov = 76.0

func _exit_vehicle() -> void:
	if is_instance_valid(current_vehicle):
		current_vehicle.call("set_controlled", false)
		global_position = current_vehicle.global_position + current_vehicle.global_basis.x * 2.35
	visual_root.visible = true
	collision_layer = 1
	collision_mask = 1
	current_vehicle = null
	camera.fov = 70.0

func _clamp_to_play_area() -> void:
	var horizontal := Vector2(global_position.x, global_position.z)
	if horizontal.length() > MAP_LIMIT:
		horizontal = horizontal.normalized() * MAP_LIMIT
		global_position.x = horizontal.x
		global_position.z = horizontal.y
		velocity.x = 0.0
		velocity.z = 0.0

func _ensure_input_actions() -> void:
	_add_key_action("move_forward", KEY_W)
	_add_key_action("move_forward", KEY_UP)
	_add_key_action("move_back", KEY_S)
	_add_key_action("move_back", KEY_DOWN)
	_add_key_action("move_left", KEY_A)
	_add_key_action("move_left", KEY_LEFT)
	_add_key_action("move_right", KEY_D)
	_add_key_action("move_right", KEY_RIGHT)
	_add_key_action("jump", KEY_SPACE)
	_add_key_action("run", KEY_SHIFT)
	_add_key_action("interact", KEY_E)
	_add_key_action("brake", KEY_CTRL)

func _add_key_action(action_name: StringName, key: Key) -> void:
	if not InputMap.has_action(action_name):
		InputMap.add_action(action_name)
	for existing in InputMap.action_get_events(action_name):
		if existing is InputEventKey and existing.keycode == key:
			return
	var event := InputEventKey.new()
	event.keycode = key
	InputMap.action_add_event(action_name, event)
