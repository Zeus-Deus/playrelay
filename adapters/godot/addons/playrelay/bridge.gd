extends Node
## Opt-in 2D autoload. Only game code moves the pawn or changes the world.

signal relay_event(kind: String, data: Dictionary)

const LOCAL_ACTIONS := ["ui_left", "ui_right", "ui_up", "ui_down", "ui_accept"]

var _seat: Node
var _player: CharacterBody2D
var _targets := {}
var _local_actions: Array
var _hand_back: String
var _held := []
var _goal := ""
var _best_distance := INF
var _stalled := 0.0


func _ready() -> void:
	set_physics_process(false)
	var args := OS.get_cmdline_user_args()
	var flag := args.find("--playrelay")
	if not OS.is_debug_build() or OS.has_feature("web") or "--playrelay-auto" not in args:
		return
	if flag >= 0 and flag + 1 < args.size():
		# Autoloads enter the tree before the project's main scene.
		_start.call_deferred(args[flag + 1], "--playrelay-video" in args)


func _start(ticket: String, video: bool) -> void:
	if not _bind():
		push_warning("PlayRelay: no valid 2D player, controls or tagged targets; not attaching.")
		return
	_seat = load("res://addons/playrelay/seat.gd").new()
	add_child(_seat)
	if not _seat.start(ticket, video):
		_seat.queue_free()
		_seat = null
		return
	_seat.disconnected.connect(_disconnected)
	process_physics_priority = _player.process_physics_priority - 1
	process_mode = Node.PROCESS_MODE_ALWAYS
	set_physics_process(true)


func _has_hooks() -> bool:
	# Do not call a similarly named method (or trust a truthy non-boolean) by accident.
	var hooks := {}
	for method in _player.get_method_list():
		var args: Array = method.args
		var result: int = method["return"].type
		match method.name:
			"objective_text":
				if not args.is_empty() or result != TYPE_STRING:
					return false
			"set_move_intent":
				if args.size() != 1 or args[0].type != TYPE_VECTOR2 or result != TYPE_NIL:
					return false
			"can_see", "in_reach", "try_interact":
				if args.size() != 1 or args[0].class_name != &"Node2D" or result != TYPE_BOOL:
					return false
			_:
				continue
		hooks[method.name] = true
	return hooks.size() == 5


func _bind() -> bool:
	var players := get_tree().get_nodes_in_group("playrelay_player")
	if players.size() != 1 or not players[0] is CharacterBody2D:
		return false
	_player = players[0]
	if not _has_hooks():
		return false
	var actions = _player.get_meta("playrelay_local_actions", LOCAL_ACTIONS)
	var back = _player.get_meta("playrelay_hand_back", "ui_focus_next")
	if not actions is Array or actions.is_empty() or not back is String or back in actions:
		return false
	for action in actions + [back]:
		if not action is String or not InputMap.has_action(action):
			return false
	_local_actions = actions.duplicate()
	_hand_back = back
	var valid_id := RegEx.create_from_string("\\A[A-Za-z0-9_.:-]{1,64}\\z")
	for target in get_tree().get_nodes_in_group("playrelay_target"):
		var id = target.get_meta("playrelay_id", "")
		if not target is Node2D or target == _player or not id is String:
			return false
		if not valid_id.search(id) or _targets.has(id):
			return false
		_targets[id] = target
	return not _targets.is_empty() and _bound()


func _bound() -> bool:
	var scene := get_tree().current_scene
	if not scene or not is_instance_valid(_player) or _player.is_queued_for_deletion():
		return false
	if scene != _player and not scene.is_ancestor_of(_player):
		return false
	if get_tree().get_nodes_in_group("playrelay_player") != [_player]:
		return false
	if get_tree().get_node_count_in_group("playrelay_target") != _targets.size():
		return false
	for id in _targets:
		var target: Node2D = _targets[id]
		if not is_instance_valid(target) or target.is_queued_for_deletion() or not scene.is_ancestor_of(target):
			return false
		if not target.is_in_group("playrelay_target") or target.get_meta("playrelay_id", "") != id:
			return false
	return true


func _disconnected() -> void:
	_seat = null
	set_physics_process(false)


func _physics_process(delta: float) -> void:
	if not _bound():
		_seat.free()
		return
	# Give native controls priority even over commands arriving on this tick.
	if _local_actions.any(func(action): return Input.is_action_pressed(action) or Input.is_action_just_pressed(action)):
		_seat.interrupt()
	elif Input.is_action_just_pressed(_hand_back):
		_seat.hand_back()
	_seat.begin_tick()
	if not _seat:
		return
	if not _seat.local:
		if _playing():
			_steer(delta)
		else:
			stop_controls()
	_seat.end_tick()


func _playing() -> bool:
	return _player.can_process() and _player.is_visible_in_tree() and not get_tree().paused


func _visible(target: Node2D) -> bool:
	return target.is_visible_in_tree() and _player.can_see(target)


func describe() -> Dictionary:
	return {"game": ProjectSettings.get_setting("application/config/name", "Godot"), "actions": [
		{"name": "approach", "mechanic": "walk", "version": 1, "permission": "player", "target": true,
			"precondition": "Active player and visible target with direct passage"},
		{"name": "interact", "mechanic": "use", "version": 1, "permission": "player", "target": true,
			"precondition": "Visible target in reach; game permits interaction"},
	]}


func observe() -> Dictionary:
	var entities := []
	for id in _targets:
		var target: Node2D = _targets[id]
		if _visible(target):
			entities.append({"id": id, "x": target.global_position.x, "y": target.global_position.y,
				"in_range": _player.in_reach(target)})
	return {"self": {"x": _player.global_position.x, "y": _player.global_position.y},
		"entities": entities, "objective": _player.objective_text(), "goal": _goal,
		"ui": {"paused": get_tree().paused, "local": _seat.local}}


func inspect() -> Dictionary:
	return {"velocity": _player.velocity.length(), "keys": _held, "stalled_seconds": _stalled}


func act(action: String, id: String) -> String:
	if action not in ["approach", "interact"]:
		return "unknown_action"
	if not _targets.has(id) or not _visible(_targets[id]):
		return "unknown_target"
	if not _playing():
		return "unavailable"
	var target: Node2D = _targets[id]
	if action == "interact":
		if not _player.in_reach(target):
			return "out_of_range"
		if not _player.try_interact(target):
			return "unavailable"
		stop_controls()
		relay_event.emit("interacted", {"target": id})
	else:
		stop_controls()
		_goal = id
		relay_event.emit("started", {"target": id})
	return ""


func apply_keys(keys: Array) -> void:
	if not _playing():
		return
	if "interact" in keys and "interact" not in _held:
		var nearby := _targets.keys().filter(func(id): return _visible(_targets[id]) and _player.in_reach(_targets[id]))
		if nearby.size() == 1:
			act("interact", nearby[0])
	_held = keys


func stop_controls() -> void:
	if _goal:
		relay_event.emit("cancelled", {"target": _goal})
	_goal = ""
	_held = []
	_stalled = 0.0
	_best_distance = INF
	if is_instance_valid(_player):
		_player.set_move_intent(Vector2.ZERO)


func _steer(delta: float) -> void:
	if not _goal:
		var x := int("right" in _held) - int("left" in _held)
		var y := int("down" in _held) - int("up" in _held)
		_player.set_move_intent(Vector2(x, y).normalized())
		return
	var target: Node2D = _targets[_goal]
	if not _visible(target):
		stop_controls()
		return
	var offset := target.global_position - _player.global_position
	if offset.length() < _best_distance:
		_best_distance = offset.length()
		_stalled = 0.0
	else:
		_stalled += delta
	if _player.in_reach(target):
		relay_event.emit("arrived", {"target": _goal})
	elif _stalled >= 1.0:
		relay_event.emit("blocked", {"target": _goal})
	else:
		_player.set_move_intent(offset.normalized())
		return
	_goal = ""
	stop_controls()
