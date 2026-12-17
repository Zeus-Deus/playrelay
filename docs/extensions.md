# Keep game mechanics when the adapter updates

Keep PlayRelay stock. Put the rules, controller and action handlers in your game's source tree, not in `Plugins/PlayRelay`. Share a small JSON contract with the team so the launcher can check that the running game still offers the expected player actions.

## Choose who creates the session

| Your integration | Setup | What updates on `run` |
| --- | --- | --- |
| The Unreal pawn binding creates the session. Your game may add mechanics through [pawn hooks](pawn-extensions.md). | `playrelay init GAME` for a new project; `--adopt` for an existing stock development plugin. | Stock adapter, with `-PlayRelayAuto`. |
| Your Unreal game creates and ticks its own `FSession`. | `playrelay init GAME --extension` | Stock adapter, **without** `-PlayRelayAuto`. |
| You maintain a fork, external plugin or other custom integration. | `playrelay init GAME --custom` | Nothing in the game. Update your integration manually. |

`--extension` is an Unreal installation mode, not a second bridge or a code generator. In a trusted development copy, start with `playrelay init GAME --extension --dry-run`. A fresh install adds the catalogued development plugin and a guarded project reference. [Register your mechanics](adapter.md#unreal-project-plugin) in game code before connecting, consume `-PlayRelay=…`, tick the session and respect cancellation. Keep the module dependency and all bridge code out of Shipping and Test. Don't also start an automatic controller.

## Share the player contract

Manifests are optional and independent of installation mode. An existing automatic or adopted project can add them **without** changing its binding. Create `.playrelay/extensions/` in the game. For example, this is `garden.json` for the [sample game's registered mechanic](../examples/SignalGarden/Source/SignalGarden/GardenBinding.cpp):

```json
{
  "id": "garden",
  "version": 1,
  "actions": [
    {"name": "interact", "target_kind": "entity"},
    {"name": "menu", "target_kind": "none"},
    {"name": "restart", "target_kind": "none"}
  ]
}
```

Use your actual mechanic ID and positive 32-bit integer version, not the PlayRelay release. Give each mechanic a unique ID and each action a unique name across the directory. All actions are player-only. Do not add a permission field, handler, path, command, credential or arbitrary metadata. The broker never imports this directory. The manifest doesn't register an action, grant authority, change visibility or bypass a precondition.

- `none`: no target. `entity`: a currently visible entity.
- `choice`: include `"choices": ["express", "local"]` for a fixed set of 1–32 distinct targets. Only this kind takes `choices`.
- `route`: a route ID offered by the current observation, not an arbitrary destination. For example, `{"name":"ride","target_kind":"route","completion":"docked"}` waits for the game's `docked` event for the requested route.
- Optional `completion` names a required event. IDs, names, choices and event kinds use 1–64 ASCII letters, digits or `_.:-`. Use one regular UTF-8 JSON file per mechanic, up to 32 files of 64 KiB each, with 1–64 actions per file. No duplicate keys, links, nested directories or other files.

Run `playrelay sync GAME --check` to check the local schema and adapter state, **not** to prove registration. `playrelay run GAME --check` builds, connects, checks advancing ticks and compares the declarations with live `describe` before committing a pending automatic upgrade. Check actual behavior separately: perform an allowed action, verify its effect and test an invalid target. If the contract changes, review the game code and manifest in the same commit.

## Compare live actions

Use a trusted copy with a running development game. For a terminal launch (`playrelay run GAME`), use its `player_ticket` **path** in another terminal. Confirm it belongs to the intended game: a player ticket selects a session, not a project directory.

```sh
playrelay migrate GAME --player "$PLAYER_TICKET"
playrelay migrate GAME --player "$PLAYER_TICKET" --draft
```

With `--player`, migration compares contracts **only**, even while the launcher holds the project lock. It reads the local manifests and asks once for player `describe`. It doesn't sync, send controls or prove gameplay. `extensions.live` is `compatible`, `undeclared` (no local expectations) or `mismatch`. On mismatch, the command exits nonzero and `differences` lists the fields to review by action. A missing player action can also mean the action isn't player-authorized. `undeclared` actions are informational: games may expose more than a manifest requires.

`--draft` prints candidate manifests in `drafts`, never files. Review each against the actual game code, then copy only the desired objects into **new**, separately named files under `.playrelay/extensions/`. Don't redirect the report to a manifest. Drafts exclude existing mechanic IDs, incomplete or inconsistent contracts and non-player actions. The legacy `target` boolean means `entity` for true and `none` for false when `target_kind` is absent, just as in `run --check`. No target information means no draft. A mismatch suppresses all drafts. Stop the game and run `playrelay run GAME --check` after review.

## Migrate and upgrade

1. Close the editor and other builds. Back up the project. [Run `playrelay migrate GAME`](projects.md#update-an-existing-project) for the read-only comparison. An existing managed pawn binding stays automatic; adding a manifest doesn't change session ownership.
2. For a legacy custom session with an enabled, unmodified `Plugins/PlayRelay`, preview `playrelay init GAME --extension --dry-run`. Expect **only** `.playrelay/project.json` to change, with `adopted_from` identifying the original release. Repeat without `--dry-run` to enroll that version in `follow`. This also works without a previous lock. Don't use `--adopt` for a game-created session; that selects the automatic binding.
3. If adoption refuses modified, missing or additional plugin sources, stop. Keep the fork on `--custom`, or port its game-specific work into the game, recover the matching stock plugin from a reviewed release and preview again. Build outputs under `Binaries` and `Intermediate` are not framework sources. There is no force merge.
4. [Update the installation](projects.md#update-an-existing-project) used for launch. Review `playrelay sync GAME --dry-run`, then `playrelay run GAME --check` to test the upgrade. A failed build, connection or contract check rolls back pending managed files and lock, **not** build products or game edits. `playrelay sync GAME` (also `init GAME --upgrade`) commits immediately without a live test. `sync GAME --pin` holds a release; `--follow` resumes updates. `--rollback` restores and pins the previous local snapshot.
5. Preview `playrelay init GAME --undo --dry-run`. For an adoption, first return to `adopted_from`; undo removes management, not the plugin or descriptor. Use `--custom` again if you want a manual lock. For a fresh install undo requires the original private descriptor and an unchanged installation. Neither path removes game manifests or game source.

## Hand off to a teammate

Commit the game source, descriptor, stock plugin sources and descriptor, `.playrelay/project.json`, `.playrelay/.gitignore` if generated, and the reviewed `.playrelay/extensions/*.json`. Check `git status` for broad ignore rules hiding these files. Never commit `.playrelay/original`, `.playrelay/.sync/`, runtime paths, tickets, logs or build products. Keep line endings unchanged in managed files: their hashes cover exact bytes.

A clean clone can run `playrelay sync GAME --dry-run` and `playrelay run GAME --check` with a compatible installation and its own engine. No reinstallation, author backup or shared session is needed. A clone has no previous local snapshot and can't undo a fresh descriptor edit without the private original; use version control to restore an earlier team revision.

From the PlayRelay checkout, `python3 -B -m integration.team` tests a real local Git commit and fresh clone without an engine. Add `--previous "$PRIOR"` for a trusted earlier checkout to exercise migration, an aborted update, upgrade, rollback and undo. Add `--runtime "$UE"` to build and check the cloned game via the launcher instead of applying an offline sync.

For a headless Godot check, run `python3 -B -m integration.migration --runtime "$GODOT"`. It checks a fork, catalogued legacy stock, adoption, live drafts, gameplay and recovery after a failed contract check in a disposable copy.
