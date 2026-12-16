"""Exercise the scenario command at its client boundary; live engines in integration.scenarios."""

import argparse
import importlib.util
import io
import json
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from playrelay.__main__ import register_scenario
from playrelay.client import RelayError

ROUTE = {"op": "approach", "target": "dock"}
DELIVER = {"op": "interact", "target": "dock", "field": "objective", "equals": "Open"}


class Seat:
    def __init__(self):
        self.calls = []
        self.outcome = "arrived"
        self.open = True
        self.frames: Iterator[int | None] = iter(())
        self.bad_stop = False
        self.duplicate_action = False
        self.view: dict = {
            "tick": 4,
            "seq": 1,
            "driver": "agent",
            "goal": "",
            "lease": "private-agent",
            "self": {"x": 1},
            "ui": {"menu": False},
            "entities": [{"id": "dock", "in_range": False, "label": "private-label"}],
            "objective": "Deliver",
        }

    def call(self, role, op, **args):
        self.calls.append((role, op, args))
        if op == "frame" and role == "spectator":
            self.view["tick"] += 1
            number = next(self.frames, None)
            if number is None:
                raise RelayError("not_ready")
            return {"number": number, "jpeg": "/9j/2Q=="}
        if op == "takeover" and role == "human":
            self.view.pop("lease")
            self.view.update(driver="human", goal="dock" if self.bad_stop else "")
            return {"lease": "private-human"}
        if op == "release" and role == "human" and args["lease"] == "private-human":
            self.view.update(driver="agent", goal="", lease="private-new")
            return {}
        if op == "describe":
            names = ["interact", "approach"]
            if self.duplicate_action:
                names.append("approach")
            return {"actions": [{"name": name, "permission": "player"} for name in names]}
        if op == "observe":
            return json.loads(json.dumps(self.view))
        if op == "act":
            if self.outcome == "refuse":
                raise RelayError("private-reason", "private-message", {"route": "private-route"})
            if args["action"] == "approach":
                self.view["goal"] = args["target"]
            elif self.open:
                self.view["objective"] = "Open"
            return {"seq": self.view["seq"], "tick": self.view["tick"]}
        if op == "wait":
            if self.outcome != "frozen":
                self.view["tick"] += 1
            self.view["seq"] += 1
            if self.outcome == "moving":
                self.view["self"]["x"] += 1
            seq = self.view["seq"]
            kind = "pickup" if seq == 2 or self.outcome == "stuck" else self.outcome
            data = {"target": "other" if kind == "wrong" else "dock"}
            if kind in ("arrived", "wrong", "far", "stationary"):
                self.view["goal"] = ""
                dock = next(e for e in self.view["entities"] if e["id"] == "dock")
                dock["in_range"] = kind != "far"
                if kind != "stationary":
                    self.view["self"]["x"] += 10
                kind = "arrived"
            if kind == "takeover":
                self.view.update(driver="human", goal="")
                self.view.pop("lease")
            event = {"seq": seq, "kind": kind, "data": data}
            return {"events": [event], "lost": kind == "lost", "seq": seq}
        if op == "cancel":
            if args["lease"] != self.view.get("lease"):
                raise RelayError("stale_lease")
            self.view["goal"] = ""
            return {}
        raise AssertionError(op)


class Scenarios(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("playrelay.scenarios"), "No scenario runner")
        from playrelay import scenarios

        self.scenarios = scenarios
        self.parser = argparse.ArgumentParser()
        register_scenario(self.parser.add_subparsers(dest="command", required=True))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.case = Path(tmp.name) / "case.json"
        self.report = Path(tmp.name) / "result.json"
        self.seat = Seat()

    def invoke(self, steps, *flags, status=0):
        raw = steps if isinstance(steps, str) else json.dumps({"version": 1, "steps": steps})
        self.case.write_text(raw)
        options = self.parser.parse_args(["test", "player", str(self.case), *map(str, flags)])

        class Ticket:
            def __init__(ticket, path):
                ticket.role = path.name
                ticket._port = 1234 if path.parent == Path(".") else 4321

            def call(ticket, op, **args):
                return self.seat.call(ticket.role, op, **args)

        out = io.StringIO()
        with patch.object(self.scenarios, "Client", Ticket), redirect_stdout(out):
            code = self.scenarios.run(options)
        self.assertNotIn("private-", out.getvalue())
        self.assertNotIn(str(self.case), out.getvalue())
        self.assertEqual(code, status, out.getvalue())
        data = json.loads(out.getvalue())
        self.assertIs(data["ok"], status == 0)
        return data

    def test_discover_and_check_visible_state_without_dumping_observations(self):
        report = self.invoke(
            [
                {"op": "discover", "actions": ["interact"], "visible": ["dock"], "absent": ["hidden"]},
                {"op": "check", "field": "ui.menu", "equals": False},
                {"op": "check", "entity": "dock", "field": "in_range", "equals": False},
            ],
            "--out",
            self.report,
        )
        self.assertEqual(report, json.loads(self.report.read_text()))
        self.assertEqual(report["steps"][0]["visible"], ["dock"])
        self.assertEqual(report["steps"][0]["actions"], ["approach", "interact"])
        self.assertEqual(len(report["steps"]), 3)
        self.assertEqual({op for _, op, _ in self.seat.calls}, {"describe", "observe"})

    def test_route_tracks_cursor_through_pickup_then_confirms_delivery(self):
        result = self.invoke([ROUTE, DELIVER])
        self.assertEqual([a["after"] for _, op, a in self.seat.calls if op == "wait"], [1, 2])
        self.assertEqual(result["steps"][0]["arrived_seq"], 3)
        self.assertIs(result["steps"][1]["changed"], True)
        self.assertEqual(
            [a["action"] for _, op, a in self.seat.calls if op == "act"], ["approach", "interact"]
        )

    def test_route_failure_stops_sequence_and_cancels_only_own_goal(self):
        for outcome, reason in (
            ("blocked", "blocked"),
            ("cancelled", "cancelled"),
            ("wrong", "missing_arrival"),
            ("far", "out_of_range"),
            ("lost", "history_lost"),
            ("takeover", "control_changed"),
        ):
            with self.subTest(outcome=outcome):
                self.seat = Seat()
                self.seat.outcome = outcome
                result = self.invoke([ROUTE, DELIVER], status=1)
                self.assertEqual((result["step"], result["error"]), (1, reason))
                self.assertEqual(self.seat.view["goal"], "")
                self.assertEqual(sum(op == "act" for _, op, _ in self.seat.calls), 1)
                if outcome == "takeover":
                    self.assertNotIn("cancel", [op for _, op, _ in self.seat.calls])

    def test_repeated_wakeups_do_not_reset_stuck_clock(self):
        self.seat.outcome = "stuck"
        with patch.object(self.scenarios.time, "monotonic", side_effect=(i / 100 for i in range(500))):
            report = self.invoke([{**ROUTE, "stuck_ms": 200}], status=1)
        self.assertEqual(report["error"], "stuck")
        self.assertEqual(self.seat.view["goal"], "")
        self.assertGreater(self.seat.view["tick"], 4)

    def test_postcondition_must_actually_change(self):
        self.seat.open = False
        self.seat.view["entities"][0]["in_range"] = True
        self.assertEqual(self.invoke([DELIVER], status=1)["error"], "state_mismatch")
        self.seat.view["objective"] = "Open"
        self.assertEqual(self.invoke([DELIVER], status=1)["error"], "already_satisfied")
        self.assertEqual(sum(op == "act" for _, op, _ in self.seat.calls), 1)

    def test_no_blind_action_or_overriding_existing_goal(self):
        self.assertEqual(self.invoke([DELIVER], status=1)["error"], "out_of_range")
        self.assertEqual(self.invoke([{**ROUTE, "target": "hidden"}], status=1)["error"], "not_visible")
        self.seat.view["goal"] = "elsewhere"
        self.assertEqual(self.invoke([ROUTE], status=1)["error"], "seat_busy")
        self.assertNotIn("act", [op for _, op, _ in self.seat.calls])
        self.assertNotIn("cancel", [op for _, op, _ in self.seat.calls])

    def test_explicit_takeover_interrupts_motion_and_returns_fresh_authority(self):
        self.seat.outcome = "moving"
        report = self.invoke([{"op": "takeover", "target": "dock"}], "--human", "human")
        self.assertIs(report["steps"][0]["handback"], True)
        self.assertEqual(self.seat.view["lease"], "private-new")
        self.assertIn(("player", "cancel", {"lease": "private-agent"}), self.seat.calls)
        self.assertEqual(sum(op == "cancel" for _, op, _ in self.seat.calls), 2)
        self.assertEqual(
            [op for role, op, _ in self.seat.calls if role == "human"], ["takeover", "release"]
        )

    def test_failed_takeover_still_releases(self):
        self.seat.outcome = "moving"
        self.seat.bad_stop = True
        result = self.invoke([{"op": "takeover", "target": "dock"}], "--human", "human", status=1)
        self.assertEqual(result["error"], "takeover_failed")
        self.assertEqual(self.seat.view["driver"], "agent")

    def test_role_preflight_before_any_calls(self):
        for step, role in (({"op": "takeover", "target": "dock"}, "human"), ({"op": "media"}, "spectator")):
            with self.subTest(role=role):
                self.assertEqual(self.invoke([ROUTE, step], status=2)["error"], f"{role}_required")
                result = self.invoke([ROUTE, step], "--" + role, "inspector", status=2)
                self.assertEqual(result["error"], "wrong_ticket")
        self.assertFalse(self.seat.calls)

    def test_media_counts_new_frames_not_polls_and_never_writes_jpeg(self):
        step = {"op": "media", "duration_ms": 500, "min_frames": 2}
        for sequence, status in (([None, 2, 2, 5], 0), ([2, 2, 2], 1)):
            self.seat.frames = iter(sequence)
            with (
                patch.object(self.scenarios.time, "monotonic", side_effect=(i / 1000 for i in range(1000))),
                patch.object(self.scenarios.time, "sleep"),
            ):
                report = self.invoke([step], "--spectator", "spectator", status=status)
            row = report["steps"][0]
            self.assertEqual(row["frames"], 2 if not status else 1)
            self.assertGreater(row["duplicates"], 0)
            self.assertGreater(row["control_p95_ms"], 0)
            self.assertNotIn("/9j/", json.dumps(report))
            if status:
                self.assertEqual(report["error"], "insufficient_frames")

    def test_baseline_compares_selected_state_not_timing_or_order(self):
        steps = [{"op": "discover"}, {"op": "sample", "field": "objective"}, ROUTE]
        self.seat.view["entities"].append({"id": "side"})
        first = self.invoke(steps, "--out", self.report)
        self.assertNotIn("Deliver", json.dumps(first))
        self.seat = Seat()
        self.seat.view["entities"].insert(0, {"id": "side"})
        self.seat.view["tick"] = 500
        self.invoke(steps, "--baseline", self.report)
        self.seat.calls.clear()
        self.seat.view["objective"] = "private-drift"
        result = self.invoke(steps, "--baseline", self.report, status=1)
        self.assertEqual((result["error"], result["step"]), ("regression", 2))
        self.assertNotIn("act", [op for _, op, _ in self.seat.calls])

    def test_baseline_must_be_a_pass_for_same_case_and_out_is_exclusive(self):
        self.invoke([{"op": "discover"}], "--out", self.report)
        original = self.report.read_bytes()
        self.seat.calls.clear()
        self.invoke([ROUTE], "--out", self.report, status=2)
        self.assertEqual(self.report.read_bytes(), original)
        self.invoke([ROUTE], "--baseline", self.report, status=2)
        self.report.write_text('{"ok":false}')
        self.invoke([ROUTE], "--baseline", self.report, status=2)
        self.assertFalse(self.seat.calls)

    def test_invalid_steps_do_not_execute_valid_prefix(self):
        for invalid in (
            {"op": "inspect"},
            {"op": "check", "field": "lease", "equals": "x"},
            {"op": "sample", "field": "ui.token"},
            {"op": "sample", "field": "x", "equals": True},
            {"op": "discover", "visible": ["dock", "dock"]},
            {"op": "discover", "actions": "go"},
            {**ROUTE, "timeout_ms": True},
            {**ROUTE, "stuck_ms": 60001},
            {**ROUTE, "target": "../file"},
            {**ROUTE, "lease": "x"},
            {**DELIVER, "equals": None},
            {"op": "media", "duration_ms": 100000},
            {"op": "takeover", "ticket": "file"},
            {"op": "check", "field": "ui.menu", "equals": float("inf")},
            [],
            None,
        ):
            with self.subTest(step=invalid):
                self.assertEqual(self.invoke([ROUTE, invalid], status=2)["step"], 2)
        for raw in ('{"version":1,"version":1,"steps":[{"op":"discover"}]}', "[" * 2000, " " * 65537, "[]"):
            self.invoke(raw, status=2)
        self.assertFalse(self.seat.calls)

    def test_strict_check_and_non_disclosure_of_ticket_shaped_ids(self):
        step = {"op": "check", "field": "ui.menu", "equals": 0}
        self.assertEqual(self.invoke([step], status=1)["error"], "state_mismatch")
        self.seat.view["entities"] = [{"id": "a" * 64}]
        report = self.invoke([{"op": "discover"}], status=1)
        self.assertNotIn("a" * 64, json.dumps(report))

    def test_external_ticket_cannot_interrupt_a_different_game(self):
        case = [ROUTE, {"op": "takeover", "target": "dock"}]
        report = self.invoke(case, "--human", "other/human", status=2)
        self.assertEqual(report["error"], "different_broker")
        self.assertFalse(self.seat.calls)

    def test_ambiguous_action_is_not_executed(self):
        self.seat.duplicate_action = True
        self.assertEqual(self.invoke([ROUTE], status=1)["error"], "invalid_actions")
        self.assertFalse(any(op == "act" for _, op, _ in self.seat.calls))

    def test_untrusted_game_error_is_not_reflected_or_retried(self):
        self.seat.outcome = "refuse"
        self.assertEqual(self.invoke([ROUTE], status=1)["error"], "relay_error")
        self.assertEqual(sum(op == "act" for _, op, _ in self.seat.calls), 1)

    def test_idle_approach_cannot_pass_by_claiming_arrival_without_motion(self):
        self.seat.outcome = "stationary"
        self.assertEqual(self.invoke([ROUTE], status=1)["error"], "no_motion")

    def test_frozen_tick_is_not_reported_as_an_obstruction(self):
        self.seat.outcome = "frozen"
        with patch.object(self.scenarios.time, "monotonic", side_effect=(i / 100 for i in range(500))):
            result = self.invoke([{**ROUTE, "stuck_ms": 200}], status=1)
        self.assertEqual(result["error"], "tick_stalled")
        self.assertTrue(result["steps"][0]["stopped"])

    def test_media_rejects_rewound_frames_and_slow_control(self):
        for numbers, code in (([5, 2], "frame_reset"), ([2, 5], "slow_control")):
            step = {"op": "media", "duration_ms": 250, "max_control_p95_ms": 1}
            self.seat.frames = iter(numbers)
            with (
                patch.object(self.scenarios.time, "monotonic", side_effect=(i / 100 for i in range(100))),
                patch.object(self.scenarios.time, "sleep"),
            ):
                result = self.invoke([step], "--spectator", "spectator", status=1)
            self.assertEqual(result["error"], code)
