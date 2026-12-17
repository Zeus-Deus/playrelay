extends Node2D

signal relay_event(kind: String, data: Dictionary)

const GATE := Vector2(921, 360)
const REACH := 88.0
const SUNS := [Vector2(272, 475), Vector2(504, 374), Vector2(688, 260)]
const SPEED := 254.0
const SHOALS := [Vector2(385, 230), Vector2(689, 516)]
const KEYS := {
	KEY_W: "up", KEY_UP: "up", KEY_S: "down", KEY_DOWN: "down",
	KEY_A: "left", KEY_LEFT: "left", KEY_D: "right", KEY_RIGHT: "right",
	KEY_SPACE: "interact", KEY_P: "menu", KEY_R: "restart",
}

@onready var boat: CharacterBody2D = $Boat
@onready var berth := boat.position
var relay: Node
var goal := ""
var menu := false
var held: Array = []
var gate: StaticBody2D
var steps := 0
var score := 0
var suns := SUNS.duplicate()
var blocked_ticks := 0
var pilotage := false
var destination := GATE


func _ready() -> void:
	for edge in [Rect2(-50, 0, 50, 648), Rect2(1152, 0, 50, 648),
			Rect2(0, 0, 1152, 195), Rect2(0, 552, 1152, 100),
			Rect2(895, 190, 260, 118), Rect2(895, 412, 260, 150)]:
		_wall(edge)
	for point in SHOALS:
		var rock := CircleShape2D.new()
		rock.radius = 47
		_obstacle(point, rock)
	gate = _wall(Rect2(GATE.x - 12, 308, 24, 104))
	var args := OS.get_cmdline_user_args()
	pilotage = "--pilotage" in args
	var flag := args.find("--playrelay")
	if OS.is_debug_build() and not OS.has_feature("web") and flag >= 0 and flag + 1 < args.size():
		relay = load("res://addons/playrelay/seat.gd").new()
		add_child(relay)
		relay.disconnected.connect(func(): relay = null)
		if not relay.start(args[flag + 1], "--playrelay-video" in args):
			relay.queue_free()
			relay = null


func _wall(bounds: Rect2) -> StaticBody2D:
	var shape := RectangleShape2D.new()
	shape.size = bounds.size
	return _obstacle(bounds.get_center(), shape)


func _obstacle(at: Vector2, shape: Shape2D) -> StaticBody2D:
	var body := StaticBody2D.new()
	var collider := CollisionShape2D.new()
	collider.shape = shape
	body.position = at
	body.add_child(collider)
	add_child(body)
	return body


func describe() -> Dictionary:
	var info := {"game": "Sunpost", "actions": [
		{"name": "approach", "mechanic": "sail", "permission": "player", "version": 1,
			"precondition": "Chart closed; visible target with clear passage"},
		{"name": "interact", "mechanic": "deliver", "permission": "player", "version": 1,
			"precondition": "Chart closed; unopened gate in range"},
	]}
	if pilotage:
		info.actions[0].merge({"target":true, "target_kind":"entity", "completion":"moored"})
		info.actions[1].merge({"target":true, "target_kind":"entity", "completion":"opened"})
		info.actions.append({"name":"sail", "target":true, "target_kind":"route", "completion":"landfall",
			"mechanic":"pilotage", "permission":"player", "version":1,
			"precondition":"Chart closed; follow a nearby uncollected light"})
	return info


func _routes() -> Array:
	var routes := []
	for point in suns:
		if boat.position.distance_to(point) <= 310:
			routes.append({"id":"light_%d" % SUNS.find(point), "label":"Sunlight", "action":"sail",
				"x":point.x, "y":point.y})
	return routes


func _in_range() -> bool:
	return boat.position.distance_to(GATE) <= REACH


func observe() -> Dictionary:
	var view := {"self": {"x": boat.position.x, "y": boat.position.y}, "goal": goal,
		"ui": {"menu": menu}, "score": score,
		"objective": "Open" if not gate.collision_layer else "Deliver sunlight to the lighthouse gate",
		"entities": [{"id": "gate", "label": "Lighthouse gate", "x": GATE.x, "y": GATE.y,
			"in_range": _in_range()}]}
	if pilotage:
		view.routes = _routes()
		if boat.position.distance_to(GATE) > 310:
			view.entities = []
	return view


func inspect() -> Dictionary:
	return {"input_ticks": steps, "velocity": boat.velocity.length(), "keys": held,
		"gate_blocking": bool(gate.collision_layer),
		"submerged": {"id": "hidden", "x": $Submerged.position.x, "y": $Submerged.position.y}}


func stop_controls() -> void:
	if goal:
		relay_event.emit("cancelled", {"target": goal})
	goal = ""
	held = []
	boat.velocity = Vector2.ZERO


func act(action: String, target: String) -> String:
	if pilotage and action == "sail":
		if menu:
			return "menu_open"
		for route in _routes():
			if route.id == target:
				goal = target
				destination = Vector2(route.x, route.y)
				blocked_ticks = 0
				relay_event.emit("started", {"target": goal})
				return ""
		return "not_visible"
	if action not in ["approach", "interact"]:
		return "unknown_action"
	if target != "gate":
		return "unknown_target"
	if menu:
		return "menu_open"
	if action == "approach":
		if pilotage and boat.position.distance_to(GATE) > 310:
			return "not_visible"
		destination = GATE
		blocked_ticks = 0
		goal = target
		relay_event.emit("started", {"target": goal})
		return ""
	if not gate.collision_layer:
		return "already_open"
	if not _in_range():
		return "out_of_range"
	gate.collision_layer = 0
	score += 100
	goal = ""
	relay_event.emit("opened", {"target": target, "score": score})
	return ""


func apply_keys(keys: Array) -> void:
	if "restart" in keys and "restart" not in held:
		boat.position = berth
		gate.collision_layer = 1
		score = 0
		suns = SUNS.duplicate()
		menu = false
		relay_event.emit("restarted", {})
	elif "menu" in keys and "menu" not in held:
		menu = not menu
		relay_event.emit("menu", {"open": menu})
	elif "interact" in keys and "interact" not in held:
		act("interact", "gate")
	held = keys


func _physics_process(_delta: float) -> void:
	if relay:
		relay.begin_tick()
	var keys := []
	for key in KEYS:
		if Input.is_key_pressed(key) and KEYS[key] not in keys:
			keys.append(KEYS[key])
	if relay and keys:
		relay.interrupt()
	if not relay or relay.local:
		apply_keys(keys)
		if relay and not keys and Input.is_key_pressed(KEY_TAB):
			relay.hand_back()
	_sail()
	if relay:
		relay.end_tick()


func _sail() -> void:
	if menu:
		boat.velocity = Vector2.ZERO
		return
	var direction := Vector2(int("right" in held) - int("left" in held),
		int("down" in held) - int("up" in held)).normalized()
	if goal:
		direction = boat.position.direction_to(destination)
	boat.velocity = direction * SPEED
	if not direction.is_zero_approx():
		steps += 1
		boat.move_and_slide()
		if gate.collision_layer:
			for i in range(suns.size() - 1, -1, -1):
				if boat.position.distance_to(suns[i]) < 44:
					suns.remove_at(i)
					score += 25
					relay_event.emit("collected", {"score": score})
	if goal:
		blocked_ticks = blocked_ticks + 1 if boat.get_position_delta().length() < 0.1 else 0
		if blocked_ticks > 15:
			relay_event.emit("blocked", {"target": goal})
			goal = ""
			boat.velocity = Vector2.ZERO
	if goal and destination != GATE and destination not in suns:
		relay_event.emit("landfall", {"target": goal})
		goal = ""
		boat.velocity = Vector2.ZERO
	elif goal and _in_range():
		relay_event.emit("moored" if pilotage else "arrived", {"target": goal})
		goal = ""
		boat.velocity = Vector2.ZERO
