"""Bounded, versioned UTF-8 frames. No endpoint or game dependencies."""

import json
import math

from protocol.operations import VERSION

REQUEST_LIMIT = 64 * 1024
RESPONSE_LIMIT = 2 * 1024 * 1024


class RelayError(Exception):
    def __init__(self, code: str, message: str = "", details: dict | None = None):
        self.code = code
        self.message = message or code.replace("_", " ")
        self.details = details or {}
        super().__init__(self.message)

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "details": self.details}


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _validate(value, depth=0):
    if depth > 32:
        raise ValueError("too deeply nested")
    if isinstance(value, dict):
        for name, child in value.items():
            name.encode("utf-8")
            _validate(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            _validate(child, depth + 1)
    elif isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite")


def decode(line: bytes, limit: int = RESPONSE_LIMIT) -> dict:
    if len(line) > limit:
        raise RelayError("too_large")
    if not line.endswith(b"\n") or line.count(b"\n") != 1:
        raise RelayError("invalid_frame")
    try:
        value = json.loads(line.decode("utf-8"), object_pairs_hook=_object)
        if not isinstance(value, dict):
            raise ValueError("not an object")
        _validate(value)
    except (ValueError, RecursionError):
        raise RelayError("invalid_frame") from None
    if type(value.get("v")) is not int or value["v"] != VERSION:
        raise RelayError("incompatible_version")
    return value


def encode(message: dict, limit: int = RESPONSE_LIMIT) -> bytes:
    try:
        line = (
            json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode() + b"\n"
        )
    except (ValueError, RecursionError, TypeError):
        raise RelayError("invalid_frame") from None
    if len(line) > limit:
        raise RelayError("too_large")
    return line


def in_use(view: dict) -> bool:
    """The game's own evidence of use, which can never reach a broker: local input or a moving goal."""
    return view.get("driver", "agent") != "agent" or bool(view.get("goal"))


def result(reply: dict) -> dict:
    if "error" not in reply and isinstance(reply.get("result"), dict):
        return reply["result"]
    error = reply.get("error")
    if (
        "result" not in reply
        and isinstance(error, dict)
        and isinstance(error.get("code"), str)
        and isinstance(error.get("message", ""), str)
        and isinstance(error.get("details", {}), dict)
    ):
        raise RelayError(error["code"], error.get("message", ""), error.get("details"))
    raise RelayError("invalid_response")
