"""Per-attachment player automation. The game still owns every action and tick."""

import asyncio
import math
import secrets
from dataclasses import dataclass, field

from playrelay.wire import RelayError
from protocol.operations import denial


def _visible(view):
    targets = {}
    for item in view["entities"]:
        name = item.get("id")
        if denial("player", "act", {"lease": "test", "action": "approach", "target": name}):
            continue
        if name in targets:
            raise RelayError("ambiguous_target")
        targets[name] = item
    return targets


def _distance(start, entity):
    try:
        return math.hypot(*(entity[k] - start[k] for k in ("x", "y")))
    except (KeyError, TypeError, OverflowError):
        return math.inf


@dataclass
class _Plan:
    lease: str
    steps: list
    timeout: float
    explore: dict | None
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
            "mode": "explore" if self.explore else "plan",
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

    def choose(self, view):
        options = self.explore
        if not options or len(self.visited) >= options["limit"]:
            return False
        start = view.get("self", {})
        targets = _visible(view)
        candidates = [k for k in targets if k not in self.visited and k in options.get("targets", targets)]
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
            for name in _visible(view):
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
            return {
                "actions": info["actions"],
                "objective": view.get("objective"),
                "driver": view["driver"],
                "tick": view["tick"],
                "visible": list(visible.values()),
                "remembered": [
                    {"id": k, "last_seen": v} for k, v in self._seen.items() if k not in visible
                ],
            }
        if op not in ("act", "cancel", "explore", "plan"):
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
                reply = await self._player("cancel", **args)
                if current and current.lease == args["lease"]:
                    current.finish("cancelled", "cancelled")
                return reply
            if "append" in args:
                if not current:
                    raise RelayError("stale_plan")
                await self._validate_actions(args)
                await self._view(args["lease"])
                current.extend(args)
                return current.report()
            if current and not current.ended.is_set():
                raise RelayError("plan_busy", "Plan busy; append or cancel it first.")
            if op == "act":
                return await self._player("act", **args)
            await self._validate_actions(args)
            view = await self._view(args["lease"])
            if view.get("goal"):
                raise RelayError("goal_busy")
            plan = _Plan(
                args["lease"],
                [dict(s) for s in args.get("steps", [])],
                args.get("timeout_ms", 15000) / 1000,
                args if op == "explore" else None,
            )
            self._active = plan
            worker = asyncio.create_task(self._run(plan))
            self._workers.add(worker)
            worker.add_done_callback(self._workers.discard)
            return plan.report()

    async def _validate_actions(self, args):
        description = await self._player("describe")
        legal = {a["name"]: a for a in description["actions"] if a.get("permission") == "player"}
        for step in args.get("steps", []):
            action = legal.get(step["action"])
            if not action:
                raise RelayError("unknown_action")
            if "target" in action and action["target"] != ("target" in step):
                raise RelayError("invalid_target")
        if "limit" in args and (
            "approach" not in legal or (args.get("interact") and "interact" not in legal)
        ):
            raise RelayError("unsupported")

    async def _completion(self, plan, step, receipt, until):
        cursor = receipt["seq"]
        deadline = asyncio.get_running_loop().time() + plan.timeout
        # A game may emit its own completion before the adapter's generic acknowledgement.
        immediate = "until" in step and cursor > step["before_seq"]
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
            for event in batch["events"]:
                if event["seq"] != cursor + 1:
                    raise RelayError("history_lost")
                cursor = event["seq"]
                if cursor <= receipt["seq"] and event["tick"] != receipt["tick"]:
                    continue
                kind = event["kind"]
                if kind in ("handoff", "takeover", "released"):
                    raise RelayError("stale_lease")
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
                if kind != until or (target and step.get("target") and target != step["target"]):
                    continue
                step["finished"] = event["tick"]
                return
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
                    if "until" in step:
                        step["before_seq"] = view["seq"]
                    if "target" in step and step["target"] not in _visible(view):
                        raise RelayError("not_visible")
                    if plan.ended.is_set():
                        return
                    payload = {k: step[k] for k in ("action", "target") if k in step}
                    receipt = await self._player("act", lease=plan.lease, **payload)
                    step["started"] = receipt["tick"]
                    if plan.completed:
                        step["gap_ticks"] = step["started"] - plan.steps[index - 1]["finished"]
                until = "arrived" if action == "approach" else step.get("until")
                if until and receipt.get("kind") != until:
                    await self._completion(plan, step, receipt, until)
                else:
                    step["finished"] = receipt["tick"]
                if plan.ended.is_set():
                    return
                if action == "approach":
                    confirmed = await self._view(plan.lease)
                    if (
                        confirmed.get("goal")
                        or _visible(confirmed).get(step["target"], {}).get("in_range") is not True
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
