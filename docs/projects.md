# Connect an existing game

Use a trusted development copy. `init` reads project metadata and writes an adapter; it does not build the game or run project scripts. **`run` executes the project's build system and game as your user.** Docker only changes where the broker runs. Never use an untrusted repository, a retail build, production saves or a shared active session.

## Update an existing project

Not sure who owns an existing integration? Close the editor and other builds, then run:

```sh
playrelay migrate ./MyGame
```

This prints a JSON report. It doesn't install, recover an interrupted update, start a broker, execute project code or write project files. `changes` is a preview, not a record of edits. Read each option's `when` before using its `preview` and `apply` commands. Choose **one** controller. The report can't tell which code creates a session.

| `status` | What to do |
| --- | --- |
| `unmanaged` | Review the proposed install. For an existing external binding use `init --custom` instead. |
| `adoptable` | The enabled adapter matches a catalog release. Adoption changes only the lock. For Unreal choose `--extension` for a game-created session, `--adopt` for the automatic pawn binding. Then rerun `migrate` to see the upgrade. |
| `managed` | Compare `release` with `target` and inspect `changes`. The preview honors pins. Use `run --check` to test the update before it commits. |
| `manual` | Keep the external binding or review the Bevy integration manually. No automatic port is available. |
| `diverged` | Keep the original. `diff` lists modified, missing and extra vendor paths. `diff.against` names the comparison release: the identified release or, if unknown, the launcher's release. A difference from that reference is **not** proof of a local edit. Port and test in a separate copy before retrying. |
| `blocked` | Resolve `reason` before making changes. For example, restore the right lock from version control or review the pending update before recovery. |

`diverged` and `blocked` exit nonzero. Migration is conservative: it also flags unexpected files inside adapter directories that ordinary sync might leave untouched. `local_broker` flags a separate broker copy, not a managed update target. Local manifest validation leaves `extensions.live` at `not_checked`; [compare live actions](extensions.md#compare-live-actions) separately.

For new gameplay code, use [project extensions](extensions.md). An extension is a declaration checked against game code, not a Python plugin loaded into the broker. Keep a custom fork intact until its game-specific changes have been ported and played on a separate development copy.

**One installation, many projects.** Update the Git plugin once in the profile that owns it. Use [its bundled CLI](#install-once) to launch each game. A separately installed CLI, a checked-out broker and an existing Docker image do not follow a plugin update. `playrelay --version` identifies the launcher; `relay_status` reports the running host's `framework`. Reconnect MCP when idle if these differ or that field is missing. A stale broker ticket won't launch a managed game. Updating files cannot hot-reload an already connected MCP process.

`playrelay run` (including `--check`, `--ticket` and `--mcp`) takes the project lock, compares the adapter with the launcher's local catalog, updates only changed framework files and starts the normal development build. No package lookup or download is needed for sync itself. A current installation is not rewritten. Merely opening an editor or chat, calling `relay_start`, or launching outside PlayRelay doesn't run this check. Close independently started editors and builds first: they don't participate in PlayRelay's lock.

| Command | Effect |
| --- | --- |
| `playrelay sync GAME --dry-run` | Report policy, versions and planned file changes without building or writing. Also flag a local broker at `Bridge/playrelay` or `playrelay`. |
| `playrelay sync GAME --check` | Read-only check. Exit nonzero on pending changes, conflicts or an uninitialized project. A manual policy is not a version check. |
| `playrelay sync GAME` | Apply the plan now, **without** a build or play check. `init GAME --upgrade` is a compatibility alias. |
| `playrelay sync GAME --pin` | Keep the current adapter, even before the first managed launch. The broker still comes from the launcher. |
| `playrelay sync GAME --follow` | Resume tracking the installed release and sync now. |
| `playrelay sync GAME --rollback` | Restore and pin the last local adapter snapshot. Rebuild with `run` before playing. |

**What is managed?** New automatic installs follow by default. `.playrelay/project.json` records the release, protocol, policy and source hashes. Commit it with the adapter sources. Legacy automatic installs are recognized by exact content: Unreal from `85eccee` and all three adapters from 0.2.0. Identical older Godot and Bevy sources resolve to 0.2.0. The installed catalog, not the project, defines allowed paths and hashes. The game descriptor, game code, Bevy runner's `src/binding.rs` and unrelated files are not update targets. Keep custom behavior in game-owned files. An unknown release, changed managed file or mixed tree stops the upgrade; there is no force overwrite.

**Existing custom projects.** `init --custom` keeps manual control. `sync --dry-run` reports `manual` or `unmanaged` for projects without a managed adapter. To opt into the automatic binding on a recognized, unmodified Unreal or Godot integration, review `init GAME --adopt --dry-run`, then repeat without `--dry-run`. This records ownership of the stock adapter only. It requires an enabled development plugin or autoload. Undo of adoption removes management, not the existing game files; first roll back if the version changed. A modified adapter or custom Bevy package needs an explicit port. Replace project-specific broker launch scripts with the installed launcher separately; PlayRelay never rewrites those scripts, game forks or container definitions.

**Recovery.** During automatic updates, a failed build, failed connection or mismatched runtime restores the previous managed sources and lock. The launcher checks advancing ticks and, from 0.3.0, `adapter_release` in the live description. Legacy adapters can't report a version, so `--no-build` is not allowed for them or for pending changes. `run` does not undo build artifacts or changes made by game code. An explicit `sync` commits immediately, independently of a later launch.

Keep `.playrelay/.sync/` private. On Linux, updates use atomic file publication (`renameat2`), a pending journal and one ignored rollback slot. The next normal sync or launch first recovers an interrupted change. A conflicting later edit stops recovery for manual review. A damaged advisory snapshot cannot be used for rollback; it is set aside as `saved-*` when replaced. A clean clone has no offline rollback snapshot. Use version control for older versions and deliberate forks.

## Install once

On Linux, use Python 3.11+ for all three engines. With a reviewed checkout, `uv tool install '.[mcp]'` installs the CLI and its stdio dependencies. A virtual environment with `python -m pip install '.[mcp]'` also works. The wheel includes the adapter sources. The game can live anywhere.

Already installed the Hermes plugin? No second checkout is needed. `hermes plugins info playrelay` confirms activation but may not show the install path. For a Git install, use the `plugins/playrelay` directory next to the active profile's configuration. The plugin does not add a command to your shell's PATH. From the game folder, try:

```sh
plugin="$(dirname "$(hermes config path)")/plugins/playrelay"
python3 -IB "$plugin" --version
python3 -IB "$plugin" init . --dry-run
```

Substitute `python3 -IB "$plugin"` for `playrelay` in the commands here. For example, `python3 -IB "$plugin" run . --ticket "$TICKET"` connects to the already started broker. Use the same profile for every command. This form selects the installed code even if the game folder contains a package named `playrelay`. For ordinary launches Hermes supplies the MCP SDK; standalone `--mcp` requires that dependency in your Python environment.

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

- **Hermes plugin.** Call `relay_status`. If idle, call `relay_start`, take the returned `adapter_ticket` **path** as `TICKET`, and use the returned `cli` launcher to run `run /path/to/game --ticket "$TICKET"` as a foreground process in a separate terminal or a tracked background job. Never read or paste the ticket contents. Wait for `ready: true` and `relay_status` → `attached: true`. `relay_stop` retires the broker. The launcher stops its child game when that session ends. Stopping only the launcher leaves the externally owned broker available.
- **Standalone MCP.** Configure one stdio command `playrelay` with arguments `run`, the absolute project path, and `--mcp`. This launches the trusted project before initialization; allow time for the build or prepare it with `--check` first. Only the six player tools are exposed. Closing stdin ends the session. Do not combine this with the plugin for the same game.
- **Terminal.** Plain `playrelay run /path/to/game` stays in the foreground and prints a private `player_ticket` path once ready. Use `playrelay call "$PLAYER_TICKET" observe` in another terminal. Ctrl+C ends the launch. `--compose` is available for CLI-owned sessions on [supported Linux hosts](running.md#managed-mcp).

`--window` enables a native window and requests video for Unreal or Godot. `--render` requests Unreal offscreen rendering. On a video-capable integration, open the browser station separately with `playrelay view /private/session/human.json` or `spectator.json` from the same session directory. Keep the one-use URL private. Do not give the player MCP client other role credentials.

**Example test request:** “Describe the available actions, observe the player, approach a visible target, wait for arrival and confirm it's in range. Interact and verify a change in the game. Stop if a human takes over.” Use a fresh lease after handback; other events can arrive before the one you're waiting for.
