# Adapter contract · v1

An adapter is a game component, not a second broker. Game code decides which entities and actions exist. Do not expose an actor registry, internal names, arbitrary method invocation or hidden diagnostics to a player.

## Attach and exchange

1. Start a private broker. The launcher passes the adapter ticket path to a development game. The JSON file holds integer `v` = 1, `role` = `adapter`, a loopback TCP `port` and a random `token`. Do not log the file. The broker owns exactly one attached connection at a time.
2. Connect to `127.0.0.1`. Send a single `{v, token, op: "attach", args: {}}` message. Require a versioned result containing boolean `lab`. A game may enable fewer capabilities, never more. Ignore developer mutations unless the game has opted into a disposable lab separately.
3. The adapter now receives `{v, id, role, op, args}`. `id` is a positive per-connection correlation number. Reply exactly once with `{v, id, result}` or `{v, id, error: {code, message?, details?}}`; results and details are objects. No ticket is forwarded. Only trust roles from that connection.
4. After advancing the event ring, push `{v, seq}` with a strictly increasing sequence. The broker implements `wait` by sleeping outside the game then requesting `events`. Legacy adapters may publish `{v, frame: {number, jpeg}}` on this socket. New Unreal builds request `args: {media: "jpeg-v1"}` on attach and receive an ephemeral capability for a [separate media connection](media.md). No game action goes through that connection.
5. The broker executes [plans and exploration](continuous-play.md) through ordinary player requests. Do not implement a second scheduler or expose privileged traversal commands. Recheck the lease and game rules on every mutation. Refuse without side effects: a plan step with `within_ms` asks again until the game accepts.
6. On channel failure clear held inputs, cancel pending movement and revoke old authority. Do not retry mutations on reconnection. A timeout does not say whether an action executed.

Notation above describes fields, not literal wire bytes. Send one compact UTF-8 JSON object per line, terminated by LF. The broker accepts up to 64 KiB for requests and 2 MiB for responses including LF. Use finite numbers and integral sequence values up to `2^53 - 1`. Client calls use one connection per request and omit the adapter-only `id`. The SDK and CLI share [operation schemas and authorization](../protocol/operations.py); test raw calls as well as advertised tools. Tools are role-scoped; consult `describe` for actual game support, not just tool presence.

## Play and inspect

- `describe`: identify `engine`, `game`, fixed `rate`, `capabilities`, and `actions`. Each action declares `name`, owning `mechanic`, `version`, `permission`, target requirement and human-readable `precondition`. The engine must check the precondition again at execution.
- `observe`: return `tick`, `seq`, `driver`, `self`, visible `entities` with stable IDs, `objective`, `goal` and `ui`. Position and entity-specific fields are game-defined. Avoid screen coordinates. For the demo, `self.x/y` are world units and each beacon advertises `in_range`, `active` and `usable`. Omit private routes. Never give a spectator the lease.
- `act` and `cancel`: require current agent authority. A successful `approach` starts a controller, not a blocking path traversal. A refusal must not teleport, pick up or activate anything. Report completion separately. Distinguish `unknown_target` from `out_of_range` without revealing hidden actors.
- `events` and `wait`: return events after the supplied `after` cursor. A sequence identifies event order, not elapsed time. On `lost`, re-observe. `wait` takes 1–30000 ms and returns `timed_out` when empty. Cancelling an MCP request stops result delivery, not a previously accepted action.
- `takeover`, `input`, `release`: the human client sends the entire current button set. Empty means release. Handoffs clear queued and held input, cancel navigation and rotate leases even when returning to the same driver. A local player has priority over the remote driver. Test stale leases after takeover **and** after handback.
- `inspect`, `profile`: diagnostics are read-only. Report the consuming subsystem, hidden rejection cause and timings here, not in player observations. The Unreal timing window is the last 256 controller samples, not a GPU profiler.

## Unreal project plugin

Use the sample [project descriptor](../examples/SignalGarden/SignalGarden.uproject) and [module rules](../examples/SignalGarden/Source/SignalGarden/SignalGarden.Build.cs) as the opt-in recipe. Keep the Shipping/Test deny lists, platform filter and compile guard together. The public interface is [PlayRelay.h](../adapters/unreal/PlayRelay/Source/PlayRelay/Public/PlayRelay.h).

1. Bind one `IWorld` per playable world. It must outlive the session. Implement safe observation, fixed-step movement and synchronous cancellation. The [course](../examples/SignalGarden/Source/RelayCourse/RouteMode.cpp) binds a real pawn with direct steering; it is not a general NavMesh planner. [Garden](../examples/SignalGarden/Source/SignalGarden/GardenBinding.cpp) uses an obstacle graph instead.
2. Register versioned `FMechanic` values before connecting. Duplicate mechanic IDs and duplicate action names are rejected. The callback receives the actual world to mutate. Do not capture the live world in a callback that may run against a fork. Unregister before unloading code: removal resets lab work, rotates control and cancels motion.
3. Call `FSession::Tick` from the game thread with delta seconds, local button mask and an explicit handback edge. Do not synchronously call out to the model. The adapter reads a bounded number of messages per tick, carries fixed-step remainder and clamps long stalls. The game loop remains responsible for rendering and input focus.
4. Optionally implement [ISimulation](../adapters/unreal/PlayRelay/Source/PlayRelay/Public/PlayRelaySimulation.h). Capture all authoritative state, including RNG, held buttons, pending motion, configuration and game clock. `FSnapshot::Capture` is for self-contained copyable values only. Copying a pointer to a live actor does not fork it. Apply declared changes atomically and digest a stable field order, never raw struct padding.
5. Verify the [same seat test](../integration/seat.py) before adding engine-specific checks. [Godot](../adapters/godot/) and [Bevy](../adapters/bevy/) supply separate hosts and games, not special cases inside the broker.

## Simulation limits

The Unreal lab retains up to 16 named checkpoints and four recordings in process memory. Each recording has at most 216000 fixed ticks and 8192 boundary writes. Overflow makes the tape unusable, not partially verified. A replay checks a snapshot digest, action outcomes, post-action and per-tick digests, including interruptions. It returns the first different boundary and first changed action outcome separately. Only the first 128 outcomes are returned. The digest is for divergence detection, not authentication.

`pace` scales the game's deterministic controller (0–32); `step` advances 1–600 ticks while paused. A human takes over at normal speed. Restore invalidates leases and increments revision; the event cursor remains monotonic. `branch` works on a disposable copy. `tune` requires an idle simulation, current lease and expected revision. Signal Garden allows integer `arrival` and `reach` in 48–140 independently, intentionally permitting a negative test. This is data reload, not C++ or TypeScript hot swapping. Neither checkpoints nor the raw tape survive game exit.
