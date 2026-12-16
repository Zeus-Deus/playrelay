# Bind a Godot 4.8 game

The optional `PlayRelayBridge` autoload connects **one top-down 2D player in the main scene**. It finds explicit groups and calls the game's controls. It doesn't guess which character to play, simulate keyboard events, move a body or decide what an interaction does. For a different controller or changing scenes, use the [custom seat API](../adapters/godot/README.md#use-the-add-on-in-another-game) instead.

## Try it on a copy

For automatic setup, use `playrelay init PATH` on that copy, then `playrelay run PATH --runtime /path/to/godot --check`. To connect a managed player, use `--ticket "$TICKET"` instead of `--check`. The following manual steps describe the equivalent game-side installation.

[Night Shift](../tests/fixtures/godot/) runs without the add-on: `godot --path tests/fixtures/godot`. Move with the arrows and press Space near the orange gate. The fixture has the groups and gameplay methods below, but no autoload, imports or PlayRelay code.

1. In a disposable project copy, install [the whole add-on](../adapters/godot/addons/playrelay/) at `res://addons/playrelay/`. Under `[autoload]` in `project.godot` add `PlayRelayBridge="*res://addons/playrelay/bridge.gd"` once. No scene rewrite or editor import is needed for the fixture.
2. Start a broker with `python3 -B -m playrelay broker "$SESSION"` using a new private directory. In another terminal, with the same absolute `SESSION` and the copy in `ROOT`, run:

   ```sh
   godot --headless --path "$ROOT" -- --playrelay "$SESSION/adapter.json" --playrelay-auto
   ```

3. Use a player client. `observe` shows `gate` but not `hidden`. `act` with `action=interact`, `target=gate` and the current `lease` initially returns `out_of_range`. Use `approach` with that target and lease. Wait for `arrived`, observe `in_range: true`, then `interact`. Check `objective: Open` and the `interacted` event. The gate's collider now lets the runner pass.

Without `--playrelay-auto` the autoload does nothing. Only native debug builds can connect. For optional video, omit `--headless` and add `--playrelay-video` after `--`: this shares the whole viewport, including overlays. Remove the autoload and add-on before exporting a release. Don't run auto and custom seats together.

## Opt in an existing controller

Use the Node dock or assign groups and metadata in game code before the main scene finishes startup. Keep membership and IDs fixed for the session.

- Exactly one `CharacterBody2D` in `playrelay_player`.
- One or more `Node2D` targets in `playrelay_target`. Give each a unique String metadata value `playrelay_id`, e.g. `gate`. Use 1–64 ASCII letters, digits or `_.:-`. IDs are public gameplay names, not node paths.
- Implement these synchronous, typed methods on the player. See [runner.gd](../tests/fixtures/godot/runner.gd) for a working example.

| Method | Game responsibility |
| --- | --- |
| `set_move_intent(direction: Vector2) -> void` | Accept one physics tick of world-space direction (length ≤ 1). Zero clears intent immediately. Apply normal speed, collision and input restrictions in your own physics step. |
| `can_see(target: Node2D) -> bool` | Decide what the player can know, including fog, camera and occlusion rules. Godot's `is_visible_in_tree()` is also required, but alone doesn't check those rules. |
| `in_reach(target: Node2D) -> bool` | Check actual interaction reach, including barriers. Also defines arrival. |
| `try_interact(target: Node2D) -> bool` | Use the same handler as native input. Recheck gameplay rules, including focus and locks. Return true only on success; a refusal must have no effect. |
| `objective_text() -> String` | Return only public objective text. Keep this and both queries read-only. |

Use the main thread. The bridge submits intent before the player's physics step. `approach` steers directly, cancels on lost visibility and reports `blocked` after a second without progress. It does not plan paths. The bridge refuses to attach on missing or ambiguous bindings and disconnects if the roster changes. Stop pending input on zero even if gameplay is paused.

Losing the broker normally leaves the game running locally. For a CLI-owned game process, add `--playrelay-exit` after `--` to quit on link loss **only after successful attachment**. This option also works with the custom seat in Sunpost, without `--playrelay-auto`.

## Who controls the player?

Local input takes priority. By default `ui_left`, `ui_right`, `ui_up`, `ui_down` or `ui_accept` interrupt remote control. Release them, then press `ui_focus_next` (normally Tab) to hand back. For other controls set player metadata `playrelay_local_actions` to a nonempty Array of your Input Map action names and `playrelay_hand_back` to a separate action name. Include **all** local controls that must interrupt the agent. These actions are read, never injected.

Remote human input supports directions and a rising `interact` with exactly one visible target in reach. `menu` and `restart` aren't mapped. The [seat](../adapters/godot/addons/playrelay/seat.gd) expires unrefreshed input after 400 ms and rotates leases on handoff. Re-observe after control changes.
