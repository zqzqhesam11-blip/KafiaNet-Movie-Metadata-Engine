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
	capsule.radius = 0.39
	capsule.height = 1.82
	collision.shape = capsule
	collision.position.y = 0.91
	add_child(collision)

	visual_root = Node3D.new()
	visual_root.name = "PlayerVisual"
	add_child(visual_root)

	var body_mesh := MeshInstance3D.new()
	var body := CapsuleMesh.new()
	body.radius = 0.37
	body.height = 1.72
	body_mesh.mesh = body
	body_mesh.position.y = 0.91
	var clothing := StandardMaterial3D.new()
	clothing.albedo_color = Color(0.10, 0.27, 0.43)
	clothing.roughness = 0.88
	body_mesh.material_override = clothing
	visual_root.add_child(body_mesh)

	var head := MeshInstance3D.new()
	var head_mesh := SphereMesh.new()
	head_mesh.radius = 0.205
	head_mesh.height = 0.41
	head.mesh = head_mesh
	head.position.y = 1.88
	var skin := StandardMaterial3D.new()
	skin.albedo_color = Color(0.64, 0.44, 0.31)
	skin.roughness = 0.9
	head.material_override = skin
	visual_root.add_child(head)

func _build_camera() -> void:
	camera_pivot = Node3D.new()
	camera_pivot.name = "ThirdPersonCameraPivot"
	camera_pivot.position = Vector3(0.0, 1.42, 0.0)
	add_child(camera_pivot)

	camera = Camera3D.new()
	camera.name = "FollowCamera"
	camera.position = Vector3(0.0, 3.15, 7.8)
	camera.rotation_degrees.x = -18.0
	camera.current = true
	camera.fov = 70.0
	camera.near = 0.08
	camera.far = 520.0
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
