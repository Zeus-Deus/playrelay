# PlayRelay

PlayRelay lets agents play, test and debug existing games. Target a stock Unreal Engine 5.9 project plugin first, not an engine fork. Check the [feature map](README.md#feature-map) for what works and what comes next.

## Architecture

- MCP and CLI clients send goals through a local broker. Both broker and engine adapters depend on the versioned protocol, never on each other’s internals.
- The in-engine controller runs every tick without waiting for the model. Use stable IDs, named actions and events. Let players see the picture they would see. Never make an action depend on pixel coordinates.
- Players obey game rules. Inspectors read diagnostics. Developers edit isolated builds. Keep privileged tools out of retail builds.
- Add game mechanics as plugins with declared capabilities, permissions and conformance tests. Keep engine APIs in adapters. Add other engines only against the same tests.

## Working here

Run `python3 -B -m unittest discover -s tests -v` from the root. No install needed.

Start with a failing scenario. Fix the API or boundary, then keep the regression test. Prefer a compiler check, lint or test over a warning comment. Reserve prose for decisions that need judgment.

For integrations, verify the outcome in a running game. Report what ran and what did not. Scrub files, traces and commit metadata before publishing.
