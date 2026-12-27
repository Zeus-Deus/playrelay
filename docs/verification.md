# Verification gates

These are local results on Linux x86-64, not hosted CI results. Run the [build steps](running.md) first. Use a new private `RUN` directory for each batch. Run the native keyboard check in a private desktop, not against another person's active window.

## Every key and chained moves · 0.9.0

- `tests/fixtures/unreal/steer.py --case keys` in Unreal 5.9.0, headless and with `--render`: 360 cm/s walking, about 600 with Shift held, and walking speed again after letting go. Jump, crouch and number keys while moving, three jumps in one plan, and a widget menu operated by keys. Keys came up at the end of a move and on cancel. A key lost with the window focus was pressed again. Engine shortcuts, console and debugger stayed out of reach.
- `--case person`: a key sent through the engine's normal input path took the seat while the agent was sprinting. The game then saw the person's key down and the agent's Shift up, headless and with `--render`.
- `--case vault`: four leaps that the game only accepts from the ground. Each started within 3 ticks of landing. The same plan without `within_ms` failed at the second leap.
- A private copy of a large Unreal game, headless: four grapples over a gorge as one plan with `until: "landed"` took 14.3 seconds, three times out of three. The project's own script, which looks and waits between grapples, took 20.6. The next throw came 0.3 seconds after landing instead of 2.2. Throwing again in mid-air worked for all four but usually fell short of the last landing, which is that game's design.
- Not tested: a physical keyboard next to an agent holding keys, gamepad buttons, Windows and macOS.

## Forgotten games and sharper clips · 0.8.1

- `python -B -m integration.unused "$LATCH" --runtime "$UE" --out "$RUN"` left a rendered Unreal 5.9.0 game open in a private queue with one slot and a 60-second limit. It stayed open for 95 unused seconds while nobody waited. When another job queued, the game closed cleanly, the job started after 50 seconds, and the chat's next status said why. The default limit of 30 minutes was not waited out.
- `tests/test_seats.py` covers a person at the game's own keyboard, a chat that still reads its game, other chats that only look, and jobs that pass through the queue without waiting.
- `integration.clip` recorded the same fixture at 1600x900 with `--size`: 9.6 seconds took 4.9 MB, 261 times less than raw, at 23 pictures a second on a graphics card shared with other games.
- The recorder's settings were compared on three 8-second lossless game films at 1440x810, after the same JPEG step the game uses. VMAF rose from 91.5, 93.2 and 95.3 to 94.0, 97.5 and 98.7. Files grew from 9, 20 and 36 MB a minute to 20, 50 and 75.
- Not tested: closing a game in the Compose broker, and Godot or Bevy games with a waiting job.

## Play a finished build · 0.8.0

- One command on a laptop sent a 2.8 GB Unreal 5.9.0 Shipping build to a second Linux computer over SSH on a wired gigabit network and opened it there, full screen at the monitor's own 2560×1440. It took 52 seconds, 25 of them watching that the game stayed open. A capture of the window showed the game's main menu. The build had been exported on the laptop earlier the same day.
- Sending the same build again took about a second. Replacing it with another version of the same game took about five, and the checksums of its content files matched the source. `-windowed` after `--` gave a window instead of full screen.
- A copy cut off after eight seconds continued on the next try, and the checksums of all files matched. Sending to a game that was still open was refused.
- A second Unreal game opened in place on the same computer. Closing and listing worked from the laptop.
- `tests/test_play.py` covers saves, changed settings, dropped files, an interrupted copy, a second sender while the game is open, a crash at startup and refusals. It uses real `rsync` with stand-ins for SSH and systemd.
- Not tested: other desktops than Hyprland, a slow or remote network, Godot and Bevy exports, and different Linux distributions on the two sides. Windows and macOS are not supported.

## Small clips and a steadier queue · 0.7.0

- `python -B -m integration.clip "$LATCH" --runtime "$UE" --out "$RUN"` recorded the Latch fixture on Unreal 5.9.0 over managed MCP while the player looked around. A 9.4-second 720p clip took 2.1 MB, 481 times less than its raw frames. The game ran as many ticks as without recording. A second clip was finished when the seat closed. The fixture is a simple scene drawn unlit; detailed games compress less.
- The same offscreen fixture without a frame limit ran at about 600 frames a second and its picture froze within 20 seconds of play. With the new limit it delivered pictures for the whole 30-second run, also after the game applied its user settings. Unreal's own frame smoothing at 30 and an explicit `t.MaxFPS 0` stayed as they were.
- With the encoder held to 6, 15 and 50% of one processor core, 1080p clips of 20 seconds stopped within 12 seconds and played at the right length with fewer pictures.
- In an isolated network without IPv6, an Unreal job under `playrelay gpu` crashed at startup with 0.6.1 and started with 0.7.0.
- A graphics driver that does not answer, and a session folder that looks abandoned to a file cleaner, are covered by `tests/test_gpu.py` and `tests/test_broker.py`, not by a live overload or a day-long session.

## Unreal without IPv6 · 0.6.1

- `playrelay run --check` started a Unreal 5.9.0 test game on Linux in an isolated network. With IPv6 off, 0.6.0 exited at startup. 0.6.1 connected over IPv4 to the shared cache. Without an installed cache server it fell back to a cache in memory. With IPv6 on, the launch is unchanged. A cache server that was already running stayed up. One that PlayRelay started ended with the game, as Unreal's own setting asked.
- `tests/fixtures/unreal/steer.py --case shelf` now also retries from right below something out of reach and repeats short walks there. Both end as `stuck`.

## Free look, a private seat per chat and the player's picture · 0.6.0

- `tests/fixtures/unreal/steer.py` ran all eight cases on Unreal 5.9.0 with NullRHI: turning while walking, remembered places, walls, something overhead, following, ten frames a second, a limited camera and a scene that takes the controls. The largest turn is 3 degrees per tick. The older one-step control turned up to 45 degrees in one tick.
- Private copies of three first-person games turned 90 and -45 degrees to within 0.1 degree. After takeover the view stood still, the player drifted at most 1.2 cm and the old lease was refused.
- A model without instructions about the controls played one rendered game twice for a few minutes. With distances only it stood still for 72% of the time and never recognised the place. With `frame` and `see_ms` it followed a marked trail through a cave, and stood still for 52%. These are two single runs, not a benchmark. The remaining pauses mostly fall between moves. The second run used the build just before the final following fix.
- `tests/test_seats.py` covers the private seats. No long session with several chats was measured.
- Known limits: only the Unreal adapter has `steer`. Scripts that walk one step at a time still stop between steps.

## One link for your other devices · 0.5.2

- `python3 -B -m integration.tailnet --engine "$UE" --render --device "$SSH_ALIAS" --out "$RUN"` ran Signal Garden on Unreal 5.9.0 on one Linux computer and Chromium 159 on another, over Tailscale 1.106.6. The remote page showed about 15 pictures per second, took control and moved the player. A reload and a second page each returned the seat. Killing the browser with a key held stopped the player and returned the seat. Killing the station removed its Tailscale port, and the computer's other Tailscale mappings were unchanged.
- The same run kept two links open at once under `/playrelay/signal-garden/`, listed both, and closed the second when its broker stopped. It also stopped the whole Unreal process for 15 seconds with a key held from the other computer. The game kept its connection, the page recovered and the old input did not continue.
- A Godot game under `playrelay run` survived a 40-second stop with the same lease. On 0.5.1 an 8-second stop closed it. `integration.upgrade` moved 0.5.1 Godot and Unreal projects to 0.5.2, rolled back and followed again.
- Refusal of other accounts and tagged devices is covered by `tests/test_tailnet.py`, not by a live second account. Phones, mobile networks, a computer's first certificate and long sessions have not been measured.

## Low targets, unused games and launcher loss · 0.5.1

- `tests/fixtures/unreal/framing.py` ran on Unreal 5.9.0 with NullRHI. The 0.5.0 adapter lost a floor-level target beside the path. The new one reached and used it. With camera pitch limited to five degrees it refused with `out_of_view` instead of claiming arrival. The other Latch checks passed on the same build.
- In a private copy of a first-person game, 0.5.0 lost a candle on both approaches from inside the hall and 0.5.1 reached it on both. This is headless movement, not a rendered comparison. Neither version climbs a blocked stair.
- A live Latch game with `--idle-exit 60` stopped 61 seconds after its last action, not 60 seconds after launch. It also stopped after its launcher was killed, after a hangup and when a standalone broker reached `--idle-detach 60`. Memory use was not measured in these headless runs.

## Browser-native play and stream recovery · 0.5

- [Dusk Dispatch](web.md#qualification) completed delivery through MCP on Three.js r180 with Chromium 160, on WebGPU (SwiftShader) and WebGL2. The check verifies the courier in two rendered locations, the shared seat contract, keyboard interruption, pause, handback and restart. This is scripted gameplay, not model-led exploration. No hardware-WebGPU performance claim.
- `python -B -m integration.media --render --picture-loss --engine "$UE" --out "$RUN"` ran Signal Garden on Unreal 5.9.0. It holds a movement key, blocks only the JPEG socket for ten seconds and requires advancing simulation, neutral input during the outage, fresh video within five seconds of resuming, no new takeover, no replay of held keys, a fresh movement and a successful handback. It does not identify the cause of an unrelated game's stall or guarantee uninterrupted rendering on a saturated GPU.
- `python -B -m integration.render_queue "$GODOT"` uses a private display and separate projects. A second rendered launch waited, a headless check ran immediately, the first game opened its gate and the queued game produced a decoded frame after handoff. This tests admission, not driver isolation or GPU throughput.
- `integration.migration`, `integration.host_swap` and `integration.perception` use live Godot games. They exercise fork preservation and rollback, replacement of a disposable plugin while retaining the same broker, and newly visible routes with interruption. The host replacement test uses a changed version marker on the current code, not an update to a user's gateway. `integration.upgrade` separately checks a real prior installation.

## Project extensions and live control · 0.4

- `python3 -B -m integration.team --previous "$PRIOR" --runtime "$UE"` ran against a separate checkout of 0.3.1. A local Git clone upgraded its stock adapter, built and attached Signal Garden on Unreal 5.9.0, then rolled back. Game code and contracts were unchanged. The clone test uses local Git, not a remote push.
- The [Latch test](../tests/fixtures/unreal/extension.py) ran with `--auto` and `--plan` on 5.9.0. The game-owned binding exposed an aisle after a signal, revoked it, and completed a `follow` action with `at_gate`. The checks include motion, look, crouch, expiry, handoff and a door callback. This is headless engine input, not a physical keyboard test.
- `python -B -m integration.pursuit "$GODOT"` and its `--compose` variant ran with Godot 4.8. Each interrupted a pursuit through the human seat and reached the gate after a fresh decision. The SDK selected the objective; the director chose intermediate routes. `python3 -B -m integration.diagnostics_live --binary "$GODOT"` checked input expiry and a deliberately emitted warning.
- `python -B -m integration.station` tests pointer lock, touch and audio against a disposable adapter. Separately, a private Unreal 5.9.0 development fixture played two test tones through the game mixer. One headless Chromium tab saw two offscreen Signal Garden launches, received nonzero Web Audio after a gesture each time, took control, moved the player and handed back. Both processes exited normally. This does not measure speaker output, lip sync, high-latency networks or universal controller support.
- For release upgrades use the commands below with `PREVIOUS` pointing to 0.3.1. Real Godot, Bevy and Unreal launches exercised update, repeat launch, rollback, pin, follow and undo. These results do not transfer the earlier timed soak to this version.

## Managed project upgrades · 0.3

With the MCP test dependencies installed, set `PREVIOUS` to a separate, reviewed checkout of `v0.2.0` (legacy) or `v0.3.0` (managed). Each command creates a disposable game using **that release's installer**, not a fabricated old lock. Run from the current checkout:

```sh
python -B -m integration.upgrade --previous "$PREVIOUS" --engine godot --runtime "$GODOT"
python -B -m integration.upgrade --previous "$PREVIOUS" --engine bevy --runtime "$(command -v cargo)"
python -B -m integration.upgrade --previous "$PREVIOUS" --engine unreal --runtime "$UE_ROOT"
```

Require live MCP movement and interaction after the upgrade, a refused concurrent write, matching runtime release, no second rewrite, an unchanged descriptor, rollback, a pinned launch, follow and undo. Godot also exercises adoption. Add `--compose` to test the isolated managed broker. CI runs the real Godot transition and checks an earlier Unreal installation against the packaged sources. Unreal compilation and gameplay require a local engine.

## Continuous play and live viewing · 0.2

The following checks ran on Linux with development builds. Timing samples describe particular runs, not performance guarantees. Use private project copies and the [integration environment](running.md).

| Game | What ran | Result |
| --- | --- | --- |
| Signal Garden · Unreal 5.9.0 | `integration.lookahead` with a scripted two-second planning delay, 65-second minimum and drain | 63 actions, five refills, seven courtyards in 5,400 simulation ticks. Median completion-to-next-start gap two ticks, p95 three. |
| Latch · Unreal 5.9.0 | `integration.continuity --rooms`, then `--rooms --explore` on a fresh game | Both refused the blocked route, cancelled a queue on takeover and completed eight steps through a gate, panel, lift and exit. The test explicitly allows interactions by ID. It does not infer a quest from natural language. |
| Latch · changing visibility | `tests/fixtures/unreal/check.py --shutter` | Visibility loss stopped the pawn. The test explicitly opened the shutter and retried. Two intermediate navigation turns and a 500 cm lift ride. |
| Sunpost · Godot 4.8 | `integration.continuity --godot adapters/godot --objective Open` | Approach, queued interaction and synchronous `opened` event, 125 points. |
| Tidekeeper · Bevy 0.20.1 | `integration.continuity --targets gate beacon --objective 'Harbor safe' --explore --compose` | Visited the newly revealed beacon; both retired IDs remained in memory, neither was visible. |

Pass the executable as the first positional argument of `integration.continuity` or `integration.lookahead`; add `--unreal "$PROJECT"` for a built Unreal `.uproject`. `--seconds 1800` sets a longer minimum for the rolling benchmark. The run finishes its queue after that minimum, so elapsed time varies. The test fails rather than silently restarting a drained plan. The model is not in this benchmark.

A longer **scripted** run on an earlier controller snapshot and Unreal 5.9.0 completed 1,314 actions over 109,568 ticks in 1,826.11 seconds, including the final drain. Across 144 refills with a two-second delay, the median gap was two ticks, p95 three, maximum four. This predates final review corrections and transport integration; the shorter combined-build check above is separate.

A separate interactive development run used player-only stdio MCP. The agent chose two routes and appended a third during the second courtyard. It finished 26 actions and scored 3,600. The median sampled interval from an arrival to movement toward the next destination, **including** the interaction, was about 84 ms across eleven transitions. This was an earlier controller build and a short game, not a 30-minute model test.

In the [video stress test](media.md) the legacy adapter delivered 1.98 frames/s to the decoder under continuous control traffic. A paired media-only change delivered 16.07; ordinary observation p95 increased from 43 to 57 ms. A combined build delivered 17.34 with observation p95 of 53 ms. In that run, while video reads were deliberately stalled for 600 ms, cancel completed in 41 ms and takeover in 17 ms. These are short local samples, not browser FPS or a guarantee for other scenes. `integration.control` independently verified real Chromium keyboard input, queued-action interruption and handback against the rendered game. The spectator-only `watch` command was exercised on a managed game alongside a live `test` media case. Both native and Compose [two-game checks](sessions.md) verified isolation.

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
