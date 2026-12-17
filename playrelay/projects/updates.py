"""One locked adapter transition, committed only when the running game proves readiness."""

import ctypes
import os
import secrets
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path

from playrelay.projects.catalog import encoded, identify, installed, record, validate, verify
from playrelay.projects.engines import document
from playrelay.projects.files import META, _checked, _replace
from playrelay.version import RELEASE
from playrelay.wire import RelayError

STATE = META.parent / ".sync"
PENDING = STATE / "pending.json"
PREVIOUS = STATE / "previous.json"
IGNORE = STATE / ".gitignore"
MAX_STATE = 8 * 1024 * 1024


def _read(project, name):
    path = _checked(project.root, name)
    if not path.exists():
        return None
    if path.stat().st_size > MAX_STATE:
        raise RelayError("conflict", "Unexpected adapter or recovery file size.")
    return path.read_bytes()


def _sync_dir(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _publish(source, destination):
    # Linux RENAME_NOREPLACE publishes a complete file in one syscall. Linking
    # then unlinking would strand a forbidden two-link file on interruption.
    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, "renameat2"):
        raise RelayError("unsupported", "Adapter sync requires Linux renameat2.")
    at_fdcwd = -100
    no_replace = 1
    if libc.renameat2(at_fdcwd, os.fsencode(source), at_fdcwd, os.fsencode(destination), no_replace):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def _write(project, name, old, new):
    path = _checked(project.root, name)
    if _read(project, name) != old:
        raise RelayError("conflict", f"File changed during synchronization: {name}")
    if new is None:
        path.unlink()
    elif old is not None:
        _replace(path, old, new)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
            tmp = Path(file.name)
            try:
                file.write(new)
                file.flush()
                os.fsync(file.fileno())
                file.close()
                _publish(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
    _sync_dir(path.parent)


def _snapshot(config, release, files):
    return {"config": config, "release": release, "files": {str(k): v.decode() for k, v in files.items()}}


def _unpack(project, snapshot):
    # Verify both the exact set of names and all bytes against the installed catalog
    # before deriving even a single filesystem operation from a journal.
    if not isinstance(snapshot, dict) or snapshot.keys() != {"config", "release", "files"}:
        raise RelayError("invalid_history")
    config, release, data = snapshot["config"], snapshot["release"], snapshot["files"]
    if (
        not isinstance(config, dict)
        or not isinstance(data, dict)
        or not all(isinstance(v, str) for v in data.values())
    ):
        raise RelayError("invalid_history")
    if config.get("version") == 1:
        legacy = {
            "version": 1,
            "engine": project.engine,
            "descriptor": project.file.name,
            "mode": "auto",
            "example": None,
        }
        if type(config["version"]) is not int or config != legacy:
            raise RelayError("invalid_history")
    else:
        validate(project, config)
        if config["release"] != release:
            raise RelayError("invalid_history")
    try:
        files = {Path(k): v.encode() for k, v in data.items()}
    except UnicodeError:
        raise RelayError("invalid_history") from None
    if len(files) != len(data) or any(str(Path(k)) != k for k in data):
        raise RelayError("invalid_history")
    verify(project, release, files)
    return config, release, files


def _ownership(config):
    return config["mode"], config.get("adopted_from")


def _history(project, raw):
    journal = document(raw)
    if journal.keys() != {"before", "after", "original"} or not isinstance(journal["original"], str):
        raise RelayError("invalid_history")
    before = _unpack(project, journal["before"])
    after = _unpack(project, journal["after"])
    if _ownership(before[0]) != _ownership(after[0]) or after[0]["version"] != 2:
        raise RelayError("invalid_history")
    try:
        original = journal["original"].encode()
    except UnicodeError:
        raise RelayError("invalid_history") from None
    if encoded(document(original)) != encoded(before[0]):
        raise RelayError("invalid_history")
    return before, after, original


def _changes(before, after, original):
    old, new = before[2], after[2]
    delta = {
        k: (old.get(k), new.get(k)) for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)
    }
    if before[0] != after[0]:
        delta[META] = (original, encoded(after[0]))
    return delta


def recover(project, dry_run=False):
    raw = _read(project, PENDING)
    if raw is None:
        return
    if dry_run:
        raise RelayError("recovery_required", "Interrupted sync. Run playrelay sync before previewing.")
    before, after, original = _history(project, raw)
    delta = _changes(before, after, original)
    restore = []
    for name, (old, new) in delta.items():
        existing = _read(project, name)
        if existing == new:
            restore.append((name, new, old))
        elif existing != old:
            raise RelayError(
                "recovery_conflict", f"Preserving concurrent edit to {name}. Review the pending sync."
            )
    for change in restore:
        _write(project, *change)
    _write(project, PENDING, raw, None)


def _previous(project):
    path = _checked(project.root, PREVIOUS)
    if not path.exists():
        return None
    try:
        raw = _read(project, PREVIOUS)
        _history(project, raw)
        return raw
    except RelayError:
        _publish(path, path.with_name(f"saved-{secrets.token_hex(8)}.json"))
        _sync_dir(path.parent)
        return None


def remove_history(project):
    raw = _previous(project)
    if raw is not None:
        _write(project, PREVIOUS, raw, None)
    if _read(project, IGNORE) == b"*\n" and not any((project.root / STATE).glob("saved-*")):
        _write(project, IGNORE, b"*\n", None)
        with suppress(OSError):
            (project.root / STATE).rmdir()
            (project.root / META.parent).rmdir()


def _target(project, before, action):
    config, release, files = before
    policy = config.get("policy", "follow")
    if action == "rollback":
        history = _read(project, PREVIOUS)
        if not history:
            raise RelayError("no_rollback")
        prior, successor, _ = _history(project, history)
        if successor[1] != release or _ownership(successor[0]) != _ownership(config):
            raise RelayError("invalid_history")
        _, release, files = prior
        policy = "pinned"
    elif action == "pin":
        policy = "pinned"
    elif policy == "follow" or action == "follow":
        if tuple(map(int, release.split("."))) > tuple(map(int, RELEASE.split("."))):
            raise RelayError("unsupported_release", "Refusing to downgrade the project.")
        release, files, policy = RELEASE, installed(project), "follow"
    return record(project, config["mode"], release, policy, config.get("adopted_from")), release, files


@contextmanager
def transition(project, config, *, action="sync", dry_run=False, no_build=False, on_failure=None):
    if config["mode"] == "custom":
        yield {"policy": "manual", "release": None, "changes": [], "framework": RELEASE}
        return
    before = (config, *identify(project, config))
    after = _target(project, before, action)
    original = _read(project, META)
    if not original or document(original) != config:
        raise RelayError("conflict")
    delta = _changes(before, after, original)
    report = {
        "policy": after[0]["policy"],
        "release": after[1],
        "previous": before[1],
        "framework": RELEASE,
        "changes": list(map(str, delta)),
    }
    if no_build and after[1] != RELEASE:
        raise RelayError(
            "rebuild_required",
            "Legacy adapters cannot attest to a prebuilt version. Rebuild the pinned adapter.",
        )
    if no_build and delta:
        raise RelayError("rebuild_required", "Launch without --no-build to synchronize and rebuild.")
    if not delta or dry_run:
        yield report
        return
    for name, (old, _) in delta.items():
        if _read(project, name) != old:
            raise RelayError("conflict", f"File changed during preflight: {name}")
    if _read(project, IGNORE) is None:
        _write(project, IGNORE, None, b"*\n")
    if _read(project, IGNORE) != b"*\n":
        raise RelayError("conflict")
    previous = _previous(project) if before[1] != after[1] else None
    raw = encoded({"before": _snapshot(*before), "after": _snapshot(*after), "original": original.decode()})
    _history(project, raw)
    if len(raw) > MAX_STATE:
        raise RelayError("too_large")
    _write(project, PENDING, None, raw)
    try:
        for name, (old, new) in delta.items():
            _write(project, name, old, new)
        yield report
        if _read(project, META) != encoded(after[0]) or identify(project, after[0])[0] != after[1]:
            raise RelayError("conflict")
        if _read(project, PENDING) != raw or (
            before[1] != after[1] and _read(project, PREVIOUS) != previous
        ):
            raise RelayError("conflict", "Recovery files changed during sync.")
        if before[1] != after[1]:
            os.replace(project.root / PENDING, project.root / PREVIOUS)
            _sync_dir(project.root / STATE)
        else:
            _write(project, PENDING, raw, None)
    except BaseException:
        if on_failure is not None:
            on_failure()
        recover(project)
        raise
