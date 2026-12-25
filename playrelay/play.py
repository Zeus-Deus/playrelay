"""Let the user play a finished build themselves, here or on another of their own computers.

The agent exports the game with the engine's own tools. Nothing here knows an engine or a game.
Development stays where it is: only the build travels, over the user's existing SSH access.
"""

import fnmatch
import json
import os
import platform
import re
import secrets
import shlex
import socket
import subprocess
import sys
from pathlib import Path

from playrelay import opener
from playrelay.wire import RelayError

_SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
_MARK = "playrelay:"
_BUSY = "playrelay: busy"
# rsync may hide the exit code of the far side, so that side says it in words before the connection ends.
_LOCKED_RSYNC = (
    f'flock -E 75 -w {opener._PATIENCE_S} "$0" rsync "$@"; s=$?; [ $s = 75 ] && echo "{_BUSY}" >&2; exit $s'
)


def register(commands):
    play = commands.add_parser(
        "play", help="open a finished build for the user, here or on another computer"
    )
    play.add_argument("build", type=Path, help="folder with the exported game, or a single-file game")
    play.add_argument("--on", metavar="DEVICE", help="computer to play on: an SSH or Tailscale name")
    play.add_argument("--start", metavar="FILE", help="program to open, relative to the folder")
    play.add_argument("--name", help="name for this build on that computer (default: the program's name)")
    play.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="PATTERN",
        help="leave out, such as an agent's own saves",
    )
    play.add_argument("--env", action="append", default=[], metavar="NAME=VALUE")
    play.add_argument(
        "--wait", type=int, default=10, help="seconds to check that it stays open (default 10)"
    )
    play.set_defaults(arguments=[])
    play.epilog = (
        "Everything after -- is passed to the game unchanged, such as a resolution the user asked for."
    )
    builds = commands.add_parser("builds", help="list, close or remove games opened with `play`")
    builds.add_argument("--on", metavar="DEVICE", help="another computer: an SSH or Tailscale name")
    action = builds.add_mutually_exclusive_group()
    action.add_argument("--stop", metavar="NAME", help="close this game")
    action.add_argument("--remove", metavar="NAME", help="delete a sent build; the game's own saves stay")


def _invalid(message):
    return RelayError("invalid_arguments", message)


def _device(name):
    """None for this computer, so naming it is never wrong."""
    if name is None:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]*", name):
        raise _invalid("--on takes the SSH or Tailscale name of a computer.")
    own = socket.gethostname().split(".")[0].lower()
    return None if name.lower() in ("localhost", own) or name.lower().startswith(own + ".") else name


def _ask(device, **request):
    if device is None:
        reply = opener.answer(request)
    else:
        # The other computer needs no PlayRelay, so both ends always run the same version.
        script = Path(opener.__file__).read_text()
        script += f"\n\nprint({_MARK!r} + json.dumps(answer(json.loads({json.dumps(request)!r}))))\n"
        try:
            run = subprocess.run(
                [*_SSH, device, "python3 -IB -"], input=script, capture_output=True, text=True, timeout=300
            )
        except FileNotFoundError:
            raise RelayError("missing_tool", "Install ssh to reach another computer.") from None
        except subprocess.TimeoutExpired:
            raise RelayError("unreachable", f"{device} did not answer in time.") from None
        lines = [line for line in run.stdout.splitlines() if line.startswith(_MARK)]
        if not lines:
            said = (run.stderr.strip().splitlines() or ["no reply"])[-1][:300]
            raise RelayError(
                "unreachable",
                f"Cannot work on {device}: {said} Check that `ssh {device}` works without a password.",
            )
        reply = json.loads(lines[-1][len(_MARK) :])
    if "error" in reply:
        raise RelayError(reply["error"], reply["message"])
    return reply["result"]


def _program(path):
    if not path.is_file() or not os.access(path, os.X_OK) or ".so" in path.suffixes:
        return False
    with path.open("rb") as file:
        head = file.read(4)
    return head == b"\x7fELF" or head[:2] == b"#!"


def _locate(build, wanted):
    """The folder to play from and the program in it."""
    build = build.resolve()
    if build.is_file():
        if wanted or not _program(build):
            raise _invalid("Pass an executable game, or its folder with --start.")
        return build.parent, build.name
    if not build.is_dir():
        raise RelayError("no_build", "No such folder. Export the game with its engine first.")
    if (
        Path.home().is_relative_to(build)
        or any(
            (build / name).exists() for name in (".git", "project.godot", "Cargo.toml", "ProjectSettings")
        )
        or any(build.glob("*.uproject"))
    ):
        raise RelayError(
            "not_a_build",
            "This is a project, not a finished game. Export it into its own folder and pass that.",
        )
    if wanted:
        program = build / wanted
        if ".." in Path(wanted).parts or Path(wanted).is_absolute() or not _program(program):
            raise _invalid("--start must name an executable inside the folder.")
        return build, wanted
    folder = build
    while True:
        inside = sorted(folder.iterdir())
        found = [path for path in inside if _program(path)]
        if found or len(inside) != 1 or not inside[0].is_dir():
            break
        folder = inside[0]
    if len(found) != 1:
        names = [str(path.relative_to(build)) for path in found[:20]]
        raise RelayError("choose_start", "Pass --start with the program to open.", {"programs": names})
    return build, str(found[0].relative_to(build))


def _files(root, excluded):
    """Every file with its size and time. A link that leaves the build would be broken elsewhere."""
    found = {}
    real = root.resolve()
    for folder, folders, names in os.walk(root):
        for name in [*names, *(name for name in folders if (Path(folder) / name).is_symlink())]:
            path = Path(folder) / name
            relative = path.relative_to(root)
            # As in .gitignore: a plain name counts at any depth, a path counts from the top.
            paths = [relative.as_posix(), *(parent.as_posix() for parent in relative.parents)]
            if any(
                fnmatch.fnmatchcase(part, pattern.strip("/"))
                for pattern in excluded
                for part in (paths if "/" in pattern.rstrip("/") else relative.parts)
            ):
                continue
            if path.is_symlink():
                if os.path.isabs(os.readlink(path)) or not path.resolve().is_relative_to(real):
                    raise RelayError("not_a_build", f"{relative} links to something outside the build.")
            elif not path.is_file():
                continue
            found[relative.as_posix()] = opener._stamp(path)
    return found


def _send(device, root, plan, names):
    """Copy what differs from the build that is there, next to it. A broken copy continues next time."""
    command = [
        "rsync",
        "-a",
        "-s",
        "--from0",
        "--files-from=-",
        "--partial-dir=.playrelay-partial",
        "--timeout=60",
    ]
    command += [f"--compare-dest={plan['root']}", "-e", " ".join(_SSH)]
    command += ["--rsync-path", f"sh -c {shlex.quote(_LOCKED_RSYNC)} {shlex.quote(plan['lock'])}"]
    try:
        run = subprocess.run(
            [*command, f"{root}/", f"{device}:{plan['incoming']}/"],
            input=b"\0".join(b"./" + os.fsencode(name) for name in names),  # rsync skips a plain "#name".
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError:
        raise RelayError("missing_tool", "Install rsync to send a build.") from None
    if run.returncode and _BUSY.encode() in run.stderr:
        raise RelayError("busy", "Another copy of this build is still arriving there. Try again later.")
    if run.returncode:
        said = (run.stderr.decode(errors="replace").strip().splitlines() or ["rsync failed."])[0][:300]
        raise RelayError("copy_failed", f"{said} Run the same command again to continue.")


def _name(text):
    plain = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].strip("-")
    if not plain:
        raise _invalid("--name needs letters or digits.")
    return plain


def play(options):
    if not 0 <= options.wait <= 120:
        raise _invalid("--wait must be between 0 and 120 seconds.")
    environment = {}
    for entry in options.env:
        key, equals, value = entry.partition("=")
        if not equals or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise _invalid("--env takes NAME=VALUE.")
        environment[key] = value
    device = _device(options.on)
    root, program = _locate(options.build, options.start)
    if device and options.build.is_file() and len(list(root.iterdir())) > 1:
        raise _invalid(f"That file may need its neighbours. Pass the folder with --start {program}.")
    name = _name(options.name or Path(program).stem)
    request = {
        "op": "start",
        "name": name,
        "launcher": program,
        "arguments": options.arguments,
        "environment": environment,
        "wait": options.wait,
        "source": socket.gethostname(),
        "folder": str(root),
    }
    if device is None:
        result = _ask(None, **request)
    else:
        files = _files(root, options.exclude)
        if program not in files:
            raise _invalid("--exclude leaves out the program itself.")
        system = [platform.system(), platform.machine()]
        token = secrets.token_hex(8)
        plan = _ask(
            device, op="prepare", name=name, files=files, system=system, launcher=program, token=token
        )
        print(f"Sending up to {plan['bytes'] / 1e6:.0f} MB to {device}.", file=sys.stderr, flush=True)
        kept = set(plan["kept"])
        _send(device, root, plan, [entry for entry in files if entry not in kept])
        result = _ask(device, **request, files=files, token=token)
        if plan["replaces"] not in (None, str(root)):
            result["replaced"] = plan["replaces"]
    result["device"] = device or socket.gethostname()
    print(json.dumps(result, indent=2))
    return 0 if result["state"] == "open" else 1


def builds(options):
    device = _device(options.on)
    if options.stop or options.remove:
        result = _ask(
            device, op="stop" if options.stop else "remove", name=_name(options.stop or options.remove)
        )
    else:
        result = _ask(device, op="builds")
    print(json.dumps({"device": device or socket.gethostname(), **result}, indent=2))
    return 0
