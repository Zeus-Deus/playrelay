import unittest

from protocol.seat import Driver, Seat


class SeatContract(unittest.TestCase):
    def test_taking_control_releases_held_input(self):
        seat = Seat().handoff(Driver.AGENT)
        moving = seat.hold(seat.lease, "forward")
        self.assertEqual(moving.held, {"forward"})

        taken = moving.handoff(Driver.HUMAN)
        self.assertEqual(taken.lease.driver, Driver.HUMAN)
        self.assertFalse(taken.held)
        self.assertEqual(taken.hold(seat.lease, "forward"), taken)

    def test_returning_to_the_same_driver_does_not_revive_old_commands(self):
        original = Seat().handoff(Driver.AGENT)
        returned = original.handoff(Driver.HUMAN).handoff(Driver.AGENT)
        self.assertEqual(returned.hold(original.lease, "jump"), returned)
        self.assertEqual(returned.hold(returned.lease, "jump").held, {"jump"})

    def test_another_seat_cannot_drive_this_one(self):
        first, second = Seat(), Seat()
        self.assertEqual(first.hold(second.lease, "turn"), first)
