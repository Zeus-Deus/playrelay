"""Cooperative local render admission. No daemon, process discovery or game authority."""

import argparse
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from playrelay.wire import RelayError

if sys.platform == "linux":
    import fcntl

_ROW = re.compile(r"([wrsx])-(\d{20})-[0-9a-f]{24}-(\d{1,2})(?:-(\d+)-(\d+)-(\d+))?")


def options(parser, prefix=""):
    parser.add_argument(
        f"--{prefix}slots",
        dest="slots",
        type=int,
        default=2,
        help="maximum concurrent render jobs (default 2)",
    )
    parser.add_argument(
        f"--{prefix}wait",
        dest="wait",
        type=int,
        default=300,
        help="maximum queue wait in seconds; 0 refuses immediately",
    )
    parser.add_argument(
        f"--{prefix}min-free-mib",
        dest="min_free_mib",
        type=int,
        default=None if prefix else 0,
        help="require this much free GPU memory on a single NVIDIA GPU; 0 disables"
        + (" (default: 4096 or half the card, whichever is less)" if prefix else " (default 0)"),
    )
    parser.add_argument(
        f"--{prefix}min-free-ram-mib",
        dest="min_free_ram_mib",
        type=int,
        help="require this much available RAM; 0 disables (default: a quarter of the RAM, at most 16384)",
    )
    parser.set_defaults(memory_flag=f"--{prefix}min-free-mib", ram_flag=f"--{prefix}min-free-ram-mib")


def register(commands):
    parser = commands.add_parser("gpu", help="queue a local render command or inspect queue occupancy")
    options(parser)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("job", nargs=argparse.REMAINDER, help="-- COMMAND [ARG ...]")


@contextmanager
def _directory(*, create=True):
    if sys.platform != "linux":
        raise RelayError("unsupported", "Render admission requires Linux.")
    runtime = os.environ.get("PLAYRELAY_GPU_DIR") or os.environ.get("XDG_RUNTIME_DIR")
    root = Path(runtime) if runtime else Path(f"/run/user/{os.getuid()}")
    if not runtime and not root.exists():
        root = Path.home() / ".cache/playrelay"
        if create:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    if not root.is_absolute():
        raise RelayError("unsafe_runtime")
    parent = os.open(root, flags)
    try:
        _private(parent)
        # A PID is only meaningful in its own PID namespace.
        folder = f"playrelay-render-v1-{os.stat('/proc/self/ns/pid').st_ino}"
        try:
            if create:
                os.mkdir(folder, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
        directory = os.open(folder, flags, dir_fd=parent)
        try:
            _private(directory)
            yield directory
        finally:
            os.close(directory)
    finally:
        os.close(parent)


def _private(fd):
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RelayError("unsafe_runtime", "Use a private runtime directory owned by this user.")


@contextmanager
def _locked(directory):
    deadline = time.monotonic() + 2
    while True:
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise RelayError("gpu_busy", "Render queue metadata is busy.") from None
            time.sleep(0.01)
    try:
        yield
    finally:
        fcntl.flock(directory, fcntl.LOCK_UN)


def _started(pid):
    # Field 22, after the parenthesized comm (which can itself contain ')').
    try:
        fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
        return int(fields[19]) if fields[0] not in (b"X", b"Z") else None
    except (FileNotFoundError, ProcessLookupError):
        return None


def _snapshot(directory, *, reap=True):
    waiting, active = [], []
    settling = 0
    # A dup of the lock descriptor shares its directory cursor. Start a new
    # enumeration even if the previous scan reached EOF before a rename.
    scan = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=directory)
    try:
        names = os.listdir(scan)
    finally:
        os.close(scan)
    for name in names:
        row = _ROW.fullmatch(name)
        if not row:
            continue
        if (row[1] in ("x", "r")) != bool(row[4]) or not 1 <= int(row[3]) <= 64:
            raise RelayError("unsafe_runtime")
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            _private(fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise RelayError("unsafe_runtime")
            if row[1] == "x":
                # exec replaces this process. Helpers and descriptor closing in
                # the child cannot extend or shorten a foreground reservation.
                live = _started(row[4]) == int(row[5])
            else:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    live = False
                except BlockingIOError:
                    live = True
                if live and row[4]:
                    live = _started(row[4]) == int(row[5])
            if not live:
                if reap:
                    os.unlink(name, dir_fd=directory)
            elif row[1] == "w":
                waiting.append(name)
            else:
                active.append(int(row[3]))
                if row[1] == "s" or (row[1] == "x" and time.monotonic_ns() - int(row[6]) < 3_000_000_000):
                    settling += 1
        finally:
            os.close(fd)
    return (
        sorted(waiting),
        settling,
        {
            "running": len(active),
            "limit": min(active, default=None),
            "waiting": len(waiting),
        },
    )


def _memory(timeout):
    """Free and total MiB, or None without exactly one NVIDIA device. Raises when the driver fails to answer."""
    try:
        value = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL,
            timeout=timeout,
        )
        free, total = map(int, value.split(b","))
        if 0 <= free <= total:
            return free, total
    except (OSError, ValueError):
        pass
    return None


def _ram():
    """Available and total MiB. Available already counts caches the kernel can drop."""
    fields = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
    return tuple(int(fields[key].split()[0]) // 1024 for key in ("MemAvailable", "MemTotal"))


def _ram_needed(floor, total, settling):
    # A game still loading has not taken its RAM yet, so leave as much again for it. Never ask
    # for more than half, or a small computer could not run a second game at all.
    return min(min(16384, total // 4) * (1 + settling), total // 2) if floor is None else floor


def _wait(directory, name, args, start, unused=lambda: []):
    deadline = start + args.wait
    previous = None
    last_notice = start
    free = None
    refusals = 0
    # Unset means automatic: skip hosts that cannot be read, scale down for small cards.
    automatic = args.min_free_mib is None
    floor = args.min_free_mib or 0
    # Launchers that call this module directly may predate the option.
    ram_floor = getattr(args, "min_free_ram_mib", None)
    while True:
        with _locked(directory):
            queue, settling, state = _snapshot(directory)
            if name not in queue:
                raise RelayError("gpu_busy", "Render reservation lost; no job started.")
            position = queue.index(name) + 1
            limit = min(state["limit"] or args.slots, args.slots)
            now = time.monotonic()
            # A job still starting has not allocated yet. Leave room for it as well.
            needed = floor * (1 + settling) if automatic else floor
            ram, ram_total = _ram()
            ram_needed = _ram_needed(ram_floor, ram_total, settling)
            if position != 1:
                reason = "fifo"
            elif state["running"] >= limit:
                reason = "slots"
            elif ram < ram_needed:
                reason = "ram"
            elif floor and settling and not automatic:
                reason = "settling"
            elif (floor or automatic) and free is None:
                reason = "probe"
            elif free is not None and free < needed:
                reason = "memory" if free < floor else "settling"
            else:
                reason = None
            if not reason and (now < deadline or not args.wait and previous is None):
                admitted = "s" + name[1:]
                os.rename(name, admitted, src_dir_fd=directory, dst_dir_fd=directory)
                return admitted
        if reason == "probe" and (not args.wait or now < deadline):
            # Only the FIFO head can probe. Never hold the mutex during a driver call.
            try:
                reading = _memory(min(5, max(0.2, deadline - now)) if args.wait else 5)
            except subprocess.SubprocessError as exc:
                # A crowded card can take seconds to answer. Keep the place in the queue and ask again.
                # A driver that keeps refusing outright means there is no card to check.
                reading = None
                refusals = 0 if isinstance(exc, subprocess.TimeoutExpired) else refusals + 1
                if not refusals or (not automatic and args.wait and refusals < 5):
                    reason = "unreadable"
            if reason != "unreadable":
                if reading:
                    refusals = 0
                    free, total = reading
                    if automatic:
                        floor = min(4096, total // 2)
                elif automatic:
                    automatic, floor = False, 0
                else:
                    raise RelayError("gpu_unknown", "The memory check requires one readable NVIDIA device.")
                continue
            now = time.monotonic()
        notice = {
            **state,
            "position": position,
            "reason": reason or "deadline",
            "limit": limit,
            "free_mib": free,
            "needed_mib": needed,
            "ram_free_mib": ram,
            "ram_needed_mib": ram_needed,
            "elapsed_s": int(now - start),
            "timeout_s": args.wait,
            "eta_s": None,
        }
        announce = previous != (position, reason) or now - last_notice >= 10
        if (now >= deadline or announce) and (forgotten := unused()):
            # Not this job's to close, but its chat can tell the user what is in the way.
            notice["unused_games"] = forgotten
        if now >= deadline:
            message = "No job started. Retry later or increase the queue wait."
            if reason == "memory":
                message = (
                    f"No job started: {free} MiB of GPU memory is free and {needed} MiB is needed. "
                    f"Stop a game you no longer use, or lower {args.memory_flag}."
                )
            elif reason == "ram":
                message = (
                    f"No job started: {ram} MiB of RAM is free and {ram_needed} MiB is needed. Stop a game you "
                    f"no longer use, or lower {getattr(args, 'ram_flag', '--min-free-ram-mib')}."
                )
            elif reason == "settling":
                message = (
                    "No job started: an earlier launch is still starting and has not taken its GPU memory "
                    f"yet. Retry later, increase the queue wait, or lower {args.memory_flag}."
                )
            elif reason == "unreadable":
                message = "No job started: the graphics card did not answer. Retry later or wait longer."
            raise RelayError("gpu_timeout", message, notice)
        if announce:
            print(json.dumps(notice), file=sys.stderr, flush=True)
            previous = position, reason
            last_notice = now
        time.sleep(min(1 if free is not None or reason == "unreadable" else 0.2, deadline - now))
        free = None


class Slot:
    def __init__(self, directory, name, fd):
        self.directory, self.name, self.fd = directory, name, fd

    def bind(self, pid, *, external=False):
        with _locked(self.directory):
            born = _started(pid)
            if born is None:
                raise RelayError("early_exit")
            mode = "x" if external else "r"
            name = f"{mode}{self.name[1:]}-{pid}-{born}-{time.monotonic_ns()}"
            os.rename(self.name, name, src_dir_fd=self.directory, dst_dir_fd=self.directory)
            self.name = name

    def forget(self):
        # A failed exec leaves the caller alive when embedded as a library.
        with _locked(self.directory):
            os.unlink(self.name, dir_fd=self.directory)


@contextmanager
def reserve(args, unused=lambda: []):
    floors = (args.min_free_mib or 0, getattr(args, "min_free_ram_mib", None) or 0)
    if not (1 <= args.slots <= 64 and 0 <= args.wait <= 86400 and all(0 <= f <= 1048576 for f in floors)):
        raise RelayError(
            "invalid_arguments",
            "Use 1–64 slots, 0–86400 seconds and a nonnegative MiB floor up to 1048576.",
        )
    with _directory() as directory:
        start = time.monotonic()
        fd = None
        try:
            with _locked(directory):
                waiting, _, state = _snapshot(directory)
                if len(waiting) + state["running"] >= 256:
                    raise RelayError("gpu_busy", "Render queue full.")
                order = int(waiting[-1].split("-")[1]) + 1 if waiting else 1
                name = f"w-{order:020}-{secrets.token_hex(12)}-{args.slots}"
                fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600, dir_fd=directory)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield Slot(directory, _wait(directory, name, args, start, unused), fd)
        finally:
            if fd is not None:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)


def status():
    try:
        with _directory(create=False) as directory, _locked(directory):
            return _snapshot(directory, reap=False)[2]
    except FileNotFoundError:
        return {"running": 0, "waiting": 0, "limit": None}


def run(args, environment=lambda owner: {}, unused=lambda: []):
    if args.status and not args.job:
        print(json.dumps(status()))
        return 0
    if args.status or len(args.job) < 2 or args.job[0] != "--":
        raise RelayError("invalid_arguments", "Use gpu --status or gpu [options] -- COMMAND ...")
    with reserve(args, unused) as slot:
        # Asked after the queue, because the answer can change during a long wait. It can take a while,
        # so the job counts as starting until then.
        os.environ.update(environment(os.getpid()))
        slot.bind(os.getpid(), external=True)
        try:
            os.execvp(args.job[1], args.job[1:])
        finally:
            slot.forget()
