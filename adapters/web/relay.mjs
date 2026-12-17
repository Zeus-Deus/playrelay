// Development builds only. The game supplies its public view, rules and fixed-step controller.
const nameOK = value => typeof value === "string" && /^[A-Za-z0-9_.:-]{1,64}$/.test(value);
const focused = () => !document.hidden && document.hasFocus();
const fail = error => ({ error });
const failures = new Set(["cancelled", "refused", "blocked", "unreachable", "stuck"]);
const buttons = new Set(["up", "down", "left", "right", "interact", "menu", "restart"]);

export class Relay {
  #world;
  #actions = new Map();
  #socket;
  #online = false;
  #paused = false;
  #disposed = false;
  #driver = "local";
  #lease;
  #pending;
  #held = [];
  #expires = 0;
  #pulse = 0;
  #watch;
  #tick = 0;
  #seq = 0;
  #events = [];

  constructor(world) {
    if (!world.game || !world.engine || !Number.isSafeInteger(world.rate) || world.rate < 1 ||
        !world.keys.every(key => buttons.has(key)) ||
        ![world.observe, world.step, world.stop].every(fn => typeof fn === "function")) {
      throw new TypeError("Invalid game binding");
    }
    this.#world = world;
    for (const action of world.actions) {
      const { name, mechanic, version, target, precondition, completion, run } = action;
      if (!nameOK(name) || !nameOK(mechanic) || this.#actions.has(name) ||
          !Number.isSafeInteger(version) || version < 1 || typeof target !== "boolean" ||
          typeof precondition !== "string" || !precondition || typeof run !== "function" ||
          (completion !== undefined && (!nameOK(completion) || failures.has(completion) ||
            ["started", "handoff", "released", "takeover"].includes(completion))) ||
          (name === "approach" && (!target || completion !== "arrived"))) {
        throw new TypeError("Invalid or duplicate player action");
      }
      const spec = { name, mechanic, version, target, precondition, completion,
        target_kind: target ? "entity" : "none", permission: "player" };
      this.#actions.set(name, { spec, run });
    }
    window.addEventListener("blur", this.#interrupt);
    window.addEventListener("pagehide", this.#interrupt);
    document.addEventListener("visibilitychange", this.#interrupt);
  }

  get connected() { return this.#online; }
  get driver() { return this.#driver; }
  get paused() { return this.#paused; }

  #interrupt = () => this.local();

  connect(pair) {
    const match = /^([1-9][0-9]{0,4})\.([a-f0-9]{64})$/.exec(pair.trim());
    if (!match || Number(match[1]) > 65535 || this.#socket || this.#disposed ||
        this.#paused || !focused()) throw new Error("Cannot pair this game");
    const ws = new WebSocket(`ws://127.0.0.1:${match[1]}/`);
    this.#socket = ws;
    ws.onopen = () => { if (this.#socket === ws) ws.send(match[2]); };
    ws.onclose = ws.onerror = () => { if (this.#socket === ws) this.disconnect(); };
    ws.onmessage = event => {
      if (this.#socket !== ws) return;
      try {
        const request = JSON.parse(event.data);
        if (request.v !== 1) throw new Error("Wrong protocol");
        if (!this.#online) {
          if (request.ready !== true || !focused() || this.#paused) return this.disconnect();
          this.#events = [];
          this.#seq = 0;
          this.#online = true;
          this.#pulse = performance.now();
          this.#watch = setInterval(() => this.#check(), 100);
          this.#switch("agent", "handoff");
          return;
        }
        this.#check();
        if (!this.#online) return;
        if (request.pulse === true) {
          this.#pulse = performance.now();
          return;
        }
        if (!Number.isSafeInteger(request.id) || request.id < 1) throw new Error("Bad ID");
        const result = this.#handle(request);
        const reply = result.error ? { error: { code: result.error } } : { result };
        this.#send({ id: request.id, ...reply });
      } catch {
        this.disconnect();
      }
    };
  }

  disconnect() {
    const ws = this.#socket;
    this.#socket = undefined;
    this.#online = false;
    clearInterval(this.#watch);
    ws?.close();
    this.#switch("local", "handoff");
  }

  dispose() {
    this.#disposed = true;
    window.removeEventListener("blur", this.#interrupt);
    window.removeEventListener("pagehide", this.#interrupt);
    document.removeEventListener("visibilitychange", this.#interrupt);
    this.disconnect();
  }

  local() {
    // Losing focus during the handshake must not grant control on a late ACK.
    if (this.#socket && !this.#online) this.disconnect();
    else if (this.#driver !== "local") this.#switch("local", "handoff");
    else this.#stop();
  }

  handback() {
    this.#check();
    if (this.#online && !this.#paused && focused()) this.#switch("agent", "released");
  }

  pause(value) {
    this.#paused = Boolean(value);
    if (this.#paused) this.local();
  }

  #check() {
    if (!this.#online) return;
    const now = performance.now();
    if (now - this.#pulse >= 2000 || this.#socket.readyState !== 1) this.disconnect();
    else if ((!focused() || this.#paused) && this.#driver !== "local") this.local();
    else if (this.#held.length && now >= this.#expires) {
      this.#stop();
      this.#event("input_expired");
    }
  }

  #stop() {
    this.#held = [];
    this.#pending = undefined;
    this.#world.stop();
  }

  #switch(driver, kind) {
    this.#driver = driver;
    this.#lease = driver === "local" ? undefined : crypto.randomUUID();
    this.#stop();
    return this.#event(kind);
  }

  #send(message) {
    if (!this.#online) return;
    if (this.#socket.bufferedAmount > 2097152) return this.disconnect();
    this.#socket.send(JSON.stringify({ v: 1, ...message }));
  }

  #event(kind, target, intent) {
    if (!nameOK(kind)) throw new TypeError("Invalid event");
    const event = { tick: this.#tick, seq: ++this.#seq, kind, target, intent };
    this.#events.push(event);
    if (this.#events.length > 128) this.#events.shift();
    this.#send({ seq: this.#seq });
    return event;
  }

  // Call once per simulation step, never once per network message.
  tick(localKeys = []) {
    if (this.#disposed) return;
    this.#check();
    if (this.#paused || !focused()) return;
    if (localKeys.length && this.#driver !== "local") this.local();
    const keys = this.#driver === "local" ? localKeys : this.#held;
    this.#tick++;
    try {
      const event = this.#world.step(1 / this.#world.rate, keys);
      if (!event) return;
      const pending = this.#pending;
      if (pending && (event.target === undefined || event.target === pending.target) &&
          (event.kind === pending.completion || failures.has(event.kind))) {
        this.#stop();
        this.#event(event.kind, pending.target, pending.intent);
      } else {
        this.#event(event.kind, event.target);
      }
    } catch (error) {
      this.disconnect();
      throw error;
    }
  }

  #act({ action, target }) {
    const entry = this.#actions.get(action);
    if (!entry) return fail("unknown_action");
    if (this.#pending) return fail("goal_busy");
    if (entry.spec.target !== (target !== undefined)) return fail("invalid_target");
    if (target !== undefined) {
      const matches = this.#world.observe().entities.filter(entity => entity.id === target);
      if (matches.length !== 1 || matches[0].available === false || matches[0].blocked) {
        return fail("unknown_target");
      }
    }
    const result = entry.run(target);
    if (nameOK(result.error)) return fail(result.error);
    const intent = crypto.randomUUID();
    const { completion } = entry.spec;
    if (result.kind === "started" && completion) {
      this.#pending = { target, action, completion, intent };
    } else if (result.kind === "started" || (completion && result.kind !== completion)) {
      throw new TypeError("Missing or mismatched completion");
    }
    return this.#event(result.kind, target, intent);
  }

  #handle({ role, op, args }) {
    const clock = { tick: this.#tick, seq: this.#seq };
    const { game, engine, rate, keys } = this.#world;
    switch (op) {
      case "describe":
        return { game, engine, rate, keys, capabilities: ["events", "takeover"],
          actions: Array.from(this.#actions.values(), entry => entry.spec) };
      case "observe": {
        const { self, entities, objective, ui } = this.#world.observe();
        const lease = role === "player" && this.#driver === "agent" ? this.#lease : undefined;
        return { ...clock, self, entities, objective, driver: this.#driver, lease,
          ui: { paused: this.#paused, menu: this.#paused || ui?.menu === true },
          goal: this.#pending?.target ?? this.#pending?.action ?? "" };
      }
      case "events":
        return { ...clock, events: this.#events.filter(e => e.seq > args.after),
          lost: args.after < this.#seq - this.#events.length || args.after > this.#seq };
      case "act":
      case "cancel":
        if (role !== "player") return fail("forbidden");
        if (this.#driver !== "agent" || this.#lease !== args.lease) return fail("stale_lease");
        if (op === "act") return this.#act(args);
        this.#stop();
        return this.#event("cancelled");
      case "takeover":
        if (role !== "human") return fail("forbidden");
        if (this.#driver === "local") return fail("local_control");
        return { ...this.#switch("human", "takeover"), lease: this.#lease };
      case "release":
      case "input":
        if (role !== "human") return fail("forbidden");
        if (this.#driver !== "human" || this.#lease !== args.lease) return fail("stale_lease");
        if (op === "release") return this.#switch("agent", "released");
        if (args.keys.some(key => !keys.includes(key)) || args.dx || args.dy || args.aux) return fail("unsupported");
        this.#held = args.keys;
        this.#expires = performance.now() + 300;
        if (!this.#held.length) this.#stop();
        return clock;
      default:
        return fail("unsupported");
    }
  }
}
