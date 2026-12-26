"""Composition root for the broker, command-line client and optional transports."""

import argparse
import asyncio
import json
import signal
import sys
from contextlib import closing, nullcontext
from pathlib import Path

from playrelay.client import Client, RelayError
from playrelay.version import RELEASE
from protocol.operations import tools_for


async def _run_broker(session: Path, lab: bool, parent: bool = False, idle: int = 0):
    from playrelay.broker import Broker

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    broker = Broker(session, lab=lab, idle=idle)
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


def register_scenario(commands):
    parser = commands.add_parser("test", help="run a JSON gameplay scenario on an attached game")
    parser.add_argument("ticket", type=Path, help="player ticket")
    parser.add_argument("case", type=Path, help="version 1 scenario JSON")
    parser.add_argument("--human", type=Path, help="opt in to takeover with a human ticket")
    parser.add_argument("--spectator", type=Path, help="opt in to frame probes with a spectator ticket")
    parser.add_argument("--out", type=Path, help="also write evidence to a new private file")
    parser.add_argument("--baseline", type=Path, help="compare against a passing report for this case")


def _share(command):
    command.add_argument(
        "--share",
        choices=("auto", "tailnet", "local"),
        default="auto",
        help="who can open the link: your own Tailscale devices where available (auto), "
        "those devices or fail (tailnet), or this computer only (local)",
    )


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(prog="playrelay", description="Play and test a connected game.")
    parser.add_argument("--version", action="version", version=RELEASE)
    commands = parser.add_subparsers(dest="command", required=True)
    register_scenario(commands)
    diagnose = commands.add_parser(
        "diagnose", help="record private inspector metrics or classify a local log"
    )
    diagnose.add_argument(
        "ticket", nargs="?", type=Path, help="inspector ticket (omit for log-only analysis)"
    )
    diagnose.add_argument("--log", type=Path)
    diagnose.add_argument("--out", type=Path, help="new evidence path for live recording")
    diagnose.add_argument("--seconds", type=int, default=60)
    doctor = commands.add_parser("doctor", help="check installation and compare with the current chat")
    doctor.add_argument(
        "--chat-version", help="framework from relay_status, or missing if no tools are visible"
    )
    doctor.add_argument(
        "--mcp", action="store_true", help="also initialize a separate stdio host and verify its tools"
    )
    preview = commands.add_parser(
        "preview", help="start a new broker, print one browser URL, then hold its station until interrupted"
    )
    preview.add_argument("--port", type=int, default=0)
    preview.add_argument("--compose", action="store_true")
    preview.add_argument("--spectator", action="store_true", help="do not offer browser control")
    _share(preview)
    commands.add_parser("sessions", help="list local managed brokers without sharing tickets")
    commands.add_parser("links", help="list PlayRelay's Tailscale links on this computer")
    watch = commands.add_parser("watch", help="open a spectator-only viewer for a local owner")
    watch.add_argument("owner_id", help="exact owner_id from sessions")
    watch.add_argument("--port", type=int, default=0)
    _share(watch)
    init = commands.add_parser("init", help="install a development adapter into one project")
    init.add_argument("project", type=Path, nargs="?", default=Path.cwd())
    init.add_argument("--custom", action="store_true", help="use an existing game-owned adapter")
    init.add_argument(
        "--extension", action="store_true", help="manage framework files alongside a game-owned binding"
    )
    init.add_argument("--example", help="Cargo example name for a custom Bevy binding")
    init.add_argument("--dry-run", action="store_true", help="show proposed changes without writing")
    update = init.add_mutually_exclusive_group()
    update.add_argument("--undo", action="store_true", help="remove an unchanged installation")
    update.add_argument("--upgrade", action="store_true", help="refresh a pristine automatic adapter")
    update.add_argument(
        "--adopt",
        action="store_true",
        help="manage a recognized stock adapter without changing game bindings",
    )
    sync = commands.add_parser("sync", help="reconcile owned adapter files with this installation")
    sync.add_argument("project", type=Path, nargs="?", default=Path.cwd())
    sync.add_argument("--dry-run", action="store_true", help="preview without writing")
    policy = sync.add_mutually_exclusive_group()
    for action, help_text in [
        ("pin", "freeze the current adapter"),
        ("follow", "resume automatic updates"),
        ("rollback", "restore and pin the previous local adapter"),
        ("check", "fail if sync is required; no changes"),
    ]:
        policy.add_argument(
            "--" + action, dest="action", action="store_const", const=action, default="sync", help=help_text
        )
    run = commands.add_parser("run", help="build, launch and verify a trusted development project")
    # A standalone broker image contains neither engine launchers nor local operators.
    if argv[:1] != ["broker"]:
        from playrelay import gpu, play, web
        from playrelay.projects import migration

        web.register(commands)
        migration.register(commands)
        gpu.register(commands)
        play.register(commands)
        gpu.options(run, "gpu-")
    run.add_argument("project", type=Path, nargs="?", default=Path.cwd())
    run.add_argument("--runtime", type=Path, help="Unreal installation root, Godot executable or Cargo")
    run.add_argument(
        "--no-build", action="store_true", help="use a prebuilt Unreal development editor target"
    )
    run.add_argument(
        "--startup", type=int, default=180, help="seconds to wait for game attachment after build"
    )
    run.add_argument(
        "--idle-exit",
        type=int,
        default=0,
        metavar="SECONDS",
        help="stop the game after nobody has played or watched it for this long (default: never)",
    )
    run.add_argument("--log", type=Path, help="new private file for build and game output")
    run.add_argument("--diagnostics", type=Path, help="record private inspector evidence to a new file")
    run.add_argument("--audio", action="store_true", help="opt in to Unreal game audio streaming")
    run.add_argument(
        "--capture-fps", type=int, help="cap Unreal video capture (2–60); does not cap simulation"
    )
    run.add_argument(
        "--size",
        metavar="WIDTHxHEIGHT",
        help="Unreal picture size with --render or --window (default 1280x720)",
    )
    run.add_argument(
        "--first-person", action="store_true", help="enable first-person input on the Unreal pawn"
    )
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
    broker.add_argument(
        "--idle-detach",
        type=int,
        default=0,
        metavar="SECONDS",
        help="disconnect a game nobody has played or watched for this long (default: never)",
    )
    broker.add_argument("--parent", action="store_true", help=argparse.SUPPRESS)
    broker.add_argument("--host-release", help=argparse.SUPPRESS)
    manage = commands.add_parser("manage", help="serve player MCP with an on-demand private broker")
    manage.add_argument("--expect-version", help="require a matching installed plugin and host")
    manage.add_argument(
        "--compose", action="store_true", help="use local Linux Docker Compose for the broker"
    )
    manage.add_argument(
        "--idle-release",
        type=int,
        default=1800,
        metavar="SECONDS",
        help="close a game its chat left unused this long while other render jobs wait (default 1800; 0 never)",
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
            command.add_argument(
                "--port", type=int, default=0, help="loopback listener port (0 chooses one)"
            )
            command.add_argument(
                "--forwarded-port",
                type=int,
                help="browser-visible port on an SSH tunnel; use with an explicit --port",
            )
            _share(command)
    record = commands.add_parser("record", help="save what a player sees as a small video")
    record.add_argument("ticket", type=Path, help="player, spectator or human ticket file")
    record.add_argument("path", type=Path, help="new .mp4 or .mkv file")
    record.add_argument("--seconds", type=int, default=60)
    record.add_argument("--fps", type=int, default=30)
    split = argv.index("--") if argv[:1] == ["play"] and "--" in argv else len(argv)
    args = parser.parse_args(argv[:split])
    try:
        if args.command == "play":
            args.arguments = argv[split + 1 :]
            return play.play(args)
        if args.command == "builds":
            return play.builds(args)
        if args.command == "web":
            return web.run(args)
        if args.command == "migrate":
            return migration.run(args)
        if args.command == "links":
            from playrelay import tailnet

            print(json.dumps({"links": tailnet.links()}, indent=2))
            return 0
        if args.command == "gpu":
            from playrelay import sessions
            from playrelay.projects import unreal_cache

            return gpu.run(args, environment=unreal_cache.environment, unused=sessions.unused)
        if args.command == "record":
            from playrelay.record import Recording

            clip = Recording(
                Client(args.ticket).call, str(args.path.absolute()), seconds=args.seconds, fps=args.fps
            )
            try:
                clip.wait()
            except KeyboardInterrupt:
                clip.stop()
            facts = clip.facts()
            print(json.dumps(facts))
            return 1 if "error" in facts else 0
        if args.command in ("preview", "doctor"):
            from playrelay import host

            return host.preview(args) if args.command == "preview" else host.doctor(args)
        if args.command == "diagnose":
            from playrelay import diagnostics

            if args.ticket and args.out:
                result = diagnostics.monitor(args.ticket, args.out, seconds=args.seconds, log=args.log)
            elif args.log and not args.ticket and not args.out:
                result = diagnostics.scan(args.log)
            else:
                raise RelayError(
                    "invalid_arguments", "Supply an inspector ticket and --out, or only --log."
                )
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "test":
            from playrelay import scenarios

            return scenarios.run(args)
        if args.command in ("sessions", "watch"):
            from playrelay import sessions

            return sessions.run(args)
        if args.command == "run":
            from playrelay.projects.run import run

            return run(args)
        if args.command == "sync":
            from playrelay.projects import synchronize

            print(json.dumps(synchronize(args.project, action=args.action, dry_run=args.dry_run), indent=2))
            return 0
        if args.command == "init":
            from playrelay.projects import initialize

            result = initialize(
                args.project,
                custom=args.custom,
                example=args.example,
                dry_run=args.dry_run,
                undo=args.undo,
                upgrade=args.upgrade,
                adopt=args.adopt,
                **({"extension": True} if args.extension else {}),
            )
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "broker":
            if args.parent and args.host_release != RELEASE:
                raise RelayError("host_stale", "Restart the PlayRelay host before creating a broker.")
            if args.idle_detach and not 60 <= args.idle_detach <= 604800:
                raise RelayError(
                    "invalid_arguments", "--idle-detach must be between 60 seconds and 7 days."
                )
            asyncio.run(_run_broker(args.session, args.lab, args.parent, args.idle_detach))
            return 0
        if args.command == "manage":
            from playrelay.seats import Seats

            if args.expect_version is not None and args.expect_version != RELEASE:
                raise RelayError("host_stale", "Reload the PlayRelay MCP connection after updating.")
            if args.idle_release and not 60 <= args.idle_release <= 604800:
                raise RelayError(
                    "invalid_arguments", "--idle-release must be 0 or between 60 seconds and 7 days."
                )
            client = Seats(compose=args.compose, idle_release=args.idle_release)
        else:
            if args.command == "view" and args.ticket.name == "adapter.json":
                raise RelayError(
                    "invalid_ticket",
                    "An adapter ticket launches the game. Use the sibling human.json or spectator.json "
                    "with `playrelay view`; the viewer stays running after printing its link.",
                )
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
            if args.forwarded_port is not None and args.share == "tailnet":
                raise RelayError("invalid_arguments", "Use --share tailnet or --forwarded-port, not both.")
            serve_viewer(
                client,
                port=args.port,
                forwarded_port=args.forwarded_port,
                share=args.share,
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
