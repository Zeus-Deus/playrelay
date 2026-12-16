# What belongs in PlayRelay?

## Replay decisions, not frames

Lauren Tan's talk puts API and dependency constraints ahead of prose (02:09–02:56, 06:12–06:53), and pairs a user-facing feature map with reusable runtime drivers (10:02–10:47).[1]
That is why this project tests which modules can talk to each other, checks role permissions on raw requests as well as tool lists, and has clients exercise a shared **running-game** scenario. A guide telling agents to be careful cannot substitute for any of those checks.

## Borrow from Amoris without requiring its engine

Source review: `qiulinfan/amoris` at `79aa17b393c1eb6f177fabb7c634229cd4e45f49`.[2]

- `crates/amoris-mcp/src/lib.rs` filters discovery for a player session. `crates/amoris-runtime/tests/thread_branches.rs` tests that a fork cannot move the main world or be used by another caller.[2]
- `docs/spec/replay.md` models ordered boundary writes, a start snapshot and per-tick digests, independent of how long a decision took.[2]
- `docs/spec/hot-update.md` describes trying new scripts on a fork, publishing at a tick boundary and keeping the old bundle on failure.[2]

PlayRelay's unit of control is a named **intent** accepted or refused by the game. A lease is an input generation, not a way to log in. A player should never have to request the next frame to keep moving. Forks, deterministic verification and reload must be explicit capabilities: the existence of an Unreal actor, a seed or a video recording does not make the entire game reproducible. Amoris's TypeScript runtime and the reference project's earlier test results are not PlayRelay features.

## Keep Epic's tools in their own trust domain

Unreal MCP is not just an editor endpoint. Epic documents direct tool registration, `AIRuntimeCallable` manifests and opt-in servers even in cooked Shipping games.[5]
The 5.9 release notes cover editor tools, UI focus and input routing, CPU/GPU profiling and an Insights MCP trace server.[4]
Use these for **authorized development** rather than recreating an editor, profiler or Python console in a game seat. The local 5.8.3 and 5.9.0 distributions mark the experimental `ModelContextProtocol` plugin `NoRedist`. Signal Garden disables it. The launcher suppresses its auto-start for the game process without changing editor preferences. PlayRelay's plugin has no dependency on it. It connects to a loopback broker only for a bound game with an adapter ticket.

The cross-engine endpoint uses MCP's initialization lifecycle, typed tool discovery and stdio transport.[8][9][10]
Neither `readOnlyHint` nor a model instruction is an authorization rule. A separate process receives one role ticket, with policy checked again in the broker. Treat every process with access to the whole session directory as trusted.

## Three different ways to see a game

1. **Native:** keep the game's renderer and game packaging pipeline. Exclude the development bridge from retail. A Steam depot is a separate release decision, not a test of gameplay semantics.
2. **Native stream:** for low-latency remote production streaming, Epic's Pixel Streaming sends rendered frames and audio over WebRTC.[7] Keep input behind a seat even when a transport has its own input channel. A local JPEG monitor is not a WebRTC deployment.
3. **Browser build:** UE 5.9's experimental WebAssembly/WebGPU target uses mobile deferred/forward renderers, not full desktop deferred.[4]
   Epic's announcement calls out a source build; the packaging guide also describes installed Preview builds and documents Windows as host.[3][6]
   Both require a C++ project.[3][6]
   Check the actual SDK, host, target and browser before promising export. Do not fork the renderer, embed a native TCP bridge in a web export, or count streamed desktop frames as proof of browser execution.

These are architectural inputs, not product qualification. See the [feature map](../README.md#feature-map) for what has actually run.

## Sources

[1] https://youtu.be/O_zcc6Xl12g
[2] https://github.com/qiulinfan/amoris
[3] https://unrealengine.com/news/unreal-engine-5-9-is-now-available
[4] https://dev.epicgames.com/documentation/unreal-engine/unreal-engine-5-9-release-notes
[5] https://dev.epicgames.com/documentation/unreal-engine/unreal-mcp-in-unreal-editor
[6] https://dev.epicgames.com/documentation/unreal-engine/packaging-your-project-for-webassembly
[7] https://dev.epicgames.com/documentation/unreal-engine/pixel-streaming-in-unreal-engine
[8] https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle.md
[9] https://modelcontextprotocol.io/specification/2025-11-25/server/tools.md
[10] https://modelcontextprotocol.io/specification/2025-11-25/basic/transports.md
