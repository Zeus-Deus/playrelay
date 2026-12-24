"""Conformance of the broker with mechanics defined outside the framework."""

import asyncio
import unittest

from playrelay.director import Director
from playrelay.wire import RelayError
from protocol.operations import denial


def action(name, kind, event=None, choices=None):
    entry = dict(
        name=name,
        permission="player",
        mechanic="expedition",
        version=1,
        target=kind != "none",
        target_kind=kind,
    )
    if event:
        entry["completion"] = event
    if choices:
        entry["choices"] = choices
    return entry


class Field(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = Director(self.call)
        self.addAsyncCleanup(self.engine.close)
        self.moves = []
        self.events = []
        self.actions = [
            action("walk", "choice", "settled", ["left", "right"]),
            action("sail", "route", "docked"),
            action("approach", "entity", "completed"),
            action("photograph", "entity"),
            action("rest", "none"),
        ]
        self.view = dict(
            lease="mine",
            driver="agent",
            entities=[],
            routes=[{"id": "bay", "label": "Harbor"}],
            self={"x": 0, "y": 0, "z": 0},
            surroundings={"forward": "blocked"},
        )

    def emit(self, kind, target=None):
        self.events.append(
            dict(kind=kind, seq=len(self.events) + 1, target=target, tick=len(self.events) + 1)
        )

    async def call(self, role, op, args):
        self.assertEqual(role, "player")
        if op == "describe":
            return {"actions": self.actions}
        if op == "observe":
            return dict(self.view, tick=len(self.events), seq=len(self.events))
        if op in ("wait", "events"):
            if op == "wait":
                await asyncio.sleep(0.005)
            return {"lost": False, "events": self.events[args["after"] :]}
        if args["lease"] != self.view["lease"]:
            raise RelayError("stale_lease")
        if op == "cancel":
            self.moves.append((op, None))
            return {}
        name, target = args["action"], args.get("target")
        self.moves.append((name, target))
        self.emit("started", target)
        return {"kind": "started", "tick": len(self.events), "seq": len(self.events)}

    async def go(self, steps):
        return await self.engine.call("player", "plan", dict(lease="mine", steps=steps, timeout_ms=270))

    async def finish(self):
        return await self.engine.call("player", "progress", {"timeout_ms": 700})

    async def wait_for(self, n):
        for _ in range(60):
            if len(self.moves) >= n:
                return
            await asyncio.sleep(0.003)
        self.fail(f"expected {n} moves: {self.moves}")

    async def test_direction_is_not_an_entity_and_completion_is_correlated(self):
        await self.go([dict(action="walk", target="right"), dict(action="rest")])
        await self.wait_for(1)
        self.emit("settled")
        self.emit("settled", "left")
        await asyncio.sleep(0.03)
        self.assertEqual(self.moves, [("walk", "right")])
        self.emit("settled", "right")
        self.assertEqual((await self.finish())["state"], "done")
        self.assertEqual(self.moves[-1], ("rest", None))

    async def test_approach_can_declare_an_alternative_arrival(self):
        self.view["entities"] = [dict(id="mast", in_range=False)]
        await self.go([dict(action="approach", target="mast")])
        await self.wait_for(1)
        self.view["entities"][0]["in_range"] = True
        self.emit("completed", "mast")
        self.assertEqual((await self.finish())["completed"], 1)

    async def test_bad_tail_rejected_before_actuation(self):
        for tail in [dict(action="walk", target="up"), dict(action="sail", target="bay", until="started")]:
            with self.assertRaises(RelayError):
                await self.go([dict(action="rest"), tail])
            self.assertFalse(self.moves)

    async def test_route_must_still_be_offered_at_dispatch(self):
        await self.go([dict(action="walk", target="left"), dict(action="sail", target="bay")])
        await self.wait_for(1)
        self.view["routes"] = []
        self.emit("settled", "left")
        self.assertEqual((await self.finish())["reason"], "not_visible")
        self.assertEqual(self.moves, [("walk", "left"), ("cancel", None)])

    async def test_survey_echoes_available_routes_and_player_perception(self):
        result = await self.engine.call("player", "discover", {})
        self.assertEqual(result.get("routes"), self.view["routes"])
        self.assertEqual(result.get("surroundings"), self.view["surroundings"])
        self.assertNotIn("lease", result)

    async def test_inconsistent_declarations_fail_closed(self):
        for extra in [
            dict(choices=[]),
            dict(choices=["left", "left"]),
            dict(target_kind="unrestricted"),
            dict(target=False),
            dict(completion="handoff"),
        ]:
            original = self.actions[0]
            self.actions[0] = {**original, **extra}
            with self.assertRaises(RelayError):
                await self.go([dict(action="walk", target="left")])
            self.actions[0] = original
        self.assertEqual(self.moves, [])

    def test_audio_and_pointer_are_role_scoped(self):
        args = dict(lease="human", keys=[], dx=-2048, dy=2048, aux=65535)
        self.assertIsNone(denial("human", "input", args))
        for key, value in [("dx", True), ("dy", -2049), ("aux", 65536)]:
            self.assertEqual(denial("human", "input", {**args, key: value}), "invalid_arguments")
        for role in ("human", "spectator"):
            self.assertIsNone(denial(role, "audio", {"after": 0}))
        for role in ("player", "inspector", "developer"):
            self.assertEqual(denial(role, "audio", {"after": 0}), "forbidden")
        self.assertEqual(denial("player", "input", args), "forbidden")

    async def pursue(self, **args):
        options = dict(lease="mine", target="camera", limit=8, timeout_ms=270, **args)
        self.assertIsNone(denial("player", "pursue", options))
        return await self.engine.call("player", "pursue", options)

    async def test_directed_plan_cannot_cross_route_action_or_blocked_route(self):
        for extra in ({"action": "jump"}, {"blocked": True}):
            self.view["routes"] = [dict(id="bay", **extra)]
            await self.go([dict(action="sail", target="bay")])
            self.assertEqual((await self.finish())["reason"], "not_visible")
            self.assertNotIn(("sail", "bay"), self.moves)

    async def test_intent_id_excludes_late_results_from_a_previous_action(self):
        request = self.engine.request

        async def tokenized(role, op, args):
            result = await request(role, op, args)
            if op == "act":
                result["intent"] = "new"
            return result

        self.engine.request = tokenized
        await self.go([dict(action="walk", target="left"), dict(action="rest")])
        await self.wait_for(1)
        self.emit("settled", "left")
        self.events[-1]["intent"] = "previous"
        await asyncio.sleep(0.035)
        self.assertEqual(self.moves, [("walk", "left")])
        self.emit("settled", "left")
        self.events[-1]["intent"] = "new"
        self.assertEqual((await self.finish())["state"], "done")

    async def test_raw_observation_survives_invalid_target_without_authorizing_it(self):
        self.view["entities"] = [dict(id="Door 1")]
        self.assertEqual(
            (await self.engine.call("player", "observe", {}))["entities"], self.view["entities"]
        )
        with self.assertRaises(RelayError):
            await self.engine.call("player", "discover", {})

    async def test_pursuit_requires_a_way_to_approach_before_sailing(self):
        self.actions.pop(2)
        with self.assertRaises(RelayError):
            await self.pursue(route_action="sail")
        self.assertFalse(self.moves)

    async def test_in_range_but_blocked_is_not_success(self):
        self.view["entities"] = [dict(id="camera", in_range=True, blocked=True)]
        await self.pursue()
        self.assertEqual((await self.finish())["reason"], "no_path")

    async def test_unavailable_entity_is_never_an_arrival(self):
        self.view["entities"] = [dict(id="near", available=False), dict(id="far")]
        await self.engine.call("player", "explore", dict(lease="mine", limit=2))
        await self.wait_for(1)
        self.assertEqual(self.moves, [("approach", "far")])
        self.view["entities"][1].update(in_range=True, available=False)
        self.emit("completed", "far")
        self.assertEqual((await self.finish())["reason"], "arrival_unconfirmed")

    async def test_reserved_events_cannot_complete_a_step(self):
        for kind in ("started", "handoff", "cancelled", "refused"):
            with self.assertRaises(RelayError):
                await self.go([dict(action="rest", until=kind)])
        self.assertFalse(self.moves)

    async def test_failed_cancel_stops_dispatch_without_claiming_engine_stopped(self):
        request = self.engine.request

        async def busy(role, op, args):
            if op == "cancel":
                raise RelayError("busy")
            return await request(role, op, args)

        self.engine.request = busy
        await self.go([dict(action="walk", target="left"), dict(action="rest")])
        await self.wait_for(1)
        with self.assertRaises(RelayError):
            await self.engine.call("player", "cancel", dict(lease="mine"))
        self.emit("settled", "left")
        report = await self.finish()
        self.assertEqual((report["state"], report["stop"]), ("cancelled", "unconfirmed"))
        self.assertEqual(self.moves, [("walk", "left")])

    async def test_pursuit_replans_at_every_boundary(self):
        await self.pursue(route_action="sail", use="photograph")
        await self.wait_for(1)
        self.view["routes"] = [dict(id="distraction")]
        self.view["entities"] = [dict(id="camera", in_range=False)]
        self.emit("docked", "bay")
        await self.wait_for(2)
        self.view["entities"][0]["in_range"] = True
        self.emit("completed", "camera")
        report = await self.finish()
        self.assertEqual(report["reason"], "target_used")
        self.assertEqual(self.moves, [("sail", "bay"), ("approach", "camera"), ("photograph", "camera")])

    async def test_pursuit_prefers_an_offered_route_to_a_memory(self):
        self.view["recalled"] = [dict(id="camera")]
        await self.pursue(route_action="sail")
        await self.wait_for(1)
        self.assertEqual(self.moves, [("sail", "bay")])

    async def test_pursuit_walks_back_to_a_memory_when_nothing_else_is_offered(self):
        self.view["recalled"] = [dict(id="camera")]
        await self.pursue()
        await self.wait_for(1)
        self.assertEqual(self.moves, [("approach", "camera")])

    async def test_pursuit_will_not_replay_a_route_or_claim_unreached_success(self):
        await self.pursue(route_action="sail")
        await self.wait_for(1)
        self.emit("docked", "bay")
        report = await self.finish()
        self.assertEqual((report["state"], report["reason"]), ("failed", "no_path"))
        self.assertEqual(self.moves, [("sail", "bay"), ("cancel", None)])

    async def test_pursuit_never_blindly_uses_when_control_changes(self):
        self.view["entities"] = [dict(id="camera", in_range=False)]
        await self.pursue(use="photograph")
        await self.wait_for(1)
        self.view.update(driver="human", lease="changed")
        self.emit("handoff")
        self.assertEqual((await self.finish())["state"], "cancelled")
        self.assertEqual(self.moves, [("approach", "camera")])

    async def test_pursuit_chooses_nearest_visible_frontier_in_three_dimensions(self):
        self.view["entities"] = [dict(id="tower", x=0, y=0, z=100), dict(id="yard", x=2, y=2, z=0)]
        await self.pursue(via=["yard", "tower"])
        await self.wait_for(1)
        self.assertEqual(self.moves, [("approach", "yard")])
        self.view["entities"][1]["in_range"] = True
        self.view["entities"].append(dict(id="camera", in_range=True))
        self.emit("completed", "yard")
        self.assertEqual((await self.finish())["reason"], "target_reached")
        self.assertEqual(len(self.moves), 1)

    async def test_dynamic_route_uses_fresh_state_not_an_obsolete_choice(self):
        self.view["routes"][0]["available"] = False
        await self.pursue(route_action="sail")
        self.assertEqual((await self.finish())["reason"], "no_path")
        self.assertNotIn(("sail", "bay"), self.moves)

    async def test_an_expired_tick_budget_never_chains_an_action(self):
        self.actions[0]["max_ticks"] = 1
        await self.go([dict(action="walk", target="left"), dict(action="rest")])
        await self.wait_for(1)
        self.emit("other")
        self.emit("settled", "left")
        self.assertEqual((await self.finish())["reason"], "step_timeout")
        self.assertEqual(self.moves[-1], ("cancel", None))


class LiveContract(unittest.TestCase):
    def test_require_the_declared_extension_before_committing_updates(self):
        from playrelay.contracts import verify_extensions

        game = action("sail", "route", "docked")
        declaration = dict(
            id="expedition",
            version=1,
            actions=[dict(name="sail", target_kind="route", completion="docked")],
        )
        for change in [
            dict(version=True),
            dict(version=2),
            dict(mechanic="other"),
            dict(permission="developer"),
            dict(target_kind="entity"),
            dict(completion="arrived"),
        ]:
            with self.assertRaises(RelayError) as err:
                verify_extensions([declaration], {"actions": [{**game, **change}]})
            self.assertEqual(err.exception.code, "extension_mismatch")
        self.assertEqual(verify_extensions([declaration], {"actions": [game]}), ["expedition"])

    def test_legacy_and_fixed_options_match_only_the_declared_shape(self):
        from playrelay.contracts import verify_extensions

        item = dict(name="look", target_kind="choice", choices=["up", "down"])
        declaration = dict(id="expedition", version=1, actions=[item])
        game = action("look", "choice", choices=["up", "down"])
        self.assertEqual(verify_extensions([declaration], {"actions": [game]}), ["expedition"])
        game["choices"].append("behind")
        with self.assertRaises(RelayError):
            verify_extensions([declaration], {"actions": [game]})
