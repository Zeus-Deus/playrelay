# PlayRelay

Let an agent play your game, watch what it does, and take over when you want.

PlayRelay connects an MCP client to a **development build**. The agent can ask to approach a gate by name. The game steers every tick, checks the rules and reports when the player arrives. No screenshots or timed key presses are needed to navigate.

## Set up Hermes

Send your agent this:

> Set up PlayRelay from https://github.com/Zeus-Deus/playrelay in my current Hermes profile. Follow the README, verify the tools, start a test broker and stop it. Don't change a game project yet.

On Linux, use Git, [uv](https://docs.astral.sh/uv/) and a version of Hermes that supports Agent Plugins v1. After reviewing the repository and approving its Python dependencies, install in the intended profile:

```sh
hermes plugins install https://github.com/Zeus-Deus/playrelay --yes-deps --enable
```

Check `hermes plugins list` for **playrelay · enabled**. Without dependency approval, a non-interactive install can leave the plugin disabled. Hermes manages its own copy. No separate checkout, skill, Docker service or special projects folder is required. The first launch downloads the MCP SDK. [Other MCP clients and Docker Compose →](docs/running.md#managed-mcp)

**Verify setup.** In a fresh Hermes session, find the nine PlayRelay tools. Call `relay_status`. If idle, call `relay_start`, check for `running: true` and `attached: false`, then call `relay_stop` and confirm `running: false`. Don't stop an existing session. This tests the connection, not gameplay.

## Connect a game

Installing the plugin gives the **agent** tools. The **game** still needs an [engine adapter](docs/adapter.md). Give your agent the project path or open it in the project. PlayRelay doesn't search your disk, edit the game or launch it automatically.

1. Call `relay_start`. It starts a private local broker or returns the current one.
2. Launch the integrated game with the returned `adapter_ticket` **path**. Don't paste the file contents into chat. Check `relay_status` for `attached: true`.
3. Ask the agent to play. `relay_describe` lists game actions, `relay_observe` reads the world, and `relay_act` sets a goal. Use `relay_wait` or `relay_events` to check the outcome and `relay_cancel` to interrupt a goal.
4. Call `relay_stop` when done. Closing the MCP connection also retires its broker. A new session gets a new ticket.

**Try a game:** [Unreal · Signal Garden](docs/running.md#build-the-unreal-example) · [Godot · Sunpost](adapters/godot/README.md) · [Bevy · Switchyard Courier](adapters/bevy/README.md) · [Offline browser game](examples/browser/README.md) (no MCP)

Tested on Linux with Unreal 5.8.3, Godot 4.8 and Bevy 0.20.1. Unreal 5.9 is a target, not a verified build. The managed player has no lab tools. [Diagnostics, replay, browser viewing and test results](docs/verification.md) depend on the adapter.

## Feature map

<details>
<summary>What works and how to verify it</summary>

| Goal | Exercise | Evidence and scope |
| --- | --- | --- |
| Keep moving during inference | [Shared seat scenario](integration/seat.py) | One goal, a silent client, advancing ticks and displacement. Unreal also tests a possessed pawn. |
| Interrupt and resume | [Local keyboard](integration/native.py) · [MCP + browser](integration/control.py) | Takeover cancels motion, held keys expire, old commands fail. A spectator gets no steering lease. |
| Explain a refusal | [Diagnostics](integration/diagnostics.py) | Compare player feedback with the inspector's event route and rolling timing samples. |
| Reproduce and correct an interaction | [Simulation lab](integration/lab.py) · [Fresh-process check](integration/regression.py) | Signal Garden only: compare a recorded failure with a rule change, then verify the result in play. |
| Scale a test | [Parallel workers](integration/parallel.py) · [MCP campaign](integration/campaign.py) | Separate Unreal processes and tickets. Speed changes affect fixed game steps, not all of Unreal. |
| Watch from another browser | [Station](playrelay/viewer/) · [SSH test](integration/tunnel.py) | Local JPEG stream and authenticated loopback forwarding test. No public service, audio or WAN performance claim. |
| Ship without the bridge | [Retail test](integration/retail.py) · [Depot staging](integration/depot.py) | Linux Shipping build and offline SteamPipe preview preparation, not a Steam release. |

See [verification and open gates](docs/verification.md) for what actually ran. A scripted player with a controlled regression is not autonomous game repair.

</details>

[Architecture](docs/decisions.md) · [Adapter contract](docs/adapter.md) · [Packaging](docs/packaging.md) · [Tests](docs/verification.md#portable-checks)
