"""One foreground launch owner. A successful spawn is not a successful connection."""

import base64
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager, suppress
from io import BytesIO
from pathlib import Path

from playrelay import gpu
from playrelay.client import Client, RelayError
from playrelay.contracts import verify_extensions
from playrelay.managed import ManagedPlayer
from playrelay.projects import configuration
from playrelay.projects.engines import detect
from playrelay.projects.files import exclusive
from playrelay.projects.launch import plan, validate_mode
from playrelay.projects.updates import recover, transition
from playrelay.version import RELEASE
from playrelay.wire import in_use

# Runs between fork and the real program, which keeps this PID. The kernel then stops that
# program if the launcher dies without cleaning up, so a crash cannot leave a game behind.
# This covers the direct child only: compilers started by a build script finish on their own.
_BOUND = """
import os, signal, sys
try:
    import ctypes
    ctypes.CDLL(None).prctl(1, signal.SIGTERM)
except Exception:
    pass  # Best effort. The launcher's own cleanup does not depend on it.
if os.getppid() != int(sys.argv[1]):
    sys.exit(1)
os.execvp(sys.argv[2], sys.argv[2:])
"""


@contextmanager
def _child(command, cwd, *, stdio=False, output=None, errors=None, lease=None, slot=None):
    if sys.platform == "linux":
        command = [sys.executable, "-IBS", "-c", _BOUND, str(os.getpid()), *command]
    with subprocess.Popen(
        command,
        cwd=cwd,
        pass_fds=tuple(fd for fd in (lease, slot) if fd is not None),
        start_new_session=True,
        stdin=None if stdio else subprocess.DEVNULL,
        stdout=output,
        stderr=errors,
    ) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    with suppress(ProcessLookupError):
                        os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=5)


def _borrow(ticket, stack):
    import fcntl

    ticket = ticket.absolute()
    if ticket.name != "adapter.json":
        raise RelayError("invalid_ticket", "Use the adapter_ticket path returned by relay_start.")
    for path in (ticket.parent, ticket, ticket.with_name("player.json")):
        try:
            info = path.lstat()
        except OSError:
            raise RelayError("invalid_ticket") from None
        if (
            info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or not (stat.S_ISDIR(info.st_mode) if path == ticket.parent else stat.S_ISREG(info.st_mode))
        ):
            raise RelayError("invalid_ticket", "Use a private session owned by this user.")
    handle = stack.enter_context(ticket.open("rb"))
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RelayError("busy", "Session already has a launcher.") from None
    client = Client(ticket.with_name("player.json"))
    if client.role != "player":
        raise RelayError("invalid_ticket")
    try:
        client.call("describe")
    except RelayError as exc:
        if exc.code != "no_game":
            raise
        if exc.details.get("framework") != RELEASE:
            raise RelayError(
                "host_stale",
                "Use the CLI from the same PlayRelay release as the broker. Reload MCP after updating.",
            ) from None
        return ticket, client
    raise RelayError("already_attached", "Use a fresh session or stop the existing game first.")


def _connected(client, game, timeout):
    deadline = time.monotonic() + timeout
    start = None
    while time.monotonic() < deadline:
        if game.poll() is not None:
            raise RelayError("early_exit", "Game exited before connection. Retry with --log FILE.")
        try:
            if start is None:
                description = client.call("describe")
                start = client.call("observe")["tick"]
            current = client.call("observe")["tick"]
            if current > start:
                return {
                    "ready": True,
                    "engine": description["engine"],
                    "game": description["game"],
                    "ticks": current - start,
                    "actions": description["actions"],
                    "adapter_release": description.get("adapter_release"),
                }
        except RelayError as exc:
            if exc.code != "no_game" or start is not None:
                raise
        except (KeyError, TypeError):
            raise RelayError(
                "invalid_response", "Game did not provide a valid description or tick."
            ) from None
        time.sleep(0.08)
    raise RelayError("startup_timeout", "No advancing gameplay. Check bindings and rerun with --log FILE.")


def _decoder():
    try:
        from PIL import Image

        return Image
    except ImportError:
        raise RelayError(
            "missing_decoder", "Install playrelay[media] for rendered launch checks."
        ) from None


def decode_frame(encoded):
    Image = _decoder()
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not raw.endswith(b"\xff\xd9"):
            raise ValueError
        with Image.open(BytesIO(raw), formats=["JPEG"]) as image:
            if image.width * image.height > 16777216:
                raise ValueError
            image.load()
            return image.size
    except (OSError, ValueError, TypeError, Image.DecompressionBombError):
        raise RelayError("invalid_frame", "Cannot decode the game JPEG.") from None


def check_media(viewer, *, video, audio, deadline):
    pending = {key for key, enabled in (("frame", video), ("audio", audio)) if enabled}
    checks = {}
    first = None
    attachment = None
    while pending:
        if time.monotonic() >= deadline:
            raise RelayError(
                "media_timeout",
                "Game attached but requested media did not advance.",
                {"pending": sorted(pending)},
            )
        if attachment is None:
            info = viewer.call("describe")
            attachment = info.get("attachment")
            if not isinstance(attachment, str) or not attachment:
                raise RelayError("invalid_response", "Missing media attachment identity.")
            if not pending.issubset(info.get("capabilities", [])):
                raise RelayError("unsupported", "The attached game does not advertise requested media.")
        for key in sorted(pending):
            try:
                packet = viewer.call(key, **({"after": 0} if key == "audio" else {}))
                if key == "audio":
                    from playrelay.client import pcm_packet

                    number, rate, raw = pcm_packet(packet, 0)
                    checks[key] = {"number": number, "rate": rate, "samples": len(raw) // 4}
                else:
                    number = packet["number"]
                    if type(number) is not int or number < 0:
                        raise ValueError
                    if packet.get("age_ms", 0) >= 1500:
                        continue
                    if first is None:
                        first = number
                        continue
                    if number <= first:
                        continue
                    width, height = decode_frame(packet["jpeg"])
                    checks[key] = {"number": number, "width": width, "height": height}
                pending.remove(key)
            except RelayError as exc:
                if exc.code not in ("busy", "not_ready", "unsupported"):
                    raise
            except (KeyError, ValueError, TypeError):
                raise RelayError("invalid_response", "Invalid media packet.") from None
        if pending:
            time.sleep(0.08)
    if attachment and viewer.call("describe").get("attachment") != attachment:
        raise RelayError("stale_attachment")
    return checks


def _wait(game, client, ticket, stdio, *, viewer=None, idle=0):
    """Return the unused time in seconds when that ends the launch, otherwise None."""
    used = time.monotonic()
    with ExitStack() as stack:
        server = None
        if stdio:
            command = [
                sys.executable,
                "-E",
                "-s",
                "-B",
                "-m",
                "playrelay",
                "mcp",
                ticket.with_name("player.json"),
            ]
            server = stack.enter_context(_child(command, Path(__file__).resolve().parents[2], stdio=True))
        missing_since = None
        while game.poll() is None:
            if server and server.poll() is not None:
                if server.returncode:
                    raise RelayError("mcp_failed", "Install playrelay[mcp] to use stdio.")
                return
            if not ticket.exists():
                return
            try:
                if in_use(client.call("observe")):
                    used = time.monotonic()
                missing_since = None
                if idle and time.monotonic() - used >= idle:
                    with suppress(RelayError):
                        unused = viewer.call("presence")["idle_s"]
                        if unused >= idle:
                            return unused
                        used = time.monotonic() - unused
            except RelayError as exc:
                if not ticket.exists() or game.poll() == 0:
                    return
                if exc.code == "unavailable":
                    # The broker closes sockets before unlinking its tickets. Wait
                    # only for teardown evidence, never resend the request.
                    for _ in range(20):
                        time.sleep(0.05)
                        if not ticket.exists() or game.poll() == 0:
                            return
                    raise RelayError("disconnected", "Game or broker disconnected.") from exc
                # Travel or a new possession can replace the adapter without replacing the game.
                now = time.monotonic()
                if missing_since is None:
                    missing_since = now
                if exc.code not in ("no_game", "busy", "disconnected") or now - missing_since >= 5:
                    raise RelayError("disconnected", "Game or broker disconnected.") from exc
            time.sleep(0.4)
        if game.returncode != 0:
            raise RelayError("game_failed", "Game exited with an error.")


def launch(options, ready):
    if not 1 <= options.startup <= 3600:
        raise RelayError("invalid_arguments", "--startup must be between 1 and 3600 seconds.")
    idle = getattr(options, "idle_exit", None) or 0
    if idle and not 60 <= idle <= 604800:
        raise RelayError("invalid_arguments", "--idle-exit must be between 60 seconds and 7 days.")
    project = detect(options.project)
    validate_mode(project, options)
    with ExitStack() as stack:
        # Queue before locking, editing or creating a broker. Re-read everything
        # after admission: a previous job may have updated the project.
        slot = None
        if options.render or options.window:
            if options.ticket:
                with ExitStack() as probe:
                    _borrow(options.ticket, probe)
            if options.check:
                _decoder()
            slot = stack.enter_context(gpu.reserve(options))
            project = detect(options.project)
        lease = stack.enter_context(exclusive(project))
        recover(project, dry_run=options.no_build)
        config = configuration(project)
        from playrelay.projects import read_extensions

        extensions = read_extensions(project)
        if options.ticket:
            ticket, client = _borrow(options.ticket, stack)
        else:
            owner = ManagedPlayer(compose=options.compose)
            stack.callback(owner.close)
            ticket = Path(owner.call("start")["adapter_ticket"])
            client = Client(ticket.with_name("player.json"))
        recipe = plan(project, config, options, ticket)
        log = subprocess.DEVNULL
        log_path = options.log
        if getattr(options, "diagnostics", None) and not log_path:
            log_path = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "game.log"
        if log_path:
            try:
                file = os.open(log_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                raise RelayError("log_exists", "Choose a new private log file.") from None
            log = stack.enter_context(os.fdopen(file, "wb"))
        children = stack.enter_context(ExitStack())
        with transition(project, config, no_build=options.no_build, on_failure=children.close) as report:
            if recipe.build:
                with tempfile.TemporaryFile() as artifacts:
                    output = artifacts if recipe.cargo_target else log
                    with _child(
                        recipe.build, project.root, output=output, errors=log, lease=lease
                    ) as build:
                        if build.wait():
                            raise RelayError(
                                "build_failed", "Development build failed. Retry with --log FILE."
                            )
                    artifacts.seek(0)
                    recipe.built(artifacts)
            if getattr(options, "diagnostics", None):
                from playrelay import diagnostics

                children.enter_context(
                    diagnostics.record(ticket.with_name("inspector.json"), options.diagnostics, log_path)
                )
            game = children.enter_context(
                _child(
                    recipe.game,
                    project.root,
                    output=log,
                    errors=log,
                    lease=lease,
                    slot=slot.fd if slot else None,
                )
            )
            deadline = time.monotonic() + options.startup
            info = _connected(client, game, options.startup)
            if slot:
                slot.bind(game.pid)
            expected = report["release"]
            if expected and info["adapter_release"] != expected:
                if expected not in ("0.1.0", "0.2.0") or info["adapter_release"] is not None:
                    raise RelayError(
                        "adapter_mismatch",
                        "The game loaded a different adapter. Rebuild the development target.",
                    )
            if read_extensions(project) != extensions:
                raise RelayError("extension_changed", "Extension declarations changed during launch.")
            info["extensions"] = verify_extensions(extensions, info)
            if options.check and (options.render or options.window or options.audio):
                viewer = Client(ticket.with_name("spectator.json"))
                if viewer.role != "spectator":
                    raise RelayError("invalid_ticket")
                deadline = max(deadline, time.monotonic() + 10)
                info["media"] = check_media(
                    viewer, video=options.render or options.window, audio=options.audio, deadline=deadline
                )
                if read_extensions(project) != extensions:
                    raise RelayError("extension_changed")
            info["sync"] = report
        if not options.mcp:
            if not options.check and not options.ticket:
                info["player_ticket"] = str(ticket.with_name("player.json"))
            print(json.dumps(info), flush=True)
        ready()
        if not options.check:
            viewer = Client(ticket.with_name("spectator.json")) if idle else None
            unused = _wait(game, client, ticket, options.mcp, viewer=viewer, idle=idle)
            if unused is not None:
                notice = {
                    "stopped": "idle",
                    "idle_s": unused,
                    "next": "Run the same command to play again.",
                }
                print(json.dumps(notice), file=sys.stderr, flush=True)
        if not options.ticket:
            owner.close()
        if not ticket.exists():
            with suppress(subprocess.TimeoutExpired):
                game.wait(timeout=3)


def run(options):
    started = False
    code = 130

    def ready():
        nonlocal started
        started = True

    def interrupted(signum, _):
        nonlocal code
        code = 128 + signum
        # A closing terminal can signal twice. Let the first cleanup finish.
        for handled in previous:
            signal.signal(handled, signal.SIG_IGN)
        raise KeyboardInterrupt

    previous = {signal.SIGTERM: signal.signal(signal.SIGTERM, interrupted)}
    # A closed terminal must clean up too, unless the caller chose nohup.
    if hasattr(signal, "SIGHUP") and signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
        previous[signal.SIGHUP] = signal.signal(signal.SIGHUP, interrupted)
    try:
        launch(options, ready)
        return 0
    except KeyboardInterrupt:
        return 0 if started else code
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
