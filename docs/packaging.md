# Packaging boundaries

## Python

The repository root is also an Agent Plugins v1 package. `plugin.json`, `mcp.json` and `skills/` ship in the source archive. A host that supports plugin skills loads them from the installed plugin, so they update with it. The wheel includes the Compose service and adapter sources, not sample games. This lets `playrelay init` and `playrelay manage --compose` work outside a checkout.

Build from a clean source tree with `python -m build`. The source archive includes the adapter sources, samples and integration tests. The wheel contains the broker, protocol, CLI, optional SDK entry point and local station assets, not an engine or game. Install `.[mcp]` for stdio, `.[qa]` for the Unreal/browser checks, and `.[qa,tunnel-test]` for the SSH fixture. Run the tests from the unpacked source distribution as well as from the checkout.

Run `python -B -m integration.distribution dist` on a fresh output directory. The Linux source-build configuration uses neutral tar ownership to keep the build account out of archive headers. This does not require elevated privileges. The check rejects unexpected owner metadata, missing source components and unexpected wheel files.

## Linux Shipping

Use an isolated copy with a compiled editor target as in [running](running.md). Choose a new private `ARCHIVE` directory. This is the command used with the installed Linux engine. Ensure `env` and `chmod` resolve to system binaries during staging; the restricted PATH below is local to the command.

```sh
/usr/bin/env PATH=/usr/bin:/bin "$UE/Engine/Build/BatchFiles/RunUAT.sh" BuildCookRun \
  -nop4 -utf8output -unattended -installed -nocompile -NoCompileEditor \
  "-project=$PROJECT" -platform=Linux -clientconfig=Shipping -build -cook \
  -map=/Engine/Maps/Entry -stage -pak -archive "-archivedirectory=$ARCHIVE" \
  -nodebuginfo -NoCodeSign
```

Launch `Linux/SignalGarden.sh` from the archive, or run the negative test against the actual executable:

```sh
python -B -m integration.retail \
  --binary "$ARCHIVE/Linux/SignalGarden/Binaries/Linux/SignalGarden-Linux-Shipping" \
  --out "$RUN/retail"
```

After the board renders, open the route map with M, then close the window normally before the deadline. The harness deliberately supplies a live adapter ticket, video and lab flags. A connection is a failure, as are early exit, forced shutdown and an unresponsive broker. Confirm visible play separately: `no_game` alone could mean a game that never started.

The sample gates module dependencies, project plugins and target configurations. Unreal can still include module **names** in cooked descriptors and script metadata. Those strings alone prove neither executable linkage nor absence of privileged behavior. Inspect the Shipping receipt and executable and run the negative test on each target. Do not copy Development builds, broker directories or editor logs into a depot.

## SteamPipe preview, offline only

In a trusted, quiescent archive use your assigned numeric identifiers:

```sh
python -B -m integration.depot "$ARCHIVE/Linux" "$BUNDLE" --app "$APP_ID" --depot "$DEPOT_ID"
(cd "$BUNDLE" && sha256sum --check SHA256SUMS)
```

This produces a fresh `content/`, a checksum list, an empty build output directory and a `Preview`-only `app.vdf` with explicit mappings. It has no credentials, upload or promotion step. The reviewed file list is deliberately specific to the tested Linux Signal Garden build. A changed SDK or dependency should fail until reviewed. The executable marker check is a smoke test, not a binary security or license audit. Re-run the retail test against `content/`.

Before any distribution, review third-party notices, engine redistribution terms, signing, Steam launch options, clean-machine installation, controller support, performance and the [SteamPipe build process](https://partner.steamgames.com/doc/sdk/uploading). No Steam account, backend or client installation is exercised by the offline tool. Do not claim Steam compatibility from VDF generation.
