"""An intent is never stronger or longer lived than its player's seat."""

import asyncio
import unittest

from playrelay.wire import RelayError
from protocol.operations import denial, tools_for


class PlanContract(unittest.TestCase):
    def test_role_gates_and_closed_schemas(self):
        extra = {"discover", "explore", "plan", "progress"}
        self.assertTrue(extra <= tools_for("player").keys())
        for role in ("spectator", "human", "inspector", "developer", "adapter"):
            self.assertFalse(extra & tools_for(role).keys())
            for op in extra:
                self.assertEqual(denial(role, op, {}), "forbidden")
        good = {"action": "approach", "target": "gate"}
        self.assertIsNone(denial("player", "plan", {"lease": "a", "steps": [good]}))
        for steps in ([], [good] * 33, [dict(good, lease="b")], [{}], [{"action": "a\n"}]):
            self.assertEqual(denial("player", "plan", {"lease": "a", "steps": steps}), "invalid_arguments")
        for limit in (True, 1.5, 0, 17):
            self.assertEqual(
                denial("player", "explore", {"lease": "a", "limit": limit}), "invalid_arguments"
            )
        self.assertEqual(denial("player", "explore", {"lease": "a", "interact": True}), "invalid_arguments")
        self.assertEqual(denial("player", "progress", {"timeout_ms": 60000}), "invalid_arguments")


class SteerContract(unittest.TestCase):
    def test_only_a_player_steers_and_always_for_a_bounded_time(self):
        wish = {"lease": "a", "ticks": 60, "turn": -90, "move": "forward"}
        self.assertIsNone(denial("player", "steer", wish))
        self.assertIsNone(denial("player", "steer", {"lease": "a", "ticks": 1}))
        self.assertIsNone(denial("player", "steer", {**wish, "hold": ["LeftShift", "SpaceBar"]}))
        self.assertIsNone(denial("player", "steer", {**wish, "hold": []}))
        for role in ("spectator", "human", "inspector", "developer"):
            self.assertEqual(denial(role, "steer", wish), "forbidden")
        self.assertEqual(denial("player", "input", {"lease": "a", "keys": ["up"]}), "forbidden")
        for bad in (
            {"ticks": 0},
            {"ticks": 601},
            {"turn": 181},
            {"turn": 1.5},
            {"pitch": 81},
            {"move": "up"},
            {"face": "gate"},
            {"keys": ["interact"]},
            {"see_ms": 3001},
            {"hold": ["SpaceBar", "SpaceBar"]},
            {"hold": ["not a key"]},
            {"hold": [f"Key{n}" for n in range(9)]},
        ):
            self.assertEqual(denial("player", "steer", {**wish, **bad}), "invalid_arguments", bad)


class Playback(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from playrelay.director import Director

        self.director = Director(self.request)
        self.addAsyncCleanup(self.director.close)
        self.tick = 10
        self.lease = "a"
        self.goal = ""
        self.calls = []
        self.start = asyncio.Event()
        self.event = asyncio.Event()
        self.rows = []
        self.lost = False
        self.refusals = []
        self.entities = {"gate": False, "bell": False}
        self.steps = [{"action": "approach", "target": "gate"}, {"action": "interact", "target": "gate"}]

    async def request(self, role, op, args):
        self.assertEqual(role, "player")
        self.assertIsNone(denial(role, op, args))
        if op == "observe":
            return {
                "tick": self.tick,
                "seq": len(self.rows),
                "driver": "agent",
                "lease": self.lease,
                "goal": self.goal,
                "entities": [{"id": k, "in_range": v} for k, v in self.entities.items()],
            }
        if op == "describe":
            return {"actions": [{"name": a, "permission": "player"} for a in ("approach", "interact")]}
        if op == "wait":
            if args["after"] == len(self.rows):
                try:
                    await asyncio.wait_for(self.event.wait(), args["timeout_ms"] / 1000)
                except TimeoutError:
                    pass
            self.event.clear()
            return {"events": self.rows[args["after"] :], "lost": self.lost}
        if self.lease != args["lease"]:
            raise RelayError("stale_lease")
        if op in ("cancel", "steer"):
            self.goal = ""
            self.calls.append(op)
            return {"tick": self.tick, "seq": len(self.rows), "kind": "started"}
        self.calls.append(args["action"])
        if self.refusals:
            self.tick += 1
            raise RelayError(self.refusals.pop(0))
        if args["action"] == "approach":
            self.goal = args["target"]
            self.start.set()
        else:
            self.entities.pop(args["target"])
        return {"seq": len(self.rows), "tick": self.tick}

    def emit(self, kind, **data):
        self.tick += 1
        self.rows.append({"seq": len(self.rows) + 1, "kind": kind, "tick": self.tick, **data})
        self.event.set()

    async def begin(self, steps=None, **kw):
        info = await self.director.call(
            "player", "plan", {"lease": "a", "steps": steps or self.steps, **kw}
        )
        await asyncio.wait_for(self.start.wait(), 1)
        return info

    async def result(self, state):
        info = await self.director.call("player", "progress", {"timeout_ms": 1500})
        self.assertEqual(info["state"], state, info)
        return info

    async def test_append_is_compare_and_swap_and_unrelated_events_do_not_finish(self):
        plan = await self.begin(self.steps[:1])
        kwargs = {"lease": "a", "steps": self.steps[1:], "append": plan["id"], "offset": 1}
        await self.director.call("player", "plan", kwargs)
        with self.assertRaisesRegex(RelayError, "stale"):
            await self.director.call("player", "plan", kwargs)
        self.emit("collected")
        self.emit("arrived", target="bell")
        await asyncio.sleep(0.02)
        self.assertEqual(self.calls, ["approach"])
        self.goal = ""
        self.entities["gate"] = True
        self.emit("arrived", data={"target": "gate"})
        info = await self.result("done")
        self.assertEqual(self.calls, ["approach", "interact"])
        self.assertEqual(info["completed"], 2)
        self.assertEqual(info["steps"][0]["finished"], info["steps"][1]["started"])
        self.assertNotIn("lease", info)

    async def chain(self, **step):
        """Two moves back to back. The game is not ready for the second one yet."""
        steps = [{"action": "interact", "target": "gate"}, {"action": "interact", "target": "bell", **step}]
        await self.director.call("player", "plan", {"lease": "a", "steps": steps})

    async def test_a_chained_move_fires_as_soon_as_the_game_accepts_it(self):
        self.refusals = ["out_of_range", "goal_busy", "no_mote"]
        await self.director.call(
            "player",
            "plan",
            {"lease": "a", "steps": [{"action": "interact", "target": "gate", "within_ms": 1000}]},
        )
        info = await self.result("done")
        self.assertEqual(self.calls, ["interact"] * 4)
        self.assertEqual(info["completed"], 1)

    async def test_a_chained_move_waits_for_its_target_to_come_into_view(self):
        bell = self.entities.pop("bell")
        await self.chain(within_ms=1000)
        await asyncio.sleep(0.1)
        self.assertEqual(self.calls, ["interact"])
        self.entities["bell"] = bell
        await self.result("done")
        self.assertEqual(self.calls, ["interact"] * 2)

    async def test_a_chained_move_gives_up_in_time_and_says_why(self):
        self.refusals = ["out_of_range"] * 1000
        await self.director.call(
            "player",
            "plan",
            {"lease": "a", "steps": [{"action": "interact", "target": "gate", "within_ms": 150}]},
        )
        info = await self.result("failed")
        self.assertEqual(info["reason"], "out_of_range")
        self.assertGreater(len(self.calls), 2)
        self.assertEqual(self.calls[-1], "cancel")

    async def test_without_it_a_refusal_still_ends_the_plan(self):
        self.refusals = ["out_of_range"]
        await self.director.call("player", "plan", {"lease": "a", "steps": self.steps[1:]})
        info = await self.result("failed")
        self.assertEqual((info["reason"], self.calls), ("out_of_range", ["interact", "cancel"]))

    async def test_an_unknown_outcome_is_never_tried_again(self):
        for code in (
            "timeout",
            "disconnected",
            "game_timeout",
            "invalid_response",
            "unknown_action",
            "interaction_denied",
        ):
            with self.subTest(code):
                self.calls.clear()
                self.refusals = [code]
                step = {"action": "interact", "target": "gate", "within_ms": 1000}
                await self.director.call("player", "plan", {"lease": "a", "steps": [step]})
                info = await self.result("failed")
                self.assertEqual((info["reason"], self.calls), (code, ["interact", "cancel"]))

    async def test_a_waiting_move_can_be_steered_away_from_at_any_moment(self):
        self.refusals = ["out_of_range"] * 1000
        step = {"action": "interact", "target": "gate", "within_ms": 5000}
        await self.director.call("player", "plan", {"lease": "a", "steps": [step]})
        await asyncio.sleep(0.05)
        await asyncio.wait_for(self.director.call("player", "steer", {"lease": "a", "ticks": 60}), 1)
        info = await self.result("cancelled")
        self.assertEqual(info["reason"], "steered")
        tried = len(self.calls)
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.calls), tried)

    async def test_the_last_landing_does_not_count_for_the_next_leap(self):
        accept = self.request

        async def land_first(role, op, args):
            if op == "act":  # The feet touch down between the look and the leap.
                self.rows.append({"seq": len(self.rows) + 1, "kind": "landed", "tick": self.tick})
            return await accept(role, op, args)

        self.director.request = land_first
        step = {"action": "interact", "target": "gate", "until": "landed"}
        await self.director.call("player", "plan", {"lease": "a", "steps": [step]})
        await asyncio.sleep(0.05)
        self.assertEqual((await self.director.call("player", "progress", {}))["state"], "running")
        self.emit("landed")
        await self.result("done")

    async def test_keys_are_never_promised_by_a_game_that_ignores_them(self):
        with self.assertRaises(RelayError) as error:
            await self.director.call("player", "steer", {"lease": "a", "ticks": 60, "hold": ["LeftShift"]})
        self.assertEqual((error.exception.code, self.calls), ("unsupported", []))

    async def test_a_player_can_steer_while_the_queued_moves_go_on(self):
        self.refusals = ["out_of_range"] * 3
        step = {"action": "interact", "target": "gate", "within_ms": 2000}
        await self.director.call("player", "plan", {"lease": "a", "steps": [step]})
        wish = {"lease": "a", "ticks": 60, "move": "forward", "keep_plan": True}
        await self.director.call("player", "steer", wish)
        await self.result("done")
        self.assertIn("steer", self.calls)
        self.assertNotIn("cancel", self.calls)
        self.assertEqual(denial("player", "steer", {**wish, "keep_plan": 1}), "invalid_arguments")

    async def test_steering_takes_over_a_running_plan_without_a_cancel(self):
        await self.begin()
        reply = await self.director.call("player", "steer", {"lease": "a", "ticks": 60, "turn": 30})
        self.assertEqual(reply["view"]["tick"], self.tick)
        info = await self.result("cancelled")
        self.assertEqual(info["reason"], "steered")
        self.emit("arrived", target="gate")
        await asyncio.sleep(0.02)
        self.assertEqual(self.calls, ["approach", "steer"])

    async def test_seeing_waits_for_the_end_of_the_move_but_never_blocks_a_cancel(self):
        look = {"lease": "a", "ticks": 60, "turn": 30, "see_ms": 2000}
        seen = asyncio.create_task(self.director.call("player", "steer", look))
        await asyncio.sleep(0.05)
        self.assertFalse(seen.done())
        await asyncio.wait_for(self.director.call("player", "cancel", {"lease": "a"}), 0.5)
        self.emit("steered", reason="stuck")
        reply = await asyncio.wait_for(seen, 1)
        self.assertEqual((reply["ended"], reply["view"]["tick"]), ("stuck", self.tick))
        self.assertEqual(self.calls, ["steer", "cancel"])

    async def test_a_replaced_steer_never_reports_the_end_of_the_next_one(self):
        look = {"lease": "a", "ticks": 60, "turn": 30, "see_ms": 2000}
        first = asyncio.create_task(self.director.call("player", "steer", look))
        await asyncio.sleep(0.05)
        second = asyncio.create_task(self.director.call("player", "steer", look))
        await asyncio.sleep(0.05)
        self.emit("steered", reason="done")
        replies = await asyncio.wait_for(asyncio.gather(first, second), 1)
        self.assertEqual([r["ended"] for r in replies], ["replaced", "done"])

    async def test_a_refused_steer_leaves_the_plan_running(self):
        await self.begin()
        with self.assertRaisesRegex(RelayError, "stale"):
            await self.director.call("player", "steer", {"lease": "old", "ticks": 60, "turn": 30})
        self.assertEqual((await self.director.call("player", "progress", {}))["state"], "running")

    async def test_a_recalled_place_can_be_approached_but_not_used(self):
        from playrelay import contracts

        view = {"entities": [], "recalled": [{"id": "gate"}]}
        contracts.authorize({}, {"action": "approach", "target": "gate"}, view)
        for step in ({"action": "interact", "target": "gate"}, {"action": "approach", "target": "bell"}):
            with self.assertRaisesRegex(RelayError, "visible"):
                contracts.authorize({}, step, view)

    async def test_handoff_permanently_discards_remainder(self):
        await self.begin()
        self.lease = "new"
        self.emit("handoff")
        self.emit("arrived")
        await self.result("cancelled")
        self.assertEqual(self.calls, ["approach"])

    async def test_stale_cancel_does_not_cancel_current_plan(self):
        await self.begin()
        with self.assertRaisesRegex(RelayError, "stale"):
            await self.director.call("player", "cancel", {"lease": "old"})
        self.assertEqual((await self.director.call("player", "progress", {}))["state"], "running")
        await self.director.call("player", "cancel", {"lease": "a"})
        self.emit("arrived")
        await self.result("cancelled")
        self.assertEqual(self.calls, ["approach", "cancel"])

    async def test_local_handoff_emits_cancel_before_driver_event(self):
        await self.begin()
        self.lease = "new"
        self.emit("cancelled")
        self.emit("handoff")
        self.assertEqual((await self.result("cancelled"))["reason"], "handoff")
        self.assertEqual(self.calls, ["approach"])

    async def test_unconfirmed_cancel_is_not_presented_as_success(self):
        request = self.request

        async def congested(role, op, args):
            if op == "cancel":
                raise RelayError("busy")
            return await request(role, op, args)

        self.director.request = congested
        await self.begin()
        self.emit("refused", data={"reason": "unreachable"})
        report = await self.result("failed")
        self.assertEqual(report["reason"], "unreachable")
        self.assertEqual(report["stop"], "unconfirmed")

    async def test_incomplete_adapter_payload_is_a_typed_error(self):
        async def partial(role, op, args):
            return {"tick": 17}

        self.director.request = partial
        with self.assertRaisesRegex(RelayError, "invalid response"):
            await self.director.call("player", "discover", {})

    async def test_stuck_deadline_cancels_movement_without_trying_next_action(self):
        await self.begin(timeout_ms=150)
        info = await self.result("failed")
        self.assertEqual(info["reason"], "step_timeout")
        self.assertEqual(self.calls, ["approach", "cancel"])

    async def test_lost_cursor_fails_closed(self):
        await self.begin()
        self.lost = True
        self.emit("arrived")
        self.assertEqual((await self.result("failed"))["reason"], "history_lost")
        self.assertNotIn("interact", self.calls)

    async def test_memory_is_not_authority(self):
        await self.director.call("player", "observe", {})
        del self.entities["gate"]
        view = await self.director.call("player", "discover", {})
        self.assertIn("gate", {m["id"] for m in view["remembered"]})
        self.assertNotIn("gate", {m["id"] for m in view["visible"]})
        self.lease = "new"
        self.assertEqual((await self.director.call("player", "discover", {}))["remembered"], [])

    async def test_invalid_tail_does_not_start_a_partial_plan(self):
        with self.assertRaisesRegex(RelayError, "unknown action"):
            await self.director.call(
                "player", "plan", {"lease": "a", "steps": [*self.steps, {"action": "undeclared"}]}
            )
        self.assertEqual(self.calls, [])

    async def test_game_fires_an_immediate_event_without_kind_on_the_receipt(self):
        request = self.request

        async def instant(role, op, args):
            if op == "events":
                return {"lost": False, "events": self.rows[args["after"] :]}
            result = await request(role, op, args)
            if op == "act":
                self.emit("opened", target="gate")
                self.emit("interacted", target="gate")
                self.rows[-2]["tick"] = self.tick
                result.update(tick=self.tick, seq=len(self.rows))
            return result

        self.director.request = instant
        self.entities["gate"] = True
        await self.director.call(
            "player",
            "plan",
            {"lease": "a", "steps": [{**self.steps[1], "until": "opened"}], "timeout_ms": 120},
        )
        self.assertEqual((await self.result("done"))["completed"], 1)

    async def test_movement_failure_has_a_player_reason(self):
        await self.begin()
        self.emit("refused", reason="no_progress")
        self.assertEqual((await self.result("failed"))["reason"], "no_progress")

    async def test_no_late_arrival_after_deadline(self):
        request = self.request

        async def slow(role, op, args):
            if op == "wait":
                await asyncio.sleep(0.2)
                self.entities["gate"] = True
                self.goal = ""
                self.emit("arrived")
            return await request(role, op, args)

        self.director.request = slow
        await self.begin(timeout_ms=100)
        self.assertEqual((await self.result("failed"))["reason"], "step_timeout")
        self.assertNotIn("interact", self.calls)

    async def test_busy_rejects_direct_replacement_and_stale_append(self):
        await self.begin()
        for op, args in [("act", self.steps[0]), ("plan", {"steps": self.steps})]:
            with self.assertRaisesRegex(RelayError, "busy"):
                await self.director.call("player", op, {"lease": "a", **args})
        self.assertEqual(self.calls, ["approach"])

    async def test_rolling_window_refills_while_a_goal_is_in_flight(self):
        steps = self.steps[:1] * 32
        info = await self.begin(steps)
        with self.assertRaisesRegex(RelayError, "full"):
            await self.director.call(
                "player", "plan", {"lease": "a", "append": info["id"], "offset": 32, "steps": steps[:1]}
            )
        for i in range(80):
            self.start.clear()
            self.goal = ""
            self.entities["gate"] = True
            self.emit("arrived", target="gate")
            await asyncio.wait_for(self.start.wait(), 1)
            status = await self.director.call("player", "progress", {"refill": 31, "timeout_ms": 100})
            self.assertEqual(status["remaining"], 31)
            self.assertLessEqual(len(status["steps"]), 64)
            info = await self.director.call(
                "player", "plan", {"lease": "a", "append": info["id"], "offset": 32 + i, "steps": steps[:1]}
            )
        self.assertEqual(info["total"], 112)
        self.assertEqual(info["completed"], 80)
        self.assertEqual(info["remaining"], 32)

    async def test_queued_target_hidden_before_dispatch_fails_without_interaction(self):
        await self.begin()
        del self.entities["gate"]
        self.emit("arrived")
        await self.result("failed")
        self.assertEqual(self.calls, ["approach", "cancel"])

    async def test_step_cannot_accept_receipt_arrival_without_state_confirmation(self):
        request = self.request

        async def wrong(role, op, args):
            data = await request(role, op, args)
            if op == "act":
                data["kind"] = "arrived"
            return data

        self.director.request = wrong
        await self.begin(self.steps[:1])
        self.assertEqual((await self.result("failed"))["reason"], "arrival_unconfirmed")

    async def test_no_blind_interaction_on_discovery(self):
        self.entities = {"bell": True, "gate": True}
        await self.director.call("player", "explore", {"lease": "a", "limit": 2})
        status = await self.result("done")
        self.assertEqual(sorted(status["visited"]), ["bell", "gate"])
        self.assertEqual(self.calls, [])

    async def test_handoff_during_a_wait_does_not_consume_new_generation_events(self):
        first = await self.begin()
        self.director.interrupt()
        self.lease = "new"
        self.goal = ""
        replacement = await self.director.call("player", "plan", {"lease": "new", "steps": self.steps[:1]})
        self.assertNotEqual(first["id"], replacement["id"])
        with self.assertRaisesRegex(RelayError, "stale"):
            await self.director.call("player", "progress", {"id": first["id"]})
        self.start.clear()
        await asyncio.wait_for(self.start.wait(), 1)
        self.goal = ""
        self.entities["gate"] = True
        self.emit("arrived")
        self.assertEqual((await self.result("done"))["id"], replacement["id"])
        self.assertEqual(self.calls, ["approach", "approach"])
