extends CharacterBody2D

const SPEED := 200.0
const REACH := 56.0

@onready var gate: StaticBody2D = $"../Barrier"
var intent := Vector2.ZERO


func _draw() -> void:
	draw_circle(Vector2.ZERO, 15, Color("78e8d5"))
	draw_circle(Vector2(5, -3), 5, Color("122031"))


func set_move_intent(direction: Vector2) -> void:
	intent = direction.limit_length()


func can_see(target: Node2D) -> bool:
	return target == gate and gate.is_visible_in_tree()


func in_reach(target: Node2D) -> bool:
	return can_see(target) and global_position.distance_to(target.global_position) <= REACH


func objective_text() -> String:
	return "Open" if gate.collision_layer == 0 else "Open the gate"


func try_interact(target: Node2D) -> bool:
	if not in_reach(target) or gate.collision_layer == 0:
		return false
	gate.collision_layer = 0
	$"../Barrier/Stripe".scale.y = 0.1
	$"../Barrier/Stripe".color = Color("78e8d5")
	$"../Status".text = "NIGHT SHIFT    /    " + objective_text()
	return true


func _physics_process(delta: float) -> void:
	var direction := Input.get_vector("ui_left", "ui_right", "ui_up", "ui_down")
	if direction != Vector2.ZERO:
		set_move_intent(direction)
	if Input.is_action_just_pressed("ui_accept"):
		try_interact(gate)
	var step := (position + intent * SPEED * delta).clamp(Vector2(16, 120), Vector2(784, 280))
	velocity = (step - position) / delta
	move_and_slide()
	intent = Vector2.ZERO
