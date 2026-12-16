# Verification gates

These are local results on Linux x86-64, not hosted CI results. Run the [build steps](running.md) first. Use a new private `RUN` directory for each batch. Run the native keyboard check in a private desktop, not against another person's active window.

## Portable checks

### Project launch

`python -B -m integration.projects` also ran against fresh copies of three games without a preinstalled adapter. These fixtures implement the documented gameplay contracts. Latch (Unreal 5.9.0) opened its gate and removed collision. Night Shift (Godot 4.8) changed its objective to Open. Tidekeeper (Bevy 0.20.1, Compose broker) unlocked its second target; a separate seat test lit the beacon. The shared launcher check includes duplicate launch rejection, movement, arrival, interaction and teardown. It doesn't establish support for arbitrary projects.

On Linux with stock Unreal 5.9.0, `init --custom` and `run` built Signal Garden and connected it to a managed player. The player reached Aurora and activated it for 100 points. Direct `run --mcp` also passed. A separate `run --render` test of this sample decoded 15 changing 1280×720 frames after asset prewarm and confirmed courier motion in both the observed world and the image. These are native engine results, not a web export. The longer historical campaign below used a different build.

For the already integrated samples, use `python -B -m integration.projects examples/SignalGarden --custom --runtime "$UE" --target aurora`, `python -B -m integration.projects adapters/godot --custom --runtime "$GODOT"`, or `python -B -m integration.projects adapters/bevy --custom --example courier`. Use disposable copies: the test runs `init`, launches a real game, checks movement, arrival, range and interaction, then stops the session. Add `--stdio` to exercise the standalone player MCP route. `--compose` selects the optional Docker broker.

### Test suite

Run the first command from the root with Python 3.10+ and no packages. The native rules test requires C++17 and skips if no compiler is available. The integration checks need the QA environment in [running](running.md).

For managed MCP, build the [Bevy courier](../adapters/bevy/README.md) and run `python -B -m integration.mcp_managed --courier adapters/bevy/target/debug/examples/courier`. Add `--compose` to test Docker instead. This checks discovery with the broker off, concurrent start, invalid requests, explicit stop, restart, EOF and a delivery in a real game. Compose mode also inspects the running container and checks removal. No engine SDK or game is installed by `relay_start`.

```sh
python3 -B -m unittest discover -s tests -v
python -B -m unittest discover -s integration -p 'mcp*.py' -v
python -B -m unittest integration.viewport_test -v
python -B -m integration.viewer
python -B examples/browser/build.py "$RUN/game.html"
python -B examples/browser/test_browser.py "$RUN/game.html"
```

The first suite includes native C++ game tests when a compiler is present. The SDK suite uses a real stdio client and server with a controlled peer; warnings about unlisted tools are expected in negative permission cases. The viewer suite uses a controlled frame source. Neither suite by itself proves game integration. The separate offline browser test played all three gardens, restarted, and tested touch, manual control and the map.

## Running games

```sh
python -B -m integration.seat --engine "$UE" --out "$RUN/pawn" --course
python -B -m integration.seat --engine "$UE" --out "$RUN/garden"
python -B -m integration.diagnostics --engine "$UE" --out "$RUN/profile" --course
python -B -m integration.native --engine "$UE" --out "$RUN/keyboard" --window
python -B -m integration.capture --engine "$UE" --out "$RUN/frames" --render
python -B -m integration.control --engine "$UE" --out "$RUN/controls" --render
python -B -m integration.tunnel --engine "$UE" --out "$RUN/forward" --render
python -B -m integration.lab --engine "$UE" --out "$RUN/lab"
python -B -m integration.parallel --engine "$UE" --out "$RUN/parallel" --workers 2
```

- **Seat:** Unreal 5.8.3, [Godot 4.8](../adapters/godot/README.md) and [Bevy 0.20.1](../adapters/bevy/README.md) each advanced through a 250 ms gap with no player calls. The shared test requires displacement, interrupted motion, input expiry, old-lease rejection and arrival. The pawn course also checked possession and opening the gate. Godot completed a delivery; the Bevy cart cleared its gate under both manual and semantic controls.
- **Native:** while a goal was active the local S key took control and moved the courier. M opened and closed the map. Tab issued new agent authority and the courier arrived at the gate. Focus the game window before following the prompts.
- **Browser:** the official Python SDK negotiated MCP 2025-11-25. A Chromium spectator watched the native render while a second page interrupted an outstanding wait, drove, toggled the map and handed back. The separate SSH fixture used ephemeral keys, a pinned host key and loopback forwarding restricted to the viewer. Cutting the connection while moving stopped input and restored agent authority. No public SSH service or second physical network was tested.
- **Image admission:** black imagery and a stale frame with a shader message exposed gaps in earlier checks. The capture now drains 12 successive frames with no pending assets, checks the next 15 and compares the central pad with independent displacement. In one concurrent run 3,565 pad pixels changed above the threshold and the courier moved from (800, 480) to (1110, 360). The 1280×720 JPEG receiver measured 9.8 fps over that short interval. This is not a native frame-rate or latency benchmark.
- **Parallel:** two headless Unreal processes with distinct seeds rejected each other's leases. Both measured about 15.5× simulation speed during a short 16× test. Each replayed 401 fixed ticks and two actions; correcting the arrival distance changed the score from 0 to 100. Separate user directories do not isolate arbitrary shared game backends.

## Campaign and repeatable failure

```sh
python -B -m integration.campaign --engine "$UE" --out "$RUN/play" \
  --seconds 1800 --render --experiment --takeover
python -B -m integration.regression --engine "$UE" --out "$RUN/fresh" "$RUN/play/experiment.json"
```

The experiment deliberately sweeps a rule, rather than claiming the default game is broken. In the observed run, 84 worked and 88 was the first **sampled** arrival distance that left Aurora out of reach. The developer applied that setting to the disposable game. The player received `out_of_range` even after arriving. Replaying the same recorded inputs reproduced it. Changing arrival to 84 on a copy changed the interaction outcome at tick 400. The live corrected simulation then matched the candidate digest. A fresh process independently reproduced the refusal and verified the correction on Aurora, Solstice and Vesper.

The timed player is [a deterministic policy](../integration/policy.py) using MCP, not an LLM. Timing excludes startup, the experiment and the final replay. `timeline.jsonl` captures events and periodic diagnostics; `campaign.json` records actual elapsed time and replay verdict. Also check `exits.json` and the command exit status. These reports do not contain a portable copy of the full input tape. Only the two-action experiment is re-runnable in a new game from its report.

### Recorded run

In an isolated rendered Unreal 5.8.3 run the scripted client played for 1,800.12 wall-clock seconds at normal speed. It logged 108,007 simulation ticks, 1,309 boundary writes, 435 activations, 144 gate openings and two automated browser turns (four handoffs). All 1,889 delivered events were consecutive. The in-memory replay matched throughout and finished with digest `3b0d22209527e47c`. The game and broker both exited zero. Earlier interrupted desktop jobs are not counted. This was a pinned build; subsequent host, forwarding and capture changes received shorter runs, not another 30-minute test.

A separate interactive agent run used player-only stdio MCP against a headless game. The agent chose named routes from observations, with the client waiting for arrival events. The game reported all three gardens completed, gate open and 3,600 points. That session did not use developer tools or perform the scripted regression.

## Still open

- Qualify Epic's experimental WebGPU target with a compatible build host. The offline preview is **not** that export.
- Test real third-party projects, additional mechanics, Unity, networked games and less deterministic physics. This is not generic Unreal world serialization.
- Test independent model-led discovery and source changes in a disposable build, followed by rebuild, bug-specific regression and human review. Live rule edits are not source-code hot reload.
- Qualify long-distance audio/video, sustained latency and resource limits, other operating systems and the [distribution pipeline](packaging.md). No public streaming service or Steam upload has been tested.
