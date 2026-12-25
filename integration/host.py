"""Own one private broker and one game process for a bounded integration test."""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from playrelay.client import Client, RelayError

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples" / "SignalGarden" / "SignalGarden.uproject"


def arguments(description):
    parser = argparse.ArgumentParser(description=description)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--engine", type=Path, help="Unreal installation (parent of Engine)")
    source.add_argument("--binary", type=Path, help="packaged Development game executable")
    parser.add_argument("--out", type=Path, required=True, help="new, private artifact directory")
    parser.add_argument("--render", action="store_true", help="render offscreen instead of NullRHI")
    parser.add_argument("--window", action="store_true", help="open a native window instead of NullRHI")
    parser.add_argument("--startup", type=int, default=180)
    parser.add_argument("--course", action="store_true", help="exercise stock Unreal pawn movement")
    return parser


def launch_command(options):
    if options.engine:
        exe = options.engine.resolve() / "Engine/Binaries/Linux/UnrealEditor"
        command = [str(exe), str(PROJECT), "-game"]
    else:
        command = [str(options.binary.resolve())]
    if options.course:
        command.append("/Engine/Maps/Entry?game=/Script/RelayCourse.RouteMode")
    command += [
        f"-UserDir={options.out.resolve() / 'user'}",
        "-unattended",
        "-nosplash",
        "-nosound",
        "-nop4",
        "-NoLiveCoding",
        "-NoSteam",
        "-NoSaveConfig",
        "-ini:EditorPerProjectUserSettings:[/Script/ModelContextProtocol.ModelContextProtocolSettings]:bAutoStartServer=False",
        "-windowed",
        "-ResX=1280",
        "-ResY=720",
        "-ExecCmds=t.MaxFPS 60",
    ]
    if not options.window:
        command.append("-RenderOffscreen" if options.render else "-nullrhi")
    if options.window or options.render:
        command.append("-PlayRelayVideo")
    return command


class Game:
    def __init__(self, options, *, lab=True, extra=()):
        self.out = options.out.resolve()
        self.options = options
        self.session = self.out / "session"
        self.lab = lab
        self.extra = list(extra)
        self.broker = self.game = None

    def client(self, role="player") -> Client:
        return Client(self.session / f"{role}.json")

    def __enter__(self):
        self.out.mkdir(mode=0o700, parents=True, exist_ok=False)
        try:
            broker = [sys.executable, "-B", "-m", "playrelay", "broker", str(self.session)]
            if self.lab:
                broker.append("--lab")
            with (self.out / "broker.log").open("wb") as log:
                self.broker = subprocess.Popen(broker, cwd=ROOT, stdout=subprocess.PIPE, stderr=log)
            if not json.loads(self.broker.stdout.readline())["ready"]:
                raise RuntimeError("broker failed to start")
            argv = launch_command(self.options) + [
                f"-PlayRelay={self.session / 'adapter.json'}",
                "-GardenExitOnDisconnect",
                f"-abslog={self.out / 'engine.log'}",
            ]
            if self.lab:
                argv.append("-PlayRelayLab")
            with (self.out / "game.log").open("wb") as log:
                self.game = subprocess.Popen(argv + self.extra, stdout=log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + self.options.startup
            client = self.client()
            while time.monotonic() < deadline:
                if self.game.poll() is not None:
                    raise RuntimeError(f"game exited before connecting: {self.game.returncode}")
                try:
                    self.info = client.call("describe")
                    return self
                except RelayError as exc:
                    if exc.code != "no_game":
                        raise
                    time.sleep(0.1)
            raise TimeoutError("engine failed to attach before startup deadline")
        except BaseException:
            self.close(check=False)
            raise

    def close(self, *, check=True):
        if self.broker:
            self.broker.terminate()
            self.broker.stdout.close()
            try:
                self.broker.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                self.broker.wait()
        if not self.game:
            return
        try:
            self.game.wait(timeout=90 if check else 2)  # A large game on a busy computer needs 40.
        except subprocess.TimeoutExpired:
            self.game.terminate()
            try:
                self.game.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.game.kill()
                self.game.wait()
        exits = {"game": self.game.returncode, "broker": self.broker.returncode}
        (self.out / "exits.json").write_text(json.dumps(exits) + "\n")
        if check and any(exits.values()):
            raise RuntimeError(f"unclean shutdown: {exits}")

    def __exit__(self, exc_type, exc_value, traceback):
        self.close(check=exc_type is None)
