"""Local, read-only diagnostics. Never forward a log line or an adapter-supplied label."""

import json
import os
import re
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from playrelay.client import Client, RelayError
from protocol.operations import MAX_CURSOR

_NEXT = {
    "fatal": "Inspect the first crash in the original log and reproduce with the same build.",
    "error": "Check the first error at the recorded byte offset before following later warnings.",
    "launch_failed": "Check build and game exit status, then inspect the first log error.",
    "no_game": "Check that an adapter attached to the broker and that the inspector can observe it.",
    "probe_failed": "Check the failing read operation, broker availability and adapter response schema.",
    "log_unavailable": "Check that the local game log exists and is a readable regular file.",
    "detached": "Check game exit or travel. Compare only samples from the same attachment.",
    "render_budget": "Check GPU memory, texture streaming and shadow budgets at the same camera and resolution.",
    "frame_hitch": "Trace the game and render threads around this sample. Compare controller time separately.",
    "controller_spike": "Profile the controller tick, active path searches and input dispatch.",
    "video_stalled": "Compare consecutive producer, delivery and station counters at the first quiet stage.",
    "video_failure": "Check video readback, encoding and media transport under the same viewer load.",
    "failed": "Repeat the preceding action from the recorded state and check the completion event.",
    "blocked": "Retry the approach from this position; check collision and navigation reachability.",
    "refused": "Check the reason, route, menu and target range at this cursor before repeating the action.",
    "input_expired": "Check human input refresh intervals and transport stalls before retrying.",
    "history_lost": "Repeat with recording enabled before play; the event history has a gap.",
    "log_hitch": "Capture a frame trace around this log offset; compare loading, shaders and game-thread work.",
    "counter_hitch": "Compare the game hitch counter with a frame trace over the same interval.",
    "game_warning": "Inspect game diagnostics near this event cursor, then repeat the previous interaction.",
    "warning": "Review the original warning locally at the recorded byte offset.",
}

_KINDS = (
    "started approaching arrived opened collected activated gate_opened round_started cancelled "
    "handoff menu restarted input_expired refused blocked failed error warning timeout stuck "
    "unreachable"
).split()
_REASONS = (
    "out_of_range unknown_target unknown_action no_progress route_blocked target_lost out_of_view "
    "input_blocked menu_open stale_lease interrupted already_open timeout unreachable"
).split()


def _object(value):
    return value if isinstance(value, dict) else {}


def _enum(value, choices):
    return value if value in choices else "other"


def _cursor(value):
    if type(value) is not int or not 0 <= value <= MAX_CURSOR:
        raise RelayError("invalid_response")
    return value


def _numbers(source, names, minimum=0):
    out = {}
    for key in names:
        value = _object(source).get(key)
        if type(value) in (int, float) and minimum <= value <= MAX_CURSOR:
            out[key] = round(value, 3)
    return out


_COUNTERS = (
    "seed speed revision pending_assets world_tick input_ticks stalled nav_paths nav_turns "
    "draw_calls triangles actors entities memory_mb gpu_ms fps hitches"
).split()


class _Report:
    def __init__(self):
        self.started = time.monotonic()
        self.cursor = 0
        self.targets = {}
        self.findings = {}
        self.data = {"findings": self.findings}

    def elapsed(self):
        return int((time.monotonic() - self.started) * 1000)

    def flag(self, code, **where):
        if self.data.get("samples"):
            where = {"observed": self.data["samples"][-1], **where}
        if code not in self.findings:
            self.findings[code] = {"count": 0, "first": where, "next": _NEXT[code]}
        item = self.findings[code]
        item["count"] += 1
        item["last"] = where

    def summary(self):
        priority = next((code for code in _NEXT if code in self.findings), None)
        return {**self.data, "priority": priority}

    def observe(self, view):
        tick, seq = _cursor(view.get("tick")), _cursor(view.get("seq"))
        self.targets.clear()
        entities = view.get("entities")
        if isinstance(entities, list):
            for index, entity in enumerate(entities[:256]):
                name = _object(entity).get("id")
                if isinstance(name, str) and 0 < len(name) <= 64:
                    geometry = _numbers(entity, ("distance", "reach"))
                    if type(entity.get("in_range")) is bool:
                        geometry["in_range"] = entity["in_range"]
                    self.targets[name] = index, geometry
        sample = {
            "ms": self.elapsed(),
            "tick": tick,
            "seq": seq,
            "attachment": self.data.get("attachments", 1),
            "driver": _enum(view.get("driver"), ("human", "agent", "local")),
            "position": _numbers(view.get("self"), "xyz", -MAX_CURSOR),
            "goal": bool(view.get("goal")),
            "menu": _object(view.get("ui")).get("menu") is True,
        }
        goal = view.get("goal")
        if isinstance(goal, str) and goal in self.targets:
            sample["goal_index"] = self.targets[goal][0]
        samples = self.data.setdefault("samples", [])
        samples.append(sample)
        del samples[:-16]
        self.data.setdefault("start", sample)
        self.data["observations"] = self.data.get("observations", 0) + 1

    def events(self, page):
        rows = page.get("events")
        seq = _cursor(page.get("seq"))
        lost = page.get("lost")
        if not isinstance(rows, list) or len(rows) > 512 or type(lost) is not bool:
            raise RelayError("invalid_response")
        before = seq - len(rows)
        if seq < self.data["samples"][-1]["seq"]:
            raise RelayError("invalid_response")
        if before < self.cursor or (not lost and before != self.cursor):
            raise RelayError("invalid_response")
        # Validate a complete page before committing any event or advancing the cursor.
        safe = []
        for expected, row in enumerate(rows, before + 1):
            if _cursor(_object(row).get("seq")) != expected or not isinstance(row.get("kind"), str):
                raise RelayError("invalid_response")
            data = _object(row.get("data"))
            event = {"tick": _cursor(row.get("tick")), "seq": expected, "kind": _enum(row["kind"], _KINDS)}
            event["attachment"] = self.data["samples"][-1]["attachment"]
            target = row.get("target", data.get("target"))
            if isinstance(target, str) and target in self.targets:
                event["target_index"], geometry = self.targets[target]
                if geometry:
                    event["observed_target"] = geometry
            for key, choices in (
                ("reason", _REASONS),
                ("route", ("pawn", "ui", "map", "courier", "world")),
            ):
                if key in row or key in data:
                    event[key] = _enum(row.get(key, data.get(key)), choices)
            safe.append(event)
        if lost:
            self.flag("history_lost", after=self.cursor, missing=before - self.cursor)
        for event in safe:
            kind = event["kind"]
            if kind in ("refused", "failed", "blocked", "input_expired"):
                self.flag(kind, **event)
            elif kind == "unreachable":
                self.flag("blocked", **event)
            elif kind in ("error", "timeout", "stuck"):
                self.flag("failed", **event)
            elif kind == "warning":
                self.flag("game_warning", **event)
        events = self.data.setdefault("events", [])
        events.extend(safe)
        del events[:-48]
        self.data["event_count"] = self.data.get("event_count", 0) + len(safe)
        self.cursor = seq

    def inspect(self, value):
        counters = _numbers(value, _COUNTERS) | _numbers(value.get("counters"), _COUNTERS)
        last = self.data.get("counters", {}).get("hitches")
        if last is not None and counters.get("hitches", 0) > last:
            self.flag("counter_hitch", increase=counters["hitches"] - last)
        self.data["counters"] = counters

    def profile(self, value):
        previous = self.data.get("profile", {})
        current = _numbers(value, ("tick", "samples"))
        if _cursor(current.get("samples")):
            for name in ("frame_ms", "controller_us"):
                window = _numbers(value.get(name), ("p50", "p95", "max"))
                if len(window) != 3 or not window["p50"] <= window["p95"] <= window["max"]:
                    raise RelayError("invalid_response")
                current[name] = window
        peak = self.data.setdefault("peak", {})
        for name, threshold, code in (
            ("frame_ms", 50, "frame_hitch"),
            ("controller_us", 5000, "controller_spike"),
        ):
            if name not in current:
                continue
            window = current[name]
            peak[name] = max(peak.get(name, 0), window["max"])
            if previous.get(name, {}).get("max", 0) < threshold <= window["max"]:
                self.flag(code, **window)
        video = _numbers(
            value.get("video"),
            (
                "presented throttled unsupported submitted pending peak_pending stalled oldest_pending_ms full "
                "reserve discarded expired_gpu copy_errors copied readback_ms superseded expired_queue "
                "expired_encode expired_send oversize oversize_drops fallback encode_errors encoded encode_ms "
                "capture_age_ms slow_exchanges exchange_ms acknowledged connect_errors exchange_errors "
                "failures target_fps target_quality quality"
            ).split(),
        )
        if video:
            current["video"] = video
            if video.get("failures", 0) > previous.get("video", {}).get("failures", 0):
                self.flag("video_failure", **video)
        delivery = _numbers(
            value.get("delivery"), ("age_ms", "connections", "idle_closes", "number", "served", "expired")
        )
        if delivery:
            current["delivery"] = delivery
            old = previous.get("delivery", {})
            if delivery.get("age_ms", 0) >= 2000 > old.get("age_ms", 0):
                # This is the first non-advancing counter, not a causal diagnosis.
                stage = "delivery"
                for key, label in (
                    ("presented", "present"),
                    ("copied", "readback"),
                    ("encoded", "encoder"),
                    ("acknowledged", "socket"),
                ):
                    if key not in previous.get("video", {}) or key not in video:
                        stage = "unknown"
                        break
                    if previous["video"][key] == video[key]:
                        stage = label
                        break
                self.flag("video_stalled", stage=stage, **delivery)
        self.data["profile"] = current


_FATAL = re.compile(
    rb"\b(fatal|panic(?:ked)?|assertion failed|segmentation fault|out of (?:video )?memory)\b"
)
_RENDER = re.compile(rb"render|gpu|video memory|vram|texture|streaming pool|shadow map|rhi")
_BUDGET = re.compile(
    rb"over.{0,48}budget|budget.{0,48}exceed|exceed.{0,48}budget|memory.{0,20}exhaust|pool overflow"
    rb"|rendertargetpoolmin exceeded"
)
_HITCH = re.compile(rb"\bhitch(?:es|ing|ed)?\b(?! detection)|long frame")
_ZERO_COUNT = re.compile(rb"\b0\s+(?:warning|error)\(s\)")
_ERROR = re.compile(rb"\berror\b|ensure condition failed")
_WARNING = re.compile(rb"\bwarn(?:ing)?\b")


def _classify(line):
    line = _ZERO_COUNT.sub(b"", line.lower())
    if _FATAL.search(line):
        return "fatal"
    if _RENDER.search(line) and _BUDGET.search(line):
        return "render_budget"
    if b"logtemp: error " in line and b": ue::unifiederrortest::" in line:
        return None
    if _ERROR.search(line):
        return "error"
    if _HITCH.search(line):
        return "log_hitch"
    if _WARNING.search(line):
        return "warning"
    return None


@contextmanager
def _regular(path, error):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY)
    except OSError:
        raise RelayError(error) from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise RelayError(error)
        with os.fdopen(fd, "rb", closefd=False) as file:
            yield file, info
    finally:
        os.close(fd)


class _Tail:
    """Keep a byte cursor, never a copy of the raw log in the report."""

    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.identity = None
        self.stats = {"skipped_bytes": 0, "long_lines": 0, "generation": 0}

    def read(self, report, *, final=False):
        report.data["log"] = self.stats
        with _regular(self.path, "invalid_log") as (file, info):
            key = info.st_dev, info.st_ino
            if self.identity not in (None, key) or info.st_size < self.offset:
                self.offset = 0
                self.stats["generation"] += 1
            self.identity = key
            start = max(self.offset, info.st_size - 1024 * 1024)
            file.seek(start)
            chunk = file.read(info.st_size - start)
        # Skip a torn first line and defer any uncommitted last line until the next poll.
        rows = chunk.rsplit(b"\n", 8192)
        if start > self.offset or len(rows) > 8192:
            start += min(len(chunk), len(rows.pop(0)) + 1)
        self.stats["skipped_bytes"] += start - self.offset
        self.offset = start
        if not final and rows:
            rows.pop()
        for line in rows:
            if len(line) > 4096:
                self.stats["long_lines"] += 1
            if code := _classify(line[:4096]):
                report.flag(code, byte=self.offset, generation=self.stats["generation"])
            self.offset += len(line) + 1
        self.stats["offset"] = self.offset = min(self.offset, info.st_size)


def scan(log: Path) -> dict:
    """Classify the last bounded window of a local log, without a broker."""
    report = _Report()
    _Tail(log).read(report, final=True)
    return report.summary()


_PROBE_ERRORS = (
    "timeout game_timeout unavailable invalid_cursor invalid_response unsupported forbidden busy "
    "unauthorized"
).split()


class _Session:
    def __init__(self, client, report, stop):
        self.stop = stop
        self.client = client
        self.report = report
        self.capabilities = None
        self.op = "describe"

    def read(self, op, **args):
        if self.stop.is_set():
            raise InterruptedError
        self.op = op
        return self.client.call(op, **args)

    def attach(self):
        description = self.read("describe")
        caps = description.get("capabilities")
        if not isinstance(caps, list):
            raise RelayError("invalid_response")
        self.capabilities = [name for name in ("profile", "inspect", "events") if name in caps]
        engine = description.get("engine")
        data = self.report.data
        data["capabilities"] = self.capabilities
        data["attachments"] = data.get("attachments", 0) + 1
        data["engine"] = "other"
        if isinstance(engine, str) and (
            match := re.match(r"(Unreal|Godot|Bevy) [0-9]{1,3}(?:\.[0-9]{1,3}){1,2}\b", engine)
        ):
            data["engine"] = match.group()
        data.pop("rate", None)
        self.inspect_enabled = "inspect" in self.capabilities or "profile" in self.capabilities
        data.update(_numbers(description, ("rate",)))
        self.report.cursor = 0
        data.pop("profile", None)
        data.pop("counters", None)

    def poll(self):
        report = self.report
        try:
            if self.capabilities is None:
                self.attach()
            view = self.read("observe")
            report.observe(view)
            if view["seq"] < report.cursor:
                raise RelayError("invalid_cursor")
            if "events" in self.capabilities and view["seq"] > report.cursor:
                page = self.read("events", after=report.cursor)
                report.events(page)
                if page["lost"]:
                    report.observe(self.read("observe"))
            # The stock Unreal adapter advertises profile, not inspect, to inspectors.
            if self.inspect_enabled:
                try:
                    report.inspect(self.read("inspect"))
                except RelayError as exc:
                    if exc.code != "unsupported":
                        raise
                    self.inspect_enabled = False
            if "profile" in self.capabilities:
                report.profile(self.read("profile"))
        except InterruptedError:
            return
        except RelayError as exc:
            if exc.code in ("disconnected", "no_game", "invalid_cursor", "unavailable"):
                if self.capabilities is not None:
                    report.flag("detached", op=self.op)
                self.capabilities = None
            if exc.code not in ("disconnected", "no_game"):
                report.flag("probe_failed", op=self.op, reason=_enum(exc.code, _PROBE_ERRORS))


def _save(fd, path, result):
    # Keep one exclusive inode. A renamed file or a swapped symlink can never redirect a write.
    raw = json.dumps(result, separators=(",", ":"), allow_nan=False).encode()
    info = os.fstat(fd)
    try:
        match = os.path.samestat(info, path.lstat())
    except OSError:
        match = False
    if not match or info.st_nlink != 1 or info.st_mode & 0o077 or info.st_size > 65536:
        raise RelayError("diagnostics_replaced")
    raw = raw.ljust(info.st_size - 1) + b"\n"
    if len(raw) > 65536 or os.pwrite(fd, raw, 0) != len(raw):
        raise RelayError("diagnostics_write_failed")


@contextmanager
def record(ticket: Path, output: Path, log: Path | None = None):
    """Record during a foreground launch. The yielded summary is ready after context exit."""
    with _regular(ticket, "invalid_ticket") as (file, info):
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise RelayError("invalid_ticket", "Use your private inspector ticket.")
        client = Client(file)
        if client.role != "inspector":
            raise RelayError("forbidden", "Use an inspector ticket.")
    report = _Report()
    report.data.update(finished=False, observations=0, events=[], event_count=0, samples=[])
    stop = threading.Event()
    session = _Session(client, report, stop)
    tail = _Tail(log) if log is not None else None
    if tail:
        tail.read(report)
    try:
        fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise RelayError("diagnostics_exists", "Choose a new private report file.") from None
    result = {}

    def snapshot(final=False):
        if tail:
            try:
                tail.read(report, final=final)
            except (RelayError, OSError):
                report.flag("log_unavailable")
        summary = dict(report.summary(), finished=final, elapsed_ms=report.elapsed())
        _save(fd, output, summary)
        if final:
            result.update(summary)

    def watch():
        while not stop.is_set():
            session.poll()
            snapshot()
            stop.wait(0.3 if session.capabilities is not None else 0.05)

    try:
        snapshot()
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(watch)
            failed = False
            try:
                yield result
            except Exception:
                failed = True
                raise
            finally:
                stop.set()
                try:
                    worker.result()
                    if failed:
                        report.flag("launch_failed")
                    if not report.data["observations"]:
                        report.flag("no_game")
                    snapshot(final=True)
                except (RelayError, OSError):
                    if not failed:
                        raise
    finally:
        os.close(fd)


def monitor(ticket: Path, output: Path, *, seconds: int, log: Path | None = None) -> dict:
    """Watch an existing broker without starting, steering or stopping the game."""
    if type(seconds) is not int or not 1 <= seconds <= 3600:
        raise RelayError("invalid_arguments", "Choose 1 to 3600 seconds.")
    with record(ticket, output, log) as summary:
        time.sleep(seconds)
    return summary
