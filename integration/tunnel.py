"""Local SSH forwarding test: no host accounts, external listeners or persistent keys."""

import asyncio
import json
import shutil
import socket
from urllib.parse import urlsplit

import asyncssh
from playwright.async_api import async_playwright

from integration.control import page_for, station
from integration.host import Game, arguments
from integration.seat import require

LOOPBACK = "127.0.0.1"


async def test_forward(game):
    host = asyncssh.generate_private_key("ssh-ed25519")
    user = asyncssh.generate_private_key("ssh-ed25519")
    forwarded = 0
    with socket.socket() as reservation:
        reservation.bind((LOOPBACK, 0))
        destination = reservation.getsockname()[1]

    class ForwardOnly(asyncssh.SSHServer):
        def public_key_auth_supported(self):
            return True

        def validate_public_key(self, username, key):
            return username == "viewer" and key == user.convert_to_public()

        def connection_requested(self, dest_host, dest_port, orig_host, orig_port):
            nonlocal forwarded
            if (dest_host, dest_port) != (LOOPBACK, destination):
                return False
            forwarded += 1
            return True

    async with asyncssh.listen(LOOPBACK, 0, server_factory=ForwardOnly, server_host_keys=[host]) as server:
        async with asyncssh.connect(
            LOOPBACK,
            server.get_port(),
            username="viewer",
            client_keys=[user],
            known_hosts=([host.convert_to_public()], [], []),
            agent_path=None,
            config=None,
        ) as connection:
            async with await connection.forward_local_port(LOOPBACK, 0, LOOPBACK, destination) as listener:
                port = listener.get_port()
                require(port != destination, "expected two distinct ports")
                options = ("--port", str(destination), "--forwarded-port", str(port))
                async with station(game, "human", *options) as invitation, async_playwright() as pw:
                    require(urlsplit(invitation).port == port, "wrong browser endpoint")
                    browser = await pw.chromium.launch(
                        executable_path=shutil.which("chromium"), headless=True
                    )
                    try:
                        page = await page_for(browser, invitation)
                        player = game.client()
                        before = player.call("observe")
                        await page.get_by_role("button", name="Take control", exact=True).click()
                        await page.get_by_role("button", name="Hand back", exact=True).wait_for()
                        await page.keyboard.down("s")
                        await asyncio.sleep(0.35)
                        moved = player.call("observe")
                        require(moved["driver"] == "human" and moved["self"] != before["self"], "no input")
                        require(forwarded > 0, "browser bypassed tunnel")
                        connection.abort()
                        await connection.wait_closed()
                        await asyncio.sleep(0.9)
                        stopped = player.call("observe")
                        await asyncio.sleep(4.5)
                        after = player.call("observe")
                        require(after["self"] == stopped["self"], "stuck key after disconnect")
                        require(
                            after["driver"] == "agent" and after["lease"] != before["lease"],
                            "seat not returned",
                        )
                        return {"forwarded": forwarded, "driver": after["driver"], "stopped": after["self"]}
                    finally:
                        await browser.close()


if __name__ == "__main__":
    args = arguments(__doc__).parse_args()
    require(args.render and not args.course, "use Signal Garden with --render")
    with Game(args, lab=False) as game:
        result = asyncio.run(test_forward(game))
    print(json.dumps(result))
