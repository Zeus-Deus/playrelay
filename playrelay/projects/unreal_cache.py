"""Reach Unreal's shared cache on a computer without IPv6.

Unreal looks for its cache server at [::1] only and stops with a fatal error when that address is
gone. Some VPNs switch IPv6 off, even inside the computer. The same server also listens on IPv4.
"""

import http.client
import json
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


def flags(owner, patience=30):
    """Extra switches for one game. The server stays up at least as long as process `owner`."""
    if _has_ipv6():
        return []
    install = Path.home() / ".config/Epic/UnrealEngine/Common/Zen/Install"
    try:
        # Unreal's own record of how it starts the server. Another command would mean another cache.
        context = json.loads((install / "zenserver.runcontext").read_text("utf-8-sig"))
        arguments = shlex.split(context["CommandlineArguments"])
        port = int(arguments[arguments.index("--port") + 1])
        # With a server already running, this only adds the owner to it and exits.
        subprocess.Popen(
            [install / "zenserver", *arguments, "--owner-pid", str(owner)],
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
