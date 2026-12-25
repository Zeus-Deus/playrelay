"""Open a finished game on the computer this runs on, in its owner's desktop session.

`playrelay play` also sends this file over SSH as text, so it uses nothing but Python itself.
A build that was sent here belongs to its sender. Whatever the game writes belongs to the player.
A new build waits in its own folder. It is moved into place only when it is complete and the game is closed.
"""

import fcntl
import json
import os
import platform
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

_SPARE = 2 * 1024**3  # Never fill the player's disk to the brim.
_PATIENCE_S = 10  # A copy that was cut off needs a moment to end on this side.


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
    """What tells one version of a file from another: size and time, or where a link leads."""
    try:
        info = path.lstat()
        return [0, "link " + os.readlink(path)] if path.is_symlink() else [info.st_size, int(info.st_mtime)]
    except OSError:
        return None


def _incoming(name):
    return _base() / f"{name}.incoming"


@contextmanager
def _turn(name):
    """One change to a build at a time. The sender's rsync holds the same lock while it copies."""
    _base().mkdir(mode=0o700, parents=True, exist_ok=True)
    with (_base() / f"{name}.lock").open("w") as lock:
        deadline = time.monotonic() + _PATIENCE_S
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    message = "This build is being sent or opened there right now. Try again later."
                    raise Refused("busy", message) from None
                time.sleep(0.2)
        yield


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


def _changed(root, relative, stamp, sent):
    """The game or the player changed this file after it was sent."""
    present = _stamp(root / relative)
    return present is not None and present != stamp and present not in sent.get(relative, [])


def prepare(name, files, system, launcher, token):
    """Say where the build goes and which files to leave alone, because they were changed here."""
    if [platform.system(), platform.machine()] != system:
        here = f"{platform.system()} {platform.machine()}"
        raise Refused("wrong_platform", f"That computer runs {here}. Export the game for it first.")
    if not shutil.which("rsync") or not shutil.which("flock"):
        raise Refused("missing_tool", "Install rsync and util-linux on that computer.")
    _desktop()
    with _turn(name):
        _closed(name)
        record = _load(name)
        if record and record.get("launcher") not in (None, launcher):
            before = f" ({record['folder']})" if record.get("folder") else ""
            raise Refused(
                "name_taken",
                f"{name} is there already and opens {record['launcher']}, not {launcher}. For the same game, "
                f"pass the same folder as before{before}. For another game, choose --name.",
            )
        root, incoming = _base() / name, _incoming(name)
        sent = record.get("sent") or {}
        kept = [relative for relative, stamp in files.items() if _changed(root, relative, stamp, sent)]
        if launcher in kept:
            raise Refused(
                "modified", f"{root / launcher} was changed there. Delete that file or choose --name."
            )
        need = sum(
            stamp[0]
            for relative, stamp in files.items()
            if relative not in kept and stamp not in (_stamp(root / relative), _stamp(incoming / relative))
        )
        for folder in (root, incoming):
            folder.mkdir(mode=0o700, exist_ok=True)
        if need + _SPARE > shutil.disk_usage(root).free:
            raise Refused(
                "no_space", f"The build needs {need // 1024**2} MiB and some room to spare there."
            )
        _save(name, {**record, "root": str(root), "sent": sent, "launcher": launcher, "token": token})
    return {
        "root": str(root),
        "incoming": str(incoming),
        "lock": str(_base() / f"{name}.lock"),
        "kept": kept,
        "bytes": need,
        "replaces": record.get("folder"),
    }


def _install(name, record, files):
    """Move a complete build into place. The game is closed and nobody else is sending."""
    root, incoming, sent = Path(record["root"]), _incoming(name), record["sent"]
    kept = [relative for relative, stamp in files.items() if _changed(root, relative, stamp, sent)]
    moves = [r for r, stamp in files.items() if r not in kept and _stamp(root / r) != stamp]
    for relative in moves:
        if _stamp(incoming / relative) != files[relative]:
            raise Refused("incomplete", f"{relative} did not arrive. Run the same command again.")
    if moves and root.stat().st_dev != incoming.stat().st_dev:
        raise Refused(
            "unsupported", f"{root} is on another disk than its parent folder. Move it back first."
        )
    # Stopped halfway, both versions of a file are the sender's. Neither may look like the player's work.
    for relative, stamp in files.items():
        if relative not in kept:
            sent[relative] = [*(old for old in sent.get(relative, []) if old != stamp), stamp]
    _save(name, record)
    _forget(root, sent, keep=files)
    for relative in moves:
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        os.replace(incoming / relative, root / relative)
    record["sent"] = {r: [stamp] if r not in kept else sent.get(r, []) for r, stamp in files.items()}
    shutil.rmtree(incoming, ignore_errors=True)
    return kept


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


def start(name, launcher, arguments, environment, wait, source, folder, files=None, token=None):
    _desktop()
    version = (_systemctl("--version").stdout.split() + ["", "0"])[1]
    version = int(version) if version.isdigit() else 0
    if version < 248:
        raise Refused("unsupported", "Opening a game needs systemd 248 or newer.")
    kept = []
    with _turn(name):
        _closed(name)
        record = _load(name)
        if files is None:
            if "sent" in record:
                raise Refused(
                    "name_taken", "A build sent from another computer has this name. Choose --name."
                )
            record = {"root": folder}
        else:
            if record.get("token") != token:
                raise Refused(
                    "busy", "Somebody else sent this build at the same time. Run the same command again."
                )
            kept = _install(name, record, files)
        record.update(launcher=launcher, folder=folder, opened=int(time.time()), **{"from": source})
        record.pop("token", None)
        _save(name, record)
        _open(name, Path(record["root"]) / launcher, arguments, environment, version)
    deadline = time.monotonic() + wait
    while (state := _state(name))[0] == "open" and time.monotonic() < deadline:
        time.sleep(0.25)
    result = {"name": name, "state": state[0], "root": record["root"], "log": str(_base() / f"{name}.log")}
    if kept:
        result["kept_from_player"] = kept[:20]
    if state[0] != "open":
        result.update(exit_code=state[1] or 0, output=_tail(name))
    return result


def _open(name, program, arguments, environment, version):
    log = _base() / f"{name}.log"
    command = [
        "systemd-run",
        "--user",
        "--quiet",
        f"--unit={_unit(name)}",
        f"--working-directory={program.parent}",
    ]
    command += ["--property=TimeoutStopSec=20", f"--property=StandardOutput=truncate:{log}"]
    command += [f"--property=StandardError=append:{log}"]
    if version >= 250:
        # Some launchers start the game and leave. The game must not close with them.
        command.append("--property=ExitType=cgroup")
    command += [f"--setenv={key}={value}" for key, value in environment.items()]
    # systemd replaces $NAME in arguments, even without a shell, but takes the program as it is.
    command += ["--", str(program), *(part.replace("$", "$$") for part in arguments)]
    _systemctl("reset-failed", _unit(name))
    try:
        begun = subprocess.run(
            command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40
        )
    except subprocess.TimeoutExpired:
        raise Refused("open_failed", "systemd did not answer in time.") from None
    if begun.returncode:
        raise Refused(
            "open_failed", (begun.stderr.strip().splitlines() or ["systemd refused to start it."])[-1]
        )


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
        waiting = [entry.lstat().st_size for entry in _incoming(name).rglob("*") if entry.is_file()]
        if waiting:
            row["unfinished_copy_bytes"] = sum(waiting)
        rows.append(row)
    return {"builds": rows}


def _known(name):
    if not (_base() / f"{name}.json").is_file() and not _incoming(name).is_dir():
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
    left = 0
    with _turn(name):
        _closed(name)
        record = _load(name)
        if "sent" in record:
            root = Path(record["root"])
            _forget(root, record["sent"])
            left = sum(1 for path in root.rglob("*") if not path.is_dir())
            if not left:
                shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(_incoming(name), ignore_errors=True)
        # The lock stays. Deleting it would let two others each hold "the" lock.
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
