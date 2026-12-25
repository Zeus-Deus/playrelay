"""Reach Unreal's shared cache on a computer without IPv6.

Unreal looks for its cache server at [::1] only and stops with a fatal error when that address is
gone. Some VPNs switch IPv6 off, even inside the computer. The same server also listens on IPv4.
"""

import http.client
import json
import os
import shlex
import socket
import subprocess
import time
from pathlib import Path

# Slower, but the game starts. Unreal still installs its cache server for the next time.
_MEMORY = ["-DDC-ForceMemoryCache"]


def _has_ipv6():
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
            probe.bind(("::1", 0))
        return True
    except OSError:
        return False


def _ready(port):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/health/ready")
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def environment(owner):
    """The same switches for a queued job that may start Unreal itself, even from its own script."""
    extra = flags(owner)
    if not extra:
        return {}
    return {"UE_CmdLineArgs": " ".join(filter(None, [os.environ.get("UE_CmdLineArgs"), *extra]))}


def flags(owner, patience=30):
    """Extra switches for one game. A server that stops with its users stays up for process `owner`."""
    if _has_ipv6() or os.environ.get("PLAYRELAY_UNREAL_CACHE") == "unchanged":
        return []
    install = Path.home() / ".config/Epic/UnrealEngine/Common/Zen/Install"
    try:
        # Unreal's own record of how it starts the server. Another command would mean another cache.
        context = json.loads((install / "zenserver.runcontext").read_bytes())
        arguments = shlex.split(context["CommandlineArguments"])
        port = int(arguments[arguments.index("--port") + 1])
        # A server without owners stays up for good. Giving it one would end it with this game.
        if context.get("LimitProcessLifetime"):
            arguments += ["--owner-pid", str(owner)]
        # With a server already running, this only adds the owner to it and exits.
        subprocess.Popen(
            [context["Executable"], *arguments],
            cwd=install,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        return _MEMORY
    deadline = time.monotonic() + patience
    while time.monotonic() < deadline:
        if _ready(port):
            return [f"-NoZenAutoLaunch=127.0.0.1:{port}"]
        time.sleep(0.1)
    return _MEMORY
