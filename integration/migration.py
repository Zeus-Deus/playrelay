"""Exercise read-only migration, live player drafts and rollback in an isolated Godot game."""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from integration.seat import refused, require
from playrelay.client import Client
from playrelay.projects import detect
from playrelay.projects.catalog import identify
from playrelay.projects.files import META
from playrelay.version import RELEASE

ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, "-EBs", "-m", "playrelay"]


def command(op, game, *args, status=0):
    p = subprocess.run([*CLI, op, game, *args], capture_output=True, timeout=40)
    require(p.returncode == status, f"{op} exited {p.returncode}, expected {status}")
    return json.loads(p.stdout if p.stdout else p.stderr)


def play(ticket):
    client = Client(ticket)
    before = client.call("observe")
    goal = {"target": "gate", "lease": before["lease"]}
    refused("out_of_range", client, "act", action="interact", **goal)
    client.call("act", action="approach", **goal)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        view = client.call("observe")
        if any(e["id"] == "gate" and e["in_range"] for e in view["entities"]):
            break
        time.sleep(0.05)
    else:
        raise AssertionError("gate not reached")
    client.call("act", action="interact", **goal)
    require(client.call("observe")["objective"] == "Open" != before["objective"], "gate stayed closed")


def exercise(runtime):
    with tempfile.TemporaryDirectory() as work:
        game = Path(work) / "New Game"
        shutil.copytree(ROOT / "tests/fixtures/godot", game)
        require(command("migrate", game)["status"] == "unmanaged", "wrong initial state")
        command("init", game)
        desc = game / "project.godot"
        code = game / "runner.gd"
        original = (desc.read_bytes(), code.read_bytes())
        seat = game / "addons/playrelay/seat.gd"
        # Reconstruct the legacy fixture, then prove byte identity against the shipped catalog.
        previous = seat.read_bytes().replace(f'\t\t\tinfo.adapter_release = "{RELEASE}"\n'.encode(), b"")
        seat.write_bytes(previous)
        (game / META).unlink()
        require(identify(detect(game), {})[0] == "0.2.0", "fixture is no longer the catalogued adapter")
        command("init", game, "--custom")
        manual = (game / META).read_bytes()
        seat.write_bytes(previous + b"# game-owned changes\n")
        fork = command("migrate", game, status=1)
        require(fork["status"] == "diverged" and not fork["options"], "fork was eligible")
        require(seat.read_bytes().endswith(b"# game-owned changes\n"), "fork lost")
        seat.write_bytes(previous)
        stock = command("migrate", game)
        require(
            stock["status"] == "adoptable" and (game / META).read_bytes() == manual, "premature adoption"
        )
        command("init", game, "--adopt")
        managed = command("migrate", game)
        require(managed["target"] == RELEASE and managed["release"] == "0.2.0", "wrong upgrade")
        require(seat.read_bytes() == previous, "premature update")
        print("fork preserved; exact 0.2.0 stock identified and adopted")
        launch = ["run", game, "--runtime", runtime, "--startup", "10"]
        with subprocess.Popen([*CLI, *launch], stdout=subprocess.PIPE) as runner:
            try:
                info = json.loads(runner.stdout.readline())
                require(info["sync"]["changes"] == managed["changes"], "wrong sync delta")
                ticket = Path(info["player_ticket"])
                report = command("migrate", game, "--player", ticket, "--draft")
                drafts = {d["id"]: d for d in report["drafts"]}
                require(report["review_required"] and drafts.keys() == {"walk", "use"}, "bad draft")
                require(not (game / ".playrelay/extensions").exists(), "draft auto-installed")
                # Compare a proposed contract without touching the live project's declarations.
                review = Path(work) / "review"
                proposal = review / ".playrelay/extensions/use.json"
                proposal.parent.mkdir(parents=True)
                shutil.copyfile(desc, review / desc.name)
                proposal.write_text(json.dumps({**drafts["use"], "version": 2}))
                bad = command("migrate", review, "--player", ticket, status=1)
                require(bad["extensions"]["differences"] == {"interact": ["version"]}, "wrong difference")
                proposal.write_text(json.dumps(drafts["use"]))
                ok = command("migrate", review, "--player", ticket)
                require(ok["extensions"]["live"] == "compatible", "live comparison failed")
                play(ticket)
                print(
                    f"{info['engine']} adapter {info['adapter_release']}; live draft, mismatch, match and gate passed"
                )
            finally:
                if runner.poll() is None:
                    runner.terminate()
                require(runner.wait(timeout=15) == 0, "unclean exit")
        require(not ticket.exists(), "ticket not retired")
        command("sync", game, "--rollback")
        require(command("migrate", game)["policy"] == "pinned", "pin lost")
        command("init", game, "--undo")
        command("init", game, "--adopt")
        lock = (game / META).read_bytes()
        use = drafts["use"]
        require(
            use == {"id": "use", "version": 1, "actions": [{"name": "interact", "target_kind": "entity"}]},
            "unexpected use contract",
        )
        manifest = game / ".playrelay/extensions/use.json"
        manifest.parent.mkdir()
        manifest.write_text(json.dumps({**use, "version": 2}))
        failed = command(*launch, "--check", status=1)
        require(failed["error"]["code"] == "extension_mismatch", "unexpected failure")
        require(seat.read_bytes() == previous and (game / META).read_bytes() == lock, "rollback failed")
        manifest.write_text(json.dumps(use))
        result = command(*launch, "--check")
        require(
            result["extensions"] == ["use"] and result["adapter_release"] == RELEASE, "wrong live contract"
        )
        require(not command("migrate", game)["changes"], "not converged")
        require((desc.read_bytes(), code.read_bytes()) == original, "game source changed")
        print("rollback, pin, undo, mismatch recovery and verified upgrade passed; game unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, type=Path)
    exercise(parser.parse_args().runtime)
