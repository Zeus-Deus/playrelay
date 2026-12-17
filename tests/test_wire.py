import importlib.util
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


class Wire(unittest.TestCase):
    def test_socket_eof_is_transport_loss_not_a_malformed_message(self):
        from unittest.mock import patch

        from playrelay.client import Client, RelayError

        with (
            patch("playrelay.client._load", return_value={"role": "player", "port": 1, "token": ""}),
            patch("socket.create_connection") as create,
        ):
            client = Client(Path("unused"))
            reader = create.return_value.__enter__.return_value.makefile.return_value.__enter__.return_value
            reader.readline.side_effect = [b"", b"broken"]
            with self.assertRaises(RelayError) as eof:
                client.call("observe")
            self.assertEqual(eof.exception.code, "unavailable")
            with self.assertRaises(RelayError) as malformed:
                client.call("observe")
            self.assertEqual(malformed.exception.code, "invalid_frame")

    def test_strict_single_object_frames(self):
        self.assertIsNotNone(importlib.util.find_spec("playrelay.wire"), "No wire codec")
        from playrelay.wire import RelayError, decode, encode

        obj = {"label": "Snow ❄\n", "v": 1}
        self.assertEqual(decode(encode(obj)), obj)
        for raw in [
            b"{}",
            b"{}\n{}\n",
            b'{"v":1,"v":2}\n',
            b"[1]\n",
            b'{"v":true}\n',
            b'{"v":2}\n',
            b'{"v":1,"x":NaN}\n',
            b'{"v":1,"x":1e999}\n',
            b'{"v":1,"x":"\\ud800"}\n',
            b"\xff\n",
            b'{"v":1,"x":' + b"[" * 2000 + b"]" * 2000 + b"}\n",
        ]:
            with self.subTest(raw=raw[:64]), self.assertRaises(RelayError):
                decode(raw)
        with self.assertRaises(RelayError):
            decode(encode(obj), limit=5)

    def test_invalid_ticket_does_not_disclose_path_or_material(self):
        self.assertIsNotNone(importlib.util.find_spec("playrelay.client"), "No role-bound client")
        from playrelay.client import Client, RelayError

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.json"
            for field, value in [
                ("role", "admin"),
                ("port", True),
                ("port", 65536),
                ("v", 0),
                ("token", "x"),
            ]:
                ticket = dict(v=1, role="player", port=1, token="f" * 64)
                ticket[field] = value
                path.write_text(json.dumps(ticket))
                with self.assertRaises(RelayError) as caught:
                    Client(path)
                self.assertEqual(caught.exception.code, "invalid_ticket")
                self.assertNotIn(tmp, str(caught.exception))
                self.assertNotIn("ffff", str(caught.exception))
