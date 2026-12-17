# Play while the model thinks

Give the player a short route and let the game steer. The agent can inspect a changed objective, reason about the next turn and add more steps without releasing the controls. No model runs on the render thread. A second model is not required.

## A player turn

1. `relay_observe` returns the current player lease, driver and visible state. If a human owns the seat, **do not** try to acquire it. `relay_discover` lists available actions, what is visible now, and last-seen IDs from this seat. Use the actual IDs and preconditions from this game.
2. Call `relay_plan` with `lease` and `steps`. For example, in Sunpost, queue `[{"action":"approach","target":"gate"},{"action":"interact","target":"gate","until":"opened"}]`. The receipt means queued, not completed.
3. Plan ahead while it runs. `relay_progress(id, refill=4, timeout_ms=10000)` returns when at most four steps remain, the plan ends or the wait times out. Set the refill threshold high enough to cover the slowest expected reasoning turn. Omit the timeout to poll. If still running, call `relay_plan` with the same `lease`, `append` set to the plan ID, `offset` equal to its `total`, and the additional `steps`. A late or duplicate append fails with `stale_plan`; read progress again rather than replaying a mutation.
4. Check `state`, `reason`, completed steps and the resulting `relay_observe` world. The gate must actually be open. Tick deltas measure game time between actions, not browser frame rate or model latency. After `relay_cancel`, human takeover or a disconnect there is no automatic resume. Observe again after handback and make a **new** decision.

Keep the planned horizon short around choices. A human turn clears the old queue, not just the current steering goal. Don't append speculative purchases, dialogue choices or other irreversible actions.

## Exploration without a route

Use `relay_explore` with the current `lease` and `limit` (1–16 distinct targets). The controller rechecks visibility at each stop, preferring objects in range, then XY proximity and stable ID. Optional `targets` narrows the search. No interactions run by default. To allow opening the gate and lighting the beacon in Tidekeeper, also pass `interact: ["gate", "beacon"]`. The beacon only becomes available after the gate opens. The broker does not search the scene for it.

This is a bounded visit policy, not a quest solver or path planner. Empty candidates means `exhausted`, **not** proof that every area is reachable. Last-seen IDs are a rolling memory of up to 256 observed entities per lease, not extra authority. A missing target must become visible again before the player can use it. The game supplies navigation, sight rules, usable interactions and any traversal links. An inaccessible target can stop a run. Re-observe and change route rather than spinning on a blocked action.

## Protocol and limits

- `plan`, `explore`, `progress` and `discover` are broker operations with **player** permissions. The broker calls existing v1 actions using the original lease. An older game adapter can participate if its player observations include `driver`, `tick`, `seq`, `goal` and `entities` with stable IDs and `in_range`, its description lists player actions, and it publishes sequenced movement events. An old broker must be updated separately.
- There is one plan per attachment, at most 32 pending steps and 64 recent step records. `base` is the index of the first retained step. A running plan refuses an unrelated `act` or replacement plan. Append is for explicit plans only. A drained plan ends `done/queue_empty`. No input is invented if the model misses a refill. A full horizon can hide inference time, **not** eliminate every pause.
- The game owns movement every tick. Between steps the broker waits on events and checks the next target; this can take a few ticks. `approach` requires its declared completion (default `arrived`), an empty movement goal and confirmed range. Other actions finish on acceptance unless the game or `until` specifies a completion event. Use a uniquely meaningful event for that action and target. An accepted interaction alone is not evidence of its effect. Use [scenario assertions](scenarios.md) for results.
- An event gap, refusal or expired wait ends the plan. `timeout_ms` on the initial plan or exploration bounds each event wait in **wall time** (100–60000 ms, default 15000). Don't pause a lab or fast-forward across an event history while expecting this real-time controller to wait indefinitely. Failure cleanup attempts to cancel the same lease. If `stop` is `unconfirmed`, inspect the live seat before sending new commands. An adapter failure or disconnect can leave the outcome unknown.

See [the real-game continuity test](../integration/continuity.py) and [the rolling route benchmark](../integration/lookahead.py). The benchmark injects planning delays into a scripted route. It is not a model benchmark.

## Choose a destination, not a script

With a fresh player lease, try `relay_pursue(lease=lease, target="gate", route_action="sail", use="interact", limit=8)` in Sunpost's `--pilotage` mode. Check `relay_progress` with the returned ID. The [live test](../integration/pursuit.py) uses the official MCP SDK. It interrupts the first attempt, proves the old lease is stale and starts a new pursuit. The client never lists the waypoints.

- `via` optionally authorizes approaches to named, visible intermediate landmarks. `route_action` authorizes the named traversal of **any currently offered route** for that action. Omit it if you don't want that. The game must declare a route completion event. Unobserved targets and remembered IDs are not permission to move.
- At each boundary, prioritize a visible destination; otherwise prefer a route marked `toward` it, then the nearest eligible option (including height when known). Each intermediate ID is tried once per kind. There is no global map search. `no_path` means no remaining authorized choice, not proof the destination is unreachable.
- `limit` bounds actions including the optional `use` at the destination. `target_used` means the game accepted that action and any declared completion was observed, not that the objective changed. Read the resulting state. On failure check `reason` and `stop`; a new turn needs a fresh observation, not an automatic retry.
- In a plan, `target_kind` distinguishes visible `entity`, finite `choice`, offered `route` and `none`. A game-declared `completion` cannot be replaced with a client `until`. Targeted completion must name that target. `max_ticks` optionally limits a declared event in simulation ticks; wall time remains a separate bound. Games must disambiguate events and enforce preconditions on the game thread. No model is in the tick loop.
