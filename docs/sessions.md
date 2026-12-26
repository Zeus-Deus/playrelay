# Independent local sessions

## Sharing a GPU on Linux

Rendered project launches are supported on Linux only. A job marked `settling` is waiting for an earlier launch to finish building and attach, or for an external command's startup interval. Budget for that build time when setting the queue timeout. Free GPU memory is checked too where it can be read; the slot limit applies either way.

`run --render` and `run --window` reserve a slot **before** editing the project, building or starting a broker. Two jobs can run by default. More wait in arrival order for up to five minutes. A running job never gets kicked out. The limit is the lowest one requested by the incoming job or any current holder. For example, start a demanding game with `--gpu-slots 1` for exclusive use among cooperating launchers. Headless `run` bypasses admission.

```sh
playrelay run ./MyGame --render --gpu-slots 1 --gpu-wait 900 --capture-fps 24
playrelay gpu --status
playrelay gpu --slots 1 --wait 600 -- node scripts/render-test.mjs
```

Use the last form for a **foreground command that owns its renderer**, such as a browser test. Don't wrap a launch that already reserves a slot, a daemonizing script, or a server that merely serves files. Tabs on another device render on that device. The wrapper follows the command's process, not its descendants. On a computer without IPv6 where Unreal's cache server is installed, it also passes Unreal the cache switches that `run` uses, through `UE_CmdLineArgs`, and may start that cache server. Use `--gpu-wait 0` (`gpu --wait 0`) to refuse instead of queuing. Keyboard interruption before admission cancels the waiter. There's no durable job submission: the waiting launcher must stay alive. Don't resend the same launch on each notice.

While waiting, stderr reports position, reason, elapsed time and deadline in JSON. `eta_s` is null: a player may stay indefinitely. `relay_sessions` and `playrelay sessions` also show aggregate `render_queue` occupancy when active. These counts do not give access to another player's commands, tickets or saves. A `gpu_timeout` means the game never started. A stopped process loses its place; the next admission cleans up dead reservations.

On a host with one NVIDIA GPU, a rendered `run` also waits until `nvidia-smi` reports 4096 MiB free, or half the card if that is less. It asks for that much again for each earlier launch still starting, so on a small card the second launch waits until the first has connected. Hosts without one readable NVIDIA device skip this. Set your own floor with `--gpu-min-free-mib N`, or `0` to turn it off. An explicit floor waits for earlier launches to settle and fails without exactly one NVIDIA device. If the driver does not answer in time, the job keeps its place with reason `unreadable` and asks again. Several refusals in a row count as no device. The `gpu` wrapper checks memory only with `--min-free-mib N`. Only the front waiter probes. This is a sample, not a memory reservation. Builds, textures loaded later, other applications and unrelated renderers can still exhaust memory. The queue does not change graphics settings or schedule GPU kernels.

Coordination uses short directory locks and per-job files in the same private `XDG_RUNTIME_DIR` and PID namespace. If unset, the default is the user's Linux runtime directory, falling back to a private cache. To coordinate different runtime directories, set `PLAYRELAY_GPU_DIR` to the same existing local, absolute, owner-only directory in each launcher and status client. Separate hosts, users, PID namespaces and unwrapped commands don't coordinate. Keep a single directory per GPU pool. No daemon or project registry is needed.

**RAM is checked too**, for both `run` and the `gpu` wrapper. The next job waits with reason `ram` until a quarter of the computer's RAM is available, at most 16 GiB. While an earlier launch is still starting it asks for that much again, but never for more than half. Change it with `--gpu-min-free-ram-mib N` (`gpu --min-free-ram-mib N`), or use `0` to turn it off. This prevents a new launch from making a shortage worse. It cannot stop a running game from growing.

**Every launcher has to join.** A script that starts a game directly, for example with `docker run`, takes no turn and holds no slot. Start it with `playrelay gpu -- COMMAND`.

## Release a game nobody uses

A running game keeps its GPU memory and RAM even when no one plays, and a chat can end without stopping its game. So the MCP host closes a game from `relay_start` when **all** of these are true:

- another job has waited in the [render queue](#sharing-a-gpu-on-linux) for 30 to 60 seconds. With a queue folder of your own (`PLAYRELAY_GPU_DIR`), set the variable in the MCP server's `env` too, or the host can't see the queue;
- nobody has played or watched the game for 30 minutes;
- its own chat has not used the seat in any call for 30 minutes. Reading the game with `observe` counts; `relay_status` doesn't, because any chat may check that.

Closing works like `relay_stop`: the game exits if it does so on disconnect, as every game under `playrelay run` does. `relay_status` and other calls with that seat then say why it closed; `relay_start` simply opens it again. Add `--idle-release SECONDS` to the `manage` arguments for another limit, or `0` for never. Someone who only looks at a local game window, without touching it, is not seen. Games opened with [`playrelay play`](play.md), standalone brokers and games without a seat are never closed this way. While a job waits, its notices list seats unused for 15 minutes or more as `unused_games`, so an agent can tell you what is in the way. That list can't see someone playing at a game's own keyboard; closing a game does check that first.

Choose a stricter limit when you start a game yourself:

```sh
playrelay run ./MyGame --render --ticket "$TICKET" --idle-exit 1800   # stop this game after 30 unused minutes
playrelay broker "$SESSION/seat" --idle-detach 1800                   # for a stack that starts its own broker
```

`--idle-exit` stops the game and leaves a `--ticket` broker running, so you can launch again with the same ticket. `--idle-detach` only disconnects. The memory is freed if the game exits on disconnect, as `-PlayRelayExitOnDisconnect` does in Unreal. Unsaved progress is lost in both cases. Both accept 60 seconds to 7 days.

**What counts as use:** player actions, plans, waits and surveys, a human driver in the browser or at the game's own keyboard, a movement still in progress, and watching video or listening. Reading `observe`, `describe`, `events`, status or the session list does not, and neither does `--diagnostics` recording. `idle_s` in `relay_status` and `relay_sessions` shows the time since the last use. Standalone brokers are not listed, so give them a limit.

On Linux a game also stops when its launcher is killed or its terminal closes. Use `nohup` to keep a launch after closing the terminal. Engine helpers can hold the project lock for a few more seconds. If it is killed during a build, the compilers finish that build first.

## Finding a session

**Each `relay_start` opens its own private seat**, even when several chats use the same MCP process. The reply contains `seat`; pass it to every later call. One chat cannot stop or play another chat's game by accident. Seats are names, not passwords: any chat in the process can still use a seat it names. For separate credentials, run separate `playrelay manage` processes. One process holds up to eight seats.

1. Call `relay_start` and keep its `seat`. Give each trusted game launcher only its own `adapter_ticket` path: `playrelay run PROJECT --ticket "$TICKET"`. Use separate project copies for simultaneous launchers. Don't read the ticket or paste its contents into chat.
2. Call `relay_sessions` (no arguments) or run `playrelay sessions` locally. Match each row to `relay_status` by the full `owner_id`. A live broker can have `attached: false` while waiting for a game. Idle owners and standalone ticket brokers are not listed. Discovery doesn't start, join or stop games.
3. To watch, copy the full ID into `OWNER_ID` and run `playrelay watch "$OWNER_ID"` in a local terminal. Open the printed link privately. It works like any [station link](station.md#open-it-on-another-device). Use `--port` to choose a local port; the default picks a free one. This is a spectator, **not** a human seat. Video requires a streaming game; watch doesn't turn on rendering. Ctrl+C stops this viewer only.
4. Stop your own seat with `relay_stop(seat=…)`, or close that server's stdio connection. Its game disconnects and may exit. A new start gets a fresh `owner_id`, `session_id` and tickets. Existing viewers don't follow the restart. Run `watch` again.

`label` is a short display aid, not a selector. Session rows include backend, owner PID, uptime in milliseconds, and `resources`: resident memory (`rss_bytes`) and cumulative user plus system CPU time (`cpu_ms`) for the owner and its direct child. That child is `broker` in native mode or `compose_launcher` for Compose. These are process samples, **not** container totals, game usage or GPU metrics. No process search is used to infer which game you launched.

## Limits and trust

Discovery requires Linux with `/proc`, the same local account, home directory and network namespace. A kernel-managed abstract Unix socket represents a live owner. Both ends check peer credentials. An occupied ID fails startup rather than replacing an owner. Dead or unresponsive brokers are omitted; discovery uses a short deadline, so retry if a busy owner is missing. The owner checks attachment against the broker's frame cache, not the game's command queue. There is no on-disk registry to edit or recover.

The local account is the trust boundary. Any program running as that user can request a spectator view; this is not protection against hostile software under the same account. Owner IDs are not credentials. The catalog contains no tickets, paths, game-supplied descriptions, broker ports or viewer links. Only the local `watch` command starts a viewer. Its connection is pinned to the owner PID and broker generation. The owner keeps the spectator ticket and forwards only frames and public Station fields. There is no ID-based control, shutdown, takeover or ticket lookup. Ticket-based MCP servers don't gain lifecycle tools.

[Managed setup and Docker requirements](running.md#managed-mcp) · [Two-game check](../integration/sessions.py): run `python -B -m integration.sessions --courier "$BIN"` with the built development Courier example and the MCP SDK. Add `--compose` to exercise two local Compose brokers. This checks live gameplay and spectator HTTP permissions, not rendered video.
