"""Spatial surveys compare player-visible samples, not privileged world state."""

import unittest

from playrelay.director import Director
from playrelay.wire import RelayError
from protocol.operations import denial


def action(name, kind, **fields):
    return dict(name=name, permission="player", target=True, target_kind=kind, **fields)


class Survey(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = Director(self.request)
        self.addAsyncCleanup(self.engine.close)
        self.actions = [
            action("approach", "entity"),
            action("interact", "entity"),
            action("scan", "entity"),
            action("turn", "choice", choices=["left"]),
            action("ride", "route", completion="arrived"),
            action("jump", "route", completion="landed"),
            {"name": "debug", "permission": "inspector"},
        ]
        self.view = dict(
            lease="a",
            driver="agent",
            tick=11,
            seq=1,
            self=dict(x=1, y=1, z=2),
            entities=[dict(id="a", x=4, y=5, z=14, in_range=False, affordances=["approach", "debug"])],
            routes=[dict(id="a", x=1, y=4, action="ride")],
        )

    async def request(self, role, op, args):
        self.assertEqual(role, "player")
        self.assertIsNone(denial(role, op, args))
        if op == "describe":
            return {"actions": self.actions}
        self.assertEqual(op, "observe")
        return self.view

    async def survey(self):
        result = await self.engine.call("player", "discover", {"detail": "spatial"})
        self.assertNotIn("lease", result)
        return result["spatial"]

    async def test_spatial_is_optional_typed_and_role_scoped(self):
        self.assertIsNone(denial("player", "discover", {"detail": "spatial"}))
        self.assertEqual(denial("human", "discover", {"detail": "spatial"}), "forbidden")
        for detail in (True, "all", ["spatial"]):
            self.assertEqual(denial("player", "discover", {"detail": detail}), "invalid_arguments")
        basic = await self.engine.call("player", "discover", {})
        self.assertNotIn("spatial", basic)
        self.assertEqual(basic["visible"], self.view["entities"])
        entity, route = (await self.survey())["targets"]
        self.assertEqual((entity["target_kind"], route["target_kind"]), ("entity", "route"))
        self.assertEqual((entity["distance"], route["distance"]), (13, 3))
        self.assertEqual(entity["offset"], dict(x=3, y=4, z=12))
        self.assertEqual(entity["actions"], ["approach"])
        self.assertEqual(route["actions"], ["ride"])
        self.assertNotIn("actions", basic["visible"][0])

    async def test_target_motion_is_distinct_from_observer_motion_and_visibility(self):
        first = await self.survey()
        self.assertIsNone(first["since"])
        self.assertEqual(first["targets"][0]["visibility"], "new")
        self.view["self"]["x"] += 1
        self.view["entities"][0].update(y=7, in_range=True, affordances=["interact", "scan"])
        self.view.update(routes=[], tick=14)
        await self.engine.call("player", "observe", {})
        second = await self.survey()
        self.assertEqual(second["since"], 11)
        self.assertEqual(second["self_delta"], dict(x=1, y=0, z=0))
        (item,) = second["targets"]
        self.assertEqual(item["delta"], dict(x=0, y=2, z=0))
        self.assertEqual(item["actions"], ["interact", "scan"])
        self.assertEqual(second["lost"], [dict(id="a", target_kind="route", last_seen=11)])
        entity = self.view["entities"].pop()
        self.view.update(tick=16)
        lost = await self.survey()
        self.assertEqual(lost["lost"], [dict(id="a", target_kind="entity", last_seen=14)])
        self.assertEqual(lost["targets"], [])
        self.view.update(tick=23, entities=[entity])
        (back,) = (await self.survey())["targets"]
        self.assertEqual((back["visibility"], back["last_seen"]), ("returned", 14))
        self.assertIsNone(back["delta"])
        self.view.update(lease="b", entities=[])
        fresh = await self.survey()
        self.assertIsNone(fresh["since"])
        self.assertFalse(fresh["lost"])

    async def test_unknown_geometry_and_blocked_actions_are_not_fabricated(self):
        self.view.update(
            entities=[dict(id="far", x=True, y=1, blocked=True), dict(id="near", in_range=True)]
        )
        self.view["routes"][0].update(available=False, x=10**400)
        far, near, route = (await self.survey())["targets"]
        for row in (far, near, route):
            self.assertIsNone(row["distance"])
            self.assertIsNone(row["offset"])
        self.assertEqual(
            (far["actions"], near["actions"], route["actions"]), ([], ["interact", "scan"], [])
        )
        self.view["entities"][1].update(affordances="interact")
        self.assertEqual((await self.survey())["targets"][1]["actions"], [])

    async def test_range_change_is_not_target_motion_or_a_guess_about_reach(self):
        first = await self.survey()
        self.assertIn("distance_delta", first["targets"][1])
        self.view.update(tick=12, self=dict(x=1, y=2, z=2))
        self.view["entities"][0].update(blocked=True)
        entity, route = (await self.survey())["targets"]
        self.assertFalse(entity["available"])
        self.assertIs(entity["in_range"], False)
        self.assertTrue(route["available"])
        self.assertIsNone(route["in_range"])
        self.assertEqual(route["delta"], dict(x=0, y=0))
        self.assertEqual(route["distance_delta"], -1)
        self.view["routes"][0].update(z=3)
        self.view.update(tick=13)
        self.assertIsNone((await self.survey())["targets"][1]["distance_delta"])
        self.assertIsNone((await self.survey())["self_delta"])

    async def test_bad_tick_cannot_poison_subsequent_samples(self):
        await self.survey()
        self.view.update(tick=True)
        with self.assertRaises(RelayError) as err:
            await self.survey()
        self.assertEqual(err.exception.code, "invalid_response")
        self.view.update(tick=15)
        self.assertEqual((await self.survey())["since"], 11)

    async def test_human_turn_forgets_both_spatial_and_last_seen_memory(self):
        await self.survey()
        self.view.update(driver="human", entities=[], routes=[])
        human = await self.engine.call("player", "discover", {"detail": "spatial"})
        self.assertFalse(human["remembered"])
        self.assertFalse(human["spatial"]["lost"])
        self.view.update(driver="agent")
        self.assertIsNone((await self.survey())["since"])

    async def test_survey_is_bounded_and_never_infers_motion_across_a_rollback(self):
        self.view.update(entities=[dict(id=str(n), x=n, y=2) for n in range(300)], routes=[])
        result = await self.survey()
        self.assertEqual((len(result["targets"]), result["omitted"]), (256, 44))
        self.view.update(entities=[], tick=2)
        rolled = await self.survey()
        self.assertIsNone(rolled["since"])
        self.assertEqual(rolled["lost"], [])
