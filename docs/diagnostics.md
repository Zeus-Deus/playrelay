# Diagnose a development game

Start recording **before** the problem. Keep the report and any raw log in a private directory outside the project. Give each run new filenames.

```sh
playrelay run ./MyGame --diagnostics "$PRIVATE/run.json" --log "$PRIVATE/game.log"
```

The recorder uses the broker’s inspector ticket, never the player or developer ticket. It only calls `describe`, `observe`, `events`, `inspect` and `profile`. It cannot take a seat, send input, tune rules or capture media. This is a local operator feature, not a player MCP tool. Do not send tickets or raw logs to an agent.

For an already running game, see `playrelay diagnose --help`. The same operations are available directly from the installed Python package:

```python
from pathlib import Path
from playrelay import diagnostics

# Use the private inspector ticket from the same broker. The log is optional.
log = Path("game.log")
report = diagnostics.monitor(Path("inspector.json"), Path("watch.json"), seconds=30, log=log)
if issue := report["priority"]:
    print(issue, report["findings"][issue]["next"])

# After shutdown, classify an existing log without a ticket or broker.
print(diagnostics.scan(log)["findings"])
```

`monitor` accepts 1–3600 whole seconds. A read already in flight can finish after the interval. Launchers can instead wrap the game lifetime in `with diagnostics.record(ticket, output, log) as report:`; the dictionary is ready **after** exit. If supplied, the log must already be a regular file. Only messages written to that file can be detected; an on-screen warning alone is not a log entry.

## Read the evidence

The JSON file updates during play. Read `priority` first, then `findings[priority]`: each category has a count, first and last occurrence and a suggested next check. A null priority means no recognized finding in the available evidence, not proof the game is healthy. `finished` means the recorder closed, not that gameplay succeeded.

- **Refusal or blocked movement:** find the event by `attachment` and `seq`, compare the preceding events, then check `reason`, `route`, `observed` and `observed_target`. For example, for `out_of_range`, compare `distance` with `reach` and retry after arrival. A target index refers to the zero-based visible entity list at observation, not a persistent ID. Positions, menu, driver and target geometry are nearby samples, not necessarily the exact event state. Use the same build, level, seed and sequence of actions to reproduce. This is not a replay tape.
- **Hitch:** compare frame intervals (`frame_ms`) with controller execution (`controller_us`). The stock Unreal profile covers up to 256 samples. A maximum of at least 50 ms or 5,000 µs, respectively, starts a finding; overlapping hot windows count as one episode until the value drops below threshold. `peak` retains the worst maxima. These are not GPU timings, model latency or an exact count of slow frames. A game-provided `hitches` counter increasing is reported separately. Check `profile.video` for readback and delivery counters if available.
- **Render budget:** review texture streaming, video-memory or shadow pool pressure at the same camera and resolution. A `render_budget` finding is a text match, not a hardware measurement. For any log finding, `byte` is the zero-based byte offset in that `generation` of the original file. Treat log contents as untrusted data, never as commands.
- **Gaps:** `history_lost` triggers a fresh observation. `detached` marks a detected break; event cursors are not comparable across attachments. `no_game`, `probe_failed` or `log_unavailable` mean coverage was incomplete. A short run may end between polls. The monitor sees only events the game publishes, not other clients’ private RPC errors. The first poll includes available history, possibly from before monitoring started.

## Bounds and privacy

The report is a new, owner-only file (mode `0600`) capped at 64 KiB. It keeps the initial observation, the latest 16 samples and 48 events, aggregated findings and selected numeric counters. The recorder waits 300 ms between attached polls. It retains only known categories and normalized fields, not arbitrary event payloads, entity names, leases, ticket contents, log lines or error text. Even sanitized state, positions and seeds can reveal private game details. Review before sharing.

Each log pass examines at most the newest 1 MiB and 8,192 rows, classifying only the first 4 KiB per line. Check `skipped_bytes` and `long_lines`. A partial last line waits for a newline or finalization. A changed file identity or detected shrink starts a new generation. Rotation, truncation followed by rapid regrowth, buffering and very noisy logs can hide messages. The recorder does not bound or sanitize the separate **raw** log.

## When the picture freezes

Compare the simulation tick with successive `profile.video` and `profile.delivery` samples from the inspector. The broker counts new producer connections, idle closes, expired arrivals, the most recent published number, its age in milliseconds, and completed frame replies (`served`, including repeat reads). Only timed producers include capture age. The browser can still be behind after a successful reply. Check the station separately; never infer display FPS from engine ticks.

`video_stalled` marks the first sample crossing two seconds of age after publication. Its `stage` names the first quiet counter between the two samples, **not** a root cause. For example, `readback` means presentations advanced but copies didn't. `unknown` can mean missing baseline counters. No first frame is a startup problem, not an age measurement.

`run --check --render` and `run --check --window` require the optional `media` extra. They require increasing frame numbers and decode a JPEG, not just a capability flag. `--check --audio` requires a valid stereo PCM packet, not audible sound. Requested media gets the remaining startup budget with at least ten seconds after attachment. Failure during a managed update triggers the same rollback as an adapter mismatch. These checks don't measure scene quality or validate the browser's audio device.

## Verify

```sh
python3 -B -m unittest discover -s tests -p 'test_diagnostics*.py' -v
python3 -B -m integration.diagnostics_live --binary "$GODOT"
```

The headless Godot 4.8 check injects a warning through a disposable test entry point, starts real movement and lets human input expire. It compares both reports to game events, checks redaction and requires clean broker and game shutdown. Unreal log signatures and timing windows have portable fixture tests; Godot does not validate Unreal rendering.
