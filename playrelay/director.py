"""Per-attachment player automation. The game still owns every action and tick."""

import asyncio
import math
import secrets
from dataclasses import dataclass, field

from playrelay import contracts
from playrelay.wire import RelayError
from protocol.operations import denial


def _visible(view):
    return contracts.offered(view, "entities")


def _distance(start, entity):
    try:
        axes = ("x", "y", "z") if "z" in start and "z" in entity else ("x", "y")
        return math.hypot(*(entity[k] - start[k] for k in axes))
    except (KeyError, TypeError, OverflowError):
        return math.inf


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

    def decide(self, view):
        options = self.explore
        goal = options["target"]
        if self.steps and self.steps[-1].get("decision") == "use":
            self.finish("done", "target_used")
            return
        entities = _visible(view)
        visible = {
            k: v
            for k, v in entities.items()
            if v.get("available", True) is True and v.get("blocked", False) is False
        }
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
                    if item.get("available", True) is not True or item.get("blocked", False) is not False:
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
            if not choices:
                raise RelayError("no_path")
            _, _, reason, target = min(choices)
            action = options["route_action"] if reason == "route" else "approach"
        if self.completed >= options["limit"]:
            raise RelayError("decision_limit")
        self.steps.append(
            {"action": action, "target": target, "decision": reason, "observed": view["tick"]}
        )

    def choose(self, view):
        options = self.explore
        if not options or len(self.visited) >= options["limit"]:
            return False
        start = view.get("self", {})
        targets = _visible(view)
        candidates = [
            k
            for k in targets
            if k not in self.visited
            and k in options.get("targets", targets)
            and targets[k].get("available", True) is True
            and targets[k].get("blocked", False) is False
        ]
        if not candidates:
            return False
        name = min(
            candidates, key=lambda k: (not targets[k].get("in_range"), _distance(start, targets[k]), k)
        )
        if targets[name].get("in_range") is True:
            self.visited.append(name)
        else:
            self.steps.append({"action": "approach", "target": name})
        if name in options.get("interact", ()):
            self.steps.append({"action": "interact", "target": name})
        return True


class Director:
    def __init__(self, request):
        self.request = request
        self._active: _Plan | None = None
        self._workers = set()
        self._lock = asyncio.Lock()
        self._seen = {}
        self._generation = None
        self._closed = False

    def interrupt(self, reason="handoff"):
        if self._active:
            self._active.finish("cancelled", reason)
        self._seen.clear()
        self._generation = None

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
        lease = view.get("lease")
        if lease != self._generation:
            self._seen.clear()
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
            raise RelayError(code)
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
            self._remember(view)
            visible = _visible(view)
            contracts.actions(info)
            return {
                "actions": info["actions"],
                "routes": list(contracts.offered(view, "routes").values()),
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
        if op not in ("act", "cancel", "explore", "plan", "pursue"):
            result = await self.request(role, op, args)
            if op == "observe" and role == "player":
                self._remember(result)
            elif op in ("takeover", "restore"):
                self.interrupt(op)
            return result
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
            self._active = plan
            worker = asyncio.create_task(self._run(plan))
            self._workers.add(worker)
            worker.add_done_callback(self._workers.discard)
            return plan.report()

    async def _validate_actions(self, args):
        description = await self._player("describe")
        legal = contracts.actions(description)
        for step in args.get("steps", []):
            contracts.validate_step(legal, step)
        if "target" in args:
            contracts.pursuit(legal, args)
        elif "limit" in args and (
            "approach" not in legal or (args.get("interact") and "interact" not in legal)
        ):
            raise RelayError("unsupported")
        return legal

    async def _completion(self, plan, step, receipt, until):
        cursor = receipt["seq"]
        if "intent" in receipt and not contracts.valid_name(receipt["intent"]):
            raise RelayError("invalid_response")
        deadline = asyncio.get_running_loop().time() + plan.timeout
        # A game may emit its own completion before the adapter's generic acknowledgement.
        immediate = (
            "before_seq" in step and cursor > step["before_seq"] and receipt.get("kind") != "started"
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
                        "route_blocked",
                        "movement_disabled",
                        "interrupted",
                        "no_progress",
                        "timeout",
                    ):
                        raise RelayError(detail)
                    raise RelayError(kind)
                target = event.get("target") or event.get("data", {}).get("target")
                strict = "completion" in plan.legal[step["action"]]
                if kind != until or ("target" in step and (strict or target) and target != step["target"]):
                    continue
                step["finished"] = event["tick"]
                return
            if budget and batch.get("tick", 0) - receipt["tick"] > budget:
                raise RelayError("step_timeout")
        return

    async def _run(self, plan):
        try:
            confirmed = None
            while not plan.ended.is_set():
                async with self._lock:
                    if plan.ended.is_set():
                        return
                    if plan.completed == plan.total and not plan.explore:
                        plan.finish("done", "queue_empty")
                        return
                    view = confirmed or await self._view(plan.lease)
                    confirmed = None
                    if plan.pursuing:
                        plan.decide(view)
                        if plan.ended.is_set():
                            return
                    while plan.completed == plan.total:
                        if not plan.choose(view):
                            plan.finish(
                                "done",
                                "limit" if len(plan.visited) == plan.explore["limit"] else "exhausted",
                            )
                            return
                    index = plan.completed - plan.base
                    step = plan.steps[index]
                    action = step["action"]
                    spec = contracts.validate_step(plan.legal, step)
                    contracts.authorize(spec, step, view)
                    until = spec.get("completion", "arrived" if action == "approach" else step.get("until"))
                    if "until" in step or "completion" in spec:
                        step["before_seq"] = view["seq"]
                    if plan.ended.is_set():
                        return
                    payload = {k: step[k] for k in ("action", "target") if k in step}
                    receipt = await self._player("act", lease=plan.lease, **payload)
                    step["started"] = receipt["tick"]
                    if plan.completed:
                        step["gap_ticks"] = step["started"] - plan.steps[index - 1]["finished"]
                if receipt.get("kind") in contracts.FAILURES:
                    raise RelayError(receipt["kind"])
                if until and (
                    receipt.get("kind") != until
                    or (
                        "completion" in spec
                        and "target" in step
                        and receipt.get("target") != step["target"]
                    )
                ):
                    await self._completion(plan, step, receipt, until)
                else:
                    step["finished"] = receipt["tick"]
                if plan.ended.is_set():
                    return
                if action == "approach":
                    confirmed = await self._view(plan.lease)
                    arrival = _visible(confirmed).get(step["target"], {})
                    if (
                        confirmed.get("goal")
                        or arrival.get("in_range") is not True
                        or arrival.get("available", True) is not True
                        or arrival.get("blocked", False) is not False
                    ):
                        raise RelayError("arrival_unconfirmed")
                if plan.ended.is_set():
                    return
                if plan.explore and action == "approach":
                    plan.visited.append(step["target"])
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
