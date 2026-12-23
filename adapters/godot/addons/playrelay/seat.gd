extends Node
## Attach as a child of a game implementing the hooks documented in README.md.

signal disconnected

const Link = preload("link.gd")
const READERS := ["player", "human", "spectator", "inspector", "developer"]
const HISTORY := 128

var driver := "agent"
var local := false
var _game: Node
var _link: Link
var _lease := ""
var _expires := 0
var _tick := 0
var _seq := 0
var _notified := 0
var _video := false
var _next_frame := 0
var _events: Array[Dictionary] = []


func start(path: String, video := false) -> bool:
	if not OS.is_debug_build() or _link != null:
		return false
	var link := Link.new()
	if not link.start(path):
		return false
	_link = link
	_game = get_parent()
	_game.relay_event.connect(_record)
	_video = video and DisplayServer.get_name() != "headless"
	if _video:
		RenderingServer.frame_post_draw.connect(_capture)
	_rotate()
	return true


func _capture() -> void:
	var now := Time.get_ticks_msec()
	if now < _next_frame or not _link.attached or not _link.idle():
		return
	_next_frame = now + 125
	var image := get_viewport().get_texture().get_image()
	if image == null or image.is_empty():
		return
	var scale := minf(1, 1152.0 / maxi(image.get_width(), image.get_height()))
	if scale < 1:
		image.resize(maxi(1, roundi(image.get_width() * scale)), maxi(1, roundi(image.get_height() * scale)))
	var jpeg := image.save_jpg_to_buffer(0.85)
	if not jpeg.is_empty():
		_link.send({"v": 1, "frame": {"number": now, "jpeg": Marshalls.raw_to_base64(jpeg)}})


func _rotate() -> void:
	_lease = Crypto.new().generate_random_bytes(32).hex_encode()


func _stop() -> void:
	_expires = 0
	_game.stop_controls()


func _exit_tree() -> void:
	if not _link:
		return
	_stop()
	_game.relay_event.disconnect(_record)
	if _video:
		RenderingServer.frame_post_draw.disconnect(_capture)
	_link.peer.disconnect_from_host()
	_link = null
	_lease = ""
	disconnected.emit()


func _handoff(to: String, keyboard := false) -> void:
	_stop()
	_rotate()
	driver = to
	local = keyboard
	_record("handoff", {"driver": driver, "local": local})


func interrupt() -> void:
	if not local:
		_handoff("human", true)


func hand_back() -> void:
	if local:
		_handoff("agent")


func _record(kind: String, data: Dictionary) -> void:
	_seq += 1
	_events.append({"seq": _seq, "tick": _tick, "kind": kind, "data": data.duplicate(true)})
	if _events.size() > HISTORY:
		_events.pop_front()


func _detach() -> void:
	if _link.attached and "--playrelay-exit" in OS.get_cmdline_user_args():
		get_tree().quit()
	queue_free()
	get_parent().remove_child(self)


func begin_tick() -> void:
	_tick += 1
	if _expires and Time.get_ticks_msec() >= _expires:
		_stop()
		_record("input_expired", {})
	if not _link.poll(_dispatch):
		_detach()


func end_tick() -> void:
	if _link.attached and _seq != _notified:
		if not _link.send({"v": 1, "seq": _seq}):
			_detach()
			return
		_notified = _seq
	if not _link.flush():
		_detach()


func _error(code: String) -> Dictionary:
	return {"error": {"code": code}}


func _reply(result: Dictionary) -> Dictionary:
	result.tick = _tick
	result.seq = _seq
	return {"result": result}


func _dispatch(role: String, op: String, args: Dictionary) -> Dictionary:
	if role not in READERS:
		return _error("forbidden")
	match op:
		"describe":
			var info: Dictionary = _game.describe()
			info.adapter_release = "0.5.2"
			var v := Engine.get_version_info()
			var patch := ".%d" % v.patch if v.patch else ""
			info.engine = "Godot %d.%d%s.%s.%s.%s" % [v.major, v.minor, patch, v.status, v.build, v.hash.left(9)]
			info.rate = Engine.physics_ticks_per_second
			info.capabilities = ["observe", "events", "wait", "act", "cancel", "takeover", "input", "release", "inspect"]
			if _video:
				info.capabilities.append("frame")
			return _reply(info)
		"observe":
			var view: Dictionary = _game.observe()
			view.driver = driver
			if driver == "agent" and role == "player":
				view.lease = _lease
			return _reply(view)
		"events":
			var after := int(args.after)
			var lost := after < _seq - _events.size() or after > _seq
			return _reply({"events": _events.filter(func(e): return e.seq > after), "lost": lost})
		"inspect":
			if role not in ["inspector", "developer"]:
				return _error("forbidden")
			return _reply(_game.inspect())
		"act", "cancel":
			if role != "player":
				return _error("forbidden")
			if driver != "agent" or args.get("lease") != _lease:
				return _error("stale_lease")
			if op == "cancel":
				_stop()
			else:
				var refusal: String = _game.act(args.action, args.get("target", ""))
				if refusal:
					return _error(refusal)
		"takeover", "input", "release":
			if role != "human":
				return _error("forbidden")
			if op == "takeover":
				if local:
					return _error("local_control")
				_handoff("human")
				return _reply({"driver": driver, "lease": _lease})
			if driver != "human" or local or args.get("lease") != _lease:
				return _error("stale_lease")
			if op == "release":
				_handoff("agent")
			else:
				_expires = 0 if args.keys.is_empty() else Time.get_ticks_msec() + 400
				_game.apply_keys(args.keys)
		_:
			return _error("unsupported")
	return _reply({"driver": driver})
