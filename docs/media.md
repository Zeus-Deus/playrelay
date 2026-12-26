# Separate viewport transport

On an Unreal development build, pass `-PlayRelayVideo` with the usual `-PlayRelay=` adapter ticket. Use the same version of the broker and plugin for video. No new ticket file, port or input path is needed. A player, spectator or human calls `frame`. Over MCP it arrives as an image. The result is the latest `{number, jpeg}` with optional `age_ms`. Numbers can skip. For `jpeg-v2`, age includes time from GPU copy submission to the first write plus broker residency, not time spent decoding or displaying in a viewer. Treat an age of 1,500 ms or more as stale. `not_ready` means there is no fresh picture, not that the game is offline. A saturated viewer pool returns `busy`; retry later rather than building a queue.

## Record a clip

`relay_record` takes a new absolute `.mp4` or `.mkv` path, with optional `seconds` (default 60, at most 1800) and `fps` (default 30, at most 60). It returns at once and records in the background. `stop=true` finishes early, and `relay_status` shows the clip. Without MCP, use a role ticket:

```sh
playrelay record "$SESSION/player.json" clip.mp4 --seconds 30
```

The clip is made from the pictures described above, so it has their size and no sound. `playrelay run --size 1920x1080` asks an Unreal game for larger pictures; the default is 1280x720. Compression is light (x264 at `crf 19`), and a complete picture every two seconds lets `ffmpeg -c copy` shorten a clip without encoding it again. `ffmpeg` (5.1 or newer, with libx264) compresses it while the game plays; raw frames never reach the disk. A clip keeps real time: while the picture is missing the last one stays, and `without_picture_s` reports gaps of more than a second. A computer too busy to encode every picture gets a less smooth clip, not a longer one; `pictures` and `fps` show how many it holds. The clip ends when the game has been gone for five seconds. It never overwrites a file, and PlayRelay never deletes one. Closing the seat finishes the clip. An encoder that cannot finish within 30 seconds is stopped and reported as an error.

This is a lossy record of play. For exact pixels, use the game's own renderer and pipe its frames into a lossless encoder. The bundled [game-footage skill](../skills/game-footage/SKILL.md) tells agents the same.

## Why a second socket?

A frame used to be admitted only when the gameplay output buffer was empty. A control reply on every tick could therefore starve video. Conversely, once a large frame started sending, an urgent takeover reply could not pass it on the TCP stream. Giving responses priority in a shared queue doesn't fix both problems.

## Capture under load

The game thread binds only the opted-in game window. Render callbacks poll fences before checking the capture deadline. They submit at most three normal GPU copies. If all three are still pending after 900 ms, one spare can carry new frames. No timeout makes a staging texture reusable: if all four fences stall, capture skips submissions until at least one signals. The newest signalled copy wins, with one replaceable CPU buffer waiting for the worker. A stalled or older copy cannot make frame numbers go backwards.

The default ceiling is 60 captures/s and about 1080p30 worth of pixels. Pass `-PlayRelayCaptureFPS=20` for a lower ceiling. This caps capture, not the game's frame rate. An offscreen Unreal game with video and no frame limit of any kind is limited to 60 frames a second, because an unlimited one can starve these copies until the picture freezes. Set `t.MaxFPS` in a config file or on the command line to choose another limit, or 0 for none. A full ring, slow readback, slow encoding, oversized image or slow/failed media exchange reduces the target rate and JPEG quality. The remote human seat retains more cadence under pressure, within the same caps. Recovery steps back up after clear intervals of 1.5 seconds.

A dedicated worker converts and encodes pixels. If a JPEG exceeds 1,536,000 bytes, it retries once at quality 45, halving each dimension for inputs above 1080p's pixel count. It uses that cheaper path for five seconds at the same input size. Read the actual dimensions from the JPEG. The worker does not start sending a frame aged 900 ms or more. It completes one record and waits for acknowledgment before taking the latest waiting copy. A failed exchange, including a missed deadline (750 ms or 1,500 ms since capture, whichever comes first), discards the connection including any partial packet. Retries back off for 500 ms. Neither the game nor the render thread waits for media I/O during capture. Shutdown removes the viewport delegate, drains render work and joins the worker.

## Reading `profile.video`

Diagnostic roles only. Compare counter deltas over the same interval. Gauges are snapshots, not rates. Acknowledgment means publication, not display.

| Stage | Counters | Gauges |
| --- | --- | --- |
| Admission | `presented`, `throttled`, `unsupported`, `full`, `submitted`, `reserve` (spare submissions) | `target_fps`, `target_quality` |
| Readback | `discarded` (includes older copies, `expired_gpu` and `copy_errors`), `copied`, `superseded` (waiting CPU copy replaced) | `pending`, `peak_pending`, `stalled` (pending ≥900 ms), `oldest_pending_ms`, `readback_ms` |
| Worker | `expired_queue`, `expired_encode`, `encode_errors`, `oversize` (attempts), `oversize_drops`, `fallback` (reduced JPEGs), `encoded` | `quality`, `encode_ms` |
| Transport | `acknowledged`, `slow_exchanges` (≥50 ms), `failures` (`connect_errors` + `exchange_errors`, including `expired_send`) | `capture_age_ms`, `exchange_ms` |

A high `full` count with rising `oldest_pending_ms` points to pending GPU work; `superseded` with long `exchange_ms` points to downstream pressure. These can overlap. Don't add them as independent lost frames.

## Optional media extension

The [original adapter handshake](adapter.md) with `args: {}` keeps its exact response and legacy inline-frame behavior. The Unreal plugin requests `args: {"media":"jpeg-v2"}`. The broker also accepts `jpeg-v1` from older producers. Only a negotiated media attachment receives a fresh `media_token` alongside `lab`. That attachment uses **no** inline frames. Old brokers do not implement this extension; omit `-PlayRelayVideo` for control only.

1. Open a second loopback TCP connection to the ticket's port. Send one ordinary v1 JSON line with `op: "publish"`, empty `args` and the in-memory `media_token` as `token`. Never log either credential. This capability cannot attach a game, request a frame or issue commands. A second simultaneous publisher is refused. The gameplay attachment owns the capability, not the broker directory.
2. Expect one byte `0x01` on acceptance. Send a big-endian unsigned 64-bit frame number, unsigned 32-bit JPEG byte count and unsigned 32-bit capture age in milliseconds (`!QII`), then exactly that many raw JPEG bytes. `jpeg-v1` omits age (`!QI`). Wait for `0x01` after every record. Numbers must increase even after a producer reconnects and cannot exceed `2^53 - 1`. An invalid acknowledgment or unexpected EOF ends that stream.
3. The broker bounds each record including idle time to one second and JPEG size to 1,536,000 bytes. It checks JPEG start/end markers, **not** full codec validity. It paces ingestion to at most 60 records/s, prepares one shared v1 response per frame off the event loop, and expires it within two seconds (earlier for age-limited frames). Up to eight frame writes can drain concurrently, each for at most 500 ms. A failed producer clears the cache; a detached game also revokes the capability and resets the watermark for its successor. Gameplay never waits for a media write.

The common listener, OS resources and broker event loop are still shared. These limits aren't a denial-of-service sandbox. This is a local JPEG monitor with [optional game audio](audio.md), not WebRTC. Unreal's Pixel Streaming 2 has a viewport producer and a real-time media stack worth using for a separately authorized remote viewer. That requires signaling, codec and network setup, and disabling or separately securing its input paths. This plugin doesn't enable it or expose a second seat.

## Run the regression

Build [Signal Garden](running.md#build-the-unreal-example), install the QA dependencies and choose a new private output directory:

```sh
"$UE/Engine/Binaries/Linux/UnrealEditor" "$PROJECT" -game -nullrhi -nosound -unattended \
  -ExecCmds="Automation RunTests PlayRelay.Media;Quit" -TestExit="Automation Test Queue Empty"
python3 -B -m unittest discover -s tests -p test_media.py -v
python3 -B -m integration.media --engine "$UE" --out "$RUN" --render
```

Add `--picture-loss` with the QA extra and Chromium for the [ten-second station recovery check](verification.md). `profile.delivery` covers the broker; [diagnostics](diagnostics.md#when-the-picture-freezes) explains the distinction between producer, delivery and display counters.

Require `Result={Success}` for `PlayRelay.Media.Readbacks`, `PlayRelay.Media.Pressure`, `PlayRelay.Media.Exchange` and `PlayRelay.Media.Audio`. The native video tests inject fence readiness, clock values and partial writes, and encode and decode a noisy 4K source with the real JPEG codec. They don't exercise a GPU.

The offscreen test checks motion at 1280×720, then polls and decodes distinct spectator images during three seconds of concurrent `observe` and `inspect` requests. It separately pauses broker reads on the frame-carrying socket for 600 ms, issuing `cancel` and `takeover` 150 ms into separate pauses. Both must finish before reads resume, with game ticks advancing and queued images superseded. It drops the producer and checks for a newer decodable image on a replacement connection. `media.json` records per-call samples, frame IDs and timing; `exits.json` records teardown. Require a passing harness and an unforced exit zero. The test measures native delivery, not browser presentation, input-to-photon latency or model deliberation.
