import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import test from "node:test";

// Deterministic game clock; the integration test uses a real browser, bridge and broker.
test("only live, focused seats can execute game callbacks", async t => {
  assert.ok(existsSync(new URL("./relay.mjs", import.meta.url)), "missing web SDK");
  const { Relay } = await import("./relay.mjs");
  let now = 0, socket, id = 0, moving = false, moves = 0;
  globalThis.window = new EventTarget();
  globalThis.document = Object.assign(new EventTarget(), { hidden: false, hasFocus: () => true });
  globalThis.performance = { now: () => now };
  globalThis.WebSocket = class {
    readyState = 1;
    messages = [];
    constructor() { socket = this; }
    close() { this.readyState = 3; }
    send(text) { this.messages.push(text); }
    receive(value) { this.onmessage({ data: JSON.stringify({ v: 1, ...value }) }); }
  };
  const call = (op, args = {}, role = "player") => {
    socket.receive({ id: ++id, role, op, args });
    const reply = JSON.parse(socket.messages.at(-1));
    assert.equal(reply.id, id);
    return reply.error?.code ?? reply.result;
  };
  const action = {
    name: "approach", mechanic: "walk", version: 1, precondition: "visible", target: true,
    completion: "arrived", run() { moving = true; return { kind: "started" }; },
  };
  const world = {
    game: "Trial", engine: "Web", rate: 60, keys: ["right"], actions: [action],
    observe: () => ({ self: { moves }, entities: [{ id: "dock" }], objective: "Reach dock" }),
    step(dt, keys) { if (moving || keys.includes("right")) moves++; },
    stop() { moving = false; },
  };
  assert.throws(() => new Relay({ ...world, actions: [action, action] }));
  const seat = new Relay(world);
  t.after(() => seat.dispose());
  assert.throws(() => seat.connect("ws://remote.invalid/path"));
  seat.connect("8855." + "f".repeat(64));
  socket.onopen();
  assert.equal(socket.messages.shift(), "f".repeat(64));
  socket.receive({ ready: true });
  const agent = () => call("observe").lease;
  const walk = lease => call("act", { lease, action: "approach", target: "dock" });
  const original = agent();
  assert.ok(original);
  assert.equal(call("observe", {}, "spectator").lease, undefined);
  assert.equal(call("act", { lease: original, action: "constructor" }), "unknown_action");
  assert.equal(call("act", { lease: original, action: "approach", target: "hidden" }), "unknown_target");
  assert.equal(call("takeover"), "forbidden");
  assert.equal(call("inspect", {}, "inspector"), "unsupported");
  const step = world.step;
  const pending = walk(original);
  world.step = () => ({ kind: "arrived", target: "elsewhere" });
  seat.tick();
  assert.equal(call("observe").goal, "dock", "another arrival completed our goal");
  world.step = () => ({ kind: "arrived", target: "dock" });
  seat.tick();
  assert.equal(call("events", { after: pending.seq }).events.at(-1).intent, pending.intent);
  assert.equal(call("observe").goal, "");
  world.step = step;
  for (const interrupt of [
    () => window.dispatchEvent(new Event("blur")),
    () => { document.hidden = true; document.dispatchEvent(new Event("visibilitychange")); },
    () => seat.pause(true),
    () => seat.local(),
  ]) {
    const lease = agent();
    assert.equal(walk(lease).kind, "started");
    seat.tick();
    const before = moves;
    interrupt();
    assert.equal(moving, false);
    document.hidden = false;
    seat.pause(false);
    seat.tick();
    assert.equal(moves, before);
    assert.equal(agent(), undefined);
    assert.equal(call("takeover", {}, "human"), "local_control");
    seat.handback();
    assert.notEqual(agent(), lease);
    assert.equal(walk(lease), "stale_lease");
  }
  const human = call("takeover", {}, "human").lease;
  call("input", { lease: human, keys: ["right"] }, "human");
  const before = moves;
  now += 450;
  seat.tick();
  assert.equal(moves, before);
  assert.equal(call("events", { after: 0 }).events.at(-1).kind, "input_expired");
  call("release", { lease: human }, "human");
  walk(agent());
  now += 3000;
  socket.receive({ pulse: true }); // a delayed pulse must not revive the command
  seat.tick();
  assert.equal(seat.connected, false);
  assert.equal(moves, before);
  assert.equal(moving, false);
  seat.connect("8855." + "e".repeat(64));
  socket.onopen();
  seat.local();
  socket.receive({ ready: true });
  assert.equal(seat.connected, false);
  seat.connect("8855." + "d".repeat(64));
  socket.onopen();
  socket.receive({ ready: true });
  assert.equal(walk(original), "stale_lease");
  assert.equal(call("events", { after: 0 }).events.length, 1, "prior attachment events leaked");
  for (let i = 0; i < 130; ++i) seat.handback();
  const history = call("events", { after: 0 });
  assert.equal(history.lost, true);
  assert.equal(history.events.length, 128);
  walk(agent());
  socket.onclose();
  assert.equal(moving, false);
  assert.equal(seat.driver, "local");

});
