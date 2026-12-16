# Unreal: bind an existing pawn

Use `playrelay init PATH` on a development copy, then `playrelay run PATH --runtime "$UE" --check`. For a managed player use `--ticket "$TICKET"` instead of `--check`. These commands apply the project setup and flags below. The launcher disables auto-start of Epic's separate MCP server for this process only.

Install the [project plugin](../adapters/unreal/PlayRelay) in a trusted C++ project, rebuild its Development Editor target, then launch the project with `-game -PlayRelayAuto -PlayRelay=<absolute adapter ticket path>`. The plugin waits for a single local player to possess a pawn in a standalone game world. **No game module dependency, custom GameMode or tick hook is required.** A project without marked actors can still report its pawn position, driver and tick; `entities` is empty. The plugin does not invent targets.

Keep both the plugin and project reference excluded from Shipping and Test. Omit `-PlayRelayAuto` when the game already creates its own `FSession`. For managed launches only, `-PlayRelayExitOnDisconnect` requests normal engine shutdown when an attached session loses its broker. A failed handshake does not count. Without this flag the bridge stops, not the game.

## Choose what players can do

1. In **Actor → Tags**, add `PlayRelay:gate` to an actor already present when possession starts. Use one stable, unique ID of 1–64 ASCII letters, digits, periods, underscores or hyphens. IDs are reported in lowercase. Multiple marker tags or duplicate IDs at binding are ignored. The tag is also the public label; internal object names are never used.
2. Put the actor origin inside its visible mesh and make the mesh block the **Visibility** trace channel. The origin must project into the player's view. The camera trace must hit that actor's visible mesh first. Hidden actors, hidden components and owner-specific meshes are excluded. NullRHI uses the active camera projection, not a rendered image. Rechecking on each observation, action and navigation step prevents reaching through a newly closed door.
3. For `interact`, expose the actor's normal gameplay handler as a **public** `UFUNCTION(BlueprintCallable) bool TryInteract(APawn* Player)`. The plugin accepts only this fixed signature, not a method name or arguments from the player. The game must enforce its own rules, including locks, inventory, cooldowns and any tighter range. Return `false` without changing state on denial. A missing or incompatible function also gives `interaction_denied`. A tag alone never opens, destroys or edits an actor.

`approach` steers in world XY with `AddMovementInput`; the pawn's movement component and collisions still decide where it can go. The default reach is 150 cm in 3D. `arrived` means in range, not that interaction succeeded. Takeover cancels steering and revokes the old lease. Native WASD, E, left click, left stick or F7 yield to the local player without replaying the game's input. Release controls and press F8 to hand back. Paused, cinematic and movement-disabled states block actions.

Use a [custom binding](adapter.md#unreal-project-plugin) for streaming target sets, custom fog of war, extra UI focus rules, other input layouts, pathfinding or special movement. The automatic binding scans once per possession, uses the game's Visibility collision as its occlusion contract and cannot infer shader visibility or arbitrary game rules. Losing possession releases the session. Re-observe after a new attachment.

## Reproduce the headless check

From the repository root on Linux, set `UE` to the stock Unreal 5.9 installation directory (the parent of `Engine`). Use a private, disposable directory. [Latch](../tests/fixtures/unreal/Latch) starts without a PlayRelay plugin reference or build dependency. Its E key and the adapter call the same door function.

```sh
work=$(mktemp -d)
cp -R tests/fixtures/unreal/Latch "$work/"
project="$work/Latch/Latch.uproject"
python3 -B -m playrelay init "$project"
"$UE/Engine/Build/BatchFiles/Linux/Build.sh" LatchEditor Linux Development \
  -Project="$project" -MaxParallelActions=3 -NoUBA -log="$work/build.log"
PYTHONPATH=. python3 -B tests/fixtures/unreal/check.py --engine "$UE" --project "$project" --out "$work/play"
PYTHONPATH=. python3 -B tests/fixtures/unreal/check.py --engine "$UE" --project "$project" --out "$work/fast" --uncapped
PYTHONPATH=. python3 -B tests/fixtures/unreal/check.py --engine "$UE" --project "$project" --out "$work/empty" --empty
PYTHONPATH=. python3 -B tests/fixtures/unreal/lifecycle.py --engine "$UE" --project "$project" --out "$work/lifecycle"
```

The first run uses the [shared seat test](../integration/seat.py), then opens a gate, observes the previously occluded exit, walks through the original collision volume and verifies the locked exit refuses. Repeat without a frame cap: Unreal consumes movement input every frame, even between controller steps. The empty run uses no tags. The last checks rejected attachment, a ticket without automatic opt-in, and broker shutdown without the quit flag. Each run starts a private broker. Keep the output private; it includes logs and session paths. These are game-logic checks, not a rendered viewport or native keyboard test.

**Observed on stock 5.9.0, Linux Development Editor, NullRHI:** the capped run advanced 16 controller ticks during 250 ms without client requests. The possessed pawn moved from x=54.66 to x=1009.88 at arrival, then to x=1506.32 past the gate. The game logged `Latch: opened, collision=0` and `Latch: locked` once each. The uncapped run passed the same checks. Both game and broker exited with status 0. The unmarked world returned `entities: []`, and all three lifecycle controls ran to the fixture's own timed exit.
