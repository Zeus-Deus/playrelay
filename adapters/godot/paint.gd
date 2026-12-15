extends Node2D
## A small palette of drawing primitives shared by the coast and animated sprites.

const INK := Color("163955")
const MILK := Color("fff9e2")
const SUN := Color("ffda53")
const OCHRE := Color("ff992d")
const POPPY := Color("fa5247")
const RED := Color("bd3444")
const FOAM := Color("aeffed")
const SHADE := Color("10668d88")
const LEAF := Color("66c875")
const PINE := Color("138877")


func rect(x, y, w, h, color: Color) -> void:
	draw_rect(Rect2(x, y, w, h), color)


func oval(x, y, rx, ry, color: Color) -> void:
	draw_set_transform(Vector2(x, y), 0, Vector2(rx, ry))
	draw_circle(Vector2.ZERO, 1, color)
	draw_set_transform(Vector2.ZERO)


func poly(points: Array, color: Color, outline := 0.0) -> void:
	var path := PackedVector2Array()
	for i in range(0, points.size(), 2):
		path.append(Vector2(points[i], points[i+1]))
	draw_colored_polygon(path, color)
	if outline:
		path.append(path[0])
		draw_polyline(path, INK, outline, true)


func line(x, y, u, v, color: Color, width := 3.0) -> void:
	draw_line(Vector2(x, y), Vector2(u, v), color, width, true)


func sun(at: Vector2, radius: float, color: Color, angle := 0.0) -> void:
	for i in 8:
		var ray := Vector2.from_angle(angle + i * PI / 4) * radius
		draw_line(at + ray * 1.22, at + ray * 1.65, color, radius * 0.26, true)
	draw_circle(at, radius, color)
