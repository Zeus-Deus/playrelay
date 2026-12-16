"""Composition root for the broker, command-line client and optional transports."""

import argparse
import asyncio
import json
import signal
import sys
from contextlib import closing, nullcontext
from pathlib import Path

from playrelay.client import Client, RelayError
from protocol.operations import tools_for


async def _run_broker(session: Path, lab: bool, parent: bool = False):
    from playrelay.broker import Broker

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    broker = Broker(session, lab=lab)
    await broker.start()
    try:
        if parent:
            loop.add_reader(sys.stdin.fileno(), stop.set)
        print(json.dumps({"ready": True, "lab": lab}), flush=True)
        await stop.wait()
    finally:
        await broker.close()


def _call(client: Client, op: str, raw: str):
    try:
        args = json.loads(raw)
    except (ValueError, RecursionError):
        raise RelayError("invalid_arguments", "Pass a JSON object.") from None
    if not isinstance(args, dict) or "op" in args or "self" in args:
        raise RelayError("invalid_arguments")
    return client.call(op, **args)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="playrelay", description="Play and test a connected game.")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="install a development adapter into one project")
    init.add_argument("project", type=Path, nargs="?", default=Path.cwd())
    init.add_argument("--custom", action="store_true", help="use an existing game-owned adapter")
    init.add_argument("--example", help="Cargo example name for a custom Bevy binding")
    init.add_argument("--dry-run", action="store_true", help="show proposed changes without writing")
    init.add_argument("--undo", action="store_true", help="remove an unchanged installation")
    run = commands.add_parser("run", help="build, launch and verify a trusted development project")
    run.add_argument("project", type=Path, nargs="?", default=Path.cwd())
    run.add_argument("--runtime", type=Path, help="Unreal installation root, Godot executable or Cargo")
    run.add_argument(
        "--no-build", action="store_true", help="use a prebuilt Unreal development editor target"
    )
    run.add_argument(
        "--startup", type=int, default=180, help="seconds to wait for game attachment after build"
    )
    run.add_argument("--log", type=Path, help="new private file for build and game output")
    broker = run.add_mutually_exclusive_group()
    broker.add_argument("--ticket", type=Path, help="join an existing managed session using adapter.json")
    broker.add_argument(
        "--compose", action="store_true", help="use Docker Compose instead of a native broker"
    )
    lifetime = run.add_mutually_exclusive_group()
    lifetime.add_argument("--check", action="store_true", help="verify live ticks and exit")
    lifetime.add_argument("--mcp", action="store_true", help="serve player tools on stdin/stdout until EOF")
    display = run.add_mutually_exclusive_group()
    display.add_argument("--window", action="store_true", help="open a game window and enable streaming")
    display.add_argument("--render", action="store_true", help="enable Unreal offscreen streaming")
    broker = commands.add_parser("broker", help="create a private local session")
    broker.add_argument("session", type=Path, help="new directory for role tickets")
    broker.add_argument("--lab", action="store_true", help="issue a developer ticket for an isolated game")
    broker.add_argument("--parent", action="store_true", help=argparse.SUPPRESS)
    manage = commands.add_parser("manage", help="serve player MCP with an on-demand private broker")
    manage.add_argument(
        "--compose", action="store_true", help="use local Linux Docker Compose for the broker"
    )
    for name, help_text in [
        ("tools", "list a role's operations and schemas"),
        ("call", "invoke an operation"),
        ("mcp", "serve this role over stdio"),
        ("view", "watch or take over in a browser"),
    ]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument("ticket", type=Path, help="role ticket file")
        if name == "call":
            command.add_argument("op")
            command.add_argument("arguments", nargs="?", default="{}", help="JSON object")
        if name == "view":
            command.add_argument("--port", type=int, default=0)
            command.add_argument(
                "--forwarded-port",
                type=int,
                help="expected browser loopback port on an existing SSH tunnel",
            )
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            from playrelay.projects.run import run

            return run(args)
        if args.command == "init":
            from playrelay.projects import initialize

            result = initialize(
                args.project, custom=args.custom, example=args.example, dry_run=args.dry_run, undo=args.undo
            )
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "broker":
            asyncio.run(_run_broker(args.session, args.lab, args.parent))
            return 0
        if args.command == "manage":
            from playrelay.managed import ManagedPlayer

            client = ManagedPlayer(compose=args.compose)
        else:
            client = Client(args.ticket)
        if args.command == "tools":
            print(json.dumps(tools_for(client.role), indent=2))
        elif args.command == "call":
            print(json.dumps(_call(client, args.op, args.arguments), ensure_ascii=False))
        elif args.command in ("mcp", "manage"):
            try:
                from playrelay.mcp_server import serve
            except ModuleNotFoundError as exc:
                if exc.name != "mcp":
                    raise
                raise RelayError("missing_sdk", "Install the playrelay[mcp] extra.") from None
            with closing(client) if args.command == "manage" else nullcontext():
                serve(client)
        elif args.command == "view":
            from playrelay.viewer import serve as serve_viewer

            if client.role not in ("spectator", "human"):
                raise RelayError("forbidden", "Use a spectator or human ticket for the viewer.")
            if not 0 <= args.port <= 65535 or (
                args.forwarded_port is not None and (not args.port or not 1 <= args.forwarded_port <= 65535)
            ):
                raise RelayError("invalid_port")
            serve_viewer(
                client,
                port=args.port,
                forwarded_port=args.forwarded_port,
                ready=lambda url: print(url, flush=True),
            )
        return 0
    except KeyboardInterrupt:
        return 130
    except RelayError as exc:
        print(json.dumps({"error": exc.as_dict()}), file=sys.stderr)
        return 1
    except OSError:
        print(json.dumps({"error": RelayError("io_error").as_dict()}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
