extends Control

const BUTTON_SIZE := Vector2(68.0, 68.0)

func _ready() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	_add_hold_button("◀", "move_left", false, 12.0, -140.0)
	_add_hold_button("▶", "move_right", false, 156.0, -140.0)
	_add_hold_button("▲", "move_forward", false, 84.0, -212.0)
	_add_hold_button("▼", "move_back", false, 84.0, -68.0)
	_add_hold_button("جري", "run", true, -166.0, -140.0)
	_add_hold_button("قفز", "jump", true, -92.0, -212.0)
	_add_hold_button("E", "interact", true, -92.0, -140.0)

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
	var style := StyleBoxFlat.new()
	style.bg_color = Color(0.035, 0.055, 0.075, 0.68)
	style.border_color = Color(0.8, 0.88, 0.94, 0.45)
	style.set_border_width_all(1)
	style.set_corner_radius_all(14)
	button.add_theme_stylebox_override("normal", style)
	button.add_theme_stylebox_override("hover", style)
	button.add_theme_stylebox_override("pressed", style)
	button.add_theme_font_size_override("font_size", 20)
	button.button_down.connect(_press_action.bind(action))
	button.button_up.connect(_release_action.bind(action))
	add_child(button)

func _press_action(action: StringName) -> void:
	Input.action_press(action)

func _release_action(action: StringName) -> void:
	Input.action_release(action)

func _exit_tree() -> void:
	for action in ["move_left", "move_right", "move_forward", "move_back", "run", "jump", "interact"]:
		Input.action_release(action)
