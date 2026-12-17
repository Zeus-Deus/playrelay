"""Exercise bounded exploration through the same player boundary as the broker."""

import asyncio
import unittest
from copy import deepcopy

from playrelay.director import Director
from playrelay.wire import RelayError
from protocol.operations import denial


class Exploration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = Director(self.request)
        self.addAsyncCleanup(self.engine.close)
        self.actions = [
            dict(
                name="approach", target=True, permission="player", target_kind="entity", completion="near"
            ),
            dict(
                name="interact", target=True, permission="player", target_kind="entity", completion="used"
            ),
            dict(name="sail", target=True, permission="player", target_kind="route", completion="docked"),
        ]
        self.view = dict(
            driver="agent",
            lease="mine",
            self=dict(x=0, y=0),
            entities=[],
            routes=[dict(id="a", x=20, y=0, action="sail")],
            goal="",
            tick=1,
            seq=0,
        )
        self.events = []
        self.calls = []
        self.changed = asyncio.Event()
        self.options = dict(lease="mine", limit=2, route_action="sail", route_limit=4, timeout_ms=200)
        self.receipt = {}

    def emit(self, kind, target):
        self.view["tick"] += 1
        self.view["seq"] += 1
        record = dict(seq=self.view["seq"], tick=self.view["tick"], kind=kind, target=target)
        self.events.append(record)
        self.changed.set()
        return record

    async def request(self, role, op, args):
        self.assertEqual(role, "player")
        self.assertIsNone(denial(role, op, args))
        if op == "describe":
            return dict(actions=deepcopy(self.actions))
        if op == "observe":
            return deepcopy(self.view)
        if op in ("wait", "events"):
            if op == "wait" and args["after"] == len(self.events):
                self.changed.clear()
                try:
                    await asyncio.wait_for(self.changed.wait(), args["timeout_ms"] / 1000)
                except asyncio.TimeoutError:
                    pass
            return dict(lost=False, events=self.events[args["after"] :])
        if args["lease"] != self.view["lease"]:
            raise RelayError("stale_lease")
        if op == "cancel":
            self.calls.append("cancel")
            return {}
        self.calls.append((args["action"], args["target"]))
        return {**self.emit("started", args["target"]), **self.receipt}

    async def start(self, **args):
        options = {**self.options, **args}
        self.assertIsNone(denial("player", "explore", options))
        return await self.engine.call("player", "explore", options)

    async def expect(self, action, target):
        for _ in range(50):
            if self.calls and self.calls[-1] == (action, target):
                return
            await asyncio.sleep(0.002)
        self.fail(f"missing {action} {target}: {self.calls}")

    async def finish(self, state, reason):
        report = await self.engine.call("player", "progress", dict(timeout_ms=600))
        self.assertEqual((report["state"], report["reason"]), (state, reason), report)
        return report

    def test_explicit_route_authority_and_separate_bounded_budget(self):
        self.assertIsNone(denial("player", "explore", self.options))
        for limit in (False, 0, 1.0, 33):
            self.assertEqual(
                denial("player", "explore", dict(self.options, route_limit=limit)), "invalid_arguments"
            )
        for key in ("route_action", "route_limit"):
            incomplete = self.options.copy()
            del incomplete[key]
            self.assertEqual(denial("player", "explore", incomplete), "invalid_arguments")

    async def test_no_traversal_by_default_or_after_all_authorized_visits(self):
        await self.engine.call("player", "explore", dict(lease="mine", limit=1))
        await self.finish("done", "exhausted")
        self.assertFalse(self.calls)
        self.view["entities"] = [dict(id="stop", in_range=True)]
        await self.start(targets=["stop"])
        await self.finish("done", "exhausted")
        self.assertFalse(self.calls)

    async def test_replans_around_new_entities_and_never_uses_an_old_offer(self):
        self.view["routes"] += [
            dict(id="closed", x=1, y=0, blocked=True),
            dict(id="wrong", x=2, y=0, action="jump"),
            dict(id="gone", x=3, y=0, available=False),
            dict(id="locked", x=4, y=0, affordances=[]),
            dict(id="later", x=40, y=0),
        ]
        await self.start(interact=["b"])
        await self.expect("sail", "a")
        self.view.update(
            routes=[dict(id="b")], entities=[dict(id="b", in_range=False)], self=dict(x=19, y=0)
        )
        self.emit("docked", "a")
        await self.expect("approach", "b")
        self.view["entities"][0].update(in_range=True)
        self.emit("near", "b")
        await self.expect("interact", "b")
        self.view.update(entities=[], routes=[dict(id="now")])
        self.emit("used", "b")
        await self.expect("sail", "now")
        self.view.update(self=dict(x=40, y=0), entities=[dict(id="a", in_range=True)])
        self.emit("docked", "now")
        result = await self.finish("done", "limit")
        self.assertEqual(result["visited"], ["b", "a"])
        self.assertEqual(result["completed"], 4)
        self.assertEqual([s["decision"] for s in result["steps"]], ["route", "visit", "interact", "route"])
        self.assertEqual([s["observed"] for s in result["steps"]], [1, 3, 5, 7])

    async def test_target_filter_applies_to_visits_and_interactions_after_traversal(self):
        self.view["entities"] = [dict(id="other", in_range=True)]
        await self.start(targets=["pier"], interact=["other"])
        await self.expect("sail", "a")
        self.view.update(self=dict(x=19, y=0), routes=[dict(id="next")])
        self.view["entities"].append(dict(id="pier", in_range=True))
        self.emit("docked", "a")
        result = await self.finish("done", "exhausted")
        self.assertEqual(result["visited"], ["pier"])
        self.assertEqual(self.calls, [("sail", "a")])

    async def test_never_tries_the_same_route_twice(self):
        await self.start()
        await self.expect("sail", "a")
        self.view.update(self=dict(x=19, y=0))
        self.emit("docked", "a")
        result = await self.finish("done", "exhausted")
        self.assertFalse(result["visited"])
        self.assertEqual(self.calls, [("sail", "a")])

    async def test_budget_still_allows_visits_but_not_another_route(self):
        await self.start(route_limit=1)
        await self.expect("sail", "a")
        self.view.update(
            self=dict(x=19, y=0), routes=[dict(id="b")], entities=[dict(id="pier", in_range=True)]
        )
        self.emit("docked", "a")
        result = await self.finish("done", "route_limit")
        self.assertEqual(result["visited"], ["pier"])
        self.assertEqual(self.calls, [("sail", "a")])

    async def test_route_completion_without_progress_stops_before_next_leg(self):
        await self.start()
        await self.expect("sail", "a")
        self.view.update(routes=[dict(id="b")])
        self.emit("docked", "a")
        result = await self.finish("failed", "no_progress")
        self.assertEqual(result["completed"], 0)
        self.assertEqual(self.calls, [("sail", "a"), "cancel"])

    async def test_changing_route_ids_cannot_keep_a_shuttle_loop_alive(self):
        await self.start()
        for route, x, following in [("a", 19, "b"), ("b", 0, "c"), ("c", 19, "d")]:
            await self.expect("sail", route)
            self.view.update(self=dict(x=x, y=0), routes=[dict(id=following)])
            self.emit("docked", route)
        result = await self.finish("failed", "no_progress")
        self.assertEqual(result["completed"], 2)
        self.assertNotIn(("sail", "d"), self.calls)

    async def test_wrong_target_does_not_count_even_if_player_moved(self):
        await self.start()
        await self.expect("sail", "a")
        self.view.update(self=dict(x=10, y=0), entities=[dict(id="pier", in_range=True)])
        self.emit("docked", "b")
        result = await self.finish("failed", "step_timeout")
        self.assertFalse(result["visited"])

    async def test_old_completion_receipt_cannot_unlock_a_new_route(self):
        self.receipt.update(seq=0, tick=1, kind="docked", target="a")
        await self.start()
        result = await self.finish("failed", "invalid_response")
        self.assertEqual(result["completed"], 0)

    async def test_matching_receipt_alone_is_not_a_completed_route(self):
        self.receipt.update(kind="docked", target="a")
        await self.start()
        await self.expect("sail", "a")
        self.view.update(self=dict(x=19, y=0), entities=[dict(id="pier", in_range=True)])
        result = await self.finish("failed", "step_timeout")
        self.assertEqual(result["completed"], 0)

    async def test_event_older_than_dispatch_is_not_an_arrival(self):
        await self.start()
        await self.expect("sail", "a")
        self.view.update(self=dict(x=19, y=0), entities=[dict(id="pier", in_range=True)])
        self.emit("docked", "a")["tick"] = 1
        result = await self.finish("failed", "invalid_response")
        self.assertEqual(result["completed"], 0)

    async def test_bad_cursor_stops_before_autonomous_dispatch(self):
        self.view.update(seq=False)
        with self.assertRaises(RelayError) as err:
            await self.start()
        self.assertEqual(err.exception.code, "invalid_response")
        self.assertFalse(self.calls)

    async def test_a_change_of_contract_stops_before_new_decisions(self):
        await self.start(interact=["here"])
        await self.expect("sail", "a")
        self.actions[1]["completion"] = "purchased"
        self.view.update(self=dict(x=19, y=0), entities=[dict(id="here", in_range=True)])
        self.emit("docked", "a")
        await self.finish("failed", "contract_changed")
        self.assertEqual(self.calls, [("sail", "a"), "cancel"])

    async def test_no_blind_route_without_a_way_to_verify_displacement(self):
        self.view.pop("self")
        await self.start()
        result = await self.finish("failed", "invalid_response")
        self.assertEqual(result["completed"], 0)
        self.assertNotIn(("sail", "a"), self.calls)

    async def test_roaming_stops_if_the_game_still_reports_an_active_goal(self):
        await self.start()
        await self.expect("sail", "a")
        self.view.update(self=dict(x=19, y=0), goal="a")
        self.emit("docked", "a")
        await self.finish("failed", "arrival_unconfirmed")
        self.assertEqual(self.calls, [("sail", "a"), "cancel"])

    async def test_maximum_run_has_a_finite_journal_and_no_duplicate_visits(self):
        self.view["routes"] = [dict(id="hop0")]
        ids = [f"stop{i}" for i in range(16)]
        await self.start(limit=16, route_limit=32, interact=ids)
        for i in range(32):
            await self.expect("sail", f"hop{i}")
            self.view.update(self=dict(x=i + 1, y=0), routes=[dict(id=f"hop{i + 1}")])
            if i % 2:
                target = ids[i // 2]
                self.view["entities"].append(dict(id=target, in_range=False))
            self.emit("docked", f"hop{i}")
            if i % 2:
                await self.expect("approach", target)
                self.view["entities"][-1].update(in_range=True)
                self.emit("near", target)
                await self.expect("interact", target)
                self.emit("used", target)
        report = await self.finish("done", "limit")
        self.assertEqual(report["visited"], ids)
        self.assertEqual((len(self.calls), report["completed"], report["total"]), (64, 64, 64))

    async def test_stale_postcondition_cannot_confirm_movement(self):
        await self.start()
        await self.expect("sail", "a")
        self.emit("docked", "a")
        self.view.update(self=dict(x=10, y=0), seq=1, entities=[dict(id="pier", in_range=True)])
        result = await self.finish("failed", "invalid_response")
        self.assertEqual(result["completed"], 0)

    async def test_contract_must_be_a_route_with_completion(self):
        for action in ("approach", "interact", "sail"):
            self.actions[-1].pop("completion", None)
            with self.assertRaises(RelayError) as err:
                await self.start(route_action=action)
            self.assertEqual(err.exception.code, "invalid_contract")
        self.assertFalse(self.calls)

    async def test_interrupted_lease_cannot_continue_to_new_target(self):
        await self.start(interact=["gate"])
        await self.expect("sail", "a")
        self.view.update(lease="new", self=dict(x=20, y=0), entities=[dict(id="gate", in_range=True)])
        self.emit("docked", "a")
        result = await self.finish("cancelled", "handoff")
        self.assertEqual(result["completed"], 0)
        self.assertEqual(self.calls, [("sail", "a")])

    async def test_affordances_are_rechecked_before_interacting(self):
        self.view["entities"] = [dict(id="a", in_range=False, affordances=["approach", "interact"])]
        await self.engine.call(
            "player", "explore", dict(lease="mine", limit=1, interact=["a"], timeout_ms=150)
        )
        await self.expect("approach", "a")
        self.view["entities"][0].update(in_range=True, affordances=["approach"])
        self.emit("near", "a")
        result = await self.finish("done", "limit")
        self.assertEqual(result["visited"], ["a"])
        self.assertEqual(self.calls, [("approach", "a")])
