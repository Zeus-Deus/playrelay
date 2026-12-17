"""One goal through MCP. No action sequence, waypoint list or inspection privileges."""

import argparse
import asyncio
import json
from pathlib import Path

from integration.mcp_managed import call, connect
from integration.seat import require
from playrelay.client import Client


async def voyage(binary, compose=False):
    root = Path(__file__).resolve().parents[1]
    async with connect() as agent:
        start = await call(agent, "start", backend="compose" if compose else "native")
        require(start["backend"] == ("compose" if compose else "native"), "wrong broker")
        ticket = Path(start["adapter_ticket"])
        client = Client(ticket.with_name("human.json"))
        game = await asyncio.create_subprocess_exec(
            binary,
            "--headless",
            "--path",
            root / "adapters/godot",
            "--",
            "--playrelay",
            ticket,
            "--playrelay-exit",
            "--pilotage",
            stdout=asyncio.subprocess.DEVNULL,
        )
        try:
            for _ in range(120):
                require(game.returncode is None, "game exited")
                if (await call(agent, "status"))["attached"]:
                    break
                await asyncio.sleep(0.075)
            else:
                raise TimeoutError("attach")
            initial = await call(agent, "discover")
            require(not initial["visible"] and initial["routes"], "destination leaked or no routes")
            task = dict(target="gate", route_action="sail", use="interact", limit=8, timeout_ms=8000)
            state = await call(agent, "observe")
            first = await call(agent, "pursue", lease=state["lease"], **task)
            await asyncio.sleep(0.17)
            human = await asyncio.to_thread(client.call, "takeover")
            wait = await call(agent, "progress", id=first["id"], timeout_ms=1000)
            require(wait["state"] == "cancelled", "takeover missed pursuit")
            await asyncio.to_thread(client.call, "release", lease=human["lease"])
            await call(agent, "pursue", lease=state["lease"], error="stale_lease", **task)
            resumed = await call(agent, "observe")
            require(
                not resumed["goal"] and resumed["lease"] != state["lease"], "resumed without permission"
            )
            plan = await call(agent, "pursue", lease=resumed["lease"], **task)
            final = await call(agent, "progress", id=plan["id"], timeout_ms=16000)
            require(final["state"] == "done" and final["reason"] == "target_used", final)
            end = await call(agent, "observe")
            require(
                end["objective"] == "Open" and end["score"] >= 150 and end["tick"] > resumed["tick"] + 60,
                end["objective"],
            )
            require(
                len({s["target"] for s in final["steps"] if s["decision"] == "route"}) >= 2,
                "no route discovery",
            )
            print(
                json.dumps(
                    {
                        "engine": start["backend"],
                        "driver": "agent",
                        "ticks": end["tick"] - resumed["tick"],
                        "score": end["score"],
                        "objective": end["objective"],
                        "decisions": final["steps"],
                        "takeover": wait["state"],
                    }
                ),
                flush=True,
            )
            await call(agent, "stop")
            require(await asyncio.wait_for(game.wait(), 10) == 0, "game did not exit cleanly")
        finally:
            if game.returncode is None:
                game.terminate()
                await asyncio.wait_for(game.wait(), 10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--compose", action="store_true")
    options = parser.parse_args()
    asyncio.run(voyage(options.binary, options.compose))
