# Listen to an Unreal game

Audio is off by default. In a trusted development session, opt in with `playrelay run … --audio` or pass `-PlayRelayAudio` to the Unreal game alongside its usual adapter ticket. `-PlayRelayVideo` is independent. Check for `audio` in `describe.capabilities` before polling. A human or spectator can listen without taking the seat; player, inspector and developer tickets cannot.

The default source is the standalone game world's main output submix. PlayRelay does not open a microphone, record the desktop, redirect output devices or start a separate audio engine. **Anything the game routes to its main mix can be heard**, including voice chat or private UI cues. For a restricted mix use the game-supplied path below. Disconnecting the session unregisters the listener. Turning off playback in a browser is not the same as disabling capture in the game.

For an offscreen test with no output device, use Unreal 5.9's `-NonRealtimeAudio` instead of `-nosound`. That renderer advances on engine updates, not a hardware clock. On 5.9.0 it can render about twice as much audio as wall time at 60 updates/s. For a real-time test cadence use `-ExecCmds="t.MaxFPS 30"` and measure the actual rate. An overloaded or accelerated simulation is not an A/V synchronization test. A silent game produces silence or no callbacks; the adapter never adds a test tone.

## Supply a separate mix

A game that owns the session can choose an exclusive source when it connects. This works even with `-nosound` and still requires `-PlayRelayAudio`.

```cpp
// At startup: don't register a main-submix listener for this session.
Session.Connect(Ticket, /* bGameAudio */ true);

// On the game thread after Session.Tick, for each new block of your mix:
// Interleaved is a TArray<int16> of signed left/right sample pairs.
Session.SubmitAudio(Interleaved, 48000);
```

Submit at the source's actual pace, not once per simulation step. Use 1–12,000 complete stereo frames per call, 8,000–96,000 Hz. A false return means the block was not accepted (not attached yet, disabled, wrong source or invalid input); don't queue it for replay. Never call a session from a mixer callback. Hand off data to the game thread through a bounded buffer of your own if necessary.

## Read stereo PCM

Call `audio` with `{"after":0}` initially, then use the returned `number` as `after` on the next request. Reset the cursor and discard scheduled playback when changing attachments. Each listener has its own cursor; reading doesn't drain another listener's samples. `after` is an integer from 0 to 2^53−1.

| Field | Meaning |
| --- | --- |
| `number` | Positive, advancing source-frame cursor, not a video ID or simulation tick. |
| `rate` | Source sample rate in Hz. Start a new playback segment on rate change. |
| `channels` | Always `2`. Mono is duplicated. For 5.1/7.1, center and surrounds fold into the fronts without LFE. Other multichannel layouts use the front pair. |
| `pcm` | Base64 of interleaved little-endian signed 16-bit L,R pairs. No file header. At most 12,000 frames (48,000 bytes decoded). |

The callback writes to a fixed-size ring without waiting for readers. At most the newest 125 ms survives. Slow consumers can miss samples; resume at the live edge instead of requesting the gap. A change of rate or a production gap longer than 125 ms drops prior history. Blocks expire after 250 ms without new samples. The game serializes at most two successful reads per engine frame; the mixer never encodes, performs I/O or waits for the broker. Requests share the control transport, unlike [JPEG video](media.md). Keep only one request outstanding per listener and allow time for new audio between polls. `not_ready` means retry later (including a busy frame); `unsupported` means the session has no source. Browser playback needs a user gesture.

## Verify

After [building the sample](running.md#build-the-unreal-example), run the native tests without an audio device:

```sh
"$UE/Engine/Binaries/Linux/UnrealEditor" "$PROJECT" -game -nullrhi -nosound -unattended \
  -ExecCmds="Automation RunTests PlayRelay.Media;Quit" -TestExit="Automation Test Queue Empty"
```

Require `Result={Success}` for both `PlayRelay.Media.Audio` and `PlayRelay.Media.Readbacks` in the log. They cover ring wrap, separate readers, cursor and rate changes, PCM byte order, clipping, pending fences, out-of-order completion and stale copies. They don't prove an audible game. For a live check, play a known stereo sound **in the game**, decode successive viewer responses, check each channel against the source, take over during playback and check normal disconnect. Repeat without `-PlayRelayAudio`: the capability must disappear and `audio` must return `unsupported`.
