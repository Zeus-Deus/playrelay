# First-person pawns and project mechanics (Unreal 5.9)

Keep the plugin stock. Put game rules, input bindings and registration in the game module. The [Latch example](../tests/fixtures/unreal/Latch/Source/Latch/LatchBinding.cpp) exercises both paths on the same pawn:

| Binding | Who owns the session? | Engine flags, in addition to the adapter ticket |
| --- | --- | --- |
| Automatic | The plugin | `-PlayRelayAuto -PlayRelayFirstPerson` |
| Project | The game | Latch uses `-PlayRelayFirstPerson` to select its walker and create its own session. **No** `-PlayRelayAuto`. |

The automatic flag opts an existing local pawn into controller-relative movement and look. It doesn't create a camera, replace your input mappings or implement weapons. The game needs a pawn movement component and a camera that follows control rotation. Leave the flag off for the original world-axis controls. Use the [automatic tag and interaction rules](unreal-binding.md) in either mode.

## What the player sees

Check `describe.capabilities` for `first_person`, then read the live action list. Pass one declared choice as the ordinary `target` string, not coordinates or a raw input packet.

| Action | Target | Result |
| --- | --- | --- |
| `walk` | `forward`, `back`, `left`, `right` | 30 controller steps of ground-plane input; `walked` after forward progress along the requested direction, otherwise `no_progress`. No guaranteed distance. |
| `look` | `left`, `right`, `up`, `down`, `level` | Turn 45°, pitch 15° or level the view smoothly, also while walking. Wait for `looked`; a second `look` adds to the first. For other angles use [`steer`](continuous-play.md#look-and-move-freely). |
| `crouch` | `lower`, `stand` | Only for a crouch-capable `ACharacter`. `stance_changed` confirms actual stance. A blocked change times out after 30 controller steps. |
| `use` | none | Use the in-range, visible interaction closest to the view axis. Calls the same game handler as `interact`. |

`observe.self` includes view yaw and pitch in degrees and, for characters, `crouched`. Visible entities carry `direction`, `bearing` (positive right), `elevation` (positive up), `distance` and `reach` in cm, in-range state, visible links and action hints. `focus` is the current contextual target ID or an empty string. An affordance is not permission: the game must still enforce locks, resources, cooldowns and range.

`obstacles` samples the camera's left, center and right rays out to 1,200 cm. It reports only direction and distance to a visible first mesh hit, never an actor path, hidden ID or navmesh. An absent sample **does not mean clear passage**. This is projection and Visibility collision, not shader visibility or a collision sweep. For fog of war, custom cameras or geometry that should not be observable by these traces, use your own `IWorld` with game-filtered observations instead.

`routes` are live offers supplied by the game. Latch's `signal` choice `brass` offers `aisle` only while the gate is visible. `follow` targets `aisle`, not `gate`. It steers with ordinary pawn movement and reports `at_gate` with target `aisle` only on arrival. Turning the signal `off` withdraws the offer and interrupts active steering. Observe again before `use`; the exit appears only after the gate opens.

## Register in the game

1. Conditionally depend on `PlayRelay` in the game module, never in Shipping or Test. See [Latch.Build.cs](../tests/fixtures/unreal/Latch/Source/Latch/Latch.Build.cs) for a project that also builds without the plugin installed. Include `PlayRelayPawn.h` only in guarded code. Check `#if defined(PLAYRELAY_PAWN_EXTENSIONS)` after including it to retain a legacy build path when pinned to an older plugin.
2. With automatic binding, subscribe to `PlayRelay::OnPawnBinding()` before play. The game-thread callback gets `APawn&`, `PlayRelay::FPawnWorld&` and `PlayRelay::FSession&` after defaults, before connection. Register only for your pawn, check the return value, and remove your delegate at shutdown. Don't retain session references across possession changes.
3. Alternatively, own `FPawnWorld` and `FSession` as Latch does. Call `ConfigureDefaults()` for stock input gates, tag discovery, braking and navigation. Register `World.Movement()`, call `World.EnableFirstPerson(Session)` if appropriate, register the game's mechanics, then `Connect(Ticket)`. Each native frame call `Session.Tick` followed by `World.ContinueInput()` while connected. Destroy the session before its world on unpossession or teardown. Only use the single-local-player standalone development path.

A mechanic has an ID, a positive version, a list of actions and an invocation callback. All actions grant **player** permission only. The first three fields of `FAction` are still name, precondition and target required. Optional trailing fields are `TargetKind`, `Choices`, `Completion`. For example:

```cpp
PlayRelay::FAction Follow{TEXT("follow"), TEXT("Follow a visible, signalled aisle"), true,
                          TEXT("route"), {}, TEXT("at_gate")};
```

- `none`: no target. `entity`: a unique ID in the current `observe.entities`. `route`: a unique ID in `observe.routes`. `choice`: one of 1–32 unique names declared on the action. Names are 1–64 ASCII letters, digits or `_.:-`. Omitting the kind preserves legacy behavior.
- Return a refusal before changing anything when game checks fail. Check `World.CanAct()` and your own rules. A declared completion is a game event, not the initial acknowledgement. For targeted actions, return the requested target on completion. `World.Follow(id, completion)` handles this for a visible destination from `World.Offers`; register that same completion on the action. Keep offer generation cheap and free of side effects. An independent `IWorld` can return its own delayed completion from `Step`.
- `FPawnWorld` filters offers to visible destinations and drops duplicate route IDs. Labels, objectives, events, callbacks and custom visibility policies are game-authored public information. Never put secrets, undiscovered objectives or debug paths there. Use `Inspect` for privileged diagnostics.

## Human control

Only the current human lease can send `input`. `keys` replaces held buttons; with `first_person`, optional `dx` and `dy` are signed integer deltas in [−2048, 2048], applied once at 0.1° per unit (positive right/down). The optional `aux` is a held 16-bit mask: crouch `1`, jump `2`, sprint `4`, primary `8`, secondary `16`, higher bits game-defined. Missing fields are zero. Refresh held inputs within 400 ms. Handoff clears pending deltas and releases buttons; don't replay an old lease.

The stock binding uses normal character crouch and jump requests. `FPawnWorld::Auxiliary` receives the current and previous masks for game controls. Latch maps sprint to walk speed and primary/secondary to the signal. Local input yields the seat without injecting a duplicate key. Release controls and press F8 to hand back. For a different controller implement `IWorld::SupportsFirstPerson`, `HumanInput` and `Cancel`; release all held effects on cancellation. Human input is not a player MCP tool.

## Reproduce in a disposable project

From the repository root, set `UE` to the directory containing `Engine`. Use the same built copy for the two session owners. The integration launches its own private broker and supplies the flags above; it doesn't use the launcher to select the binding.

```sh
work=$(mktemp -d)
cp -R tests/fixtures/unreal/Latch "$work/"
project="$work/Latch/Latch.uproject"
python3 -B -m playrelay init "$project" --extension
"$UE/Engine/Build/BatchFiles/Linux/Build.sh" LatchEditor Linux Development \
  -Project="$project" -DisableUnity -NoUBA -MaxParallelActions=1 -NoEngineChanges -NoHotReloadFromIDE
PYTHONPATH=. python3 -B tests/fixtures/unreal/extension.py --engine "$UE" --project "$project" --out "$work/auto" --auto
PYTHONPATH=. python3 -B tests/fixtures/unreal/extension.py --engine "$UE" --project "$project" --out "$work/project"
PYTHONPATH=. python3 -B tests/fixtures/unreal/extension.py --engine "$UE" --project "$project" --out "$work/plan" --plan
for case in steady recall wall shelf follow slow stiff scene keys person vault; do
  PYTHONPATH=. python3 -B tests/fixtures/unreal/steer.py --engine "$UE" --project "$project" --out "$work/$case" --case "$case"
done
```

These are scripted NullRHI gameplay checks, not rendered images, browser input or desktop keyboard tests. Keep the output directories private. The [original Latch runs](unreal-binding.md#reproduce-the-headless-check) remain separate controls.
