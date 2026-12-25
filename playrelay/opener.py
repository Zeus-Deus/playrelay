"""Open a finished game on the computer this runs on, in its owner's desktop session.

`playrelay play` also sends this file over SSH as text, so it uses nothing but Python itself.
A build that was sent here belongs to its sender. Whatever the game writes belongs to the player.
"""

import json
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

_SPARE = 2 * 1024**3  # Never fill the player's disk to the brim.


class Refused(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _base():
    return Path.home() / ".local/share/playrelay/builds"


def _unit(name):
    return f"playrelay-play-{name}.service"


def _systemctl(*args):
    try:
        return subprocess.run(
            ["systemctl", "--user", *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=40,
        )
    except (OSError, subprocess.SubprocessError):
        raise Refused("unsupported", "Opening a game needs Linux with a systemd user session.") from None


def _load(name):
    try:
        return json.loads((_base() / f"{name}.json").read_text())
    except (OSError, ValueError):
        return {}


def _save(name, record):
    path = _base() / f"{name}.json"
    new = path.with_suffix(".new")
    new.write_text(json.dumps(record))
    new.replace(path)


def _stamp(path):
    """Size and time as the sender gave them, or None. A link has no useful time of its own."""
    try:
        info = path.lstat()
    except OSError:
        return None
    return [-1, 0] if path.is_symlink() else [info.st_size, int(info.st_mtime)]


def _state(name):
    shown = _systemctl("show", _unit(name), "--property=ActiveState,ExecMainStatus").stdout
    facts = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
    state = facts.get("ActiveState")
    if state in ("active", "activating", "reloading", "deactivating"):
        return "open", None
    return ("failed", int(facts.get("ExecMainStatus") or 0)) if state == "failed" else ("closed", None)


def _tail(name):
    try:
        with (_base() / f"{name}.log").open("rb") as file:
            file.seek(max(0, file.seek(0, 2) - 6000))
            return [
                line[:300] for line in file.read().decode(errors="replace").splitlines() if line.strip()
            ][-12:]
    except OSError:
        return []


def _closed(name):
    if _state(name)[0] == "open":
        raise Refused(
            "already_open", "This game is still open there. Ask the player, or close it with --stop."
        )


def _desktop():
    shown = _systemctl("show-environment").stdout.splitlines()
    if not any(line.startswith(("WAYLAND_DISPLAY=", "DISPLAY=")) for line in shown):
        raise Refused("no_desktop", "Nobody is logged in to a desktop on that computer.")


def prepare(name, files, system, start):
    """Say where the build goes and which files to leave alone, because the game changed them here."""
    if [platform.system(), platform.machine()] != system:
        here = f"{platform.system()} {platform.machine()}"
        raise Refused("wrong_platform", f"That computer runs {here}. Export the game for it first.")
    if not shutil.which("rsync"):
        raise Refused("missing_tool", "Install rsync on that computer.")
    _desktop()
    _closed(name)
    root = _base() / name
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = _load(name)
    sent = record.get("sent") or {}
    kept, need = [], 0
    for relative, stamp in files.items():
        present = _stamp(root / relative)
        if present and present not in sent.get(relative, []):
            kept.append(relative)
        elif present != stamp:
            need += max(0, stamp[0])
    if start in kept:
        raise Refused("modified", f"{start} was changed on that computer. Remove this build there first.")
    if need + _SPARE > shutil.disk_usage(root).free:
        raise Refused("no_space", f"The build needs {need // 1024**2} MiB and some room to spare there.")
    # An interrupted copy leaves both versions behind. Neither may look like the player's work.
    for relative, stamp in files.items():
        if relative not in kept:
            sent[relative] = [*(old for old in sent.get(relative, []) if old != stamp), stamp]
    _save(name, {**record, "root": str(root), "sent": sent})
    return {"root": str(root), "kept": kept, "bytes": need}


def _forget(root, sent, keep=()):
    """Delete files that were sent and never changed, then the folders this empties."""
    folders = set()
    for relative, stamps in sent.items():
        path = root / relative
        if relative not in keep and _stamp(path) in stamps:
            path.unlink()
            folders.update(parent for parent in path.parents if root in parent.parents)
    for folder in sorted(folders, key=lambda path: len(path.parts), reverse=True):
        try:
            folder.rmdir()
        except OSError:
            pass  # The game keeps something here.


def start(name, launcher, arguments, environment, wait, source, root=None, files=None):
    _desktop()
    _closed(name)
    _base().mkdir(mode=0o700, parents=True, exist_ok=True)
    record = _load(name)
    if files is None:
        if record.get("sent"):
            raise Refused("name_taken", "A build sent from another computer has this name. Choose --name.")
        record = {"root": root}
    else:
        sent = record["sent"]
        _forget(Path(record["root"]), sent, keep=files)
        record["sent"] = {relative: sent.get(relative, []) for relative in files}
    program = Path(record["root"]) / launcher
    log = _base() / f"{name}.log"
    _save(name, {**record, "from": source, "opened": int(time.time())})
    command = [
        "systemd-run",
        "--user",
        "--quiet",
        f"--unit={_unit(name)}",
        f"--working-directory={program.parent}",
    ]
    command += ["--property=TimeoutStopSec=20", f"--property=StandardOutput=truncate:{log}"]
    command += [f"--property=StandardError=append:{log}"]
    version = _systemctl("--version").stdout.split()
    if len(version) > 1 and version[1].isdigit() and int(version[1]) >= 250:
        # Some launchers start the game and leave. The game must not close with them.
        command.append("--property=ExitType=cgroup")
    command += [f"--setenv={key}={value}" for key, value in environment.items()]
    # systemd replaces $NAME in arguments, even without a shell.
    command += ["--", *(part.replace("$", "$$") for part in (str(program), *arguments))]
    _systemctl("reset-failed", _unit(name))
    begun = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40)
    if begun.returncode:
        raise Refused(
            "open_failed", (begun.stderr.strip().splitlines() or ["systemd refused to start it."])[-1]
        )
    deadline = time.monotonic() + wait
    while (state := _state(name))[0] == "open" and time.monotonic() < deadline:
        time.sleep(0.25)
    result = {"name": name, "state": state[0], "root": record["root"], "log": str(log)}
    if state[0] != "open":
        result.update(exit_code=state[1] or 0, output=_tail(name))
    return result


def builds():
    rows = []
    for path in sorted(_base().glob("*.json")):
        name, record = path.stem, _load(path.stem)
        state, code = _state(name)
        row = {"name": name, "state": state, "opened": record.get("opened"), "from": record.get("from")}
        if state == "failed":
            row.update(exit_code=code, output=_tail(name))
        if "sent" in record:
            root = Path(record["root"])
            sizes = [entry.lstat().st_size for entry in root.rglob("*") if entry.is_file()]
            row.update(copied=True, bytes=sum(sizes))
        else:
            row["copied"] = False
        rows.append(row)
    return {"builds": rows}


def _known(name):
    if not (_base() / f"{name}.json").is_file():
        raise Refused("unknown_build", "No such build there. `playrelay builds` lists them.")


def stop(name):
    _known(name)
    _systemctl("stop", _unit(name))
    state = _state(name)[0]
    if state == "failed":  # Many games answer a request to close with an error code.
        _systemctl("reset-failed", _unit(name))
        state = "closed"
    return {"name": name, "state": state}


def remove(name):
    """Take back what was sent. Saves and settings the game made stay."""
    _known(name)
    _closed(name)
    record = _load(name)
    left = 0
    if "sent" in record:
        root = Path(record["root"])
        _forget(root, record["sent"])
        left = sum(1 for path in root.rglob("*") if not path.is_dir())
        if not left:
            shutil.rmtree(root, ignore_errors=True)
    for suffix in (".json", ".log"):
        (_base() / f"{name}{suffix}").unlink(missing_ok=True)
    return {"name": name, "removed": True, "player_files_kept": left}


def answer(request):
    operation = {"prepare": prepare, "start": start, "builds": builds, "stop": stop, "remove": remove}
    try:
        runtime = f"/run/user/{os.getuid()}"
        if "XDG_RUNTIME_DIR" not in os.environ and os.path.isdir(runtime):
            os.environ["XDG_RUNTIME_DIR"] = runtime
        return {"result": operation[request.pop("op")](**request)}
    except Refused as exc:
        return {"error": exc.code, "message": str(exc)}
    except OSError as exc:
        return {"error": "device_failed", "message": f"{type(exc).__name__}: {exc.strerror or exc}"}
