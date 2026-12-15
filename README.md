# PlayRelay

Give an agent the controls, watch it play, then take over without restarting the game.

PlayRelay connects MCP clients and a CLI to **existing games that opt in**. An agent asks to approach `gate`. The game checks what the player can see, steers every tick without waiting for another response, and emits an arrival or refusal. The next decision comes from the current state, not from guessing how long to hold a key.

**Development release.** Tested on Linux with stock Unreal Engine 5.8.3, Godot 4.8 and Bevy 0.20.1. Unreal 5.9 is the project target, not a verified build. No engine fork or access to arbitrary retail games is required or provided.

## Try it

- **Play now:** [Build Signal Garden as one offline HTML file](examples/browser/README.md). Take over from a local autopilot, light three beacons and leave through the gate. The browser runs the same C++ rules as the Unreal sample, with a different renderer.
- **Run a live agent:** [Build the Unreal plugin and connect an MCP host](docs/running.md). Use a real native viewport, or run without rendering. No model API key is needed for the scripted tests.
- **Try another engine:** [Sunpost on Godot](adapters/godot/README.md) has a playable harbor. [Switchyard Courier on Bevy](adapters/bevy/README.md) is a headless delivery game.

## Feature map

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

## Design

```text
MCP stdio / CLI / browser station → role-bound client → local broker
                                                          ↕ protocol v1
                                                adapter → game rules
```

[Protocol](protocol/) owns permissions and argument schemas. The broker owns session credentials and event waits. The game owns movement, visibility, actions and outcomes. Only an explicit simulation implementation can fork or replay. The development adapter is not a Python console or a file editor.

[Adapter contract](docs/adapter.md) · [Design decisions and research](docs/decisions.md) · [Packaging](docs/packaging.md)

## Run the checks

From the root with Python 3.10+:

```sh
python3 -B -m unittest discover -s tests -v
```

No Python packages are needed for this suite. The native rules test requires a C++17 compiler and skips if one isn't available. The [CI workflow](.github/workflows/checks.yml) adds the official MCP SDK, Chromium, Godot and Bevy. Licensed Unreal builds run separately.
