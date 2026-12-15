extends SceneTree


func _initialize() -> void:
	_start.call_deferred()


func _start() -> void:
	change_scene_to_file(ProjectSettings.get_setting("application/run/main_scene"))
	await scene_changed
	var game := current_scene
	await game.relay.disconnected
	var stopped: Vector2 = game.boat.position
	for i in 5:
		await physics_frame
		if game.relay or game.goal or game.held or game.boat.velocity != Vector2.ZERO or game.boat.position != stopped:
			quit(1)
			return
	print("Stopped on unload")
	quit()
