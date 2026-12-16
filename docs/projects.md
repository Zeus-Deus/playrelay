# Connect an existing game

Use a trusted development copy. `init` reads project metadata and writes an adapter; it does not build the game or run project scripts. **`run` executes the project's build system and game as your user.** Docker only changes where the broker runs. Never use an untrusted repository, a retail build, production saves or a shared active session.

## Update an existing project

Update the Hermes plugin and, if installed separately, your CLI. Stop the development build before touching its adapter. For a pristine automatic Unreal installation made with the previous `init` (commit `85eccee`), preview `playrelay init ./MyGame --upgrade --dry-run`. Then run it without `--dry-run`, rebuild the game and use `playrelay run ./MyGame --check`. This does not replace the game descriptor. Modified managed files and custom bindings are refused. Unchanged current installations are a no-op.

For a game with its own broker or engine fork, keep a separate development copy and port the [broker operations](continuous-play.md) and [Unreal changes](unreal-binding.md) deliberately. Updating an MCP registration does not change containers, binaries or code already in use.

## Install once

On Linux, use Python 3.11+ for all three engines. With a reviewed checkout, `uv tool install '.[mcp]'` installs the CLI and its stdio dependencies. A virtual environment with `python -m pip install '.[mcp]'` also works. The wheel includes the adapter sources. The game can live anywhere.

Already installed the Hermes plugin? No second checkout is needed. `hermes plugins info playrelay` confirms activation but may not show the install path. For a Git install, use the `plugins/playrelay` directory next to the active profile's configuration. The plugin does not add a command to your shell's PATH. From the game folder, try:

```sh
game="$PWD"
plugin="$(dirname "$(hermes config path)")/plugins/playrelay"
(cd "$plugin" && python3 -B -m playrelay init "$game" --dry-run)
```

Use the same form without `--dry-run` to install, and replace `init "$game" --dry-run` with `run "$game" --ticket "$TICKET"` to join a session. Use the same Hermes profile for every command. This path needs no MCP SDK in your shell: Hermes owns the server.

## Set up the project

```sh
playrelay init /path/to/game --dry-run
playrelay init /path/to/game
```

The path defaults to the current directory. PlayRelay looks at that directory only. If more than one project matches, specify the descriptor file. No engine paths, credentials, or shell commands are written into the configuration.

| Project | Automatic setup | Runtime selection |
| --- | --- | --- |
| [Unreal](unreal-binding.md) | Install `Plugins/PlayRelay`, enable it for development in the `.uproject`, and use the pawn binding. | `--runtime` or `UE_ROOT` points **above** `Engine`. Otherwise put `UnrealEditor` on PATH. The Linux build expects one `Source/*Editor.Target.cs`. Use `--no-build` only with a matching prebuilt editor target. |
| [Godot](godot-binding.md) | Install the add-on under `addons/playrelay` and add a debug bridge autoload in `project.godot`. | `--runtime` or `GODOT` is the executable; otherwise use `godot4` or `godot` on PATH. Use a native Godot 4 debug runtime. |
| [Bevy](bevy-binding.md) | Detect a package with direct Bevy dependencies. Install an isolated development runner and adapter under `.playrelay`. No retail `Cargo.toml` edit. | Use Cargo on PATH or `--runtime` pointing to Cargo. Select a package, not the workspace root. The game must supply the library contract used by the runner. |

Read the engine's binding guide before testing. An untagged object is not automatically an interactable object. A connection alone does not prove that the correct player, movement rules, or actions are bound.

For **already integrated** projects, `playrelay init /path/to/game --custom` records the choice without installing a second adapter or changing a game descriptor. Custom Unreal games consume `-PlayRelay=PATH`; Godot games consume `--playrelay PATH` after `--`. Custom Bevy packages use the `development` feature and receive the ticket as the first positional argument. Use `--custom --example NAME` for a Cargo example instead of the package binary.

Review your diff. Repeat `init` to check the installation. `playrelay init /path/to/game --undo --dry-run` previews removal; omit `--dry-run` to remove an unchanged installation. PlayRelay refuses conflicting files, symlinks in managed paths and edited adapter sources instead of merging or overwriting them. Undo restores the original descriptor only when its installed version is unchanged. Keep the same CLI version for undo. Retain the `.playrelay` metadata and private backup locally; build caches, generated files and unrelated files are not cleaned. If you have edited the installed files, use version control to review and revert changes manually.

## Launch and verify

```sh
playrelay run /path/to/game --check
```

This builds where needed, starts a local broker, launches the game headlessly, requires a game description and advancing simulation ticks, and exits. No model or screenshot is involved. If the build or game fails, use `--log /private/new-file.log` to capture its output. Treat the log as private. `--startup SECONDS` sets the attachment budget **after** building, not a build timeout.

Choose one owner for the live session:

- **Hermes plugin.** Call `relay_status`. If idle, call `relay_start`, take the returned `adapter_ticket` **path** as `TICKET`, and launch `playrelay run /path/to/game --ticket "$TICKET"` as a foreground process in a separate terminal or a tracked background job. Never read or paste the ticket contents. Wait for `ready: true` and `relay_status` → `attached: true`. `relay_stop` retires the broker. The launcher stops its child game when that session ends. Stopping only the launcher leaves the externally owned broker available.
- **Standalone MCP.** Configure one stdio command `playrelay` with arguments `run`, the absolute project path, and `--mcp`. This launches the trusted project before initialization; allow time for the build or prepare it with `--check` first. Only the six player tools are exposed. Closing stdin ends the session. Do not combine this with the plugin for the same game.
- **Terminal.** Plain `playrelay run /path/to/game` stays in the foreground and prints a private `player_ticket` path once ready. Use `playrelay call "$PLAYER_TICKET" observe` in another terminal. Ctrl+C ends the launch. `--compose` is available for CLI-owned sessions on [supported Linux hosts](running.md#managed-mcp).

`--window` enables a native window and requests video for Unreal or Godot. `--render` requests Unreal offscreen rendering. On a video-capable integration, open the browser station separately with `playrelay view /private/session/human.json` or `spectator.json` from the same session directory. Keep the one-use URL private. Do not give the player MCP client other role credentials.

**Example test request:** “Describe the available actions, observe the player, approach a visible target, wait for arrival and confirm it's in range. Interact and verify a change in the game. Stop if a human takes over.” Use a fresh lease after handback; other events can arrive before the one you're waiting for.
