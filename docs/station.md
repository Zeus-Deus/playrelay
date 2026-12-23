# Keep a preview open

Use one private broker while iterating on a trusted development build. The browser displays the native game's JPEG stream. It doesn't run the game or give the agent keyboard or mouse access.

1. Start `playrelay preview` in its own terminal. Keep it running.
2. Open the printed link and keep this tab open. An `https://` link opens on [any of your Tailscale devices](#open-it-on-another-device) within 15 minutes. A `127.0.0.1` link opens once, on this computer, within two minutes. **Offline** is normal before the first game attaches.
3. Set `TICKET` in another terminal to the printed `adapter_ticket` **path**. Don't open or paste the ticket contents. For an [initialized Unreal project](projects.md), run:

   ```sh
   playrelay run ./MyGame --ticket "$TICKET" --render
   ```

4. Stop **the game launch**, not `preview`. Wait for the page to go offline, then run the same command again. The open page waits for the next game on that broker, even when frame numbering starts over. Take control again explicitly. Stop `preview` with Ctrl+C when finished.

For a native window, replace `--render` with `--window` on a supported adapter. To use an **existing** session rather than start another broker, run `playrelay view` with the path to its `human.json` or `spectator.json`. A spectator can't take control. A separate viewer needs its own invitation. Do not open the adapter ticket in `view`, and do not use `preview` for an already-started MCP session.

**Keep the link private.** Its fragment is a credential. The browser session stays only in memory. For a `127.0.0.1` link the station removes the fragment from the address bar, and refreshing or closing the page loses that session. A different broker needs a new station and link, even on the same port. Never forward the broker or expose the viewer publicly.

## Open it on another device

`preview`, `view` and `watch` use Tailscale when this computer has it. The link then works on your phone or another computer without a tunnel. The station still listens on loopback only. A foreground `tailscale serve` process lends it one HTTPS port and stops with it; other mappings are left alone.

- **Who can open it:** devices signed in to the same Tailscale account as this computer, and only with the full link. Other tailnet users, shared or tagged devices and the public internet are refused. Tailscale Funnel is never used.
- **Reload and switch devices:** open the same link again. The newest page takes over, the older one closes and any held control returns to the agent.
- **Which link is which:** every link reads `https://COMPUTER.TAILNET.ts.net:PORT/playrelay/GAME/#…`. `GAME` is the running game's name, or the project folder where you started the command. Each session has its own port, so several games can run at once and your computer's normal address stays free. `playrelay links` lists the open ones on this computer, without the private part.
- **When it closes:** with the command that printed it, or when its PlayRelay session ends, even after a crash. Closing only the game keeps the link open for the next launch.
- **Choose explicitly:** `--share local` keeps the link on this computer. `--share tailnet` fails instead of falling back. The default, `auto`, falls back to a local link and prints the reason to stderr.

Setup, once per tailnet: turn on MagicDNS and HTTPS certificates in the Tailscale admin console. Once per computer: run `sudo tailscale set --operator=$USER`. A tagged computer has no owner account, so it only gives local links. HTTPS certificates put the computer's name in public certificate logs.

Without Tailscale, use an [SSH tunnel](running.md#encrypted-forwarding).

## Drive

**Live** means the browser decoded a recent frame and put it on the page. **Waiting** means there's no fresh picture; the message distinguishes a slow decoder from missing video. **Unavailable** can mean the game didn't advertise video. Check the launch flags before troubleshooting controls.

Choose **Take control** on a live human page. Use WASD or arrow keys to move, E to interact, M for menu and R to restart. Touch users have a direction pad and action buttons. The game decides what each input does. **Hand back** returns control to the agent; the agent needs a fresh lease. Losing focus clears held inputs.

If the picture stalls, look at the header. An advancing **Tick** means the simulation is still running. **Input neutral** means the game acknowledged empty controls. **Audio streaming** means the browser is scheduling recent samples, not necessarily audible sound. These signals are independent of video.

**When video stops**, the station clears held and queued input, including mouse movement. It won't take control or steer without a fresh picture. The freshness limit is 1.5 seconds, including the frame age reported by the broker when available. While the same game is connected, empty inputs keep your seat for up to 20 seconds of video loss. You can still **Hand back**. If the picture returns in time, press the keys again; old movement won't resume. Hiding the tab, losing control or changing games ends the turn. If the browser disappears, the station releases the seat after four seconds without input.

For an opted-in Unreal binding, add `--first-person` to the launch. The extra controls appear only for a human driving a game that advertises `first_person`:

| Action | Mouse and keyboard | Touch |
| --- | --- | --- |
| Look | Click the image or **Lock mouse**, then move. Esc frees the pointer. | Drag the image, including while holding a direction. |
| Crouch / jump / sprint | C / Space / Shift | Crouch / Jump / Sprint |
| Primary / secondary | Left / right button with the pointer locked | Primary / Secondary |

Mouse lock requires browser support and a user gesture. Movement is relative. The station combines nearby motion samples and sends each delta once, not as a held direction. Losing lock clears the buttons as well.

## Hear the game

On an audio-capable Unreal binding, add `--audio` to opt in to the game mix. The speaker button appears for humans and spectators when the game advertises `audio` and Web Audio is available. Click **Enable audio** to start listening; click **Mute audio** to stop. The station doesn't request audio until that gesture and doesn't use the microphone. Hiding the tab or disconnecting closes playback. Enable it again when ready.

**An agent playing in its own browser is silent for you.** The page detects an automated browser through `navigator.webdriver` and plays into a sink with no device. The agent still receives and can measure every sample. This needs a Chromium browser. A game with its own web page can do the same:

```js
new AudioContext(navigator.webdriver ? { sinkId: { type: "none" } } : {});
```

Audio is independent of JPEG polling. The viewer allows one outstanding audio read, validates increasing cursors and at most 12,000 stereo PCM frames per response, and slows requests when playback is buffered. The audio control indicates listening is enabled, not that the game has produced audible samples. This is a local monitor, not synchronized broadcast media.

## Verify the station

Run the unit checks from the repository root. For the browser check, install the QA extras and a sandbox-capable Chromium executable:

```sh
python3 -B -m unittest discover -s tests -p test_station.py -v
python3 -B -m integration.station
```

The headless check uses the real `view` command and broker with a disposable wire adapter. It stops video for over ten seconds with controls held and audio running, delays HTTP and JPEG decoding across attachments, and checks that late input cannot replay. It also checks three attaches on one page, mouse lock, simultaneous touch movement and look, held buttons, gesture-gated nonzero Web Audio and mute. It tests the browser path, not native game rendering, a particular game's bindings or speaker hardware.
