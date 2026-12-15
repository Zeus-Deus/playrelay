# Switchyard Courier · Bevy 0.20.1

A development-only PlayRelay v1 plugin and a headless, single-track delivery game.
The cart rolls one unit per update at a target 60 Hz. The closed parcel gate blocks
it at x=150. An `approach` goal stops within four units. `interact` delivers the
parcel and opens the track through x=180. The service siding is not a player target.

## Run from the repository root

Use Rust 1.95+ and Python 3.10+ on Linux. No window, renderer or GPU is needed.

```sh
manifest=adapters/bevy/Cargo.toml
cargo fmt --manifest-path "$manifest" --all -- --check
cargo test --manifest-path "$manifest" --locked --features development --all-targets
cargo clippy --manifest-path "$manifest" --locked --features development --all-targets -- -D warnings
cargo build --manifest-path "$manifest" --locked --features development --example courier
python3 -B -m integration.bevy --binary "${CARGO_TARGET_DIR:-adapters/bevy/target}/debug/examples/courier"
```

The integration check runs two private sessions. One drives and delivers via the
human ticket, then disconnects while moving. The other runs the shared seat test
and verifies the open gate and stopped cart. Both broker and game must exit cleanly.

To drive it yourself, run `python3 -B -m playrelay broker NEW_SESSION_DIR` and pass
`NEW_SESSION_DIR/adapter.json` to the built `courier` executable. Keep tickets private.
Use `python3 -B -m playrelay call NEW_SESSION_DIR/player.json observe` to get the
current agent lease. With the human ticket, `takeover` returns a new lease. Send
`input` with that lease and a replacement list of `left`, `right` or `interact` keys;
refresh held keys before 400 ms. `release` hands back to a **new** player lease.
Stop the broker to exit the game. There is no video, desktop input or lab support.

## Use the plugin in a different game

- Leave default features off. Enable `development` only in a local debug build and
  gate the integration code in the host too. With the feature off there is no plugin
  or dependency tree; builds without debug assertions reject `development`.
- Implement `Game` for your rules and register `app.add_plugins(relay::<MyGame>(ticket))`.
  Declare actions and keys. Sensors return only `self`, visible `entities`, `objective`
  and `ui`; diagnostics belong in `inspect`. Validate the target and preconditions
  before mutating the world. Return `Effect::Pursue` or `Effect::Done` on success.
- The plugin dispatches in `PreUpdate`. During `Update` compute controls anew from
  `Seat::goal()` and `Seat::held()`; never latch the last command. Call `arrive()`
  when gameplay confirms arrival. Trigger `Interrupt` before sampling controls for a
  local takeover, or `Unload` before leaving the level. An interrupt revokes remote
  input; a fresh human takeover is needed to resume remote control.
- One worker connects outbound to `127.0.0.1`. It exchanges bounded NDJSON with a
  non-lab broker. The game never waits for I/O. `PostUpdate` notifies a changed
  event cursor once per tick. The last 128 events are retained; re-observe on `lost`.
  Queue overflow, disconnect or unload ends the session and clears input and goals.
