"""Single source for permission checks, argument validation and tool discovery."""

VERSION = 1
ROLES = ("player", "spectator", "human", "inspector", "developer")
MAX_CURSOR = (1 << 53) - 1


def _object(required, **properties):
    return {
        "type": "object",
        "properties": properties,
        "required": required.split(),
        "additionalProperties": False,
    }


def _integer(low, high):
    return {"type": "integer", "minimum": low, "maximum": high}


def _list(items, limit, *, unique=False):
    return {"type": "array", "items": items, "maxItems": limit, "uniqueItems": unique}


_NAME: dict = {"type": "string", "minLength": 1, "maxLength": 64, "pattern": "^[A-Za-z0-9_.:-]+$"}
_CURSOR = _integer(0, MAX_CURSOR)
_KEYS = _list(
    {"type": "string", "enum": ["up", "down", "left", "right", "interact", "menu", "restart"]},
    7,
    unique=True,
)
_STEP = _object("action ticks", action=_NAME, target=_NAME, ticks=_integer(0, 3600))
_SETTING = _object("key value", key=_NAME, value=_integer(-1_000_000, 1_000_000))
_LAB = ("developer",)
_DEBUG = ("inspector", "developer")
_HANDS = ("human",)
_PLAYER = ("player",)
_INTENTS = _list(
    _object("action", action=_NAME, target=_NAME, until=_NAME, within_ms=_integer(1, 30000)), 32
)
_INTENTS["minItems"] = 1


_OPERATIONS = {
    "describe": (
        ROLES,
        True,
        "Discover the game's capabilities, actions, preconditions and simulation rate.",
        _object(""),
    ),
    "observe": (
        ROLES,
        True,
        "Read the seat's visible entities, objective, input focus, event cursor and current goal.",
        _object(""),
    ),
    "events": (
        ROLES,
        True,
        "Read events strictly after a cursor. If lost, observe again.",
        _object("after", after=_CURSOR),
    ),
    "wait": (
        ROLES,
        True,
        "Wait for an event after seq, without stopping the game. Default 3000 ms.",
        _object("after", after=_CURSOR, timeout_ms=_integer(1, 30000)),
    ),
    "act": (
        _PLAYER,
        False,
        "Issue one action. For uninterrupted chains use plan; cancel before replacing an active plan. With the keys "
        "capability, action=press taps any key or button a player has, with its engine name as target, such as "
        "SpaceBar, E or LeftMouseButton, also while you steer. In menus use keys, not clicks. describe lists known ones as controls; "
        "a game may read more. Prefer a named action where the game offers one: it says whether it worked.",
        _object("lease action", lease=_NAME, action=_NAME, target=_NAME),
    ),
    "steer": (
        _PLAYER,
        False,
        "Look and move freely, like a hand on mouse and keyboard. Returns what you see now, so you can steer again "
        "at once: only the fields you pass change and the player keeps going. face turns to an entity in view or in "
        "recalled and keeps it centred; with move=forward you stop in front of it. Otherwise turn is degrees from now "
        "(right is positive) and pitch is an angle (up is positive). Moving ends after ticks (60 is about a second) "
        "with a steered event, so ask for more than you need to think, and decide the next move while this one runs. "
        "stuck means you walked against something: look, then turn. see_ms waits that long, or until the move ends, "
        "before it returns the view, together with the picture if the game renders one. "
        "hold keeps keys down meanwhile, for whatever this game has on them: sprint, crouch, aim, block, climb. It "
        "takes engine key names such as LeftShift, replaces the keys held before, and [] lets go. All keys are "
        "released when the move ends. "
        "Replaces a running plan, unless keep_plan=true: then queued moves such as jumps or grapples go on while you "
        "walk, look and hold keys. Use pursue or plan to go somewhere and use it. Needs the steer capability; hold alone needs only keys.",
        _object(
            "lease ticks",
            lease=_NAME,
            face=_NAME,
            turn=_integer(-180, 180),
            pitch=_integer(-80, 80),
            move={
                "type": "string",
                "enum": ["none", "forward", "back", "left", "right", "forward_left", "forward_right"],
            },
            hold=_list(_NAME, 8, unique=True),
            ticks=_integer(1, 600),
            see_ms=_integer(0, 3000),
            keep_plan={"type": "boolean"},
        ),
    ),
    "discover": (
        _PLAYER,
        True,
        "Survey visible targets, objective, actions and last-seen IDs. detail=spatial adds typed action "
        "candidates, offsets, motion and visibility changes since the last spatial survey. Memory is not visibility.",
        _object("", detail={"type": "string", "enum": ["spatial"]}),
    ),
    "plan": (
        _PLAYER,
        False,
        "Queue up to 32 legal player actions. Returns immediately. Approach already waits for arrival. "
        "Never add until to approach; other actions may use it to wait for a named event. For moves back to back, such "
        "as one grapple after another, give each step within_ms: it then runs the moment the game accepts it, instead "
        "of failing while the last move still runs or the target is not in view or reach yet. In Unreal games until=landed waits for "
        "the player's feet to touch the ground, so jump, land and jump again need no pause. "
        "Think ahead: append with the running plan ID and offset=its total step count. "
        "Use progress for outcomes. timeout_ms bounds each event wait. Handoff cancels the queue.",
        _object(
            "lease steps",
            lease=_NAME,
            steps=_INTENTS,
            append=_NAME,
            offset=_integer(1, MAX_CURSOR),
            timeout_ms=_integer(100, 60000),
        ),
    ),
    "explore": (
        _PLAYER,
        False,
        "Visit up to limit currently or subsequently visible targets, nearest first. Re-survey at each stop. "
        "No interactions unless allowed by ID in interact. Optionally pair route_action with route_limit "
        "to traverse that many distinct offered routes when no unvisited targets are visible. Stops on failure or takeover.",
        _object(
            "lease limit",
            lease=_NAME,
            limit=_integer(1, 16),
            route_action=_NAME,
            route_limit=_integer(1, 32),
            interact=_list(_NAME, 16, unique=True),
            targets=_list(_NAME, 32, unique=True),
            timeout_ms=_integer(100, 60000),
        ),
    ),
    "pursue": (
        _PLAYER,
        False,
        "Reach one target by ID. Reconsider after each step; via permits approach to visible landmarks, "
        "route_action authorizes routes offered by the game. Optional use is a targeted action at the destination only. "
        "Returns a plan ID. Monitor progress or cancel. limit bounds decisions; timeout_ms bounds each step.",
        _object(
            "lease target limit",
            lease=_NAME,
            target=_NAME,
            limit=_integer(1, 64),
            via=_list(_NAME, 64, unique=True),
            route_action=_NAME,
            use=_NAME,
            timeout_ms=_integer(100, 600000),
        ),
    ),
    "progress": (
        _PLAYER,
        True,
        "Read current or last plan, outcomes and tick timings. Optional timeout_ms waits for termination; "
        "use refill to wake early when that many queued actions remain. Use id to reject a superseded plan.",
        _object("", id=_NAME, refill=_integer(1, 31), timeout_ms=_integer(1, 30000)),
    ),
    "cancel": (
        _PLAYER,
        False,
        "Release the agent's pending action and inputs.",
        _object("lease", lease=_NAME),
    ),
    "takeover": (
        _HANDS,
        False,
        "Stop the agent and issue a new human lease.",
        _object("", attachment=_NAME),
    ),
    "release": (
        _HANDS,
        False,
        "Release held input and hand back to the agent.",
        _object("lease", lease=_NAME, attachment=_NAME),
    ),
    "input": (
        _HANDS,
        False,
        "Replace held controls; refresh while held. Empty keys releases them.",
        _object(
            "lease keys",
            lease=_NAME,
            attachment=_NAME,
            keys=_KEYS,
            dx=_integer(-2048, 2048),
            dy=_integer(-2048, 2048),
            aux=_integer(0, 65535),
        ),
    ),
    "audio": (
        ("spectator", "human"),
        True,
        "Read stereo PCM16 game audio after a sample cursor; start at zero.",
        _object("after", after=_CURSOR),
    ),
    "presence": (
        ("spectator",),
        True,
        "Seconds since anyone played or watched. Answered by the broker, never the game.",
        _object(""),
    ),
    "frame": (
        ("player", "spectator", "human"),
        True,
        "See the game's current picture, exactly what is on the player's screen. Look whenever the listed entities do "
        "not explain the place: what blocks the way, where a path leads, what is worth a visit. Needs a rendered game "
        "with the frame capability.",
        _object(""),
    ),
    "inspect": (
        _DEBUG,
        True,
        "Inspect game-specific diagnostics, action routing and active mechanics.",
        _object(""),
    ),
    "profile": (_DEBUG, True, "Read recent frame and controller timing samples.", _object("")),
    "checkpoint": (
        _LAB,
        False,
        "Save an in-process checkpoint of an idle world.",
        _object("name", name=_NAME),
    ),
    "restore": (
        _LAB,
        False,
        "Restore an idle checkpoint; invalidates all prior seat leases.",
        _object("lease name", lease=_NAME, name=_NAME),
    ),
    "branch": (
        _LAB,
        False,
        "Run actions and fixed ticks on a disposable checkpoint copy, never the main world.",
        _object("name steps", name=_NAME, steps=_list(_STEP, 64), changes=_list(_SETTING, 16)),
    ),
    "record": (
        _LAB,
        False,
        "Begin a tick-indexed input recording from the current state.",
        _object("name", name=_NAME),
    ),
    "finish": (_LAB, False, "Seal the recording and return its tick and input counts.", _object("")),
    "replay": (
        _LAB,
        False,
        "Rerun recorded inputs on a copy and locate the first divergent tick. Optionally compare rules.",
        _object("name", name=_NAME, changes=_list(_SETTING, 16)),
    ),
    "tune": (
        _LAB,
        False,
        "Validate and replace declared integer rules at an idle tick boundary with revision checking.",
        _object("lease revision changes", lease=_NAME, revision=_CURSOR, changes=_list(_SETTING, 16)),
    ),
    "pace": (
        _LAB,
        False,
        "Set simulation speed. Zero pauses fixed ticks. Human takeover returns to real time.",
        _object("lease speed", lease=_NAME, speed=_integer(0, 32)),
    ),
    "step": (
        _LAB,
        False,
        "Advance a paused world by fixed ticks.",
        _object("lease ticks", lease=_NAME, ticks=_integer(1, 600)),
    ),
}


def _copy(value):
    if isinstance(value, dict):
        return {key: _copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy(item) for item in value]
    return value


def tools_for(role: str) -> dict[str, dict]:
    return {
        name: {
            "name": name,
            "description": description,
            "inputSchema": _copy(schema),
            "readOnly": read_only,
        }
        for name, (roles, read_only, description, schema) in _OPERATIONS.items()
        if role in roles
    }


def _problem(schema: dict, value: object, path: str = "") -> str:
    """Empty when valid. Names fields and rules, never the rejected value."""
    here = f"{path}: " if path else ""
    if schema is _NAME:
        valid = (
            isinstance(value, str)
            and schema["minLength"] <= len(value) <= schema["maxLength"]
            and value.isascii()
            and all(c.isalnum() or c in "_.:-" for c in value)
        )
        return "" if valid else f"{here}use 1 to 64 letters, digits or _ . : -"
    if "enum" in schema:
        return "" if value in schema["enum"] else f"{here}use one of {', '.join(schema['enum'])}"
    if schema["type"] == "boolean":
        return "" if type(value) is bool else f"{here}use true or false"
    if schema["type"] == "integer":
        low, high = schema["minimum"], schema["maximum"]
        return (
            ""
            if type(value) is int and low <= value <= high
            else f"{here}use an integer from {low} to {high}"
        )
    if schema["type"] == "object":
        if not isinstance(value, dict):
            return f"{here}use an object"
        fields = schema["properties"]
        for key in value:
            if key not in fields:
                name = f"field {key}" if valid_name(key) else "field"
                return f"{here}unknown {name}; allowed: {', '.join(fields) or 'none'}"
        for key in schema["required"]:
            if key not in value:
                return f"{here}missing field {key}"
        for key, item in value.items():
            if found := _problem(fields[key], item, f"{path}.{key}" if path else key):
                return found
        return ""
    low, high = schema.get("minItems", 0), schema["maxItems"]
    if not isinstance(value, list) or not low <= len(value) <= high:
        return f"{here}use a list of {low} to {high} items"
    for index, item in enumerate(value):
        if found := _problem(schema["items"], item, f"{path}[{index}]"):
            return found
    if schema["uniqueItems"] and len(set(value)) != len(value):
        return f"{here}remove repeated items"
    return ""


def valid_name(value):
    return not _problem(_NAME, value)


def explain(op: str, args: object) -> str:
    """What to fix in a call to a known operation, or an empty string."""
    if found := _problem(_OPERATIONS[op][3], args):
        return found
    if op == "explore" and ("route_action" in args) != ("route_limit" in args):
        return "use route_action and route_limit together"
    if op == "steer" and "face" in args and ("turn" in args or "pitch" in args):
        return "use face, or turn and pitch"
    if op == "plan":
        if ("append" in args) != ("offset" in args):
            return "use append and offset together"
        if "append" in args and "timeout_ms" in args:
            return "timeout_ms is set when a plan starts; omit it with append"
        for index, step in enumerate(args["steps"]):
            if step["action"] == "approach" and "target" not in step:
                return f"steps[{index}]: approach needs a target"
            if step["action"] == "approach" and "until" in step:
                return f"steps[{index}]: remove until; approach already waits for arrival"
    return ""


def denial(role: str, op: str, args: object) -> str | None:
    if not isinstance(op, str) or op not in _OPERATIONS or role not in _OPERATIONS[op][0]:
        return "forbidden"
    return "invalid_arguments" if explain(op, args) else None
