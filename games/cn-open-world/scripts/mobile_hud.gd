extends Control

const BUTTON_SIZE := Vector2(66.0, 66.0)

@export var map_status: String = "الخريطة لم تُفحص"

func _ready() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	_add_hold_button("◀", "move_left", false, 10.0, -142.0)
	_add_hold_button("▶", "move_right", false, 150.0, -142.0)
	_add_hold_button("▲", "move_forward", false, 80.0, -210.0)
	_add_hold_button("▼", "move_back", false, 80.0, -74.0)

	_add_hold_button("ركض", "run", true, -218.0, -142.0)
	_add_hold_button("قفز", "jump", true, -144.0, -210.0)
	_add_hold_button("دخول", "interact", true, -144.0, -142.0)
	_add_hold_button("فرامل", "brake", true, -218.0, -68.0)

	var location_label := Label.new()
	location_label.text = "السنينة • صنعاء  |  نطاق 250م"
	location_label.anchor_left = 0.5
	location_label.anchor_right = 0.5
	location_label.anchor_top = 0.0
	location_label.anchor_bottom = 0.0
	location_label.offset_left = -150.0
	location_label.offset_right = 150.0
	location_label.offset_top = 12.0
	location_label.offset_bottom = 42.0
	location_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	location_label.add_theme_font_size_override("font_size", 16)
	location_label.add_theme_color_override("font_color", Color(0.96, 0.94, 0.88))
	location_label.add_theme_color_override("font_shadow_color", Color(0.04, 0.05, 0.06, 0.9))
	location_label.add_theme_constant_override("shadow_offset_x", 1)
	location_label.add_theme_constant_override("shadow_offset_y", 2)
	location_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(location_label)

	var geometry_label := Label.new()
	geometry_label.name = "Runtime Map Geometry Status"
	geometry_label.text = map_status
	geometry_label.anchor_left = 0.5
	geometry_label.anchor_right = 0.5
	geometry_label.anchor_top = 0.0
	geometry_label.anchor_bottom = 0.0
	geometry_label.offset_left = -170.0
	geometry_label.offset_right = 170.0
	geometry_label.offset_top = 42.0
	geometry_label.offset_bottom = 64.0
	geometry_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	geometry_label.add_theme_font_size_override("font_size", 13)
	geometry_label.add_theme_color_override(
		"font_color",
		Color(1.0, 0.35, 0.28) if map_status.begins_with("خطأ") else Color(0.91, 0.96, 0.91)
	)
	geometry_label.add_theme_color_override("font_shadow_color", Color(0.04, 0.05, 0.06, 0.95))
	geometry_label.add_theme_constant_override("shadow_offset_x", 1)
	geometry_label.add_theme_constant_override("shadow_offset_y", 2)
	geometry_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(geometry_label)

	var attribution := Label.new()
	attribution.text = "© OpenStreetMap contributors — ODbL 1.0"
	attribution.anchor_left = 0.5
	attribution.anchor_right = 0.5
	attribution.anchor_top = 1.0
	attribution.anchor_bottom = 1.0
	attribution.offset_left = -150.0
	attribution.offset_right = 150.0
	attribution.offset_top = -27.0
	attribution.offset_bottom = -7.0
	attribution.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	attribution.add_theme_font_size_override("font_size", 10)
	attribution.add_theme_color_override("font_color", Color(0.98, 0.97, 0.92, 0.88))
	attribution.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(attribution)

func _add_hold_button(label: String, action: StringName, from_right: bool, x: float, y: float) -> void:
	var button := Button.new()
	button.text = label
	button.focus_mode = Control.FOCUS_NONE
	button.size = BUTTON_SIZE
	button.mouse_filter = Control.MOUSE_FILTER_STOP
	if from_right:
		button.anchor_left = 1.0
		button.anchor_right = 1.0
	else:
		button.anchor_left = 0.0
		button.anchor_right = 0.0
	button.anchor_top = 1.0
	button.anchor_bottom = 1.0
	button.offset_left = x
	button.offset_top = y
	button.offset_right = x + BUTTON_SIZE.x
	button.offset_bottom = y + BUTTON_SIZE.y
	var normal := StyleBoxFlat.new()
	normal.bg_color = Color(0.035, 0.055, 0.075, 0.76)
	normal.border_color = Color(0.82, 0.85, 0.82, 0.55)
	normal.set_border_width_all(1)
	normal.set_corner_radius_all(16)
	var pressed := StyleBoxFlat.new()
	pressed.bg_color = Color(0.55, 0.31, 0.10, 0.92)
	pressed.border_color = Color(1.0, 0.83, 0.48, 0.85)
	pressed.set_border_width_all(2)
	pressed.set_corner_radius_all(16)
	button.add_theme_stylebox_override("normal", normal)
	button.add_theme_stylebox_override("hover", normal)
	button.add_theme_stylebox_override("pressed", pressed)
	button.add_theme_font_size_override("font_size", 17)
	button.add_theme_color_override("font_color", Color(0.96, 0.95, 0.90))
	button.add_theme_color_override("font_pressed_color", Color.WHITE)
	button.button_down.connect(_press_action.bind(action))
	button.button_up.connect(_release_action.bind(action))
	add_child(button)

func _press_action(action: StringName) -> void:
	Input.action_press(action)

func _release_action(action: StringName) -> void:
	Input.action_release(action)

func _exit_tree() -> void:
	for action in [
		"move_left", "move_right", "move_forward", "move_back",
		"run", "jump", "interact", "brake"
	]:
		Input.action_release(action)
