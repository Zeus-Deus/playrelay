// Publish only game files and the two pinned renderer modules, never the source tree.
import { copyFile, mkdir } from "node:fs/promises";
import { basename } from "node:path";

await mkdir("dist", { recursive: true });
for (const file of ["index.html", "game.mjs", "scene.mjs", "../../adapters/web/relay.mjs",
  "node_modules/three/build/three.webgpu.js", "node_modules/three/build/three.core.js",
  "node_modules/three/LICENSE"]) {
  await copyFile(file, `dist/${basename(file)}`);
}
