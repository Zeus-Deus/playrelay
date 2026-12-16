"""Confine setup and update writes to regular files beneath the locked project."""

import os
import stat
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path

from playrelay.wire import RelayError

META = Path(".playrelay/project.json")
ORIGINAL = Path(".playrelay/original")


def _checked(root, name):
    if name.is_absolute() or ".." in name.parts or not name.parts:
        raise RelayError("conflict")
    path = root
    for part in name.parts:
        path = path / part
        if path.is_symlink() or (
            path.exists() and not (path.is_file() if path == root / name else path.is_dir())
        ):
            raise RelayError("conflict", "A project path is linked or has the wrong type.")
    if path.exists() and path.stat().st_nlink != 1:
        raise RelayError("conflict", "Refusing to edit a hard-linked file.")
    return path


@contextmanager
def exclusive(project):
    import fcntl

    handle = os.open(project.root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RelayError("busy", "This project is already in use by PlayRelay.") from None
        try:
            yield handle
        finally:
            # The launch stack has reaped the game and build. A compiler helper
            # may still hold a duplicate; on abrupt launcher death no unlock runs.
            fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        os.close(handle)


def _replace(path, before, after):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(after)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            if path.is_symlink() or path.read_bytes() != before:
                raise RelayError("conflict", "Descriptor changed during setup.")
            tmp.chmod(stat.S_IMODE(path.stat().st_mode) & 0o777)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _apply(root, additions, descriptor, before, after, undo):
    # The descriptor is the last commit point on install. Undo never deletes a whole tree.
    created = []
    directories = set()
    try:
        if not undo:
            for name, data in additions.items():
                path = _checked(root, name)
                for parent in reversed(path.relative_to(root).parents):
                    folder = root / parent
                    if not folder.exists():
                        folder.mkdir()
                        directories.add(folder)
                with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
                    created.append(path)
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
        if before != after:
            _replace(descriptor, before, after)
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise
    finally:
        for path in sorted(directories, key=lambda p: len(p.parts), reverse=True):
            with suppress(OSError):
                path.rmdir()
    if undo:
        for name in additions:
            path = _checked(root, name)
            path.unlink()
            for parent in path.parents:
                if parent == root or parent in (root / "Plugins", root / "addons"):
                    break
                with suppress(OSError):
                    parent.rmdir()
