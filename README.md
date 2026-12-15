# PlayRelay

Give an agent the controls, watch it play, then take over without restarting the game.

PlayRelay is a proposed bridge between AI agents and existing game engines. An agent could ask to **approach the gate** instead of holding a key for a guessed duration. A controller inside the game would steer every tick, stop on a relevant event and report what actually happened.

**Status: executable specification.** This repository models control handoff. It does not yet include a game plugin, MCP server or playable demo.

## Run the checks

Python 3.10+ and the standard library are enough. From the repository root:

```sh
python3 -B -m unittest discover -s tests -v
```

[The seat model](protocol/seat.py) gives one driver control at a time. Each handoff releases held inputs and issues a fresh lease. An old command must stay invalid even when control returns to the same agent. The model uses object identity to represent a lease, not a network credential.

## Feature map

| Player goal | How to exercise it | What proves it works |
| --- | --- | --- |
| Take the controls · modeled | Switch agent → human → agent while moving. | [Seat tests](tests/test_seat.py): held inputs clear, late commands and other seats cannot steer. |
| Let the agent play · next | In an Unreal test level, ask it to approach a gate. Delay the next model response. | A tick trace shows continuous movement, a stop in range and immediate cancellation on takeover. |
| Diagnose a failed interaction · planned | Leave a menu open, attempt to use the gate, then close it and retry. | The trace identifies who consumed input. Verify the gate state, real input routing and visible prompt separately. |
| Reproduce a bug · planned | Restore a checkpoint and rerun the recorded inputs before and after a fix. | The same assertion fails, then passes. A replay video alone is not a rerun. |
| Share a preview · planned | Open an engine-supported web build or stream a native session to a browser. | Test each path independently. Streaming runs on the host; web builds run on the client. |

## Design

```text
MCP / CLI → local broker → versioned messages → engine adapter → game controller
                         ← events and outcomes ←
```

Start with a stock Unreal Engine 5.9 project plugin. Keep the game authoritative: the agent chooses a goal, not the result. Game plugins expose actions, preconditions, refusal reasons and events. Unloading a plugin must cancel pending actions and release its inputs.

Use headless runs for game rules, the native build for high-fidelity visuals and real controls, and web builds for browser compatibility. Keep native desktop distribution independent of the development tools. Unity, Godot and Bevy are potential adapters, not promised ports.

The first milestone is one gate, one seat and a human takeover in a running game. Add new engine support only after this path works end to end.
