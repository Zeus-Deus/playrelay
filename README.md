# PlayRelay

Let an agent play your game, watch what it does, and take over when you want.

PlayRelay connects an MCP client to a **development build**. The agent can ask to approach a gate by name. The game steers every tick, checks the rules and reports when the player arrives. It can also look at the picture, turn and walk freely, and change its mind mid-step. In Unreal games it can use every key a player has. No timed key presses are needed.

## Set up Hermes

Send your agent this:

> Set up PlayRelay from https://github.com/Zeus-Deus/playrelay in my current Hermes profile. Follow the README, verify the tools, start a test broker and stop it. Don't change a game project yet.

On Linux, use Git, [uv](https://docs.astral.sh/uv/) and a version of Hermes that supports Agent Plugins v1. After reviewing the repository and approving its Python dependencies, install in the intended profile:

```sh
hermes plugins install https://github.com/Zeus-Deus/playrelay --yes-deps --enable
```

Check `hermes plugins list` for **playrelay · enabled**. Without dependency approval, a non-interactive install can leave the plugin disabled. Hermes manages its own copy. No separate checkout, skill, Docker service or special projects folder is required. The first launch downloads the MCP SDK. [Other MCP clients and Docker Compose →](docs/running.md#managed-mcp)

**Updating?** Run `hermes plugins update playrelay` in the same profile. Reconnect MCP when idle and check `relay_status.framework`. On the next `run` through that installation, PlayRelay updates compatible managed adapters before building. It won't patch a running game or overwrite a custom fork. [Pins, rollback and existing projects →](docs/projects.md#update-an-existing-project)

**Verify setup.** In a fresh session, find `relay_pursue` and `relay_sessions`. Call `relay_status`. If idle, call `relay_start`, check for `running: true` and `attached: false`, then call `relay_stop` and confirm `running: false`. Don't stop an existing session. [If a chat can't see the tools](docs/running.md#missing-tools), `playrelay doctor --mcp` checks a separate host without touching the live one.

## Add PlayRelay to a project

Copy this small, engine-agnostic section into the project's `AGENTS.md` (or its equivalent project instructions):

```md
## PlayRelay

PlayRelay lets you play this game as a player. Its tool descriptions explain how.

- Play every change a player could notice before you report it as working. Scripted cameras, automated tests and footage don't replace playing.
- If you find a bug, fix it and play again. If several different fixes fail, note it, do other work and come back to it later.
- If PlayRelay fails, retry. If it still fails, keep working and try again at your next milestone.
- Never stop, wait or ask the user because of a PlayRelay problem or a failed test. List what you couldn't play, and why, in your next update.
- Only play, restart or close this project's game. Leave other games alone.
- Close the game when you finish playing, to free memory.
```

This gives an agent the default behavior without assuming Unreal, Unity, Godot, Bevy or a browser. MCP supplies the tool schemas; this project instruction tells the agent when to use them and what counts as tested. **Already have an older PlayRelay section?** Replace it with this one; the old wording never said when to play.

## Connect a game

**Already using a bridge?** Start with `playrelay migrate ./MyGame`. It compares local files without changing them. For an existing browser game, use the [JavaScript and TypeScript SDK](docs/web.md) instead of `init`. The browser renders the game locally; PlayRelay carries actions and observations, not pixels.

Give a coding agent the game folder, not a screenshot:

> Set up PlayRelay for this development project. Preview the changes first. Connect it to your PlayRelay session, describe what the player can do, then perform one legal interaction and verify the outcome. Stop the broker when done.

The Hermes plugin provides player tools, not shell access. In a **trusted development copy**, [use the CLI included in your Hermes install](docs/projects.md#install-once) or install the shell command from a PlayRelay checkout with `uv tool install '.[mcp]'`.

```sh
playrelay init ./MyGame --dry-run  # detect the engine and review the plan
playrelay init ./MyGame            # install the development binding
playrelay run ./MyGame --check     # build, connect, check live ticks and exit
```

To play through Hermes, call `relay_start`, then run `playrelay run ./MyGame --ticket "$TICKET"` with the returned `adapter_ticket` path. Keep the command running. Each start opens a private seat, so several chats can play different games at once. Ask the agent:

> Explore what you can reach. Queue a short route and plan the next leg while moving. Check what changed after each interaction. Stop if I take over, and report any place you got stuck.

`relay_discover` shows what the player can see. `relay_pursue` takes a goal and chooses the next leg from fresh observations. `relay_explore` visits nearby targets. `relay_plan` queues actions; `relay_progress` tells you when to add more. `relay_cancel` interrupts the route and `relay_stop` disconnects. [How to keep moving →](docs/continuous-play.md)

Use [sessions](docs/sessions.md) to find a game to watch, [keep a browser station open](docs/running.md#keep-the-browser-open) across builds, or [save a repeatable test](docs/scenarios.md). [Sharing a GPU?](docs/sessions.md#sharing-a-gpu-on-linux) Rendered launches queue by default on Linux; `playrelay gpu --status` shows occupancy. Headless checks bypass the queue.

**Want to play it yourself?** Tell your agent "let me play it", and add "on DEVICE" if you're at another of your computers. The agent exports the game where it develops it, and `playrelay play` opens that build on your screen. Your saves stay with you, and the agent's work isn't touched. Between computers it needs Linux, `rsync` and SSH access, for example over Tailscale. [Playing a build →](docs/play.md)

**Want a video?** Ask your agent to record a clip. `relay_record` saves what the player sees as a normal, small video while it plays. It needs `ffmpeg` 5.1 or newer and a game that shows a picture. [Recording →](docs/media.md#record-a-clip)

**Hearing your agent's game?** PlayRelay's viewer is already silent for you when an agent opens it in an automated Chromium browser; [the agent still gets the sound](docs/station.md#hear-the-game). If the game has its own web page, start the agent's browser with `--mute-audio`. Your own browser isn't affected. In Hermes, this replaces any browser flags you already set:

```sh
hermes config set browser.chromium_args '["--mute-audio"]'  # mute agent browsers
hermes config set browser.chromium_args '[]'                # undo
```

**Adding a mechanic?** Put its implementation, [extension manifest](docs/extensions.md) and tests in the **game repository**. Use `init --extension` for a game-owned binding with managed framework files. Don't patch the broker or copy the player SDK. PlayRelay verifies the declared actions against the running game. Your team reviews and shares the changes with normal Git commits; PlayRelay never pushes them.

PlayRelay can install the bridge, but **the game decides which targets and actions a player can use**. See [Unreal](docs/unreal-binding.md), [Godot](docs/godot-binding.md) and [Bevy](docs/bevy-binding.md) for the binding contracts. Existing integrations can use `init --custom`.

**Try a game:** [Three.js · Dusk Dispatch](docs/web.md) · [Unreal · Signal Garden](docs/running.md#build-the-unreal-example) · [Godot · Sunpost](adapters/godot/README.md) · [Bevy · Switchyard Courier](adapters/bevy/README.md) · [Offline browser game](examples/browser/README.md) (no MCP)

Tested on Linux with Unreal 5.9.0, Godot 4.8 and Bevy 0.20.1. The managed player has no lab tools. [Diagnostics, replay, browser viewing and test results](docs/verification.md) depend on the adapter.

## Feature map

<details>
<summary>What works and how to verify it</summary>

| Goal | Exercise | Evidence and scope |
| --- | --- | --- |
| Play a browser-native game | [Three.js](integration/web.py) | Local player priority, WebGPU and WebGL2, one-time pairing. |
| Handle a frozen picture | [Recovery](integration/picture_loss.py) | Stop movement, keep the same turn briefly and require fresh input after recovery. |
| Explore changing routes | [Perception](integration/perception.py) | Spatial observations and bounded replanning at each stop. |
| Keep moving during inference | [Queue and handoff](integration/continuity.py) · [Rolling refill](integration/lookahead.py) | The game executes while a client thinks ahead. A depleted queue stops safely. |
| Use every key, chain moves | [Keys and back-to-back moves](docs/continuous-play.md#use-every-key) · [Test](tests/fixtures/unreal/steer.py) | Unreal only. Tap or hold any key while moving, also in menus. No mouse pointer. |
| Separate control and video | [Media](docs/media.md) | Unreal transport and compatibility limits. |
| Interrupt and resume | [Local keyboard](integration/native.py) · [MCP + browser](integration/control.py) | Takeover cancels motion, held keys expire, old commands fail. A spectator gets no steering lease. |
| Explain a refusal | [Diagnostics](integration/diagnostics.py) | Compare player feedback with the inspector's event route and rolling timing samples. |
| Reproduce and correct an interaction | [Simulation lab](integration/lab.py) · [Fresh-process check](integration/regression.py) | Signal Garden only: compare a recorded failure with a rule change, then verify the result in play. |
| Scale a test | [Parallel workers](integration/parallel.py) · [MCP campaign](integration/campaign.py) | Separate Unreal processes and tickets. Speed changes affect fixed game steps, not all of Unreal. |
| Play from another device | [Station](docs/station.md#open-it-on-another-device) · [Tailscale test](integration/tailnet.py) · [SSH test](integration/tunnel.py) | One private link for your own Tailscale devices, or an SSH tunnel. JPEG stream, opt-in Unreal audio. No public service or WAN performance claim. |
| Play a finished build yourself | [Playing a build](docs/play.md) · [Contract test](tests/test_play.py) | Opens an exported game on this or another Linux computer over SSH. No broker or stream. Windows and macOS are not supported. |
| Route to an unseen goal | [Pilotage](integration/pursuit.py) | Observed routes, three lights and a gate. Bounded decisions, not a general pathfinder. |
| Record a playtest | [Diagnostics](docs/diagnostics.md) | Private inspector samples and classified log warnings. Not a player tool. |
| Ship without the bridge | [Retail test](integration/retail.py) · [Depot staging](integration/depot.py) | Linux Shipping build and offline SteamPipe preview preparation, not a Steam release. |

See [verification and open gates](docs/verification.md) for what actually ran. A scripted player with a controlled regression is not autonomous game repair.

</details>

[Architecture](docs/decisions.md) · [Adapter contract](docs/adapter.md) · [Packaging](docs/packaging.md) · [Tests](docs/verification.md#portable-checks)
