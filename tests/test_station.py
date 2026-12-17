"""Authenticated station boundary with a controlled game transport."""

import base64
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event

if __package__:
    from . import test_viewer
else:
    import test_viewer


class Peer(test_viewer.Peer):
    capabilities = ["frame", "takeover", "first_person", "audio", "inspect", "private"]

    block = None
    pcm = b"\x10\x01\xab\x80" * 12000
    packet = dict(number=4, channels=2, rate=48000, pcm=base64.b64encode(pcm).decode())

    def call(self, op, **args):
        if op == "audio":
            self.calls.append((op, args))
            if self.error:
                raise self.error
            if self.block:
                entered, release = self.block
                entered.set()
                release.wait(2)
            return self.packet
        if op == "describe":
            return {
                "capabilities": self.capabilities,
                "actions": ["private"],
                **getattr(self, "identity", {}),
            }
        return super().call(op, **args)


class Station(unittest.TestCase):
    start = test_viewer.Viewer.start
    open = test_viewer.Viewer.open
    take = test_viewer.Viewer.take
    request = test_viewer.Viewer.request

    def setUp(self):
        self.peer = Peer()

    def features(self, token):
        status, _, body = self.request("/features", token)
        self.assertEqual(status, 200)
        self.assertNotIn(b"private", body)
        return json.loads(body)

    def test_identical_game_replacement_requires_a_new_epoch_and_human_choice(self):
        token = self.open()
        self.peer.identity = {"attachment": "first"}
        epoch = self.features(token)["epoch"]
        self.peer.identity = {"attachment": "second"}
        epoch2 = self.features(token)["epoch"]
        self.assertGreater(epoch2, epoch)
        self.assertEqual(self.request("/takeover", token, dict(seq=1, epoch=epoch))[0], 409)
        self.assertEqual(self.request("/takeover", token, dict(seq=2, epoch=epoch2))[0], 200)
        self.assertIn(("takeover", {"attachment": "second"}), self.peer.calls)

    def test_feature_visibility_and_lease_scoped_relative_input(self):
        token = self.open()
        self.assertEqual(self.request("/features", None)[0], 403)
        self.assertEqual(self.request("/features", token, {"role": "human"})[0], 400)
        features = self.features(token)
        self.assertEqual(set(features["capabilities"]), {"takeover", "frame", "first_person", "audio"})
        epoch = features["epoch"]
        status, _, body = self.request("/takeover", token, dict(seq=1, epoch=epoch))
        self.assertEqual(status, 200)
        data = dict(grant=json.loads(body)["grant"], seq=2, keys=["up"], dx=-2048, dy=2048, aux=65535)
        for extra in [
            dict(dx=True),
            dict(dx=-2049),
            dict(dy=2049),
            dict(dy=0.5),
            dict(aux="1"),
            dict(aux=-1),
            dict(aux=65536),
            dict(aux=False),
            dict(action="interact"),
        ]:
            self.assertEqual(self.request("/input", token, data | extra)[0], 400)
        self.assertEqual(self.request("/input", token, data)[0], 200)
        self.assertEqual(
            self.peer.calls[-1],
            ("input", dict(lease="private1", keys=["up"], dx=-2048, dy=2048, aux=65535)),
        )
        self.assertEqual(self.request("/input", token, data)[0], 409)
        self.peer.capabilities = ["takeover", "frame"]
        self.assertNotEqual(epoch, self.features(token)["epoch"])
        self.assertEqual(self.request("/takeover", token, dict(seq=3, epoch=epoch))[0], 409)
        self.assertEqual(self.request("/input", token, data | dict(seq=4))[0], 409)

    def test_no_extended_input_without_explicit_capability(self):
        token = self.open()
        turn = self.take(token)
        data = dict(grant=turn, seq=2, keys=[], dx=0)
        self.assertEqual(self.request("/input", token, data)[0], 409)
        self.assertFalse(any(op == "input" for op, _ in self.peer.calls))

    def test_exact_bounded_audio_read_and_stale_request_denial(self):
        self.peer.role = "spectator"
        token = self.open()
        req = {"after": 0, "epoch": 0}
        self.assertEqual(self.request("/audio", None, req)[0], 403)
        self.assertEqual(self.request("/audio", token, req)[0], 409)
        req["epoch"] = self.features(token)["epoch"]
        for bad in [{}, dict(after=0), req | {"inspect": True}, req | {"epoch": False}]:
            self.assertEqual(self.request("/audio", token, bad)[0], 400)
        for value in (True, -1, 0.5, 2**53):
            self.assertEqual(self.request("/audio", token, req | {"after": value})[0], 400)
        self.assertEqual(self.peer.calls, [])
        status, headers, body = self.request("/audio", token, req)
        self.assertEqual((status, headers["X-Audio-Rate"], headers["X-Audio-Number"]), (200, "48000", "4"))
        self.assertEqual(body, self.peer.pcm)
        self.assertEqual(self.peer.calls, [("audio", {"after": 0})])
        packet = self.peer.packet
        for extra in [
            dict(number=False),
            dict(number=2**53),
            dict(number=0),
            dict(channels=1),
            dict(channels=2.0),
            dict(rate=7999),
            dict(rate=96001),
            dict(rate=48000.0),
            dict(pcm=""),
            dict(pcm="abc!"),
            dict(pcm="AA=="),
            dict(pcm="AAAA" * 16001),
        ]:
            self.peer.packet = packet | extra
            self.assertEqual(self.request("/audio", token, req)[0], 503)
        self.peer.packet = packet
        self.assertEqual(self.request("/audio", token, req | {"after": 4})[0], 503)
        self.peer.error = ConnectionError("private")
        for code, expected in [("not_ready", 202), ("unsupported", 501), ("disconnected", 503)]:
            self.peer.error.code = code
            status, _, body = self.request("/audio", token, req)
            self.assertEqual(status, expected)
            self.assertNotIn(b"private", body)
        self.peer.error = None
        self.assertEqual(self.request("/audio", token, req)[0], 409)

    def test_frame_in_flight_cannot_revive_a_retired_stream(self):
        token = self.open()
        epoch = self.features(token)["epoch"]
        entered, release = self.peer.hold["frame"] = Event(), Event()
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.request, "/frame", token, {"after": 0})
            try:
                self.assertTrue(entered.wait(1))
                self.peer.error = ConnectionError()
                self.peer.error.code = "no_game"
                self.assertEqual(self.request("/observe", token)[0], 503)
                self.peer.error = None
                self.assertNotEqual(epoch, self.features(token)["epoch"])
            finally:
                release.set()
            self.assertEqual(pending.result()[0], 409)
        self.assertEqual(self.request("/frame", token, {"after": 0, "epoch": epoch})[0], 409)

    def test_slow_audio_cannot_block_handoff_or_publish_after_reset(self):
        token = self.open()
        epoch = self.features(token)["epoch"]
        req = dict(after=0, epoch=epoch)
        entered, release = self.peer.block = Event(), Event()
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.request, "/audio", token, req)
            try:
                self.assertTrue(entered.wait(1))
                self.assertEqual(self.request("/audio", token, req)[0], 429)
                self.assertEqual(self.request("/takeover", token, dict(seq=1, epoch=epoch))[0], 200)
                self.assertEqual(self.request("/frame", token, {"after": 123})[0], 409)
                self.assertFalse(pending.done())
            finally:
                release.set()
            self.assertEqual(pending.result()[0], 409)

    def test_spectator_does_not_discover_controls(self):
        self.peer.role = "spectator"
        token = self.open()
        self.assertEqual(set(self.features(token)["capabilities"]), {"frame", "audio"})
        self.assertEqual(self.request("/input", token, dict(seq=2, keys=[], dx=0))[0], 403)

    def test_broker_rejection_ends_the_session_instead_of_polling_a_reused_port(self):
        token = self.open()
        self.take(token)
        self.peer.error = ConnectionError()
        self.peer.error.code = "unauthorized"
        self.assertEqual(self.request("/frame", token)[0], 403)
        self.peer.error = None
        self.assertEqual(self.request("/observe", token)[0], 403)
        self.assertEqual(self.request("/frame", token)[0], 403)
        self.assertEqual([op for op, _ in self.peer.calls], ["takeover", "frame"])

    def test_detach_revokes_a_grant_without_consuming_the_browser_session(self):
        token = self.open()
        first = self.take(token)
        self.peer.error = ConnectionError()
        self.peer.error.code = "no_game"
        self.assertEqual(self.request("/frame", token)[0], 503)
        self.peer.error = None
        self.assertEqual(self.request("/frame", token, {"after": -1})[0], 200)
        self.assertEqual(self.request("/input", token, dict(grant=first, seq=2, keys=["up"]))[0], 409)
        self.assertFalse(any(op == "input" for op, _ in self.peer.calls))
        self.assertNotEqual(first, self.take(token, 3))

    def test_frame_rollback_between_polls_requires_a_new_turn(self):
        token = self.open()
        first = self.take(token)
        self.assertEqual(self.request("/frame", token, {"after": 9000})[0], 409)
        self.assertEqual(self.request("/frame", token, {"after": -1})[0], 200)
        self.assertEqual(self.request("/input", token, dict(grant=first, seq=2, keys=["up"]))[0], 409)
