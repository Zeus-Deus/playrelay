import { Relay } from "./relay.mjs";
import { buildScene } from "./scene.mjs";

const $ = id => document.getElementById(id);
const ship = { x: -1.7, y: 1.6 };
const stations = [
  { id: "gate", x: -4.4, y: -2, active: false },
  { id: "east", x: 4.4, y: -2, active: false },
  { id: "port", x: 0, y: 2.45, active: false },
];
const port = stations[2];
const scene = await buildScene(stations);
const keys = new Set();
const bindings = new Map(Object.entries({
  ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down",
  KeyA: "left", KeyD: "right", KeyW: "up", KeyS: "down", Space: "interact",
}));
let destination, transferring = false, fault = "";
const distance = node => Math.hypot(node.x - ship.x, node.y - ship.y);
const count = () => Number(stations[0].active) + Number(stations[1].active);
const objective = () => port.active ? "Delivered" : count() === 2 ? "Deliver to Port" : "Collect at Gate and East";
const station = id => stations.find(node => node.id === id);
const ready = node => !node.active && (node !== port || count() === 2);

function transfer(node) {
  if (!node || distance(node) > 1.15) return { error: "out_of_range" };
  if (!ready(node)) return { error: "not_ready" };
  node.active = true;
  return { kind: "transferred", target: node.id };
}

function step(seconds, held) {
  const stride = 3.8 * seconds;
  if (destination) {
    const d = distance(destination);
    if (d <= 0.96) return { kind: "arrived" };
    ship.x += stride * (destination.x - ship.x) / d;
    ship.y += stride * (destination.y - ship.y) / d;
    return;
  }
  const dx = +held.includes("right") - held.includes("left");
  const dy = +held.includes("down") - held.includes("up");
  const speed = stride / Math.max(1, Math.hypot(dx, dy));
  ship.x = Math.min(5.9, Math.max(-5.9, ship.x + dx * speed));
  ship.y = Math.min(3.35, Math.max(-3.35, ship.y + dy * speed));
  const pressed = held.includes("interact");
  const edge = pressed && !transferring;
  transferring = pressed;
  if (edge) {
    const event = transfer(stations.find(node => distance(node) <= 1.15));
    if (event.kind) return event;
  }
}

const mechanic = { mechanic: "airmail", version: 1, target: true };
const relay = new Relay({
  game: "Dusk Dispatch", engine: `Three.js r${scene.revision} / ${scene.backend}`, rate: 60,
  keys: ["up", "down", "left", "right", "interact"],
  observe: () => ({
    self: { ...ship, cargo: port.active ? 0 : count() }, objective: objective(),
    entities: stations.map(node => ({ ...node, in_range: distance(node) <= 1.15, usable: ready(node) })),
  }),
  actions: [
    { ...mechanic, name: "approach", precondition: "Visible station", completion: "arrived",
      run(id) { destination = station(id); return { kind: "started" }; } },
    { ...mechanic, name: "interact", precondition: "In range, unused; Port requires both pickups", completion: "transferred",
      run: id => transfer(station(id)) },
  ],
  step,
  stop() { destination = undefined; transferring = false; keys.clear(); },
});

window.addEventListener("keydown", event => {
  if (event.target.matches("button,input") || event.ctrlKey || event.metaKey || event.altKey) return;
  const { code } = event;
  if (bindings.has(code)) event.preventDefault();
  if (event.repeat) return;
  fault = "";
  if (code === "Escape") relay.pause(!relay.paused);
  if (code === "KeyR" && !keys.size) relay.handback();
  if (code === "KeyN") {
    relay.local();
    relay.pause(false);
    ship.x = -1.7; ship.y = 1.6;
    for (const node of stations) node.active = false;
  }
  if (bindings.has(code) && !relay.paused) {
    if (relay.driver !== "local") relay.local();
    keys.add(code);
  }
});
window.addEventListener("keyup", event => keys.delete(event.code));
$("pair").onchange = async event => {
  const file = event.target.files[0];
  event.target.value = "";
  event.target.blur();
  if (!file || file.size > 80) return;
  try { relay.connect(await file.text()); fault = ""; }
  catch { fault = "Choose a fresh pairing file"; }
};
$("offline").onclick = () => { relay.disconnect(); $("offline").blur(); };

let last = performance.now(), remainder = 0;
function frame(now) {
  remainder += Math.min(Math.max(0, now - last), 200);
  last = now;
  while (remainder >= 1000 / 60) {
    relay.tick(Array.from(keys, key => bindings.get(key)));
    remainder -= 1000 / 60;
  }
  scene.draw(ship, now / 1000);
  $("driver").textContent = relay.driver;
  $("choose").hidden = relay.connected;
  $("leave").hidden = !relay.connected;
  $("pair").disabled = relay.connected || relay.paused;
  $("objective").textContent = objective();
  $("goal").textContent = destination?.id ?? "";
  $("meter").textContent = `${count()} / 2`;
  const near = stations.find(node => distance(node) <= 1.15);
  $("hint").textContent = relay.paused ? "Paused · Esc to resume" : fault ||
    (port.active ? "Shift complete · N to restart" : near && ready(near) ? `Space · transfer at ${near.id}` : "");
  requestAnimationFrame(frame);
}
frame(last);
$("backend").textContent = document.body.dataset.backend = scene.backend;
document.body.dataset.architecture = scene.architecture;
