# Game QA from a player ticket

`playrelay test` runs a JSON case against an **already attached** development game. It neither launches nor resets the game. Use a fresh, disposable save and a dedicated player seat with no other automation. A passing action can change the world even if a later check fails.

## Run the same case in CI

From the repository root, with [Godot 4.8](../adapters/godot/README.md) or the [development Bevy example](../adapters/bevy/README.md) built:

```sh
set -eu
python3 -B -m integration.scenarios --godot godot > sunpost.json
python3 -B -m integration.scenarios \
  --bevy "${CARGO_TARGET_DIR:-adapters/bevy/target}/debug/examples/courier" > courier.json
```

Either job stands alone. To run both in one job, pass both flags to one invocation. Each starts its own non-lab broker and headless game, invokes the CLI as a subprocess and checks that both processes exit cleanly and the broker retires its tickets. The JSON includes **expected failures**: an early interaction, a headless frame probe, a deliberately timed-out route and a changed objective compared with the pre-delivery baseline. The harness checks the exact failures, cancellation, mid-route handback, arrival and delivery. A harness exit of zero means those expectations held.

## Write your own case

Start a [private broker and game](../adapters/godot/README.md#watch-and-take-over) with the same absolute `SESSION` directory. First run a read-only discovery case. Use the returned player action names and visible IDs to choose targets. Do not copy ticket contents into the case.

```sh
printf '%s\n' '{"version":1,"steps":[{"op":"discover"}]}' > discover.json
playrelay test "$SESSION/player.json" discover.json
```

For Sunpost or Switchyard Courier, save this as `delivery.json`:

```json
{
  "version": 1,
  "steps": [
    {"op":"discover", "actions":["approach","interact"], "visible":["gate"], "absent":["hidden"]},
    {"op":"check", "field":"ui.menu", "equals":false},
    {"op":"sample", "field":"objective"},
    {"op":"approach", "target":"gate", "timeout_ms":15000, "stuck_ms":2000},
    {"op":"check", "entity":"gate", "field":"in_range", "equals":true},
    {"op":"interact", "target":"gate", "field":"objective", "equals":"Open"}
  ]
}
```

```sh
# Capture only from a reviewed, known-good build.
playrelay test "$SESSION/player.json" delivery.json --out passing.json
# On a fresh instance of the same game at the same starting point:
playrelay test "$NEXT_SESSION/player.json" delivery.json --baseline passing.json --out candidate.json
```

**Exit codes:** `0` pass, `1` gameplay, regression or connection failure, `2` invalid input, ticket or artifact setup. After argument parsing, stdout contains one JSON report. `--out` also creates a new private file for the live run, including failed steps. It never replaces an existing path; choose a fresh name per job. Use a CI job timeout too: an in-flight client request or cleanup can outlast a step budget.

## Step reference

Cases are UTF-8 JSON objects up to 64 KiB with `version: 1` and 1–64 ordered `steps`. The runner validates every step and required ticket role before any calls. Unknown keys, duplicate JSON keys, extra operations, paths to files, scripts and arbitrary RPC arguments are not part of this format. IDs use 1–64 ASCII letters, digits or `_.:-`. Use integer milliseconds, not seconds.

- **`discover`** lists sorted visible entity IDs and player action names (up to 256 of each). Optional `visible`, `absent` and `actions` are lists of distinct IDs to require, exclude or require as player actions. `absent` only tests visibility. The runner never sends an action to probe an invisible ID.
- **`check`** reads a required `field` from `observe` or from one visible `entity` by ID. A dot separates object keys, not array indices or expressions. `equals` is a boolean, finite number or string up to 1024 characters. Comparison is type-sensitive: `false` is not `0`, nor is `1` the same as `1.0`. Missing values fail.
- **`sample`** takes the same `field` and optional `entity`, but no `equals`. It fingerprints the value for comparison with a prior run. Pick stable fields like objective, score or menu focus rather than clock values or exact moving positions.
- **`approach`** starts one declared action on the visible `target`. It follows event cursors through unrelated pickups, then requires `arrived`, an idle goal and that same target visibly `in_range`. Lost event history is a failure, not inferred success. A changed lease stops the run. `timeout_ms` is 100–60000 (default 15000). `stuck_ms` is 100 through the timeout (default 2000, capped at timeout). No change in numeric `self.x/y/z` over that window distinguishes `stuck` (ticks continued) from `tick_stalled`. This detects stationary motion, not circling; the total deadline covers the latter. On failure it tries to cancel a still-matching goal with the original lease. A timeout is not permission to retry; inspect current state before continuing.
- **`interact`** requires a visible, in-range `target`, plus a `check` condition. The condition must be false before the action and true on the following observation. A receipt, missing field or already-completed objective cannot pass. This is a synchronous interaction check, not a delayed quest watcher.

### Opt-in handoff and frames

Only supply the extra ticket for a test you intend to run. Both must be from the player's broker. Example `handoff.json`:

```json
{"version":1,"steps":[{"op":"takeover","target":"gate"},{"op":"approach","target":"gate"}]}
```

```sh
playrelay test "$SESSION/player.json" handoff.json --human "$SESSION/human.json"
```

`takeover` uses the route options above. Choose a target far enough away to observe motion. It interrupts with a human ticket, checks the stopped goal, releases in cleanup and requires fresh player authority. The old player lease must be rejected during and after handoff. This tests the remote seat, not a physical keyboard. A real user taking control unexpectedly is not forcibly released.

For an adapter **already streaming** video, save `frames.json`:

```json
{"version":1,"steps":[{"op":"media","duration_ms":3000,"min_frames":6,"max_control_p95_ms":150}]}
```

```sh
playrelay test "$SESSION/player.json" frames.json --spectator "$SESSION/spectator.json"
```

`media` alternates spectator frame reads and player observations at up to 20 polls/s. It checks advancing ticks and distinct increasing frame numbers, not unique pictures. `duration_ms` is 250–10000 (default 2000); `min_frames` defaults to 2 and cannot exceed the poll budget. `max_control_p95_ms` is an optional 1–10000 limit. Evidence includes duplicates, not-ready polls, decoded JPEG byte counts including repeats, observed frames/s and nearest-rank p95 client times for frame retrieval (including base64 and marker checks) and observation. These are not render FPS, pixel correctness, input lag or simultaneous-load measurements. Headless adapters without video should fail with `insufficient_frames`.

## Read a failure

Inspect `error`, the one-based `step`, and `steps` up to that point. `tick` and `seq` are separate clocks; `elapsed_ms` is client wall time. For `state_mismatch`, check the named field in your game, not just the preceding action receipt. For `regression`, compare that step with the corresponding baseline. Only a passing report with the same case digest and step sequence is eligible. `discover` compares the full sorted inventory; `sample` compares selected scalar state. Other steps rerun their explicit checks. Times, event counters and frame measurements are not compared as exact values. A baseline is a trusted test input, not a signed attestation or a replay.

Keep artifacts private. Reports include public names/IDs and hashes, not raw observations, action arguments, leases, ticket paths, error details or images. Hashes of low-entropy values are not anonymization. Use public IDs and non-sensitive test fields. Do not upload the session directory, game logs or role tickets as CI artifacts.
