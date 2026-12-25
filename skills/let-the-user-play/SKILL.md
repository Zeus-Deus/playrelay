---
name: let-the-user-play
description: Use when the user wants to play a game themselves. Open a finished build.
---

# Let the user play

The user wants the real game on their screen, not a stream and not your test session. Give them a **finished build**. An editor or development launch can prepare graphics for minutes, and a copied project folder may not start at all.

1. **Export the game** with its engine's own tools, on the computer where you develop it. Prefer the project's own packaging script if it has one. Export for the system the user plays on, into a new folder.
2. **Know where they are.** If they say "this device", use what your app tells you about it. If you can't tell, ask for the name of the computer.
3. **Open it** with the command in the `cli` field of `relay_status`:

   ```sh
   playrelay play ./Export                  # on this computer
   playrelay play ./Export --on DEVICE      # on another one; only changed files are sent
   ```

   `DEVICE` is a name that `ssh` accepts without a password. If that fails, tell the user what is missing. Don't change their SSH or network settings yourself.
4. **Read the answer.** `state: open` means the game is running; its window can take a while to appear the first time, so say that. Otherwise `output` holds its last lines: fix the cause and open it again.

- Let the game use its own display settings. Add a resolution or other option after `--` only when the user asks for it.
- Leave out saves you made while testing, such as with `--exclude`. The player's own saves stay on their computer and survive the next build.
- A game that is still open is never replaced. Ask before you close it with `playrelay builds --stop NAME`.
- Closing the game doesn't affect your work here. Ask what they noticed, then continue.
