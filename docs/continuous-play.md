# Play while the model thinks

Give the player a short route and let the game steer. The agent can inspect a changed objective, reason about the next turn and add more steps without releasing the controls. No model runs on the render thread. A second model is not required.

## A player turn

1. `relay_observe` returns the current player lease, driver and visible state. If a human owns the seat, **do not** try to acquire it. `relay_discover` lists available actions, what is visible now, and last-seen IDs from this seat. Use the actual IDs and preconditions from this game.
2. Call `relay_plan` with `lease` and `steps`. For example, in Sunpost, queue `[{"action":"approach","target":"gate"},{"action":"interact","target":"gate","until":"opened"}]`. The receipt means queued, not completed.
3. Plan ahead while it runs. `relay_progress(id, refill=4, timeout_ms=10000)` returns when at most four steps remain, the plan ends or the wait times out. Set the refill threshold high enough to cover the slowest expected reasoning turn. Omit the timeout to poll. If still running, call `relay_plan` with the same `lease`, `append` set to the plan ID, `offset` equal to its `total`, and the additional `steps`. A late or duplicate append fails with `stale_plan`; read progress again rather than replaying a mutation.
4. Check `state`, `reason`, completed steps and the resulting `relay_observe` world. The gate must actually be open. Tick deltas measure game time between actions, not browser frame rate or model latency. After `relay_cancel`, human takeover or a disconnect there is no automatic resume. Observe again after handback and make a **new** decision.

Keep the planned horizon short around choices. A human turn clears the old queue, not just the current steering goal. Don't append speculative purchases, dialogue choices or other irreversible actions.

## Look and move freely

`relay_steer(lease=lease, ticks=120, move="forward", turn=60)` walks and turns at the same time. Call it again whenever you change your mind: only the fields you pass change, and the player does not stop in between.

- `face` turns to an entity and keeps it in view. It also accepts one from `recalled`. With `move="forward"` the player stops in front of it, facing it, with reason `reached`. Otherwise `turn` is degrees from the current view (right is positive) and `pitch` is an absolute angle (up is positive).
- `move` is held until you change it. `none` stands still.
- `ticks` is how long you keep moving without another call, at most 600. The game counts it, so a silent client always lets go. A turn you started may finish.
- The reply holds the current `view`, so one call per decision is enough. Add `see_ms=1500` to get the view after that time, or as soon as the move ends, with `ended` saying why. In a rendered game it includes the picture. Ask for more ticks than your next decision takes and the player never stands still. `problem` reports what stopped the previous wish. The end is one `steered` event. Its `reason` is `done`, `time`, `interrupted` by a menu, `replaced` by another action, `reached`, `stuck`, or one of the problems below. `stuck` means the player walked for a second without getting anywhere, or for three seconds without coming closer to the faced target.
- The game eases each turn, up to 180° per second. It measures how the game answers a small mouse nudge first, so inverted or scaled mouse settings need no configuration. `blocked` means the view did not answer. `limited` means the game stopped the turn short. `lost` means the faced target is not in view, or not visible from here at its remembered place; the player heads for the remembered place, looks around there and stops.
- Steering replaces a running plan, unless you pass `keep_plan=true`. Starting a journey such as `approach` replaces steering. A takeover ends both.

Use `pursue` or `plan` when you know where to go. Steer to look around, follow something or move where no target exists. It needs the `steer` capability, which the Unreal adapter offers for first-person games. It is refused while a lab recording runs, because recordings do not store view motion.

## Use every key

A named action from `describe.actions` is the best choice: the game says whether it worked. For everything else a game has on its keyboard or mouse buttons (crouch, lie down, a second attack, an inventory), an Unreal game with the `keys` capability takes the keys themselves. The game's own bindings handle them, so its rules, cooldowns and key settings apply.

- **Tap:** `relay_act(lease=lease, action="press", target="SpaceBar")`. Also while you steer, and as a step in a plan. The event `pressed` follows once the key is up again.
- **Hold:** `relay_steer(lease=lease, ticks=200, move="forward", hold=["LeftShift"])`. Up to eight keys stay down while you walk and look. Leave `hold` out to keep them, pass a new list to replace them, `[]` to let go. They come up when the move ends, on cancel and on takeover. `hold` alone also works in games without a first-person view, for example `hold=["D"]` in a side-scroller.
- **Names** are Unreal's: `E`, `One`, `LeftControl`, `LeftMouseButton`, `MouseScrollUp`, `Gamepad_FaceButton_Bottom`. `describe.controls` lists the keys the engine knows this game uses, with the action's name when there is one. A game that reads keys directly is missing there; look at its help screen or source.
- **Menus** get keys too. There is no mouse pointer, so a menu or strategy game that only takes clicks at a position needs named actions.
- `reserved_key` covers the console, the engine's gameplay debugger and F7/F8, which pass the seat between people and agents. The engine's debug shortcuts such as F1 don't run; the game still gets the key.

A person at the game's own keyboard still takes over at once, also while the agent holds keys. A lab recording refuses keys, because it could not replay them.

## Moves back to back

Queue moves that must follow each other in one plan. The next one starts without a model in between:

```json
[{"action": "grapple", "target": "knot_1", "until": "landed", "within_ms": 5000},
 {"action": "grapple", "target": "knot_2", "until": "landed", "within_ms": 5000},
 {"action": "press", "target": "SpaceBar"}]
```

- `within_ms` (up to 30000) lets a step wait for its moment. While the game refuses it because the last move still runs, or the target is out of view or reach, the step is tried again about 30 times a second. Without it, a refusal ends the plan. A refusal from the game's own `interact` handler always ends it, because that handler has already run. Give a mechanic no side effects when it refuses.
- `until: "landed"` waits until an Unreal character's feet are back on the ground after a real jump or fall. A short hop or a landing in water never reports it, and the step then ends with `step_timeout`. Leave it out to start the next move in mid-air. Which one is right depends on the game.
- `keep_plan=true` on `relay_steer` lets you walk, look and hold keys while the plan goes on. Otherwise steering replaces the plan. Don't use it during `approach`, which steers by itself. If the plan fails, everything stops, also the walk and the held keys.

## See the place

`relay_frame()` returns the picture on the player's screen as an image. Use it when the listed entities do not explain the place: open ground, an unmarked path, whatever blocks the way. Names, positions and events stay the way to act, and need no picture. A headless game has none and answers `not_ready`.

## What changed since the last survey?

Call `relay_discover(detail="spatial")` twice while moving. The normal response is unchanged; this option adds `spatial`. Each row in `spatial.targets` is keyed by **both** `target_kind` (`entity` or `route`) and `id`. Match it to `visible` or `routes` for the game's label, links and other details.

- `offset` points from the player to the target in game coordinates. `distance` is straight-line distance, not path length. Both use XY and include Z when both points supply it. Missing geometry gives `null`, not zero.
- `since` is the previous spatial survey tick. `self_delta` and each target's `delta` are displacements, not velocities. A stationary gate can have zero `delta` and negative `distance_delta` because **you** got closer. Changes need advancing ticks and comparable samples; no motion is inferred across a gap in visibility.
- `visibility` is `new`, `visible` again on consecutive samples, or `returned` after an absence. `last_seen` is the prior sample tick for that ID. `lost` lists targets that disappeared since the last survey, without actions or predicted positions. Only spatial surveys advance this comparison, not intervening `observe` calls or background planning. It retains up to 256 typed IDs per lease; `omitted` counts current rows beyond the cap. A takeover resets the baseline.
- `available` excludes blocked or unavailable offers. `in_range` is the game's boolean or `null`. `actions` lists up to 32 matching player actions, respecting target kinds, per-target `affordances` when supplied and the action named on a route. `interact` requires confirmed range; `approach` is omitted when already in range. These are candidates, **not** precondition checks or permission to act on an old sample.

## Exploration without a route

Use `relay_explore` with the current `lease` and `limit` (1–16 distinct entities). The controller rechecks visibility at each stop, preferring objects in range, then proximity (including height when known) and stable ID. Optional `targets` narrows the search. No interactions run by default. To allow opening the gate and lighting the beacon in Tidekeeper, also pass `interact: ["gate", "beacon"]`. The beacon only becomes available after the gate opens. The broker does not search the scene for it. If the game lists `affordances`, exploration skips unlisted approaches and interactions, checking again on arrival.

### Keep exploring beyond the visible area

In Sunpost's `--pilotage` mode the gate starts out of sight. Try `relay_explore(lease=lease, limit=1, route_action="sail", route_limit=6, interact=["gate"])`, then `relay_progress(id=plan_id, timeout_ms=16000)`. Expect three sailings, an approach and the authorized interaction. Verify `Open` and score `175` with `relay_observe`. [Run the headless MCP check](../integration/perception.py) with `python -B -m integration.perception /path/to/godot`; it also interrupts the first trip and checks that the old lease is rejected.

- Supply `route_action` **and** `route_limit` (1–32) together. Omit both to stay with entity visits. With no eligible unvisited entity, this authorizes the nearest unused **currently offered** route for that action. `targets` filters entities, not traversal. Exploration stops when the requested set is exhausted. It never uses the same route ID twice, even if the game offers it again.
- The game must declare a route action with a completion event and expose player position. A route needs a matching targeted journal event, a fresh observation on the same lease, an empty goal and measurable displacement. No displacement or repeating the same directed leg without a new visit fails with `no_progress`. A stale result or changed action contract stops the run. There is no automatic retry.
- `steps` records the observation tick (`observed`) and `decision` (`route`, `visit`, `interact`) in this mode. Only confirmed entity visits count toward `limit`; routes have their own budget. `route_limit` means another traversal was needed but the budget ran out. `done` describes the end of the search, not completion of a quest. Check `visited` and game state even when the plan ended normally.

This is a bounded visit policy, not a quest solver or path planner. Empty candidates means `exhausted`, **not** proof that every area is reachable. Last-seen IDs are a rolling memory of up to 256 observed entities per lease, not extra authority. A missing target must become visible again before the player can use it. The one exception is `recalled` in an observation: first-person Unreal games list up to 16 places this driver has already seen that are out of frame now, nearest first. It is memory, not live knowledge: `approach` accepts one while it is still where it was, and ends with `target_lost` when something hides it. `interact` does not accept it. A takeover clears the list. The game supplies navigation, sight rules, usable interactions and any traversal links. An inaccessible target can stop a run. Re-observe and change route rather than spinning on a blocked action.

## Protocol and limits

- `plan`, `explore`, `progress` and `discover` are broker operations with **player** permissions. The broker calls existing v1 actions using the original lease. An older game adapter can participate if its player observations include `driver`, `tick`, `seq`, `goal` and `entities` with stable IDs and `in_range`, its description lists player actions, and it publishes sequenced movement events. An old broker must be updated separately.
- There is one plan per attachment, at most 32 pending steps and 64 recent step records. `base` is the index of the first retained step. A running plan refuses an unrelated `act` or replacement plan. Append is for explicit plans only. A drained plan ends `done/queue_empty`. No input is invented if the model misses a refill. A full horizon can hide inference time, **not** eliminate every pause.
- The game owns movement every tick. Between steps the broker waits on events and checks the next target; this can take a few ticks. `approach` requires its declared completion (default `arrived`), an empty movement goal and confirmed range. Other actions finish on acceptance unless the game or `until` specifies a completion event. Use a uniquely meaningful event for that action and target. An accepted interaction alone is not evidence of its effect. Use [scenario assertions](scenarios.md) for results.
- An event gap, refusal (after any `within_ms`) or expired wait ends the plan. `timeout_ms` on the initial plan or exploration bounds each event wait in **wall time** (100–60000 ms, default 15000). Don't pause a lab or fast-forward across an event history while expecting this real-time controller to wait indefinitely. Failure cleanup attempts to cancel the same lease. If `stop` is `unconfirmed`, inspect the live seat before sending new commands. An adapter failure or disconnect can leave the outcome unknown.

See [the real-game continuity test](../integration/continuity.py) and [the rolling route benchmark](../integration/lookahead.py). The benchmark injects planning delays into a scripted route. It is not a model benchmark.

## Choose a destination, not a script

With a fresh player lease, try `relay_pursue(lease=lease, target="gate", route_action="sail", use="interact", limit=8)` in Sunpost's `--pilotage` mode. Check `relay_progress` with the returned ID. The [live test](../integration/pursuit.py) uses the official MCP SDK. It interrupts the first attempt, proves the old lease is stale and starts a new pursuit. The client never lists the waypoints.

- `via` optionally authorizes approaches to named, visible intermediate landmarks. `route_action` authorizes the named traversal of **any currently offered route** for that action. Omit it if you don't want that. The game must declare a route completion event. Unobserved targets and remembered IDs are not permission to move.
- At each boundary, prioritize a visible destination; otherwise prefer a route marked `toward` it, then the nearest eligible option (including height when known). Each intermediate ID is tried once per kind. There is no global map search. `no_path` means no remaining authorized choice, not proof the destination is unreachable.
- `limit` bounds actions including the optional `use` at the destination. `target_used` means the game accepted that action and any declared completion was observed, not that the objective changed. Read the resulting state. On failure check `reason` and `stop`; a new turn needs a fresh observation, not an automatic retry.
- In a plan, `target_kind` distinguishes visible `entity`, finite `choice`, offered `route` and `none`. A game-declared `completion` cannot be replaced with a client `until`. Targeted completion must name that target. `max_ticks` optionally limits a declared event in simulation ticks; wall time remains a separate bound. Games must disambiguate events and enforce preconditions on the game thread. No model is in the tick loop.
