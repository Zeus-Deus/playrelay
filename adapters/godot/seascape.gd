extends "paint.gd"
## Static scenery, cached separately from the animated surface.

const SAND := Color("ffe395")
const CLAY := Color("e4975e")


func _draw() -> void:
	for y in range(0, 196, 2):
		rect(0, y, 1152, 2, Color("52c5f5").lerp(Color("fff4c4"), y / 196.0))
	for radius in [83, 64, 51]:
		draw_circle(Vector2(722, 107), radius, Color("fff8a64d"))
	draw_circle(Vector2(722, 107), 43, Color("fff8ae"))
	for cloud in [Vector3(0, 116, 1.4), Vector3(385, 88, 1), Vector3(595, 123, 0.7),
			Vector3(826, 82, 0.76), Vector3(1110, 145, 1.32)]:
		draw_set_transform(Vector2(cloud.x, cloud.y), 0, Vector2.ONE * cloud.z)
		for puff in [Vector3(-58, -12, 14), Vector3(-29, -23, 24), Vector3(1, -32, 34),
				Vector3(31, -15, 20), Vector3(61, -9, 10)]:
			draw_circle(Vector2(puff.x, puff.y), puff.z, MILK)
		rect(-59, -17, 120, 17, MILK)
	draw_set_transform(Vector2.ZERO)
	for bird in [Vector2(490, 112), Vector2(525, 91), Vector2(554, 103), Vector2(806, 124)]:
		for side in [-1, 1]:
			draw_arc(bird + Vector2(10 * side, 6), 12, 3.76, 5.67, 12, INK, 2.6, true)
	for layer in 2:
		var ridge := PackedVector2Array([Vector2(0, 200)])
		for x in range(0, 1180, 12):
			var y := 153 + layer * 24 + 14 * sin(x * 0.017 + layer) + 10 * sin(x * 0.04)
			ridge.append(Vector2(x, minf(y, 195)))
		ridge.append(Vector2(1180, 200))
		draw_colored_polygon(ridge, [Color("8cced2"), Color("4db8b8")][layer])
	for y in range(191, 648, 3):
		rect(0, y, 1152, 3, Color("55e2d5").lerp(Color("077cb5"), (y-191.0)/405))
	line(0, 192, 1152, 192, FOAM, 4)
	var rng := RandomNumberGenerator.new()
	rng.seed = 72
	for i in 134:
		var x := rng.randi_range(0, 1150)
		var y := rng.randi_range(200, 570)
		oval(x, y, rng.randi_range(6, 40), rng.randf_range(1, 3), Color("acffeb40"))
	for i in 6:
		var x := 36 + i * 45
		var y := 135 + int(13 * sin(i * 2.0))
		rect(x-21, y, 44, 192-y, [MILK, SAND, Color("ffb294")][i%3])
		poly([x-25,y, x-10,y-17, x+13,y-17, x+25,y], [POPPY, RED][i%2])
		for dx in [-14, 4]:
			rect(x+dx, y+7, 9, 13, INK)
		rect(x-5, 177, 12, 15, PINE)
	rect(0, 185, 292, 12, CLAY)
	for x in range(0, 294, 28):
		rect(x, 183, 9, 22, INK)
		rect(x, 182, 9, 4, MILK)
	for point in get_parent().SHOALS:
		_islet(point.x, point.y)
	oval(1060, 265, 172, 59, FOAM)
	oval(1060, 259, 171, 56, CLAY)
	oval(1060, 249, 167, 53, SAND)
	oval(1060, 236, 146, 44, LEAF)
	_islet(1117, 239)
	_lighthouse()
	oval(1070, 532, 196, 121, FOAM)
	oval(1070, 535, 189, 117, SAND)
	oval(1081, 545, 150, 100, LEAF)
	_islet(975, 506)
	_islet(1104, 514)
	for y in [278, 411]:
		rect(892, y+11, 144, 37, SHADE)
		rect(890, y, 144, 40, INK)
		for x in range(892, 1030, 18):
			rect(x, y+2, 16, 29, CLAY)
			rect(x, y+2, 16, 21, SAND)
			rect(x+6, y+5, 4, 3, CLAY)
	# Breakwater along the southern edge of the navigable channel.
	for x in range(0, 1152, 48):
		oval(x, 582, 44, 33, FOAM)
		oval(x, 584, 42, 30, SAND)
	rect(0, 574, 1152, 80, SAND)


func _islet(x: float, y: float) -> void:
	oval(x, y+8, 63, 42, SHADE)
	oval(x, y, 62, 42, FOAM)
	oval(x, y-2, 58, 39, CLAY)
	oval(x, y-7, 56, 35, SAND)
	oval(x-5, y-16, 45, 28, LEAF)
	for i in [-1, 1]:
		var crown := Vector2(x+i*23, y-76+i*12)
		var trunk := Vector2(x+i*11, y-8)
		draw_line(trunk, crown, INK, 11, true)
		draw_line(trunk, crown, CLAY, 7, true)
		draw_set_transform(crown)
		for side in [-1, 1]:
			poly([0,2, 8*side,-11, 26*side,-10, 37*side,7, 19*side,1, 18*side,6], PINE)
			poly([0,0, 4*side,-18, 19*side,-28, 29*side,-24, 14*side,-14], LEAF)
			poly([0,0, 15*side,3, 21*side,14, 20*side,24], PINE)
		draw_set_transform(Vector2.ZERO)
	for dx in [-33, -21, 29]:
		oval(x+dx, y+4, 11, 8, PINE)
		oval(x+dx-2, y, 8, 6, LEAF)
		oval(x+dx, y-3, 3, 3, MILK)


func _lighthouse() -> void:
	draw_set_transform(Vector2(995, 246))
	poly([-44,0, -23,-132, 23,-132, 44,0], MILK, 5)
	poly([-35,-46, -30,-78, 30,-78, 35,-46], POPPY)
	poly([-27,-99, -22,-130, 22,-130, 27,-99], POPPY)
	poly([11,-130, 21,-130, 41,-3, 20,-3], Color("99405444"))
	for y in [-108, -64, -18]:
		draw_circle(Vector2(0,y), 9, INK)
		draw_circle(Vector2(0,y), 5, FOAM)
	rect(-48,-4,96,10,INK)
	rect(-23,-159,46,29,INK)
	rect(-18,-156,36,23,SUN)
	for x in [-35, -13, 10, 33]:
		rect(x,-145,3,16,INK)
	rect(-36,-145,72,3,INK)
	rect(-38,-131,76,8,INK)
	poly([-30,-158, 0,-181, 30,-158], POPPY, 4)
	line(0,-180,0,-203,INK,4)
	poly([2,-204, 34,-198, 2,-190], POPPY)
	draw_set_transform(Vector2.ZERO)
