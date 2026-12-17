# Browser games · development builds only

The game runs and renders in the tab. This is not a video stream, a remote browser or a generic controller for arbitrary sites. The game supplies its own public observations, named actions and simulation. The [v1 adapter contract](adapter.md) and normal player MCP tools still apply. No JavaScript, DOM or input injection tool is exposed.

## Play Dusk Dispatch

Use a trusted checkout, Node 22+ and a recent Chromium browser. From the repository root, install the bridge in your Python environment and stage only public game files. Three.js is pinned by the lockfile. No CDN is used.

```sh
python -m pip install '.[web,mcp]'
npm --prefix examples/three ci --ignore-scripts
npm --prefix examples/three run build
python -m http.server 5173 --bind 127.0.0.1 --directory examples/three/dist
```

Open `http://127.0.0.1:5173/`. Fly with WASD or arrows. Move inside a ring and press Space to collect at Gate and East, then deliver to Port. `N` restarts. WebGPU is preferred; the badge shows the actual backend after initialization. `/?webgl` forces the WebGL2 fallback. No bridge is needed for local play.

To pair, call `relay_start` in your MCP client and use its **adapter ticket path** as `TICKET`. In another terminal:

```sh
PRIVATE=$(mktemp -d)
playrelay web --ticket "$TICKET" --origin http://127.0.0.1:5173 --pair "$PRIVATE/join"
```

Choose **Pair game** in the focused tab and select the new `join` file within 90 seconds. **Never select a broker ticket.** The CLI stays open. Ask the player to `relay_observe` and then `relay_pursue` each of `gate`, `east`, `port` with `use: "interact"`, `limit: 2` and a current lease. Check `relay_progress` between legs and confirm `Delivered` in the final observation.

Local input interrupts the plan. Esc pauses or resumes. After local play, blur, a hidden tab or pause, release the keys and press `R` to explicitly hand back; observe again for a new lease. Disconnect, reload or bridge failure requires a new pairing. Disconnect before stopping your broker. Remove the empty private directory afterwards. Keep the tab focused during agent play; switching to another app to enter commands will revoke the seat. Arrange the agent's instructions before returning to the game.

## Add to a game you own

Use the game tab for local takeover. The stock station can read public state but has no video or takeover button for a browser-native game. The `takeover` capability is for an authorized human client, not permission to override a local player. The SDK reports `ui.paused` and `ui.menu` as booleans. A game can supply `ui: { menu: true }` for a menu that does not pause the simulation.

Use `npm install --save-dev /path/to/checkout/adapters/web` in the game and import `Relay` from `@playrelay/web` only in development. Alternatively copy [relay.mjs](../adapters/web/relay.mjs) and its [TypeScript declarations](../adapters/web/relay.d.mts) together. No automatic SDK update or project rewrite. See [the complete binding](../examples/three/game.mjs).

```ts
import { Relay, type Game } from '@playrelay/web';

// world is the game's existing player controller, not an object registry.
const binding: Game = {
  game: 'Harbor', engine: 'Web', rate: 60, keys: ['left', 'right'],
  observe: () => world.playerView(), // { self, entities: [{ id, in_range, ... }], objective, ui }
  actions: [{ name: 'approach', mechanic: 'walk', version: 1, target: true,
    precondition: 'Visible and reachable', completion: 'arrived',
    run: id => world.startWalk(id) ? { kind: 'started' } : { error: 'blocked' } }],
  step: (dt, keys) => world.advance(dt, keys), // return { kind: 'arrived' } on completion
  stop: () => world.clearMovementAndInput(),
};
const seat = new Relay(binding);
```

- Call `seat.tick(localKeys)` exactly once per fixed simulation step. `step` owns movement, collision and completion. Don't run the same controller twice. Clamp catch-up after stalls. Use `seat.local()` immediately on local input, `seat.pause(true)` before suspending ticks and `seat.pause(false)` on resume. `seat.handback()` must be a deliberate local action. `stop` must synchronously clear paths, velocity, button state and pending work; call `seat.dispose()` at teardown.
- Call `seat.connect(await file.text())` only from a trusted local file picker for a fresh pairing file. Don't accept grants through query parameters, fragment routing, storage or messages from other frames. Use `seat.disconnect()` to revoke. The SDK starts in local mode. Browser input expires after 300 ms without refresh from the human client; bridge heartbeat loss for two seconds disconnects. Neither lease rotation nor reconnect retries commands.
- Callbacks are synchronous. Expose only player-safe fields; use unique stable entity IDs. `run` must recheck game rules and return `{error: code}` without side effects on refusal, `{kind: completion}` for an immediate result, or `{kind: 'started'}` for a declared deferred completion. Report completion or failure (`blocked`, `unreachable`, `refused`, `stuck`, `cancelled`) from `step`. The SDK correlates it with the sole active action. The 128-event ring reports lost history. Broker plans use ordinary actions. Entity targets and untargeted actions are supported, not route or choice schemas, lab operations, media or diagnostics.

**Trust boundary.** Use a dedicated, trusted HTTP development origin (`127.0.0.1` or `localhost` with an explicit non-default port). Allow `ws://127.0.0.1:*` in its development `connect-src`. The bridge binds IPv4 loopback, checks exact Origin, Host and path, and consumes a random first-frame proof before attaching once. It never serves files or forwards the broker ticket. The pairing file is private, ephemeral and single-use; keep it and all tickets outside served directories. Local processes can forge Origin; protect the file like a credential. The selected game and scripts on its origin are trusted adapter code. Don't include this SDK or pairing UI in production.

## Qualification

After the build above, in the checkout with `.[qa,web]` installed:

```sh
node --test adapters/web/test.mjs
python -B -m unittest discover -s tests -p 'test_web*.py' -v
python -m playwright install --only-shell chromium
python -B -m integration.web --out artifacts/webgpu
python -B -m integration.web --backend webgl2 --out artifacts/webgl2
```

Use fresh output directories. The harness launches an isolated Playwright headless shell with SwiftShader flags, asserts the requested backend and live canvas context, and checks the rendered courier in two different positions. It runs the shared seat test and a scripted MCP stdio journey with keyboard takeover, pause, handback and restart. `web.json`, `scene.png` and `won.png` are local evidence. WebGPU on a software adapter is not hardware acceleration. System browsers (`--chromium PATH`) can expose WebGPU but present blank frames; use the matching Playwright shell for CI, not unsafe flags in your everyday browser.
