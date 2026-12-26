"""A chat leaves its rendered game open while another job waits. The job must get its turn, without any help."""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from integration.mcp_managed import call, connect

CLI = (sys.executable, "-B", "-m", "playrelay")


async def main(options):
    options.out.mkdir()
    idle = options.idle
    with TemporaryDirectory() as queue:
        os.environ["PLAYRELAY_GPU_DIR"] = queue  # Never the queue of the person running this check.
        async with connect("--idle-release", str(idle), env={"PLAYRELAY_GPU_DIR": queue}) as session:
            ticket = (await call(session, "start"))["adapter_ticket"]
            with (options.out / "run.log").open("xb") as log:
                game = await asyncio.create_subprocess_exec(
                    *(*CLI, "run", options.project, "--ticket", ticket, "--runtime", options.runtime),
                    *("--no-build", "--render", "--first-person", "--startup", "280"),
                    *("--gpu-slots", "1", "--gpu-min-free-ram-mib", "0"),
                    stdout=log,
                    stderr=log,
                    env=os.environ,
                )
            job = None
            try:
                for _ in range(600):
                    if (await call(session, "status"))["attached"]:
                        break
                    if game.returncode is not None:
                        raise AssertionError("the game ended before attaching")
                    await asyncio.sleep(0.5)
                else:
                    raise TimeoutError("game did not attach")
                view = await call(session, "observe")
                await call(session, "steer", lease=view["lease"], turn=30, ticks=60)
                last = time.monotonic()
                # Nobody waits yet, so an unused game may stay.
                await asyncio.sleep(idle + 35)
                if game.returncode is not None:
                    raise AssertionError("closed a game although nobody waited")
                asked = time.monotonic()
                job = await asyncio.create_subprocess_exec(
                    *(*CLI, "gpu", "--slots", "1", "--min-free-ram-mib", "0", "--wait", "300", "--"),
                    *(sys.executable, "-c", "print('my turn')"),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=os.environ,
                )
                output, notices = await asyncio.wait_for(job.communicate(), 320)
                waited = time.monotonic() - asked
                if job.returncode or output.strip() != b"my turn":
                    raise AssertionError("the waiting job did not get its turn")
                if await asyncio.wait_for(game.wait(), 60):
                    raise AssertionError("the game did not close cleanly")
                closed = await call(session, "status")
                if closed["running"] or "unused" not in closed.get("closed", ""):
                    raise AssertionError("the chat is not told why its game closed")
                first = json.loads(notices.splitlines()[0])
                print(
                    json.dumps(
                        {
                            "unused_s": round(asked - last),
                            "job_waited_s": round(waited, 1),
                            "first_notice": {key: first[key] for key in ("reason", "running", "waiting")},
                            "told_the_chat": closed["closed"],
                        }
                    )
                )
            finally:
                for process in filter(None, (job, game)):
                    if process.returncode is None:
                        process.terminate()
                        await process.wait()
    print("Unused: kept while nobody waited, closed when a job did, and the chat was told")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="built first-person Unreal development project")
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new private directory")
    parser.add_argument("--idle", type=int, default=60, help="seconds without use (default 60)")
    asyncio.run(main(parser.parse_args()))
