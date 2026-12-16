"""Project descriptors and adapter installation recipes. No subprocesses or project imports."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from playrelay.wire import RelayError

ASSETS = Path(__file__).resolve().parents[1] / "_assets"
if not ASSETS.is_dir():
    ASSETS = ASSETS.parent.parent / "adapters"


@dataclass(frozen=True)
class Project:
    file: Path
    engine: str
    package: str = ""

    @property
    def root(self):
        return self.file.parent


def unique(items):
    out = dict(items)
    if len(out) != len(items):
        raise ValueError("duplicate key")
    return out


def document(data):
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
        if isinstance(value, dict):
            return value
    except (ValueError, RecursionError):
        pass
    raise RelayError("invalid_project", "Expected a UTF-8 JSON object with unique keys.")


def cargo(file):
    try:
        import tomllib
    except ImportError:
        raise RelayError("unsupported", "Use Python 3.11+ for Bevy project detection.") from None
    try:
        manifest = tomllib.loads(file.read_text(encoding="utf-8"))
        dependencies = manifest.get("dependencies", {})
        names = {v.get("package", k) if isinstance(v, dict) else k for k, v in dependencies.items()}
        if not names.intersection({"bevy", "bevy_app", "bevy_ecs", "playrelay-bevy"}):
            return None
        name = manifest["package"]["name"]
        if re.fullmatch(r"[A-Za-z0-9_-]+", name):
            return Project(file, "bevy", name)
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    raise RelayError("invalid_project", "Select a Bevy package manifest, not a workspace.")


def detect(path):
    path = Path(path).absolute()
    if path.is_symlink():
        raise RelayError("conflict", "Select the real project, not a symlink.")
    path = path.resolve()
    choices = []
    for file in path.iterdir() if path.is_dir() else [path]:
        if (
            not file.is_file()
            or file.name not in ("project.godot", "Cargo.toml")
            and file.suffix != ".uproject"
        ):
            continue
        if file.is_symlink():
            raise RelayError("conflict", "Refusing a linked descriptor.")
        if file.name == "Cargo.toml":
            if package := cargo(file):
                choices.append(package)
        else:
            choices.append(Project(file, "godot" if file.name == "project.godot" else "unreal"))
    if not choices:
        raise RelayError("no_project", "Select a .uproject, project.godot or Bevy Cargo.toml.")
    if len(choices) > 1:
        raise RelayError("ambiguous_project", "Pass a single descriptor instead of the directory.")
    project = choices[0]
    data = project.file.read_bytes()
    if project.engine == "unreal" and document(data).get("FileVersion") != 3:
        raise RelayError("invalid_project", "Expected Unreal project FileVersion 3.")
    if project.engine == "godot":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError:
            raise RelayError("invalid_project") from None
        if not re.search(r"(?m)^\s*config_version\s*=\s*5\s*$", text):
            raise RelayError("invalid_project", "Expected a Godot 4 project.")
    return project


def bind(project, original):
    if project.engine == "bevy":
        return original
    if project.engine == "godot":
        try:
            text = original.decode("utf-8")
        except UnicodeError:
            raise RelayError("invalid_project", "Expected a UTF-8 project descriptor.") from None
        if re.search(r'(?m)^\s*"?PlayRelayBridge"?\s*=|res://addons/playrelay/', text):
            raise RelayError("conflict", "PlayRelay autoload already present. Check the existing binding.")
        nl = "\r\n" if b"\r\n" in original else "\n"
        line = 'PlayRelayBridge="*res://addons/playrelay/bridge.gd"' + nl
        sections = list(re.finditer(r"(?m)^[ \t]*\[autoload\][ \t]*\r?$", text))
        if len(sections) > 1:
            raise RelayError("invalid_project", "Multiple autoload sections.")
        if not sections:
            return original + (nl + "[autoload]" + nl + line).encode()
        end = text.find("\n", sections[0].start())
        if end == -1:
            return original + (nl + line).encode()
        return (text[: end + 1] + line + text[end + 1 :]).encode()
    manifest = document(original)
    plugins = manifest.setdefault("Plugins", [])
    if not isinstance(plugins, list) or not all(isinstance(p, dict) for p in plugins):
        raise RelayError("invalid_project", "Expected a Plugins list.")
    if any(str(p.get("Name")).casefold() == "playrelay" for p in plugins):
        raise RelayError("conflict", "Existing PlayRelay reference. For a game-owned binding use --custom.")
    plugins.append(
        {"Name": "PlayRelay", "Enabled": True, "TargetConfigurationDenyList": ["Shipping", "Test"]}
    )
    return (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode()


def assets(project):
    """Only copy development adapter sources; never generated files, binaries or samples."""
    sources = {
        "unreal": [
            (
                "unreal/PlayRelay",
                "Plugins/PlayRelay",
                ("PlayRelay.uplugin", "Source/**/*.cpp", "Source/**/*.h", "Source/**/*.cs"),
            )
        ],
        "godot": [("godot/addons/playrelay", "addons/playrelay", ("*.gd",))],
        "bevy": [
            ("bevy", ".playrelay/adapter", ("Cargo.toml", "src/*.rs")),
            ("bevy/runner", ".playrelay/runner", ("Cargo.toml", "src/*.rs")),
        ],
    }
    result = {}
    for src, dst, patterns in sources[project.engine]:
        source = ASSETS / src
        for pattern in patterns:
            for path in sorted(source.glob(pattern)):
                if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(ASSETS):
                    raise RelayError("invalid_adapter")
                data = path.read_bytes()
                if dst == ".playrelay/runner" and path.name == "Cargo.toml":
                    data = data.replace(b"__GAME_PACKAGE__", project.package.encode())
                result[Path(dst) / path.relative_to(source)] = data
    required = {
        "unreal": "Plugins/PlayRelay/PlayRelay.uplugin",
        "godot": "addons/playrelay/bridge.gd",
        "bevy": ".playrelay/runner/Cargo.toml",
    }
    if Path(required[project.engine]) not in result:
        raise RelayError("missing_adapter", "Reinstall PlayRelay with the engine sources included.")
    return result
