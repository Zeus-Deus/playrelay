# Bind a Bevy 0.20.1 game without changing its executable

Use this path when the game already exposes a **library** that builds a headless Bevy `App`. PlayRelay builds a second, debug-only executable around that app. It doesn't patch the game's `Cargo.toml`, run its `main`, infer controls from Rust source or substitute a sample world. A binary-only package or an incompatible library needs a game-specific integration first.

## Try it on a copy

From the repository root on Linux, with Python 3.11+ and Rust 1.95+:

```sh
work=$(mktemp -d)
cp -R tests/fixtures/bevy "$work/tidekeeper"
project="$work/tidekeeper"
python3 -B -m playrelay init "$project"
python3 -B -m playrelay run "$project" --check
```

`--check` builds the runner, attaches to a private broker and checks advancing ticks. To **play** instead, run `python3 -B -m playrelay run "$project" --ticket "$SESSION/adapter.json"` with the absolute adapter ticket path from a fresh `relay_start` session. Use only a trusted project: Cargo builds can execute code. Keep ticket contents private. Stop the broker to end the runner.

In [Tidekeeper](../tests/fixtures/bevy/), `observe` initially shows `gate` but not `beacon`. Use the current player lease for `approach` targeting `gate`, wait after the returned `seq` for `arrived`, then `interact` with `gate`. The lock opens and the beacon becomes accessible. Repeat for `beacon`. Look for `lit` and `objective: Harbor safe`. Early interaction returns `out_of_range`; a hidden or retired target returns `unknown_target`.

For a repeatable black-box test, use the same copy. This repository-only check starts its own broker and includes the [shared seat test](../integration/seat.py):

```sh
cargo build --manifest-path "$project/.playrelay/runner/Cargo.toml" --target-dir "$work/build"
python3 -B -m adapters.bevy.runner.verify --binary "$work/build/debug/playrelay-runner"
```

The original game is independently playable: `cargo run --manifest-path "$project/Cargo.toml"`. Enter `ddddddwwwwwwe` and then `aaaaawwwwwe` to finish using the game's own controls. Neither the game library nor its command-line frontend depends on PlayRelay.

## What the library must expose

The [binding](../adapters/bevy/runner/src/binding.rs) imports the package under the alias `game`. The default binding fits a single player on an integer grid. See the [complete game library](../tests/fixtures/bevy/src/lib.rs) for the public types and rules.

| Public export | Contract |
| --- | --- |
| `TITLE: &'static str`, `HZ: u32` | Game name and positive target update rate. The runner supplies the `ScheduleRunnerPlugin` loop. |
| `fn app() -> bevy_app::App` | Return the unrun game, with `Round` already installed and `step` scheduled once in `Update`. Don't install another loop, a renderer or a competing input driver. Keep the resource alive for the session. |
| `Round: bevy_ecs::resource::Resource`, `fn step(round: ResMut<Round>)` | The game's own player state and movement system. Consume the current intent once, applying normal movement limits and collisions. |
| `Round::position(&self) -> [i32; 2]`, `objective(&self) -> &'static str` | Public world coordinates (right and up positive) and player-facing objective. |
| `Round::targets(&self) -> impl Iterator<Item = Target>` | Only visible, reachable targets, in interaction priority order. Each owned item exposes `id` and `label` as `&'static str`, `position: [i32; 2]` and `in_range: bool`. Use unique stable IDs of 1–64 ASCII letters, digits or `_.:-`. Recompute actual reach, not just distance to a sprite. |
| `Round::steer(&mut self, direction: [i32; 2])` | Accept one tick of ordinary directional input, axes −1 to 1. `[0, 0]` must stop steering. |
| `Round::interact(&mut self, id: &str) -> Result<&'static str, &'static str>` | Run the same interaction as a human. Recheck visibility, range and game rules. Return a public event kind on success or an error code without side effects. |

The adapter dispatches in `PreUpdate`. The binding recomputes intent before `step` and checks arrival afterward. It moves along X then Y, **not** around obstacles. Only advertise destinations reachable this way. Losing the active target stops steering and detaches rather than pursuing a hidden position. A missing API fails compilation; a missing `Round` fails before connection.

A human ticket can take over, drive with `up`, `down`, `left`, `right` and use `interact` on the first nearby target. Held keys repeat and expire after 400 ms without refresh. Takeover clears goals and held input. After handback, observe again for a new lease. This headless runner doesn't read the desktop keyboard, stream frames or expose lab operations.

## Adapt another library

`init` stages the [runner template](../adapters/bevy/runner/) in `.playrelay/runner/` and adapter sources in `.playrelay/adapter/`. Only `__GAME_PACKAGE__` in the runner manifest is replaced, with the Cargo package name. The runner has its own workspace and lockfile. Its library target points directly to `../adapter/src/lib.rs` so Cargo doesn't need the adapter's separately declared Courier example. The debug binary takes exactly one argument: the absolute adapter ticket path.

For a different public API, map the game's existing systems, controls and sensors in the runner's `src/binding.rs`, not the original executable. Keep those changes separately: `init` and `init --undo` refuse to overwrite edited installation files. For custom scheduling, native input or more complex navigation, use the [adapter API](../adapters/bevy/README.md#use-the-plugin-in-a-different-game) in a dedicated development target. Never ship `.playrelay/` or the runner.
