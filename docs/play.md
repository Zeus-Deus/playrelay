# Let someone play a finished build

`playrelay play` opens an exported game for a person. It has no agent, broker or stream attached, so the game runs at full quality with its own settings. To let an **agent** play a development build, use [`playrelay run`](running.md) instead.

```sh
playrelay play ./Export                                   # on this computer
playrelay play ./Export --on DEVICE                       # on another one
playrelay play ./Export --on DEVICE -- -ResX=1920 -ResY=1080   # game options go after --
```

Export the game with its engine's own tools first. PlayRelay doesn't know how a game is built, and it refuses a project folder. Pass the export folder, or a single executable. If the folder has several programs, choose one with `--start FILE`.

The command watches for 10 seconds (`--wait`) and prints `state: open`, or why the game closed with its exit code and last output. `open` means the game is running. It can't see the screen: at a first start, some games need a while before their window appears. The game keeps running after the command ends.

## Another computer

Development stays where it is. Only the build is sent, and later builds only send what changed.

- **Needs:** Linux on both sides, `rsync` on both, Python 3 and systemd 248 or newer there, and `ssh DEVICE` working without a password prompt. A Tailscale name works when SSH does. PlayRelay doesn't have to be installed there. The person must be logged in to a desktop.
- **`DEVICE`** is any name `ssh` accepts. Naming the computer you are on simply opens the game there. An agent can't know where you sit unless its app says so; otherwise tell it the name.
- **Where it goes:** `~/.local/share/playrelay/builds/NAME`. The name comes from the program, or `--name`.
- **What the player keeps:** saves and settings the game writes next to itself stay when a new build arrives. A file from the build that was changed there is kept and listed in `kept_from_player`. Files dropped from the build are removed. If the name last held a build from another folder, the answer shows it as `replaced`; give different games different names.
- **What not to send:** `--exclude PATTERN` leaves files out, such as saves from an agent's own test. `Saved` matches a file or folder of that name anywhere, `Game/Saved` only that path.
- An open game is never replaced. A new build is copied next to the old one and moved into place when it is complete, so it needs that much extra space for a moment. An interrupted copy continues when you run the command again.

```sh
playrelay builds --on DEVICE                 # list them and their size
playrelay builds --on DEVICE --stop NAME     # close a game
playrelay builds --on DEVICE --remove NAME   # delete a sent build; the player's files stay
```

Leave out `--on` for this computer. A build opened in place is never deleted.

A build made on a newer system can need libraries an older one lacks, and a strong computer's settings can be too much for a weaker one. The first minutes can stutter while the graphics driver prepares shaders. `--env NAME=VALUE` sets a variable for the game, for example to pick the faster graphics card of a laptop.
