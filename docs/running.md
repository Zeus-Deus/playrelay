# Run a game and give it a player

These commands use Bash on Linux from the repository root. Start in a private development checkout. Do not run a development session against production accounts or saves.

## Managed MCP

Use the [project CLI](projects.md) for assisted setup and launch. The manual steps below are for separately owned builds and diagnostics.

Choose **one** registration per profile. The [Hermes plugin](../README.md#set-up-hermes) uses a native broker by default. It runs `uv` from the installed plugin directory, not your game or current terminal directory. If `playrelay` is already registered as a standalone MCP server, resolve that conflict before enabling the plugin. A manual entry takes priority. Check the plugin with `hermes plugins list` and look for `relay_status` in the agent's tool search; `hermes mcp list` may only show manual entries.

**Other MCP clients:** install `python -m pip install '.[mcp]'` in a dedicated environment. Set the stdio command to the absolute path of its `playrelay` executable and the argument list to `["manage"]`. No ticket is needed at startup. This mode exposes player actions and lifecycle only. For a separately managed broker or another role, use [ticket mode](#connect-your-own-mcp-client-instead).

**Docker Compose (optional):** the plugin accepts `relay_start(backend="compose")` on an idle host. Do this only with explicit permission for local Docker. It won't replace a live broker. To enforce Compose-only mode, use `["manage", "--compose"]` instead. For a manual Hermes entry, use this **instead of** the plugin, with `REV` set to the reviewed full Git commit SHA. Review the tools when prompted.

```sh
hermes mcp add playrelay --command uvx --args --from \
  "playrelay[mcp] @ git+https://github.com/Zeus-Deus/playrelay.git@${REV:?set REV first}" \
  playrelay manage --compose
hermes mcp test playrelay
```

The host needs Linux, Git, uv and a non-root account already authorized for local Docker Engine with Compose at `/var/run/docker.sock`. This is powerful host access; don't grant it just to use PlayRelay. Remote Docker, Docker Desktop and rootless sockets aren't supported here. The first start may need to pull the pinned Python image. If startup fails, check `docker compose version` and local daemon access. There is no silent fallback to native.

Only the broker runs in Docker. `relay_start` uses `docker compose run --rm -T` with the [bundled service](../playrelay/compose.yaml) and a unique project. The broker binds IPv4 loopback on a random port. It shares the host network so the native game can use loopback; **this is not network isolation**. It runs without added privileges, with a read-only root, two read-only code mounts and one writable private session directory. Neither the game tree nor the Docker socket is mounted. No manual `up` or `down` is needed.

**Play:** `relay_status` distinguishes a stopped broker, a broker waiting for a game, and an attached game. Every `relay_start` opens a private seat and returns its name. Pass `seat` to your later calls: chats often share one MCP process, and each has its own game there. Without `seat`, you can only read, and only while a single seat is open. Playing and stopping always need it. For an already built Unreal sample, set `TICKET` to the `adapter_ticket` path from `relay_start` and use the `UE` and `PROJECT` variables below:

```sh
"$UE/Engine/Binaries/Linux/UnrealEditor" "$PROJECT" -game -windowed "-PlayRelay=$TICKET"
```

After `attached: true`, ask the agent to describe the game, observe, approach a visible target and check the arrival and range before interacting. Stop issuing actions while a human drives. `relay_stop` disconnects the game (some samples then exit) and retires this broker's tickets. Closing the stdio connection does the same; ending a chat need not close a shared server. A new start requires a fresh game connection. The game and MCP host must share the same machine, filesystem access to the ticket and loopback network.

## Build the Unreal example

Set `UE` to the absolute path **above** the installed `Engine` directory. The descriptor targets 5.9. Explicitly invoking the installed 5.8.3 toolchain worked without changing the engine or the descriptor. Use a clean project copy for each engine version.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install '.[qa]'
export PROJECT="$PWD/examples/SignalGarden/SignalGarden.uproject"
mkdir -p examples/SignalGarden/Content
"$UE/Engine/Build/BatchFiles/Linux/Build.sh" SignalGardenEditor Linux Development \
  "-Project=$PROJECT" -NoEngineChanges -NoHotReloadFromIDE -DisableUnity -NoUBA
```

The SDK extra alone is `.[mcp]`. For the browser tests, put `chromium` on `PATH` or run `python -m playwright install chromium`. If package imports or dependencies change, reinstall the checkout before invoking the installed console script.

## Watch the sample play

Start the scripted MCP player with a private **new** output directory. Set `RUN` to the same absolute path in both terminals. `--window` gives you the native game; `--render` uses the real renderer offscreen. With neither flag there is no video.

```sh
python -B -m integration.campaign --engine "$UE" --out "$RUN" --window --seconds 1800
```

When the game is ready, move with WASD or arrows, press E to interact, M to toggle the route map, R to restart and Tab to return control. Alternatively, in another activated terminal:

```sh
python -B -m playrelay view "$RUN/session/human.json"
```

Open the printed one-use link **privately**. Click **Take control** to interrupt and **Hand back** to resume. A local keyboard takes priority. Use `spectator.json` instead for a read-only view. To open another page, start another viewer. A driving page must keep refreshing input. The controller expires held remote input after 400 ms. The viewer drops an idle browser grant after four seconds. A dead viewer process cannot promise handback; take over locally or open a fresh human viewer. The scripted test requires progress; a long human turn can change its outcome.

## Connect your own MCP client instead

Use a new session, not a second player racing the campaign. In three terminals with the same absolute `SESSION` path and activated environment:

```sh
# 1. Leave running. SESSION must not exist yet.
python -B -m playrelay broker "$SESSION"

# 2. Start the game after the broker reports ready.
"$UE/Engine/Binaries/Linux/UnrealEditor" "$PROJECT" -game -windowed \
  -ResX=1280 -ResY=720 -PlayRelayVideo "-PlayRelay=$SESSION/adapter.json"

# 3. Confirm the adapter has attached.
python -B -m playrelay tools "$SESSION/player.json"
python -B -m playrelay call "$SESSION/player.json" describe
python -B -m playrelay call "$SESSION/player.json" observe
```

For an MCP host, set the stdio command to the absolute installed `playrelay` executable, arguments `mcp` and the absolute path to **one** `player.json`. Do not put its contents into the model context. Start the viewer separately with `playrelay view "$SESSION/human.json"`. Close the game and stop the broker with Ctrl+C. Tickets are valid only for that broker lifetime.

A useful first instruction: “Call `relay_describe` and `relay_observe`. Use `relay_act` with the current lease, action `approach` and the ID of an inactive beacon. Wait with `relay_wait` after the receipt's `seq`. Check the target is usable before interacting. Stop issuing actions whenever a human drives. Re-observe after handback.” Action receipts acknowledge a decision, not completion.

If a game explicitly supports the lab, enable **both** broker `--lab` and game `-PlayRelayLab` on a disposable copy. Use a separate developer client. Player, human and developer tickets are not interchangeable. Never publish a session directory, link, engine log or raw trace. The broker binds IPv4 loopback; files are private on POSIX. A process with unrestricted filesystem access as the broker user could read sibling tickets. Isolate untrusted clients by OS permissions; tool catalogs alone do not sandbox a model with a shell.

## Encrypted forwarding

With Tailscale you don't need this: [the printed link already opens on your other devices](station.md#open-it-on-another-device). Otherwise, forward only the viewer through an existing trusted SSH account. Keep both listeners on loopback. `REMOTE_PORT` and `LOCAL_PORT` are unoccupied non-privileged TCP ports on their respective machines. On the game host:

```sh
playrelay view "$SESSION/spectator.json" --port "$REMOTE_PORT" --forwarded-port "$LOCAL_PORT"
```

On the browser machine, use a previously verified SSH host alias:

```sh
ssh -N -o ExitOnForwardFailure=yes -L "127.0.0.1:$LOCAL_PORT:127.0.0.1:$REMOTE_PORT" "$GAME_HOST"
```

Check the tunnel succeeded **before** opening the exact invitation on the browser machine. The advertised port changes the expected browser origin, never the bind address. Do not expose the broker, disable host checking or use a public reverse proxy. For input instead of viewing, use a separate human viewer and tunnel. The stream is JPEG over HTTP inside the tunnel, not WebRTC.

## Missing tools

1. In the intended profile, check `hermes plugins list` and search for `playrelay` alone. Look for `mcp__playrelay__relay_status`. Tool names are supplied by the host. A zero-result search in one conversation does not show that the game or broker failed.
2. From the [installed CLI](projects.md#install-once), run `playrelay doctor --mcp --chat-version missing` or supply the actual `framework` value from `relay_status`. Use `python3 -IB "$plugin"` instead of `playrelay` for a Git install. The check starts a separate stdio process, initializes MCP, compares tool names and calls status without launching a game or broker. The plugin may download the pinned SDK via uv. `stdio: verified` and `chat: not_exposed` can both be true; a missing or stale chat returns nonzero. Without `--chat-version` the chat is unverified.
3. Check for manual overrides, profile or tool-set restrictions. To continue in this chat, follow the steps below. The probe doesn't repair tool visibility. Verify that separately by calling `relay_status` through the chat.

## Continue in the same chat after an update

`relay_status.framework` identifies the loaded host, not the files now on disk. `build` identifies its exact Python code: two installs with the same version but different builds are not the same. A managed host that detects replaced or missing runtime files adds `reload_required: true` and `next` to status. Even a same-version replacement can trigger this. `relay_start` then refuses with `reload_required` **before** launching another broker. The host does not load the replacement into itself. Existing player operations, `relay_sessions` and explicit `relay_stop` still work. Hosts from before this check may instead report `start_failed` or `host_stale`; compare `framework` with the installed CLI's `--version`.

**Already playing?** Keep the original MCP connection and game launcher open. Use the existing player tools if visible. Don't stop the broker, reconnect, or run the game again just to refresh tools. Closing the owner can end the game.

**Tools missing but you have shell access?** Use the [reviewed installation](projects.md#install-once) on the same host and account. For a Git install substitute `python3 -IB "$plugin"` for `playrelay` in the commands below. Run `playrelay sessions` and match both `owner_id` and `session_id` against your saved `relay_start` or `relay_status`. Confirm nobody else is driving. Use only that seat's saved `adapter_ticket` path as `TICKET`, without reading its contents:

```sh
PLAYER="${TICKET%/adapter.json}/player.json"
playrelay tools "$PLAYER"
playrelay call "$PLAYER" observe
```

Check the player catalog, game state and driver before acting. A separate SDK client can instead launch `playrelay mcp "$PLAYER"` over stdio. This is a ticket client, **not** `manage`: it creates no broker, has no lifecycle tools and can disconnect without stopping the game. Use only one driver. Never fetch tickets by ID, scan temporary directories or switch roles. If ownership, ticket or compatibility is uncertain, ask the owner; an empty discovery list doesn't prove the game has stopped. Don't retry a mutation with an unknown outcome.

**Unreal stops at startup while a VPN is on?** Some VPNs switch IPv6 off, even inside the computer. Unreal then cannot find its shared cache and exits with `Unable to use cache graph`. `playrelay run` starts the same cache and points the game to it over IPv4. Your VPN and settings stay as they are. Unreal games started another way are not covered. Does Unreal use another cache server on your computer? Set `PLAYRELAY_UNREAL_CACHE=unchanged`.

**Game frozen?** A busy graphics card can hold a game for minutes. PlayRelay keeps its seat for up to five minutes and answers `game_timeout` meanwhile. Nothing new is sent, so old orders do not all run when it wakes; only letting go of controls is. Observe again before acting. After five minutes the game is detached. `playrelay run` waits just as long for a broker that an overloaded computer has held up.

**Finished or starting from idle?** Once the owner has confirmed the session can end, use its `relay_stop` and verify `running: false`. Reconnect just the PlayRelay MCP server when idle and recheck status. If the chat can't reconnect, [run `playrelay preview --spectator`](#keep-the-browser-open) from the updated installation for a new session and use its new ticket paths. Neither CLI route needs a gateway restart.

To exercise the replacement and fallback with the MCP SDK and a disposable headless game on Linux, run `python -B -m integration.host_swap --godot "$GODOT"` from a checkout with the QA extra and a Godot 4.8 binary.

## Keep the browser open

Run `playrelay preview` in a private terminal. Open the printed link and keep the tab and process open. With Tailscale it [opens on your other devices](station.md#open-it-on-another-device); otherwise it opens once, on this computer. The output also names the adapter and player ticket paths. Never publish that output. For read-only viewing add `--spectator`.

From another terminal launch `playrelay run GAME --ticket "$ADAPTER" --render` with that adapter path (Unreal; use `--window` for a rendered Godot game). For a supported Unreal binding add `--first-person` or `--audio` as needed. Run `playrelay call "$PLAYER" observe` or connect an MCP client with `playrelay mcp "$PLAYER"`. Do not start a second managed broker for the same game.

Stop **the launcher** to rebuild. Run it again with the same ticket. The private page reconnects to the new attachment, not to another owner's game. Take control again explicitly. Ctrl+C in the preview terminal ends that session and revokes tickets. Refreshing or losing the browser grant is different from relaunching the game; use a new viewer grant rather than sharing credentials.
