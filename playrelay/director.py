"""Per-attachment player automation. The game still owns every action and tick."""

import asyncio
import math
import secrets
from contextlib import suppress
from dataclasses import dataclass, field

from playrelay import contracts
from playrelay.wire import RelayError
from protocol.operations import MAX_CURSOR, denial, explain

_RETRY_S = 0.03  # Often enough to feel instant. Each try reads the scene, so not every frame.


def _visible(view):
    return contracts.offered(view, "entities")


def _fresh(sample, tick=0, seq=0):
    for key, minimum in (("tick", tick), ("seq", seq)):
        value = sample.get(key)
        if type(value) is not int or not minimum <= value <= MAX_CURSOR:
            raise RelayError("invalid_response")


def _position(item):
    if not isinstance(item, dict):
        return {}
    point = {axis: item[axis] for axis in ("x", "y", "z") if type(item.get(axis)) in (int, float)}
    try:
        if "x" in point and "y" in point and all(map(math.isfinite, point.values())):
            return point
    except OverflowError:
        pass
    return {}


def _offset(start, end):
    axes = ("x", "y", "z") if "z" in start and "z" in end else ("x", "y")
    try:
        delta = {axis: end[axis] - start[axis] for axis in axes}
        if math.isfinite(math.hypot(*delta.values())):
            return delta
    except (KeyError, OverflowError):
        pass
    return None


def _distance(start, entity):
    offset = _offset(_position(start), _position(entity))
    return math.hypot(*offset.values()) if offset else math.inf


def _available(item):
    return item.get("available", True) is True and item.get("blocked", False) is False


def _offers(item, action):
    if "affordances" not in item:
        return True
    names = item["affordances"]
    return isinstance(names, list) and action in names


def _candidates(legal, kind, item):
    if not _available(item):
        return []
    names = []
    for name, spec in legal.items():
        if spec.get("target") is False or not _offers(item, name):
            continue
        legacy = "entity" if spec.get("target") or name in ("approach", "interact") else None
        if spec.get("target_kind", legacy) != kind:
            continue
        if kind == "route" and item.get("action", name) != name:
            continue
        if name == "approach" and item.get("in_range") is True:
            continue
        if name == "interact" and item.get("in_range") is not True:
            continue
        names.append(name)
        if len(names) == 32:
            break
    return names


class _Survey:
    """Only explicit spatial surveys advance this baseline, never background planning."""

    def __init__(self):
        self.tick = None
        self.origin = {}
        self.previous = set()
        self.history = {}

    def sample(self, view, legal, entities, routes):
        tick = view["tick"]
        origin = _position(view.get("self"))
        groups = {"entity": entities, "route": routes}
        lost = [
            {"target_kind": kind, "id": name, "last_seen": self.tick}
            for kind, name in sorted(self.previous)
            if name not in groups[kind]
        ]
        advanced = self.tick is not None and tick > self.tick
        targets = []
        current = set()
        for kind, items in groups.items():
            for name, item in items.items():
                if len(targets) == 256:
                    break
                key = (kind, name)
                current.add(key)
                last, position = self.history.pop(key, (None, {}))
                point = _position(item)
                offset = _offset(origin, point)
                visible = key in self.previous
                distance = math.hypot(*offset.values()) if offset else None
                prior = _offset(self.origin, position) if advanced and visible else None
                change = None
                if offset and prior and offset.keys() == prior.keys():
                    change = distance - math.hypot(*prior.values())
                targets.append(
                    {
                        "id": name,
                        "target_kind": kind,
                        "visibility": "visible" if visible else ("new" if last is None else "returned"),
                        "last_seen": last,
                        "available": _available(item),
                        "in_range": item["in_range"] if type(item.get("in_range")) is bool else None,
                        "offset": offset,
                        "distance": distance,
                        "distance_delta": change,
                        "delta": _offset(position, point) if advanced and visible else None,
                        "actions": _candidates(legal, kind, item),
                    }
                )
                self.history[key] = tick, point
        while len(self.history) > 256:
            del self.history[next(iter(self.history))]
        result = {
            "since": self.tick,
            "self_delta": _offset(self.origin, origin) if advanced else None,
            "targets": targets,
            "omitted": len(entities) + len(routes) - len(targets),
            "lost": lost,
        }
        self.tick, self.origin, self.previous = tick, origin, current
        return result


@dataclass
class _Plan:
    lease: str
    steps: list
    timeout: float
    explore: dict | None
    legal: dict
    id: str = field(default_factory=lambda: secrets.token_hex(12))
    state: str = "running"
    reason: str = ""
    stop: str = ""
    completed: int = 0
    base: int = 0
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    visited: list = field(default_factory=list)
    legs: set = field(default_factory=set)
    ended: asyncio.Event = field(default_factory=asyncio.Event)

    def finish(self, state, reason=""):
        if not self.ended.is_set():
            self.state, self.reason = state, reason
            self.ended.set()
            self.changed.set()

    @property
    def total(self):
        return self.base + len(self.steps)

    def advance(self):
        self.completed += 1
        self.changed.set()
        self.changed = asyncio.Event()

    def report(self):
        return {
            "id": self.id,
            "state": self.state,
            "reason": self.reason,
            "stop": self.stop,
            "mode": "pursue" if self.pursuing else ("explore" if self.explore else "plan"),
            "total": self.total,
            "completed": self.completed,
            "base": self.base,
            "remaining": self.total - self.completed if not self.ended.is_set() else 0,
            "steps": [dict(step) for step in self.steps],
            "visited": list(self.visited),
        }

    def extend(self, args):
        if (
            self.ended.is_set()
            or self.id != args["append"]
            or self.explore
            or self.lease != args["lease"]
            or self.total != args["offset"]
        ):
            raise RelayError("stale_plan")
        if self.total - self.completed + len(args["steps"]) > 32:
            raise RelayError("plan_full")
        self.steps.extend(dict(step) for step in args["steps"])
        discard = max(0, len(self.steps) - 64)
        del self.steps[:discard]
        self.base += discard

    @property
    def pursuing(self):
        return self.explore is not None and "target" in self.explore

    @property
    def roaming(self):
        return self.explore is not None and not self.pursuing and "route_action" in self.explore

    def decide(self, view):
        options = self.explore
        goal = options["target"]
        if self.steps and self.steps[-1].get("decision") == "use":
            self.finish("done", "target_used")
            return
        entities = _visible(view)
        visible = {k: v for k, v in entities.items() if _available(v)}
        if view.get("goal"):
            raise RelayError("goal_busy")
        if goal in visible and visible[goal].get("in_range") is True:
            if "use" not in options:
                self.finish("done", "target_reached")
                return
            action, target, reason = options["use"], goal, "use"
        elif goal in visible:
            action, target, reason = "approach", goal, "destination"
        else:
            routes = contracts.offered(view, "routes") if "route_action" in options else {}
            choices = []
            for kind, items in (("via", visible), ("route", routes)):
                for key, item in items.items():
                    if kind == "via" and (
                        key not in options.get("via", ()) or item.get("in_range") is True
                    ):
                        continue
                    if not _available(item):
                        continue
                    if (
                        kind == "route"
                        and item.get("action", options["route_action"]) != options["route_action"]
                    ):
                        continue
                    if any(s["decision"] == kind and s["target"] == key for s in self.steps):
                        continue
                    choices.append(
                        (item.get("toward") != goal, _distance(view.get("self", {}), item), kind, key)
                    )
            if choices:
                _, _, reason, target = min(choices)
                action = options["route_action"] if reason == "route" else "approach"
            elif goal not in entities and goal in contracts.recalled(view):
                action, target, reason = "approach", goal, "destination"
            else:
                raise RelayError("no_path")
        if self.completed >= options["limit"]:
            raise RelayError("decision_limit")
        self.steps.append(
            {"action": action, "target": target, "decision": reason, "observed": view["tick"]}
        )

    def _schedule(self, view, action, name, decision):
        step = {"action": action, "target": name}
        if self.roaming:
            step.update(decision=decision, observed=view["tick"])
        self.steps.append(step)

    def visit(self, view, name, item):
        self.visited.append(name)
        self.legs.clear()
        if name in self.explore.get("interact", ()) and _offers(item, "interact"):
            self._schedule(view, "interact", name, "interact")

    def confirm_route(self, view, confirmed):
        start = _position(view.get("self"))
        end = _position(confirmed.get("self"))
        movement = _offset(start, end)
        leg = (tuple(start.values()), tuple(end.values()))
        if not movement or not any(movement.values()) or leg in self.legs:
            raise RelayError("no_progress")
        self.legs.add(leg)

    def _route(self, view):
        options = self.explore
        if not self.roaming or ("targets" in options and set(options["targets"]) <= set(self.visited)):
            return self.finish("done", "exhausted")
        used = {s["target"] for s in self.steps if s["decision"] == "route"}
        action = options["route_action"]
        routes = contracts.offered(view, "routes")
        choices = [
            (_distance(view.get("self"), item), name)
            for name, item in routes.items()
            if name not in used
            and _available(item)
            and _offers(item, action)
            and item.get("action", action) == action
        ]
        if not choices:
            return self.finish("done", "exhausted")
        if len(used) >= options["route_limit"]:
            return self.finish("done", "route_limit")
        if not _position(view.get("self")):
            raise RelayError("invalid_response")
        self._schedule(view, action, min(choices)[1], "route")

    def choose(self, view):
        options = self.explore
        if len(self.visited) >= options["limit"]:
            return self.finish("done", "limit")
        if view.get("goal"):
            raise RelayError("goal_busy")
        start = view.get("self", {})
        targets = _visible(view)
        candidates = [
            k
            for k in targets
            if k not in self.visited
            and k in options.get("targets", targets)
            and _available(targets[k])
            and (targets[k].get("in_range") is True or _offers(targets[k], "approach"))
        ]
        if not candidates:
            return self._route(view)
        name = min(
            candidates, key=lambda k: (not targets[k].get("in_range"), _distance(start, targets[k]), k)
        )
        if targets[name].get("in_range") is True:
            self.visit(view, name, targets[name])
        else:
            self._schedule(view, "approach", name, "visit")


class Director:
    def __init__(self, request, ended=None):
        self.request = request
        self._ended = ended
        self._active: _Plan | None = None
        self._workers = set()
        self._lock = asyncio.Lock()
        self._seen = {}
        self._survey = _Survey()
        self._generation = None
        self._closed = False
        self._keys = False  # Whether the game has said that it takes keys.
        self._wish = 0  # Counts accepted steers, so one call never reports the end of another.

    def interrupt(self, reason="handoff"):
        if self._active:
            self._active.finish("cancelled", reason)
        self._seen.clear()
        self._survey = _Survey()
        self._generation = None

    def track(self, worker):
        self._workers.add(worker)
        worker.add_done_callback(self._workers.discard)
        if self._ended:
            worker.add_done_callback(lambda _: self._ended())

    def running(self):
        return self._active is not None and not self._active.ended.is_set()

    def executing(self):
        return asyncio.current_task() in self._workers

    async def close(self):
        self._closed = True
        self.interrupt("disconnected")
        for task in self._workers:
            task.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)

    async def _player(self, op, **args):
        return await self.request("player", op, args)

    def _remember(self, view):
        lease = view.get("lease") if view.get("driver") == "agent" else None
        tick = view.get("tick")
        if (
            not lease
            or lease != self._generation
            or (self._survey.tick is not None and type(tick) is int and tick < self._survey.tick)
        ):
            self._seen.clear()
            self._survey = _Survey()
            self._generation = lease
        if lease and isinstance(view.get("entities"), list) and "tick" in view:
            try:
                visible = _visible(view)
            except (RelayError, AttributeError):
                return
            for name in visible:
                self._seen.pop(name, None)
                self._seen[name] = view["tick"]
                if len(self._seen) > 256:
                    del self._seen[next(iter(self._seen))]

    async def _view(self, lease):
        view = await self._player("observe")
        if view.get("driver") != "agent" or view.get("lease") != lease:
            raise RelayError("stale_lease")
        self._remember(view)
        return view

    async def _progress(self, args):
        current = self._active
        if "id" in args and (not current or args["id"] != current.id):
            raise RelayError("stale_plan")
        if not current:
            return {"state": "idle"}
        deadline = asyncio.get_running_loop().time() + args.get("timeout_ms", 0) / 1000
        while not current.ended.is_set():
            if (
                not current.explore
                and "refill" in args
                and current.total - current.completed <= args["refill"]
            ):
                break
            left = deadline - asyncio.get_running_loop().time()
            if left <= 0:
                break
            try:
                await asyncio.wait_for(current.changed.wait(), left)
            except asyncio.TimeoutError:
                break
        return current.report()

    async def call(self, role, op, args):
        if code := denial(role, op, args):
            raise RelayError(code, explain(op, args) if code == "invalid_arguments" else "")
        try:
            return await self._dispatch(role, op, args)
        except (KeyError, AttributeError, IndexError, TypeError, ValueError):
            raise RelayError("invalid_response") from None

    async def _dispatch(self, role, op, args):
        if op == "progress":
            return await self._progress(args)
        if op == "discover":
            info = await self._player("describe")
            view = await self._player("observe")
            if args.get("detail") == "spatial":
                _fresh(view)
            self._remember(view)
            visible = _visible(view)
            legal = contracts.actions(info)
            routes = contracts.offered(view, "routes")
            result = {
                "actions": info["actions"],
                **({"controls": info["controls"]} if "controls" in info else {}),
                "routes": list(routes.values()),
                "surroundings": view.get("surroundings", {}),
                "obstacles": view.get("obstacles", []),
                "focus": view.get("focus"),
                "self": view.get("self", {}),
                "objective": view.get("objective"),
                "driver": view["driver"],
                "tick": view["tick"],
                "visible": list(visible.values()),
                "remembered": [
                    {"id": k, "last_seen": v} for k, v in self._seen.items() if k not in visible
                ],
            }
            if args.get("detail") == "spatial":
                result["spatial"] = self._survey.sample(view, legal, visible, routes)
            return result
        if op not in ("act", "cancel", "explore", "plan", "pursue", "steer"):
            result = await self.request(role, op, args)
            if op == "observe" and role == "player":
                self._remember(result)
            elif op in ("takeover", "restore"):
                self.interrupt(op)
            return result
        if op == "steer":
            # One call per decision. A second call just to look is time spent standing still.
            reply = await self._order(role, op, args)
            wish = self._wish
            with suppress(RelayError):
                if ended := await self._watch(wish, reply["seq"], args.get("see_ms", 0)):
                    reply = {**reply, "ended": ended}
            with suppress(RelayError):
                reply = {**reply, "view": await self._view(args["lease"])}
            return reply
        return await self._order(role, op, args)

    async def _watch(self, wish, cursor, budget_ms):
        """Why the wish ended, if it does within the budget. Holds no lock, so anyone can interrupt it."""
        deadline = asyncio.get_running_loop().time() + budget_ms / 1000
        while (left := deadline - asyncio.get_running_loop().time()) > 0:
            batch = await self._player("wait", after=cursor, timeout_ms=max(1, min(250, int(left * 1000))))
            if self._wish != wish:
                return "replaced"
            for event in batch["events"]:
                cursor = event["seq"]
                if event["kind"] in ("steered", "cancelled", "handoff"):
                    return event.get("reason") or event["kind"]
        return None

    async def _order(self, role, op, args):
        async with self._lock:
            if self._closed:
                raise RelayError("disconnected")
            current = self._active
            if op == "cancel":
                try:
                    reply = await self._player("cancel", **args)
                except RelayError as exc:
                    if current and current.lease == args["lease"] and not current.ended.is_set():
                        current.stop = "unconfirmed"
                        current.finish(
                            "cancelled", "handoff" if exc.code == "stale_lease" else "cancel_failed"
                        )
                    raise
                if current and current.lease == args["lease"]:
                    current.finish("cancelled", "cancelled")
                return reply
            if op == "steer":
                # Taking the controls back is a decision, not a conflict. The game keeps its momentum.
                if args.get("hold") and not self._keys:
                    self._keys = "keys" in (await self._player("describe")).get("capabilities", ())
                    if not self._keys:
                        raise RelayError("unsupported", "This game does not take keys.")
                wish = {key: value for key, value in args.items() if key not in ("see_ms", "keep_plan")}
                reply = await self._player("steer", **wish)
                self._wish += 1
                if current and not current.ended.is_set() and not args.get("keep_plan"):
                    current.finish("cancelled", "steered")
                return reply
            if "append" in args:
                if not current:
                    raise RelayError("stale_plan")
                if await self._validate_actions(args) != current.legal:
                    raise RelayError("contract_changed")
                await self._view(args["lease"])
                current.extend(args)
                return current.report()
            if current and not current.ended.is_set():
                raise RelayError("plan_busy", "Plan busy; append or cancel it first.")
            if op == "act":
                return await self._player("act", **args)
            legal = await self._validate_actions(args)
            view = await self._view(args["lease"])
            if view.get("goal"):
                raise RelayError("goal_busy")
            plan = _Plan(
                args["lease"],
                [dict(s) for s in args.get("steps", [])],
                args.get("timeout_ms", 15000) / 1000,
                args if op in ("explore", "pursue") else None,
                legal,
            )
            if plan.roaming:
                _fresh(view)
            self._active = plan
            worker = asyncio.create_task(self._run(plan, view.get("tick"), view.get("seq")))
            self.track(worker)
            return plan.report()

    async def _validate_actions(self, args):
        description = await self._player("describe")
        legal = contracts.actions(description)
        for step in args.get("steps", []):
            contracts.validate_step(legal, step)
        if "target" in args:
            contracts.pursuit(legal, args)
        elif "limit" in args:
            if args.get("route_action") == "interact":
                raise RelayError("invalid_contract")
            options = {**args, "use": "interact"} if args.get("interact") else args
            contracts.pursuit(legal, options)
        return legal

    async def _completion(self, plan, step, receipt, until):
        cursor = receipt["seq"]
        if "intent" in receipt and not contracts.valid_name(receipt["intent"]):
            raise RelayError("invalid_response")
        deadline = asyncio.get_running_loop().time() + plan.timeout
        # A game may emit its own completion before the adapter's generic acknowledgement.
        immediate = (
            "before_seq" in step
            and cursor > step["before_seq"]
            and receipt.get("kind") != "started"
            and until != "landed"  # Whoever leaps comes down later. An earlier landing was another move's.
        )
        if immediate:
            cursor = step["before_seq"]
        while not plan.ended.is_set():
            left = deadline - asyncio.get_running_loop().time()
            if left <= 0:
                raise RelayError("step_timeout")
            if immediate:
                batch = await self._player("events", after=cursor)
                immediate = False
            else:
                try:
                    batch = await self._player(
                        "wait", after=cursor, timeout_ms=max(1, min(500, int(left * 1000)))
                    )
                except RelayError as exc:
                    if exc.code != "busy":
                        raise
                    await asyncio.sleep(0.01)
                    continue
            if asyncio.get_running_loop().time() > deadline:
                raise RelayError("step_timeout")
            if batch.get("lost"):
                raise RelayError("history_lost")
            if plan.ended.is_set():
                return
            budget = plan.legal[step["action"]].get("max_ticks")
            for event in batch["events"]:
                if plan.roaming:
                    _fresh(event, tick=receipt["tick"] if event["seq"] > receipt["seq"] else 0)
                if event["seq"] != cursor + 1:
                    raise RelayError("history_lost")
                cursor = event["seq"]
                if cursor <= receipt["seq"] and event["tick"] != receipt["tick"]:
                    continue
                kind = event["kind"]
                if kind in ("handoff", "takeover", "released"):
                    raise RelayError("stale_lease")
                if budget and event["tick"] - receipt["tick"] > budget:
                    raise RelayError("step_timeout")
                if (
                    "intent" in receipt
                    and event.get("intent", event.get("data", {}).get("intent")) != receipt["intent"]
                ):
                    continue
                if kind in ("blocked", "refused", "cancelled", "unreachable", "stuck"):
                    detail = event.get("reason") or event.get("data", {}).get("reason")
                    if kind == "refused" and detail in (
                        "blocked",
                        "stuck",
                        "unreachable",
                        "not_visible",
                        "lost_target",
                        "target_lost",
                        "out_of_view",
                        "route_blocked",
                        "movement_disabled",
                        "interrupted",
                        "no_progress",
                        "timeout",
                    ):
                        raise RelayError(detail)
                    raise RelayError(kind)
                target = event.get("target") or event.get("data", {}).get("target")
                strict = plan.roaming or "completion" in plan.legal[step["action"]]
                if kind != until or ("target" in step and (strict or target) and target != step["target"]):
                    continue
                step["finished"] = event["tick"]
                return cursor
            if budget and batch.get("tick", 0) - receipt["tick"] > budget:
                raise RelayError("step_timeout")
        return

    async def _outcome(self, plan, step, view, receipt, until):
        if receipt.get("kind") in contracts.FAILURES:
            raise RelayError(receipt["kind"])
        if plan.roaming:
            _fresh(receipt, view["tick"], view["seq"])
            if until and receipt.get("kind") == until and receipt["seq"] == view["seq"]:
                raise RelayError("invalid_response")
        completed_seq = receipt.get("seq")
        spec = plan.legal[step["action"]]
        # Autonomous traversal requires a journal event, not just an act receipt.
        if until and (
            plan.roaming
            or receipt.get("kind") != until
            or ("completion" in spec and "target" in step and receipt.get("target") != step["target"])
        ):
            completed_seq = await self._completion(plan, step, receipt, until)
        else:
            step["finished"] = receipt["tick"]
        if plan.ended.is_set() or (step["action"] != "approach" and not plan.roaming):
            return None

        if plan.roaming and contracts.actions(await self._player("describe")) != plan.legal:
            raise RelayError("contract_changed")
        confirmed = await self._view(plan.lease)
        if plan.ended.is_set():
            return None
        if plan.roaming:
            _fresh(confirmed, step["finished"], max(receipt["seq"], completed_seq))
        if confirmed.get("goal"):
            raise RelayError("arrival_unconfirmed")
        if plan.roaming and step["decision"] == "route":
            plan.confirm_route(view, confirmed)
        if step["action"] == "approach":
            arrival = _visible(confirmed).get(step["target"], {})
            if arrival.get("in_range") is not True or not _available(arrival):
                raise RelayError("arrival_unconfirmed")
            if plan.pursuing:
                plan.visited.append(step["target"])
            elif plan.explore:
                plan.visit(confirmed, step["target"], arrival)
        return confirmed

    async def _run(self, plan, initial_tick, initial_seq):
        try:
            confirmed = None
            patience: float | None = None  # Until when the current step may still be refused.
            now = asyncio.get_running_loop().time
            while not plan.ended.is_set():
                if patience is not None:
                    await asyncio.sleep(_RETRY_S)  # Without the lock, so anyone can interrupt.
                async with self._lock:
                    if plan.ended.is_set():
                        return
                    if plan.completed == plan.total and not plan.explore:
                        plan.finish("done", "queue_empty")
                        return
                    view = confirmed or await self._view(plan.lease)
                    confirmed = None
                    if plan.roaming:
                        _fresh(view, initial_tick, initial_seq)
                    if plan.pursuing:
                        plan.decide(view)
                    elif plan.explore:
                        while plan.completed == plan.total and not plan.ended.is_set():
                            plan.choose(view)
                    if plan.ended.is_set():
                        return
                    index = plan.completed - plan.base
                    step = plan.steps[index]
                    action = step["action"]
                    spec = contracts.validate_step(plan.legal, step)
                    if spec.get("target_kind") == "key":
                        until = step.get("until", "pressed")
                    else:
                        until = spec.get(
                            "completion", "arrived" if action == "approach" else step.get("until")
                        )
                    if "until" in step or "completion" in spec or plan.roaming:
                        step["before_seq"] = view["seq"]
                    if plan.ended.is_set():
                        return
                    payload = {k: step[k] for k in ("action", "target") if k in step}
                    if patience is None:
                        patience = now() + step.get("within_ms", 0) / 1000
                    try:
                        contracts.authorize(spec, step, view)
                        receipt = await self._player("act", lease=plan.lease, **payload)
                    except RelayError as exc:
                        if now() >= patience or not contracts.may_change(exc.code):
                            raise
                        continue
                    patience = None
                    step["started"] = receipt["tick"]
                    if plan.completed:
                        step["gap_ticks"] = step["started"] - plan.steps[index - 1]["finished"]
                confirmed = await self._outcome(plan, step, view, receipt, until)
                if plan.ended.is_set():
                    return
                plan.advance()
        except Exception as exc:
            reason = exc.code if isinstance(exc, RelayError) else "invalid_response"
            async with self._lock:
                if plan.ended.is_set():
                    return
                if reason == "stale_lease":
                    plan.finish("cancelled", "handoff")
                    return
                # Never retry a failed mutation. Release only this generation's movement.
                try:
                    await self._player("cancel", lease=plan.lease)
                    plan.stop = "confirmed"
                except RelayError as failure:
                    if failure.code == "stale_lease":
                        plan.finish("cancelled", "handoff")
                        return
                    plan.stop = "unconfirmed"
                plan.finish("failed", reason)
