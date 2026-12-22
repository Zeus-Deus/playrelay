# Unreal: bind an existing pawn

See [first-person controls, perception and registration hooks](pawn-extensions.md) to add actions from game code. If your game creates its own session use [extension mode](extensions.md) instead of starting a second controller.

Use `playrelay init PATH` on a development copy, then `playrelay run PATH --runtime "$UE" --check`. For a managed player use `--ticket "$TICKET"` instead of `--check`. These commands apply the project setup and flags below. The launcher disables auto-start of Epic's separate MCP server for this process only.

Install the [project plugin](../adapters/unreal/PlayRelay) in a trusted C++ project, rebuild its Development Editor target, then launch the project with `-game -PlayRelayAuto -PlayRelay=<absolute adapter ticket path>`. The plugin waits for a single local player to possess a pawn in a standalone game world. **No game module dependency, custom GameMode or tick hook is required.** A project without marked actors can still report its pawn position, driver and tick; `entities` is empty. The plugin does not invent targets.

Keep both the plugin and project reference excluded from Shipping and Test. Omit `-PlayRelayAuto` when the game already creates its own `FSession`. For managed launches only, `-PlayRelayExitOnDisconnect` requests normal engine shutdown when an attached session loses its broker. A failed handshake does not count. Without this flag the bridge stops, not the game.

## Choose what players can do

1. In **Actor → Tags**, add `PlayRelay:gate`. Use one stable, unique ID of 1–64 ASCII letters, digits, periods, underscores or hyphens. IDs are reported in lowercase and double as public labels. Multiple marker tags or duplicate IDs are ignored. Each observation and action checks the live world, including newly spawned actors and tag changes. Removing the marker revokes access. Never reuse an ID for an unrelated object.
2. Put the actor origin inside its visible mesh and make the mesh block the **Visibility** trace channel. The origin must project into the player's view. The camera trace must hit that actor's visible mesh first. Hidden actors, hidden components and owner-specific meshes are excluded. NullRHI uses the active camera projection, not a rendered image. Rechecking on each observation, action and navigation step prevents reaching through a newly closed door.
3. For `interact`, expose the actor's normal gameplay handler as a **public** `UFUNCTION(BlueprintCallable) bool TryInteract(APawn* Player)`. The plugin accepts only this fixed signature, not a method name or arguments from the player. The game must enforce its own rules, including locks, inventory, cooldowns and any tighter range. Return `false` without changing state on denial. A missing or incompatible function also gives `interaction_denied`. A tag alone never opens, destroys or edits an actor.

**Optional semantics.** Add `PlayRelayKind:door` and one `PlayRelayLink:other_id` per related target, using the same name rules. For each visible actor, `observe.entities` includes `id`, `label`, position, `distance`, `reach`, `in_range`, optional `kind`, `links` and `affordances`. Links name only other visible targets in this observation. A link is a hint, not an instruction to move or use a control. Affordances list `approach` and, for compatible handlers, `interact`; neither promises the game will permit the action. An absent or hidden ID returns `unknown_target`.

## Navigate and recover

`approach` steers in world XY with `AddMovementInput`; the pawn's movement component and collisions decide where it can go. In maps with navigation bounds, the automatic binding asks Unreal for a complete path to a nearby interaction point. It caches the corners, checks for invalidation and retries briefly while tiles rebuild. Configure the game's nav agent and use dynamic generation for moving obstacles. Without a navigation system or bounds it steers directly, as before. With `--first-person` it also turns the view toward the target, within the game's own pitch and yaw limits, so a low or sideways target stays in frame. Other cameras are never turned. It never takes possession, operates a switch or traverses a custom link on its own.

Wait for `arrived` or `refused` after the `started` receipt. `arrived` means within 150 cm in 3D, not that interaction succeeded. `target_lost` stops steering on occlusion, removal or replacement. `out_of_view` means the player is within reach but the camera cannot be turned far enough to see the target. `route_blocked` means no usable path was found; `no_progress` means steering stalled even after a retry. Observe again, choose an exposed control, approach and interact with it explicitly, then retry the original target only if still visible. The game owns door and lift state and any traversal. The inspector's `nav_paths` and `nav_turns` count accepted paths and intermediate corners passed, not hidden destinations.

Takeover cancels steering and revokes the old lease. Native WASD, E, left click, left stick or F7 yield to the local player without replaying the game's input. Release controls and press F8 to hand back. Paused, cinematic and movement-disabled states block actions.

Use a [custom binding](adapter.md#unreal-project-plugin) for a large world's own target index, custom fog of war, extra UI focus rules, other input layouts, smart links or special movement. The automatic binding enumerates actors on demand and periodically during steering. It uses Visibility collision, not shader visibility, and stops if something blocks the line of sight. Without `--first-person` it also stops when the target leaves the frame. Losing possession releases the session. Re-observe after a new attachment. The foreground launcher tolerates transient missing or busy attachments for up to five seconds while the game and ticket still exist. It never replays input after a reconnect.

## Reproduce the headless check

From the repository root on Linux, set `UE` to the stock Unreal 5.9 installation directory (the parent of `Engine`). Use a private, disposable directory. [Latch](../tests/fixtures/unreal/Latch) starts without a PlayRelay plugin reference or build dependency. Its E key and the adapter call the same door function.

```sh
work=$(mktemp -d)
cp -R tests/fixtures/unreal/Latch "$work/"
project="$work/Latch/Latch.uproject"
python3 -B -m playrelay init "$project"
"$UE/Engine/Build/BatchFiles/Linux/Build.sh" LatchEditor Linux Development \
  -Project="$project" -MaxParallelActions=2 -NoUBA -NoEngineChanges -log="$work/build.log"
PYTHONPATH=. python3 -B tests/fixtures/unreal/check.py --engine "$UE" --project "$project" --out "$work/play"
PYTHONPATH=. python3 -B tests/fixtures/unreal/check.py --engine "$UE" --project "$project" --out "$work/fast" --uncapped
PYTHONPATH=. python3 -B tests/fixtures/unreal/check.py --engine "$UE" --project "$project" --out "$work/empty" --empty
PYTHONPATH=. python3 -B tests/fixtures/unreal/check.py --engine "$UE" --project "$project" --out "$work/rooms" --rooms
PYTHONPATH=. python3 -B tests/fixtures/unreal/check.py --engine "$UE" --project "$project" --out "$work/shutter" --shutter
PYTHONPATH=. python3 -B tests/fixtures/unreal/framing.py --engine "$UE" --project "$project" --out "$work/framing"
PYTHONPATH=. python3 -B tests/fixtures/unreal/framing.py --engine "$UE" --project "$project" --out "$work/stiff" --stiff
PYTHONPATH=. python3 -B tests/fixtures/unreal/lifecycle.py --engine "$UE" --project "$project" --out "$work/lifecycle"
```

The first run uses the [shared seat test](../integration/seat.py), then opens a gate, observes the previously occluded exit, walks through the original collision volume and verifies the locked exit refuses. Repeat without a frame cap: Unreal consumes movement input every frame, even between controller steps. The empty run uses no tags. The last checks rejected attachment, a ticket without automatic opt-in, and broker shutdown without the quit flag. Each run starts a private broker. Keep the output private; it includes logs and session paths. These are game-logic checks, not a rendered viewport or native keyboard test.

## Play the three rooms

`--rooms` adds `-LatchRooms` and `-ini:Engine:[/Script/NavigationSystem.RecastNavMesh]:RuntimeGeneration=Dynamic` to the normal Latch launch. Use both flags to play this variation independently. The unpowered `call` is visible through a narrow slot but cannot be reached with the gate closed. Approaching it should end in `route_blocked` without moving. For each row, approach the visible ID, wait for arrival, interact, then observe again.

| Target | Game result |
| --- | --- |
| `gate` | The door opens and reveals `panel`. |
| `panel` | The pawn follows a path around a low divider. The switch powers the lift, disappears and changes `call` to `lift`. |
| `lift` | The game takes the pawn upstairs and spawns `exit`. |
| `exit` | The last door opens. No targets remain in view. |

`--shutter` also adds `-LatchShutter`. A shutter drops during the first gate approach. Expect `target_lost`, open the new `shutter` and retry `gate`. The route does not resume without a new request.

**Observed on stock 5.9.0, Linux Development Editor, NullRHI:** the rooms run refused `call` without displacement, followed four paths with two intermediate turns and reached the exit 500 cm above the start. The shutter run stopped on lost sight, then reached all five requested controls after explicit recovery. The original capped and uncapped seat checks, unmarked map and three lifecycle controls also passed. Game and broker exited with status 0.
