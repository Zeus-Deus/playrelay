"""Linux development launch plans, never read commands from project metadata."""

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from playrelay.projects import unreal_cache
from playrelay.wire import RelayError


@dataclass
class Launch:
    game: list
    build: list | None = None
    cargo_target: str | None = None
    shared_cache: bool = False

    def command(self, owner):
        """Ask right before the start: a cache server comes and goes during a long build."""
        return [*self.game, *unreal_cache.flags(owner)] if self.shared_cache else self.game

    def built(self, stream):
        if self.cargo_target is None:
            return
        binaries = []
        for line in stream:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if (
                isinstance(message, dict)
                and message.get("reason") == "compiler-artifact"
                and message["target"]["name"] == self.cargo_target
                and message.get("executable")
            ):
                binaries.append(Path(message["executable"]))
        if len(binaries) != 1 or not binaries[0].is_absolute():
            raise RelayError("build_failed", "Cargo did not identify one development executable.")
        self.game.insert(0, _executable(binaries[0]))


def _executable(path):
    if path and Path(path).is_file() and os.access(path, os.X_OK):
        return Path(path).resolve()
    raise RelayError("missing_runtime", "Set --runtime to the engine installation or executable.")


def _editor(project, runtime, skip):
    root = runtime or os.environ.get("UE_ROOT")
    if root:
        editor = _executable(Path(root) / "Engine/Binaries/Linux/UnrealEditor")
    else:
        editor = _executable(shutil.which("UnrealEditor"))
    if skip:
        return editor, None
    builder = _executable(editor.parents[2] / "Build/BatchFiles/Linux/Build.sh")
    targets = list((project.root / "Source").glob("*Editor.Target.cs"))
    if len(targets) != 1:
        raise RelayError(
            "missing_target",
            "Provide one Source/*Editor.Target.cs or use --no-build with an existing build.",
        )
    target = targets[0].name.removesuffix(".Target.cs")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", target):
        raise RelayError("invalid_project", "Invalid editor target name.")
    return editor, [
        builder,
        target,
        "Linux",
        "Development",
        f"-Project={project.file}",
        "-NoEngineChanges",
        "-WaitMutex",
        "-NoHotReloadFromIDE",
        "-MaxParallelActions=4",
        "-NoUBA",
    ]


_SIZE = re.compile(r"(\d{3,4})x(\d{3,4})", re.ASCII)


def validate_mode(project, options):
    capture = getattr(options, "capture_fps", None)
    if capture is not None and (
        project.engine != "unreal" or not (options.render or options.window) or not 2 <= capture <= 60
    ):
        raise RelayError(
            "invalid_arguments", "--capture-fps requires Unreal video and a rate from 2 to 60."
        )
    size = getattr(options, "size", None)
    if size is not None and (
        project.engine != "unreal"
        or not (options.render or options.window)
        or not (found := _SIZE.fullmatch(size))
        or not all(320 <= int(side) <= 7680 for side in found.groups())
    ):
        raise RelayError(
            "invalid_arguments",
            "--size requires Unreal video and a size such as 1920x1080 (320 to 7680 a side).",
        )
    audio = getattr(options, "audio", False)
    first_person = getattr(options, "first_person", False)
    if (audio or first_person) and project.engine != "unreal":
        raise RelayError("unsupported", "--audio and --first-person require an Unreal binding.")

    if options.render and project.engine != "unreal" or options.window and project.engine == "bevy":
        raise RelayError("unsupported", "This engine has no binding for the requested display mode.")
    if options.no_build and project.engine != "unreal":
        raise RelayError("unsupported", "--no-build is only for a prebuilt Unreal editor target.")


def plan(project, config, options, ticket):
    validate_mode(project, options)
    capture = getattr(options, "capture_fps", None)
    audio = getattr(options, "audio", False)
    first_person = getattr(options, "first_person", False)
    auto = config["mode"] in ("auto", "adopted")
    if project.engine == "unreal":
        editor, build = _editor(project, options.runtime, options.no_build)
        command = [
            editor,
            project.file,
            "-game",
            "-unattended",
            "-nosplash",
            "-nop4",
            "-NoLiveCoding",
            "-NoSteam",
            "-NoSaveConfig",
            "-ini:EditorPerProjectUserSettings:[/Script/ModelContextProtocol.ModelContextProtocolSettings]:bAutoStartServer=False",
            "-PlayRelayExitOnDisconnect",
            f"-PlayRelay={ticket}",
        ]
        if auto:
            command.append("-PlayRelayAuto")
        if first_person:
            command.append("-PlayRelayFirstPerson")
        if audio:
            command.append("-PlayRelayAudio")
        if getattr(options, "diagnostics", None):
            command.extend(["-stdout", "-FullStdOutLogOutput"])
        if options.window or options.render:
            width, height = (getattr(options, "size", None) or "1280x720").split("x")
            command += ["-windowed", f"-ResX={width}", f"-ResY={height}", "-PlayRelayVideo"]
            if capture is not None:
                command.append(f"-PlayRelayCaptureFPS={capture}")
        if not options.window:
            command.append("-RenderOffscreen" if options.render else "-nullrhi")
            command.extend(["-NonRealtimeAudio", "-ExecCmds=t.MaxFPS 30"] if audio else ["-nosound"])
        return Launch(command, build, shared_cache=True)
    if project.engine == "godot":
        godot = _executable(
            options.runtime or os.environ.get("GODOT") or shutil.which("godot4") or shutil.which("godot")
        )
        command = [godot, "--path", project.root]
        if not options.window:
            command.append("--headless")
        command += ["--", "--playrelay", ticket, "--playrelay-exit"]
        if auto:
            command.append("--playrelay-auto")
        if options.window:
            command.append("--playrelay-video")
        return Launch(command)
    cargo = options.runtime or shutil.which("cargo")
    if not cargo:
        raise RelayError("missing_runtime", "Install Cargo first.")
    # Keep rustup's argv[0] intact. Never guess a binary path from the target directory.
    manifest = project.root / ".playrelay/runner/Cargo.toml" if auto else project.file
    build = [
        Path(cargo).absolute(),
        "build",
        "--manifest-path",
        manifest,
        "--message-format=json-render-diagnostics",
    ]
    target = "playrelay-runner" if auto else config["example"] or project.package
    if not auto:
        build += ["--features", "development"]
    build += ["--example" if config["example"] else "--bin", target]
    return Launch([ticket], build, target)
