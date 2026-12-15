extends RefCounted
## One outbound, non-blocking v1 connection. A failed link is never replayed.

const MAX_REQUEST := 65536
const MAX_RESPONSE := 2097152
const MAX_PENDING := 2 * MAX_RESPONSE

var peer := StreamPeerTCP.new()
var attached := false
var _deadline: int
var _incoming := PackedByteArray()
var _outgoing := PackedByteArray()


func start(path: String) -> bool:
	if not OS.is_debug_build() or OS.has_feature("web") or path.get_file() != "adapter.json":
		return false
	var file := FileAccess.open(path, FileAccess.READ)
	if not file or file.get_length() > 1024:
		return false
	var ticket = JSON.parse_string(file.get_as_text())
	if not ticket is Dictionary or ticket.get("role") != "adapter" or ticket.get("v") != 1:
		return false
	var token = ticket.get("token")
	var port = ticket.get("port")
	if not token is String or token.length() != 64 or not token.is_valid_hex_number():
		return false
	if not port is float or port < 1 or port > 65535 or port != int(port):
		return false
	_deadline = Time.get_ticks_msec() + 3000
	if peer.connect_to_host("127.0.0.1", int(port)) != OK:
		return false
	return send({"v": 1, "op": "attach", "args": {}, "token": token})


func send(message: Dictionary) -> bool:
	var bytes := (JSON.stringify(message) + "\n").to_utf8_buffer()
	if bytes.size() > MAX_RESPONSE or _outgoing.size() + bytes.size() > MAX_PENDING:
		return false
	_outgoing.append_array(bytes)
	return true


func idle() -> bool:
	return _outgoing.is_empty()


func flush() -> bool:
	if _outgoing.is_empty() or peer.get_status() == StreamPeerTCP.STATUS_CONNECTING:
		return true
	var result := peer.put_partial_data(_outgoing)
	if result[0] != OK:
		return false
	_outgoing = _outgoing.slice(result[1])
	return true


func poll(handler: Callable) -> bool:
	if peer.poll() != OK or (not attached and Time.get_ticks_msec() > _deadline):
		return false
	if peer.get_status() == StreamPeerTCP.STATUS_CONNECTING:
		return true
	if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		return false
	var size := mini(peer.get_available_bytes(), MAX_REQUEST - _incoming.size())
	if size > 0:
		var read := peer.get_partial_data(size)
		if read[0] != OK:
			return false
		_incoming.append_array(read[1])
	# Limit work even when a client keeps issuing new requests.
	for i in 16:
		var end := _incoming.find(10)
		if end < 0:
			return _incoming.size() < MAX_REQUEST
		var message = JSON.parse_string(_incoming.slice(0, end).get_string_from_utf8())
		_incoming = _incoming.slice(end + 1)
		if not message is Dictionary or message.get("v") != 1:
			return false
		if not attached:
			if not message.get("result") is Dictionary or not message.result.get("lab") is bool:
				return false
			attached = true
			peer.set_no_delay(true)
			continue
		if not message.get("id") is float or not message.get("args") is Dictionary:
			return false
		if not message.get("role") is String or not message.get("op") is String:
			return false
		var response: Dictionary = handler.call(message.role, message.op, message.args)
		response.v = 1
		response.id = int(message.id)
		if not send(response):
			return false
	return true
