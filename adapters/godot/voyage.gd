extends "paint.gd"

@onready var game := get_parent()
var time := 0.0
var face := 1
var bold := FontVariation.new()
var wake: Array[Vector2] = []
var flash := 0.0


func _ready() -> void:
	bold.base_font = ThemeDB.fallback_font
	bold.variation_embolden = 0.8
	game.relay_event.connect(_feedback)


func _feedback(kind: String, _data: Dictionary) -> void:
	if kind in ["collected", "opened"]:
		flash = 0.65
	elif kind == "restarted":
		wake.clear()
		flash = 0
		face = 1


func _process(delta: float) -> void:
	time += delta
	flash = maxf(0, flash - delta)
	if not game.boat.velocity.is_zero_approx():
		wake.append(game.boat.position)
		if game.boat.velocity.x:
			face = 1 if game.boat.velocity.x > 0 else -1
	if wake.size() > 22 or (wake and game.boat.velocity.is_zero_approx()):
		wake.pop_front()
	queue_redraw()


func _draw() -> void:
	for i in 42:
		var x := 24 + i*223 % 840 + 6*sin(time+i)
		var y := 209 + i*157 % 334
		var w := 8+6*sin(2*time+i)
		if i%3:
			line(x-w, y, x+w, y, FOAM, 2)
		else:
			line(x-w/2, y, x+w/2, y, MILK, 2)
			line(x, y-w/2, x, y+w/2, MILK, 2)
	_gate()
	if game.gate.collision_layer:
		for point in game.suns:
			oval(point.x, point.y+13, 18, 5, SHADE)
			var pos: Vector2 = point + Vector2(0, -6+4*sin(3*time+point.x))
			draw_circle(pos, 24, Color("fffcbd66"))
			draw_circle(pos, 17, OCHRE)
			draw_circle(pos, 14, SUN)
			sun(pos, 7, MILK, time)
	elif not game.menu:
		var glow := Vector2(995, 98)
		draw_circle(glow, 52+8*sin(time*4), Color("fffbb955"))
		sun(glow, 20, SUN, time*0.4)
		draw_circle(glow, 12, MILK)
	for i in wake.size():
		var pos := wake[i] + Vector2(0, 7*sin(i*2.7))
		draw_circle(pos, 2 + i*0.4, Color("bbfff6ad"))
	_boat(game.boat.position)
	_hud()


func _gate() -> void:
	var x: float = game.GATE.x
	if game.gate.collision_layer:
		line(x, 289, x, 424, INK, 12)
		for y in range(305, 419, 22):
			line(x, y, x, y+20, POPPY, 8)
			line(x, y, x, y+10, MILK, 8)
		draw_circle(game.GATE, 22, INK)
		sun(game.GATE, 10, SUN, time/2)
	else:
		for y in [293, 426]:
			line(x, y, x+90, y, INK, 12)
			line(x, y, x+90, y, LEAF, 7)
	for y in [296, 429]:
		draw_circle(Vector2(x,y), 14, INK)
		draw_circle(Vector2(x,y-5), 10, MILK)
		draw_circle(Vector2(x,y-5), 6, POPPY if game.gate.collision_layer else PINE)
	if game.gate.collision_layer and not game._in_range():
		x -= 61 + 5*sin(time*4)
		poly([x,346, x+19,360, x,374, x-10,374, x+8,360, x-10,346], MILK)


func _boat(at: Vector2) -> void:
	oval(at.x, at.y+7, 48, 12, SHADE)
	oval(at.x, at.y+4, 44, 7, FOAM)
	var bob := 2.8*sin(time*3)
	draw_set_transform(at + Vector2(0, bob), sin(time*3)*0.035, Vector2(face, 1))
	line(-5,-88,-5,-6,INK,5)
	poly([-7,-88, -34,-83, -7,-74], POPPY, 2.8)
	poly([-12,-65, -12,-25, -39,-25], MILK, 3.2)
	poly([0,-78, 20,-64, 34,-45, 40,-25, 0,-25], SUN, 4)
	poly([3,-74, 16,-63, 23,-52, 4,-62], MILK)
	sun(Vector2(15,-41), 8, OCHRE)
	rect(-28,-20,53,9,INK)
	poly([-42,-16, 45,-18, 27,3, -28,3], POPPY, 4)
	line(-36,-10,37,-12,MILK,4)
	draw_circle(Vector2(-16,-11), 9, INK)
	draw_circle(Vector2(-16,-11), 6, MILK)
	draw_circle(Vector2(-16,-11), 3, POPPY)
	draw_set_transform(Vector2.ZERO)
	if flash:
		for i in 12:
			var ray := Vector2.from_angle(i*PI/6)
			draw_circle(at + ray*(102-flash*82), flash*9, [SUN, MILK, POPPY][i%3])


func _pill(x: float, y: float, w: float, h: float, color: Color) -> void:
	for dy in [4, 0]:
		var fill := SHADE if dy else color
		var r := h/2
		rect(x+r, y+dy, w-h, h, fill)
		draw_circle(Vector2(x+r,y+r+dy), r, fill)
		draw_circle(Vector2(x+w-r,y+r+dy), r, fill)


func _text(x: float, y: float, value: String, size: int, color: Color, width := -1) -> void:
	var align := HORIZONTAL_ALIGNMENT_CENTER if width > 0 else HORIZONTAL_ALIGNMENT_LEFT
	draw_string(bold, Vector2(x, y), value, align, width, size, color)


func _hud() -> void:
	_pill(24,22,222,62,INK)
	sun(Vector2(60,53), 14, SUN, time/5)
	_text(91,64,"Sunpost",35,MILK)
	_pill(267,31,297,44,MILK)
	var status := "Sail to the lighthouse gate"
	if not game.gate.collision_layer:
		status = "Delivered!   R   Sail again"
	elif game._in_range():
		status = "SPACE   Deliver sunlight"
	_text(267,60,status,19,INK,297)
	_pill(782,22,162,55,INK)
	sun(Vector2(815,49), 11, SUN)
	_text(837,60,"%03d" % game.score,30,MILK,90)
	_pill(27,574,1098,57,INK)
	_text(57,609,"WASD  /  Arrows",18,SUN)
	_text(222,609,"Sail",18,MILK)
	_text(304,609,"SPACE",18,SUN)
	_text(376,609,"Deliver",18,MILK)
	_text(488,609,"P",18,SUN)
	_text(512,609,"Chart",18,MILK)
	_text(609,609,"R",18,SUN)
	_text(632,609,"Restart",18,MILK)
	var control := "Local helm"
	if game.relay:
		control = "TAB   Hand back" if game.relay.local else ("Agent helm" if game.relay.driver == "agent" else "Remote helm")
	_text(808,609,control,19,FOAM,298)
	if game._in_range() and game.gate.collision_layer:
		_pill(710,212,226,43,INK)
		_text(710,240,"SPACE   Deliver",19,SUN,226)
	if game.menu:
		rect(0,0,1152,648,Color("13345499"))
		rect(311,168,530,303,INK)
		rect(318,175,516,289,MILK)
		_text(318,237,"Your sailing chart",32,INK,516)
		_text(318,289,"Gather sun coins for 25 points each.",21,PINE,516)
		_text(318,332,"Sail to the striped gate and press Space",19,INK,516)
		_text(318,362,"to light the beacon for 100 points.",19,INK,516)
		_pill(475,392,202,45,INK)
		_text(475,421,"P   Resume",19,SUN,202)
