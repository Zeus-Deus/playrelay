"""Lend one loopback port to the owner's own Tailscale devices while a station runs.

The mapping belongs to a foreground `tailscale serve` child. It ends with that child and
never edits, replaces or outlives other mappings on this computer.
"""

import json
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unicodedata

from playrelay.child import bound
from playrelay.wire import RelayError

# A computer's first link waits for its certificate. Later ones take well under a second.
_MAPPING_S = 60
_RETRY_S = 1
_SETTLED_S = 3
_PORTS = 5
_ROOT = "/playrelay"


def _unavailable(reason):
    return RelayError("share_unavailable", reason)


def _account():
    """This computer's tailnet name, addresses and owner, or the reason there is no link."""
    try:
        report = subprocess.run(
            ["tailscale", "status", "--json"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5
        )
        value = json.loads(report.stdout)
        if value["BackendState"] != "Running":
            raise _unavailable("Tailscale is stopped.")
        node = value["Self"]
        name, addresses = node["DNSName"].rstrip("."), node["TailscaleIPs"]
        if name not in (value.get("CertDomains") or ()):
            raise _unavailable("Turn on MagicDNS and HTTPS certificates in the Tailscale admin console.")
        if node.get("Tags"):
            raise _unavailable("This computer is tagged, so Tailscale cannot tell which visitor owns it.")
        owner = value["User"].get(str(node["UserID"]), {}).get("LoginName")
        if not isinstance(owner, str) or not owner or not owner.isascii():
            raise _unavailable("Tailscale did not report a usable owner account.")
        return name, addresses[0], owner
    except FileNotFoundError:
        raise _unavailable("Tailscale is not installed.") from None
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, LookupError, AttributeError):
        raise _unavailable("Tailscale did not report a usable status.") from None


def _path(game):
    """A readable address: /playrelay/ and then the game, so a link says what it belongs to."""
    plain = unicodedata.normalize("NFKD", game or "").encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:40].strip("-")
    return f"{_ROOT}/{slug}/" if slug else f"{_ROOT}/"


def links():
    """PlayRelay's own links on this computer, without the private part that opens them."""
    try:
        report = subprocess.run(
            ["tailscale", "serve", "status", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
        )
        sites = json.loads(report.stdout).get("Foreground") or {}
        return [
            {
                "game": path[len(_ROOT) + 1 :].strip("/") or None,
                "address": f"https://{host}{path.rstrip('/')}/",
            }
            for site in sites.values()
            for host, web in (site.get("Web") or {}).items()
            for path in web.get("Handlers") or ()
            if path == _ROOT or path.startswith(_ROOT + "/")
        ]
    except FileNotFoundError:
        return []
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        raise _unavailable("Tailscale did not list its links. Is it running?") from None


def _handshake(connection, name):
    with ssl.create_default_context().wrap_socket(connection, server_hostname=name):
        pass


class Share:
    def __init__(self, port, game=None):
        self.target = port
        self.path = _path(game)
        self.host = self.owner = ""
        self._child: subprocess.Popen | None = None
        self._output = None
        self._retry = self._wait = 0.0
        self._lost = False

    def __enter__(self):
        name, self._address, self.owner = _account()
        # Prefer the station's own number, so a fixed --port gives a familiar link.
        for port in (self.target, *(49152 + secrets.randbelow(16384) for _ in range(_PORTS))):
            if self._occupied(port):
                continue
            self._port = port
            try:
                if self._open(name):
                    self.host = f"{name}:{port}"
                    return self
            except BaseException:
                self._stop()
                raise
            self._stop()
        raise _unavailable("No free Tailscale port was found.")

    def __exit__(self, *_):
        self._stop()

    def _occupied(self, port):
        # Tailscale would take this port away from a program already serving it here.
        try:
            socket.create_connection((self._address, port), timeout=1).close()
        except OSError:
            return False
        return True

    def _start(self):
        self._began = time.monotonic()
        self._output = tempfile.TemporaryFile()
        self._child = subprocess.Popen(
            bound(
                [
                    "tailscale",
                    "serve",
                    "--yes",
                    f"--https={self._port}",
                    f"--set-path={self.path.rstrip('/')}",
                    f"http://127.0.0.1:{self.target}",
                ]
            ),
            stdin=subprocess.DEVNULL,
            stdout=self._output,
            stderr=subprocess.STDOUT,
        )
        return self._child

    def _open(self, name):
        """True once a verified certificate answers, False if another program has the port."""
        child = self._start()
        started = time.monotonic()
        told = False
        while (left := started + _MAPPING_S - time.monotonic()) > 0:
            if child.poll() is not None:
                self._output.seek(0)
                said = self._output.read(4096).lower()
                if b"already exists" in said:
                    return False
                if b"denied" in said:
                    raise _unavailable("Run `sudo tailscale set --operator=$USER` once to allow links.")
                raise _unavailable("Tailscale refused to share this port.")
            try:
                _handshake(socket.create_connection((self._address, self._port), timeout=left), name)
                return child.poll() is None
            except OSError:
                time.sleep(0.1)
            if not told and time.monotonic() - started > 3:
                told = True
                print("Preparing this computer's first link. This can take a minute.", file=sys.stderr)
        raise _unavailable("Tailscale did not open the link in time.")

    def tend(self):
        """Bring a lost mapping back on the same address. Never waits."""
        now = time.monotonic()
        if self._child is not None and self._child.poll() is None:
            if now - self._retry > 60:
                self._wait = 0.0
            if self._lost and now - self._began > _SETTLED_S:
                self._lost = False
                print("The Tailscale link is back.", file=sys.stderr, flush=True)
            return
        if not self._lost:
            self._lost = True
            print("The Tailscale link was lost. Restoring it.", file=sys.stderr, flush=True)
        if now >= self._retry:
            self._wait = min(30, self._wait * 2 or _RETRY_S)
            self._retry = now + self._wait
            self._stop()
            self._start()

    def _stop(self):
        child, self._child = self._child, None
        output, self._output = self._output, None
        if output is not None:
            output.close()
        if child is None:
            return
        child.terminate()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
