# Sunpost · Godot 4.8

Sail from the village to the striped lighthouse gate. Each sun coin is worth
25 points. Deliver the light for 100 more, then sail through the open channel.

Run `godot --path adapters/godot` from the repository root. No imports, editor
setup or broker are required. Use WASD or the arrows to sail, Space to deliver,
P to pause on the chart and R to restart. Any of these keys takes the local
helm immediately. Release the keys and press Tab to return control to the agent.

## Live test

```sh
python3 -B -m integration.godot --binary godot
```

This copies the game into a temporary directory, starts a private broker and
runs the shared `integration.seat.exercise` against a headless Godot process.
The additional checks cover delivery, gate collision before and after opening,
restart, menu focus, visibility, cancellation and disconnect during motion.
The test prints JSON only after both processes exit cleanly.

## Watch and take over

For native development, start a broker with a **new** private session directory:

```sh
python3 -B -m playrelay broker "$SESSION"
```

Use the same absolute `SESSION` path in separate terminals:

```sh
godot --path adapters/godot -- --playrelay "$SESSION/adapter.json" --playrelay-video
python3 -B -m playrelay view "$SESSION/human.json"
```

The video flag is optional. It samples the whole viewport as JPEG (including
any overlays), not a headless simulation. Omit it for lower overhead or private
screens. Only give the human ticket to a trusted controller; spectator tickets
also allow viewing. The adapter only connects out to the local broker. It has
no console or lab commands. The game keeps running locally on disconnect.

## Use the add-on in another game

Copy `addons/playrelay/` into your Godot project. See `harbor.gd` for the
binding. In a native debug build, add a `seat.gd` node as a child of the
controller and call `start(adapter_ticket_path, video_enabled)`. Start only
when explicitly requested. Remove the child on failure; clear the reference on
`disconnected`. Keep the add-on and `tests/` out of release exports; the game
loads the add-on dynamically only in native debug mode.

In each physics step, call `begin_tick()`, sample native controls, advance your
controller, then call `end_tick()`. Check the seat still exists after polling.
Call `interrupt()` for local play and `hand_back()` when the keyboard user is
done. The seat handles authentication, leases, role checks, history and the
400 ms held-key timeout. The broker validates operation schemas. The game owns
these hooks on the seat's parent:

- `describe()` returns a fresh dictionary with `game` and action descriptors.
- `observe()` returns a fresh player-safe view with `self`, visible `entities`,
  `objective`, `goal` and `ui`. Keep private details in `inspect()` only.
- `act(action, target)` validates the named action and returns an empty string
  on acceptance or a refusal code. Run long-lived goals in physics ticks, not
  inside this call. The sample steers directly and reports blockage, not paths.
- `apply_keys(keys)` replaces held controls. `stop_controls()` must clear every
  intent and release all inputs synchronously, including on removal.
- Emit `relay_event(kind, data)` for public changes only. The last 128 events
  are retained. Re-observe if `events` reports `lost`.

No network operation waits for a reply inside a game tick. Video readback
and encoding can still cost render time. Web exports support local play only.