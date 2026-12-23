"""Local, operator-only preflight and persistent preview. Never available to a player ticket."""

import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import time
from contextlib import closing, suppress
from pathlib import Path

from playrelay.client import RelayError
from playrelay.managed import BUILD, LIFECYCLE, RECOVERY, ManagedPlayer, _load_role
from playrelay.version import RELEASE
from playrelay.viewer import serve
from protocol.operations import tools_for


def _viewer(owner, adapter, spectator):
    role = "spectator" if spectator else "human"
    ticket = adapter.with_name(role + ".json")
    return _load_role(ticket, owner._files[ticket], role)


def preview(args):
    if not 0 <= args.port <= 65535:
        raise RelayError("invalid_port")

    def stop(*_):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        with closing(ManagedPlayer(compose=args.compose)) as owner:
            info = owner.call("start")
            adapter = Path(info["adapter_ticket"])
            viewer = _viewer(owner, adapter, args.spectator)

            def ready(url):
                print(
                    json.dumps(
                        {
                            "url": url,
                            "role": viewer.role,
                            "framework": RELEASE,
                            "adapter_ticket": str(adapter),
                            "player_ticket": str(adapter.with_name("player.json")),
                        }
                    ),
                    flush=True,
                )

            serve(viewer, port=args.port, share=args.share, ready=ready)
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous)
    return 0


def _stdio(command, root, expected):
    # Exercise exactly one fresh host without requiring the MCP SDK in this
    # interpreter. Don't reuse (or stop) a broker belonging to another chat.
    env = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "TMPDIR", "LANG", "XDG_CACHE_HOME", "UV_CACHE_DIR")
        if k in os.environ
    }
    with (
        subprocess.Popen(
            command,
            cwd=root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            bufsize=0,
            start_new_session=True,
        ) as host,
        selectors.DefaultSelector() as selector,
    ):
        selector.register(host.stdout, selectors.EVENT_READ)
        deadline = time.monotonic() + 60
        incoming = bytearray()

        def request(index, method, **params):
            envelope = {"jsonrpc": "2.0", "method": method, "params": params}
            if index:
                envelope["id"] = index
            host.stdin.write((json.dumps(envelope) + "\n").encode())
            if not index:
                return None
            while time.monotonic() < deadline:
                if b"\n" not in incoming:
                    if not selector.select(max(0, deadline - time.monotonic())):
                        break
                    data = os.read(host.stdout.fileno(), 65536)
                    if not data or len(incoming) + len(data) > 1024 * 1024:
                        break
                    incoming.extend(data)
                    continue
                raw, _, rest = incoming.partition(b"\n")
                incoming[:] = rest
                msg = json.loads(raw)
                if msg.get("id") == index:
                    return msg["result"]
            raise RelayError("mcp_unavailable")

        try:
            hello = request(
                1,
                "initialize",
                protocolVersion="2025-11-25",
                capabilities={},
                clientInfo={"name": "playrelay-doctor", "version": RELEASE},
            )
            if hello["serverInfo"]["name"] != "PlayRelay" or hello["serverInfo"]["version"] != RELEASE:
                raise RelayError("host_stale")
            request(0, "notifications/initialized")
            actual = sorted(t["name"] for t in request(2, "tools/list")["tools"])
            if actual != expected:
                raise RelayError("catalog_mismatch")
            status = request(3, "tools/call", name="relay_status", arguments={})["structuredContent"]
            if (
                status.get("framework") != RELEASE
                or status.get("running") is not False
                or status.get("reload_required")
            ):
                raise RelayError("host_stale")
        finally:
            host.stdin.close()
            try:
                host.wait(timeout=4)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(host.pid, signal.SIGKILL)
                host.wait()
        if host.returncode:
            raise RelayError("mcp_unavailable")


def doctor(args):
    root = Path(__file__).resolve().parents[1]
    portable = (
        (root / "plugin.json").is_file()
        and (root / "mcp.json").is_file()
        and (root / "__main__.py").is_file()
    )
    expected = sorted("relay_" + op for op in set(tools_for("player")) | LIFECYCLE.keys())
    report = {
        "framework": RELEASE,
        "build": BUILD,
        "tools": expected,
        "chat": "unverified",
        "stdio": "not_checked",
        "source": "plugin" if portable else "package",
    }
    if args.chat_version is not None:
        report["chat"] = (
            "matching_version"
            if args.chat_version == RELEASE
            else ("not_exposed" if args.chat_version == "missing" else "stale_connection")
        )
    try:
        command = [sys.executable, "-IB", "-m", "playrelay", "manage", "--expect-version", RELEASE]
        if portable:
            entry = json.loads((root / "mcp.json").read_bytes())["mcpServers"]["playrelay"]
            command = [
                "uv",
                "run",
                "--no-config",
                "--no-project",
                "--isolated",
                "--with",
                "mcp==1.30.0",
                "python",
                "-IB",
                ".",
                "manage",
                "--expect-version",
                RELEASE,
            ]
            if (
                json.loads((root / "plugin.json").read_bytes())["version"] != RELEASE
                or entry.get("type") != "stdio"
                or [entry["command"], *entry["args"]] != command
            ):
                raise RelayError("host_stale")
            if args.mcp and not shutil.which("uv"):
                raise RelayError("missing_uv")
        if args.mcp:
            _stdio(command, root, expected)
            report["stdio"] = "verified"
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, RelayError) as exc:
        report["error"] = exc.code if isinstance(exc, RelayError) else "invalid_host"
        report["next"] = (
            "Check the plugin installation, uv and SDK availability; do not copy the broker into a game."
        )
    if report["chat"] in ("not_exposed", "stale_connection"):
        advice = report.get("next", "Check the active profile and manual MCP overrides.")
        report["next"] = f"{advice} {RECOVERY}"
    print(json.dumps(report, indent=2))
    return int("next" in report)
