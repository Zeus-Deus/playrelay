"""Validate player mechanics advertised by the attached game, never load game code."""

from playrelay.wire import RelayError
from protocol.operations import valid_name

FAILURES = frozenset(
    ("blocked", "refused", "cancelled", "unreachable", "stuck", "handoff", "takeover", "released")
)


_KEYS = {"name": "press", "permission": "player", "target": True, "target_kind": "key"}

# A refusal is the game's answer to one attempt. These say that the order itself is wrong, or that nobody
# knows what became of it. Trying those again could do something twice.
_FINAL = frozenset(
    (
        "ambiguous_target",
        "disconnected",
        "forbidden",
        "game_timeout",
        "incompatible_version",
        "interaction_denied",  # The game's own handler ran and said no, perhaps with a sound or a price.
        "no_game",
        "reserved_key",
        "stale_attachment",
        "stale_lease",
        "timeout",
        "too_large",
        "unauthorized",
        "unavailable",
        "unknown_action",
        "unknown_key",
        "unsupported",
    )
)


def may_change(code):
    """Could the same order be accepted a moment later?"""
    return code not in _FINAL and not code.startswith("invalid_")


def actions(description):
    legal = {}
    for spec in description["actions"]:
        if spec.get("permission") != "player":
            continue
        name = spec["name"]
        if not valid_name(name) or name in legal:
            raise RelayError("invalid_contract")
        target = spec.get("target")
        if "target" in spec and type(target) is not bool:
            raise RelayError("invalid_contract")
        if "target_kind" in spec:
            kind = spec["target_kind"]
            if kind not in ("entity", "none", "choice", "route") or target is not (kind != "none"):
                raise RelayError("invalid_contract")
            if name == "approach" and kind != "entity":
                raise RelayError("invalid_contract")
        if spec.get("target_kind") == "choice":
            values = spec.get("choices")
            if (
                not isinstance(values, list)
                or not 1 <= len(values) <= 32
                or not all(map(valid_name, values))
                or len(set(values)) != len(values)
            ):
                raise RelayError("invalid_contract")
        elif "choices" in spec:
            raise RelayError("invalid_contract")
        if "completion" in spec and (
            not valid_name(spec["completion"])
            or spec["completion"] in FAILURES
            or spec["completion"] == "started"
        ):
            raise RelayError("invalid_contract")
        if "max_ticks" in spec and (
            type(spec["max_ticks"]) is not int
            or not 1 <= spec["max_ticks"] <= 360000
            or "completion" not in spec
        ):
            raise RelayError("invalid_contract")
        legal[name] = spec
    if "keys" in description.get("capabilities", ()):
        legal.setdefault("press", _KEYS)  # A game's own action of that name comes first.
    return legal


def validate_step(legal, step):
    spec = legal.get(step["action"])
    if not spec:
        raise RelayError("unknown_action")
    if "target" in spec and spec["target"] != ("target" in step):
        raise RelayError("invalid_target")
    if spec.get("target_kind") == "choice" and step.get("target") not in spec["choices"]:
        raise RelayError("invalid_target")
    if step.get("until") in FAILURES or step.get("until") == "started":
        raise RelayError("invalid_completion")
    if "until" in step and "completion" in spec and step["until"] != spec["completion"]:
        raise RelayError("invalid_completion")
    return spec


def offered(view, field):
    targets = {}
    for item in view.get(field, []):
        name = item.get("id")
        if not valid_name(name):
            raise RelayError("invalid_target")
        if name in targets:
            raise RelayError("ambiguous_target")
        targets[name] = item
    return targets


def recalled(view):
    """Places the game says this player has seen and may walk back to."""
    items = view.get("recalled")
    return {i.get("id") for i in items if isinstance(i, dict)} if isinstance(items, list) else set()


def authorize(spec, step, view):
    if "target" not in step or spec.get("target_kind") in ("choice", "key"):
        return
    field = "routes" if spec.get("target_kind") == "route" else "entities"
    item = offered(view, field).get(step["target"])
    # Out of frame, but seen before and not hidden. The game vouches for these.
    if item is None and step["action"] == "approach" and step["target"] in recalled(view):
        return
    if (
        item is None
        or item.get("available", True) is not True
        or item.get("blocked", False) is not False
        or (field == "routes" and item.get("action", step["action"]) != step["action"])
    ):
        raise RelayError("not_visible")


def pursuit(legal, options):
    if "approach" not in legal or legal["approach"].get("target") is False:
        raise RelayError("unsupported")
    for key in ("use", "route_action"):
        if key not in options:
            continue
        spec = legal.get(options[key])
        if not spec or spec.get("target") is False:
            raise RelayError("unsupported")
        if key == "route_action":
            if spec.get("target_kind") != "route" or "completion" not in spec:
                raise RelayError("invalid_contract")
        elif spec.get("target_kind", "entity") != "entity" or options[key] == "approach":
            raise RelayError("invalid_contract")


def verify_extensions(declarations, description):
    if not declarations:
        return []
    legal = actions(description)
    verified = []
    for extension in declarations:
        for expected in extension["actions"]:
            live = legal.get(expected["name"], {})
            target_kind = live.get("target_kind", "entity" if live.get("target") else "none")
            if (
                live.get("mechanic") != extension["id"]
                or type(live.get("version")) is not int
                or live["version"] != extension["version"]
                or target_kind != expected["target_kind"]
                or live.get("target") is not (target_kind != "none")
                or live.get("completion") != expected.get("completion")
                or live.get("choices") != expected.get("choices")
            ):
                raise RelayError(
                    "extension_mismatch",
                    "Rebuild the game and compare its live player actions with the project extensions.",
                )
        verified.append(extension["id"])
    return verified
