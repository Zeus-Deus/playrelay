# Separate viewport transport

On an Unreal development build, pass `-PlayRelayVideo` with the usual `-PlayRelay=` adapter ticket. Use the same version of the broker and plugin for video. No new ticket file, port, input path or player permission is needed. A spectator or human calls `frame` as before. The result is the latest `{number, jpeg}`; numbers can skip. `not_ready` means there is no fresh picture, not that the game is offline. A saturated viewer pool returns `busy`; retry later rather than building a queue.

## Why a second socket?

A frame used to be admitted only when the gameplay output buffer was empty. A control reply on every tick could therefore starve video. Conversely, once a large frame started sending, an urgent takeover reply could not pass it on the TCP stream. Giving responses priority in a shared queue doesn't fix both problems.

The game thread now only binds the opted-in game window. Render callbacks admit up to three pending GPU copies, at up to 60 Hz within a 1080p30 pixel budget, and replace a single waiting pixel buffer. A dedicated worker converts and JPEG-encodes the newest copy, handles partial nonblocking writes and waits for one acknowledgment before taking the next copy. Neither the game nor the render thread waits for that acknowledgment. A missed 750 ms exchange deadline discards the connection, including any partial packet. The worker backs off for 500 ms and tries again with fresh data. Shutdown removes the viewport delegate, drains render work and joins the worker.

`profile.video` (diagnostic roles only) counts matching `presented` callbacks, successful readbacks (`copied`), waiting copies replaced (`superseded`), broker `acknowledged` frames and failed exchanges (`failures`, including connect failures). Counters cover the current video instance; they aren't a browser frame rate. Acknowledgment means publication, not display.

## Optional v1 extension

The [original adapter handshake](adapter.md) with `args: {}` keeps its exact response and legacy inline-frame behavior. Only an adapter requesting `args: {"media":"jpeg-v1"}` receives a fresh `media_token` alongside `lab`. That attachment uses **no** inline frames. Old brokers do not implement this extension; omit `-PlayRelayVideo` for control only.

1. Open a second loopback TCP connection to the ticket's port. Send one ordinary v1 JSON line with `op: "publish"`, empty `args` and the in-memory `media_token` as `token`. Never log either credential. This capability cannot attach a game, request a frame or issue commands. A second simultaneous publisher is refused. The gameplay attachment owns the capability, not the broker directory.
2. Expect one byte `0x01` on acceptance. Send a big-endian unsigned 64-bit frame number, a big-endian unsigned 32-bit byte count, then exactly that many raw JPEG bytes. Wait for `0x01` after every record. Numbers must increase even after a producer reconnects and cannot exceed `2^53 - 1`. An invalid acknowledgment or unexpected EOF ends that stream.
3. The broker bounds each record including idle time to one second and JPEG size to 1,536,000 bytes. It checks JPEG start/end markers, **not** full codec validity. It paces ingestion to at most 60 records/s, prepares one shared v1 response per frame off the event loop, and expires it within two seconds. Up to eight frame writes can drain concurrently, each for at most 500 ms. A failed producer clears the cache; a detached game also revokes the capability and resets the watermark for its successor. Gameplay never waits for a media write.

The common listener, OS resources and broker event loop are still shared. These limits aren't a denial-of-service sandbox. This is a local JPEG monitor with [optional game audio](audio.md), not WebRTC. Unreal's Pixel Streaming 2 has a viewport producer and a real-time media stack worth using for a separately authorized remote viewer. That requires signaling, codec and network setup, and disabling or separately securing its input paths. This plugin doesn't enable it or expose a second seat.

## Run the regression

Build [Signal Garden](running.md#build-the-unreal-example), install the QA dependencies and choose a new private output directory:

```sh
python3 -B -m unittest discover -s tests -p test_media.py -v
python3 -B -m integration.media --engine "$UE" --out "$RUN" --render
```

The offscreen test checks motion at 1280×720, then polls and decodes distinct spectator images during three seconds of concurrent `observe` and `inspect` requests. It separately pauses broker reads on the frame-carrying socket for 600 ms, issuing `cancel` and `takeover` 150 ms into separate pauses. Both must finish before reads resume, with game ticks advancing and queued images superseded. It drops the producer and checks for a newer decodable image on a replacement connection. `media.json` records per-call samples, frame IDs and timing; `exits.json` records teardown. Require a passing harness and an unforced exit zero. The test measures native delivery, not browser presentation, input-to-photon latency or model deliberation.
