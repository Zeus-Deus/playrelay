"""Bounded, player-visible checks against an already attached development game."""

import base64
import hashlib
import json
import math
import os
import re
import time

from playrelay.client import Client, RelayError
from protocol.operations import MAX_CURSOR, denial


class Failure(Exception):
    """Only fixed, local reason codes belong in the report."""


def _require(condition, code="invalid_response"):
    if not condition:
        raise Failure(code)


def _object(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "duplicate_key")
    return result


def _load(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _require(len(raw) <= limit, "too_large")
    data = json.loads(raw.decode(), object_pairs_hook=_object)
    _require(isinstance(data, dict), "invalid_document")
    return data


def _digest(data):
    wire = json.dumps(data, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(wire.encode()).hexdigest()


def _name(value):
    return not denial("player", "act", {"action": value, "lease": "test"})


def _number(value, low=0, high=MAX_CURSOR):
    return type(value) is int and low <= value <= high


def _scalar(value):
    return (
        type(value) in (bool, int)
        or (type(value) is float and math.isfinite(value))
        or (isinstance(value, str) and len(value) <= 1024)
    )


def _validate(step):
    _require(isinstance(step, dict), "invalid_step")
    op = step.get("op")
    fields = step.keys() - {"op"}
    if op == "discover":
        _require(fields <= {"actions", "visible", "absent"}, "invalid_step")
        for key in fields:
            items = step[key]
            _require(
                isinstance(items, list) and all(map(_name, items)) and len(items) == len(set(items)),
                "invalid_names",
            )
        _require(not set(step.get("visible", [])) & set(step.get("absent", [])), "contradiction")
    elif op in ("approach", "takeover"):
        _require(
            fields <= {"target", "timeout_ms", "stuck_ms"} and _name(step.get("target")), "invalid_route"
        )
        timeout = step.get("timeout_ms", 15000)
        _require(_number(timeout, 100, 60000), "invalid_timeout")
        _require(_number(step.get("stuck_ms", min(timeout, 2000)), 100, timeout), "invalid_stuck_ms")
    elif op == "media":
        _require(fields <= {"duration_ms", "min_frames", "max_control_p95_ms"}, "invalid_media")
        duration = step.get("duration_ms", 2000)
        _require(_number(duration, 250, 10000), "invalid_duration")
        _require(_number(step.get("min_frames", 2), 2, math.ceil(duration / 50)), "invalid_min_frames")
        _require(_number(step.get("max_control_p95_ms", 10000), 1, 10000), "invalid_latency")
    elif op in ("check", "interact", "sample"):
        if op == "interact":
            _require(_name(step.get("target")), "invalid_target")
            fields.discard("target")
        if op != "sample":
            _require(_scalar(step.get("equals")), "invalid_check")
            fields.discard("equals")
        _require(fields <= {"entity", "field"}, "invalid_check")
        path = step.get("field")
        _require(isinstance(path, str) and 1 <= len(path) <= 128, "invalid_field")
        for part in path.split("."):
            _require(_name(part) and part.lower() not in ("lease", "token", "ticket"), "invalid_field")
        if "entity" in step:
            _require(_name(step["entity"]), "invalid_entity")
    else:
        raise Failure("unknown_step")


def _entities(view):
    rows = view.get("entities")
    _require(isinstance(rows, list) and len(rows) <= 256, "invalid_entities")
    result = {}
    for row in rows:
        _require(isinstance(row, dict) and _name(row.get("id")), "invalid_entity")
        _require(row["id"] not in result, "duplicate_entity")
        result[row["id"]] = row
    return result


def _read(view, step):
    value = view
    if "entity" in step:
        value = _entities(view).get(step["entity"])
        _require(value is not None, "not_visible")
    for key in step["field"].split("."):
        _require(isinstance(value, dict) and key in value, "missing_field")
        value = value[key]
    _require(_scalar(value), "invalid_value")
    return value


def _matches(view, step):
    value = _read(view, step)
    return type(value) is type(step["equals"]) and value == step["equals"]


def _position(view):
    body = view.get("self")
    _require(isinstance(body, dict), "missing_position")
    position = tuple(body[k] for k in ("x", "y", "z") if k in body)
    _require(position and all(type(v) in (float, int) for v in position), "missing_position")
    return position


def _events(page, after, target):
    _require(page.get("lost") is False, "history_lost")
    _require(isinstance(page.get("events"), list))
    arrived = None
    for event in page["events"]:
        _require(
            isinstance(event, dict) and _number(event.get("seq")) and event["seq"] == after + 1,
            "invalid_cursor",
        )
        after = event["seq"]
        kind = event.get("kind")
        data = event.get("data", {})
        _require(isinstance(data, dict) and isinstance(kind, str))
        # Some adapters only emit the kind. Others put the target inside data.
        if event.get("target", target) != target or data.get("target", target) != target:
            continue
        if kind in ("cancelled", "blocked", "refused", "failed", "stuck"):
            raise Failure(kind)
        if kind == "arrived":
            arrived = after
    return after, arrived


def _p95(times):
    return round(sorted(times)[math.ceil(len(times) * 0.95) - 1] * 1000, 3)


def _frame(spectator):
    try:
        frame = spectator.call("frame")
    except RelayError as exc:
        if exc.code == "not_ready":
            return None, 0
        raise
    _require(_number(frame.get("number")) and isinstance(frame.get("jpeg"), str), "invalid_frame")
    try:
        data = base64.b64decode(frame["jpeg"], validate=True)
    except ValueError:
        raise Failure("invalid_frame") from None
    _require(data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"), "invalid_frame")
    return frame["number"], len(data)


class _Run:
    def __init__(self, options, steps):
        self.player = Client(options.ticket)
        _require(self.player.role == "player", "wrong_ticket")
        self.lease = None
        self.roles = {}
        for op, role in (("takeover", "human"), ("media", "spectator")):
            if any(step["op"] == op for step in steps):
                path = getattr(options, role)
                _require(path, role + "_required")
                client = Client(path)
                _require(client.role == role, "wrong_ticket")
                _require(client._port == self.player._port, "different_broker")
                self.roles[role] = client

    def observe(self):
        view = self.player.call("observe")
        _require(_number(view.get("tick")) and _number(view.get("seq")))
        if self.lease is not None:
            _require(view.get("driver") == "agent" and view.get("lease") == self.lease, "control_changed")
        return view

    def actions(self):
        info = self.player.call("describe")
        _require("actions" in info, "invalid_actions")
        actions = info["actions"]
        _require(isinstance(actions, list) and len(actions) <= 256, "invalid_actions")
        _require(all(isinstance(a, dict) and _name(a.get("name")) for a in actions), "invalid_actions")
        _require(len({a["name"] for a in actions}) == len(actions), "invalid_actions")
        return {a["name"] for a in actions if a.get("permission") == "player"}

    def media(self, view, step, row):
        frames, controls = [], []
        last = -1
        row.update(frames=0, duplicates=0, not_ready=0, jpeg_bytes=0)
        start = time.monotonic()
        deadline = start + step.get("duration_ms", 2000) / 1000
        while time.monotonic() < deadline:
            sent = time.monotonic()
            number, size = _frame(self.roles["spectator"])
            received = time.monotonic()
            frames.append(received - sent)
            latest = self.observe()
            controls.append(time.monotonic() - received)
            row["jpeg_bytes"] += size
            if number is None:
                row["not_ready"] += 1
            elif number == last:
                row["duplicates"] += 1
            else:
                _require(number > last, "frame_reset")
                last = number
                row["frames"] += 1
            time.sleep(max(0, min(deadline, sent + 0.05) - time.monotonic()))
        _require(frames, "no_samples")
        row.update(
            end_tick=latest["tick"],
            polls=len(frames),
            frame_p95_ms=_p95(frames),
            control_p95_ms=_p95(controls),
            observed_fps=round(row["frames"] / (time.monotonic() - start), 2),
        )
        _require(row["frames"] >= step.get("min_frames", 2), "insufficient_frames")
        _require(latest["tick"] > view["tick"], "tick_stalled")
        if "max_control_p95_ms" in step:
            _require(row["control_p95_ms"] <= step["max_control_p95_ms"], "slow_control")

    def reject_stale(self, old):
        try:
            self.player.call("cancel", lease=old)
        except RelayError as exc:
            _require(exc.code == "stale_lease", "wrong_refusal")
        else:
            raise Failure("stale_lease_accepted")

    def handoff(self, row):
        human = self.roles["human"]
        old = self.lease
        taken = human.call("takeover")
        _require(_name(taken.get("lease")), "invalid_handoff")
        try:
            stopped = self.player.call("observe")
            _require(
                stopped.get("driver") == "human" and stopped.get("goal") == "" and "lease" not in stopped,
                "takeover_failed",
            )
            self.reject_stale(old)
        finally:
            human.call("release", lease=taken["lease"])
        self.lease = None
        after = self.observe()
        _require(
            after.get("driver") == "agent"
            and after.get("goal") == ""
            and _name(after.get("lease"))
            and after["lease"] not in (old, taken["lease"]),
            "handback_failed",
        )
        self.lease = after["lease"]
        self.reject_stale(old)
        row.update(handback=True, end_tick=after["tick"], end_seq=after["seq"])

    def travel(self, view, step, row):
        target = step["target"]
        timeout = step.get("timeout_ms", 15000)
        started = last_motion = time.monotonic()
        deadline = started + timeout / 1000
        stuck = step.get("stuck_ms", min(timeout, 2000)) / 1000
        origin = position = _position(view)
        cursor = view["seq"]
        last_tick = view["tick"]
        self.player.call("act", action="approach", target=target, lease=self.lease)
        while True:
            now = time.monotonic()
            _require(now < deadline, "timeout")
            wait = min(0.2, deadline - now, last_motion + stuck - now)
            page = self.player.call("wait", after=cursor, timeout_ms=max(1, int(1000 * wait)))
            current = self.observe()
            now = time.monotonic()
            row.update(end_tick=current["tick"], end_seq=current["seq"])
            _require(now <= deadline, "timeout")
            cursor, arrived = _events(page, cursor, target)
            _require(current["seq"] >= cursor and current["tick"] >= last_tick, "clock_reset")
            _require(current.get("goal") in ("", target), "goal_replaced")
            updated = _position(current)
            row["moved"] = updated != origin and current["tick"] > view["tick"]
            if arrived is not None:
                _require(step["op"] != "takeover", "missed_interruption")
                row["arrived_seq"] = arrived
                _require(current["goal"] == "", "still_moving")
                _require(_entities(current).get(target, {}).get("in_range") is True, "out_of_range")
                _require(row["moved"] or _entities(view)[target].get("in_range") is True, "no_motion")
                return
            # Arrival can land between the wait reply and observe: drain it next.
            if not current["goal"]:
                _require(current["seq"] > cursor, "missing_arrival")
                continue
            if updated != position:
                if step["op"] == "takeover" and row["moved"]:
                    return self.handoff(row)
                position, last_motion, last_tick = updated, now, current["tick"]
            elif now - last_motion >= stuck:
                raise Failure("stuck" if current["tick"] > last_tick else "tick_stalled")

    def drive(self, view, step, row):
        target = step["target"]
        _require(view.get("driver") == "agent" and _name(view.get("lease")), "no_control")
        _require(view.get("goal") == "", "seat_busy")
        self.lease = view["lease"]
        entity = _entities(view).get(target)
        _require(entity is not None, "not_visible")
        action = "approach" if step["op"] == "takeover" else step["op"]
        _require(action in self.actions(), "missing_action")
        if step["op"] == "interact":
            _require(entity.get("in_range") is True, "out_of_range")
            _require(not _matches(view, step), "already_satisfied")
            self.player.call("act", action="interact", target=target, lease=self.lease)
            after = self.observe()
            row.update(end_tick=after["tick"], end_seq=after["seq"])
            _require(_matches(after, step), "state_mismatch")
            row["changed"] = True
            return
        try:
            self.travel(view, step, row)
        except BaseException:
            try:
                if self.observe().get("goal") == target:
                    self.player.call("cancel", lease=self.lease)
                    row["stopped"] = self.observe().get("goal") == ""
            except (RelayError, Failure):
                row["stopped"] = False
            raise

    def execute(self, step, row):
        view = self.observe()
        row.update(tick=view["tick"], seq=view["seq"])
        if step["op"] == "discover":
            names = self.actions()
            visible = set(_entities(view))
            for name in names | visible:
                _require(
                    name != view.get("lease") and not re.fullmatch("[0-9a-fA-F]{64}", name), "unsafe_name"
                )
            row.update(actions=sorted(names), visible=sorted(visible))
            _require(names.issuperset(step.get("actions", [])), "missing_action")
            _require(set(step.get("visible", [])) <= visible, "not_visible")
            _require(visible.isdisjoint(step.get("absent", [])), "unexpected_entity")
            return [row["actions"], row["visible"]]
        elif step["op"] == "sample":
            return _read(view, step)
        elif step["op"] == "media":
            self.media(view, step, row)
        elif step["op"] == "check":
            _require(_matches(view, step), "state_mismatch")
            return step["equals"]
        else:
            self.drive(view, step, row)
        return True


def _baseline(path, steps, digest):
    report = _load(path, 3 * 1024 * 1024)
    rows = report.get("steps")
    _require(
        _number(report.get("version"), 1, 1)
        and report.get("ok") is True
        and report.get("case_sha256") == digest
        and isinstance(rows, list)
        and len(rows) == len(steps),
        "invalid_baseline",
    )
    for row, step in zip(rows, steps, strict=True):
        _require(
            isinstance(row, dict)
            and row.get("op") == step["op"]
            and isinstance(row.get("evidence_sha256"), str)
            and re.fullmatch("[0-9a-f]{64}", row["evidence_sha256"]),
            "invalid_baseline",
        )
    return rows


def run(options) -> int:
    report = {"version": 1, "ok": False, "steps": []}
    status = 2
    output = None
    try:
        case = _load(options.case, 65536)
        _require(set(case) == {"version", "steps"} and _number(case["version"], 1, 1), "invalid_case")
        steps = case["steps"]
        _require(isinstance(steps, list) and 1 <= len(steps) <= 64, "invalid_steps")
        for index, step in enumerate(steps, 1):
            report["step"] = index
            _validate(step)
        del report["step"]
        report["case_sha256"] = _digest(case)
        prior = _baseline(options.baseline, steps, report["case_sha256"]) if options.baseline else None
        report["comparing"] = prior is not None
        game = _Run(options, steps)
        if options.out:
            output = os.fdopen(os.open(options.out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w")
        status = 1
        for index, step in enumerate(steps, 1):
            report["step"] = index
            row = {"op": step["op"]}
            report["steps"].append(row)
            start = time.monotonic()
            try:
                evidence = game.execute(step, row)
                row["evidence_sha256"] = _digest([step, evidence])
                if prior:
                    _require(row["evidence_sha256"] == prior[index - 1]["evidence_sha256"], "regression")
            finally:
                row["elapsed_ms"] = round((time.monotonic() - start) * 1000, 2)
        del report["step"]
        report["ok"] = True
        status = 0
    except Failure as exc:
        report["error"] = str(exc)
    except RelayError as exc:
        public = (
            "invalid_ticket",
            "no_game",
            "unavailable",
            "disconnected",
            "timeout",
            "game_timeout",
            "unauthorized",
            "stale_lease",
            "local_control",
            "forbidden",
            "busy",
            "unknown_action",
            "unknown_target",
            "out_of_range",
            "blocked",
            "unsupported",
            "menu_open",
            "invalid_cursor",
        )
        report["error"] = exc.code if exc.code in public else "relay_error"
    except (ValueError, RecursionError):
        report["error"] = "invalid_data"
    except OSError:
        report["error"] = "io_error"
    finally:
        if output:
            try:
                with output:
                    print(json.dumps(report), file=output)
            except OSError:
                report.update(ok=False, error="write_failed")
                status = 2
    print(json.dumps(report))
    return status
