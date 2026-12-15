# Signal Garden · offline preview

From the repository root, use Python 3, `clang++` with the WebAssembly target, and `wasm-ld`:

```sh
python3 -B examples/browser/build.py "$HOME/SignalGarden.html"
```

Open the resulting file directly in a modern browser. It contains the [same C++ game rules](../SignalGarden/Source/SignalGarden/Garden/) compiled to WebAssembly, with an original Canvas renderer. No server, network or installation is needed to play. This is a local scripted autopilot, not an LLM, MCP connection, Unreal web build or stream.

Light the three beacons, open the gate, then interact again to travel. **Take over** or move with WASD, arrows or the touch pad. **E** interacts, **M** toggles the map, **R** restarts the campaign. **Hand back** resumes from your position. The autopilot repeats all three courtyards.

Optional offline check with Chromium on `PATH` and Playwright for Python:

```sh
python3 -B examples/browser/test_browser.py "$HOME/SignalGarden.html"
```
