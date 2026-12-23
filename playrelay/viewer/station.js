"use strict";

// Keep both capabilities out of storage and other windows. A loopback invitation works
// once, so remove it. A shared one works only for its owner's account: leave it in the
// address, so a reload or "Open in Safari" continues the game.
const invite = location.hash.slice(1);
const shared = location.protocol === "https:";
if (!shared) history.replaceState(null, "", "/");
const ended = shared
  ? "Opened on another page, or the game was stopped. Reload to continue here."
  : "Start the viewer again for a new link.";
const game = shared && location.pathname.split("/")[2];
if (game) document.title = `${game} · PlayRelay`;
const $ = selector => document.querySelector(selector);
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
let session;
let closed = false;
let live = false;
let switching = false;
let human = false;
let discover = false;
let epoch;
let capabilities = new Set();
const has = name => capabilities.has(name);
let connection = 0;
let presented, validUntil = 0;
let simulation = "", observed = 0, acknowledged = 0, audioUntil = 0;
let neutral = false;
const fresh = () => live && !closed && !document.hidden && performance.now() < validUntil;

function health() {
  const now = performance.now();
  const parts = [];
  if (simulation) parts.push(now - observed < 2000 ? simulation : "State delayed");
  if (grant) {
    const ready = now - acknowledged < 1800;
    const mode = fresh() ? "Input ready" : neutral ? "Input neutral" : "Input stopping";
    parts.push(ready ? mode : "Input delayed");
  }
  if (has("audio")) {
    const streaming = context?.state === "running" && now < audioUntil;
    parts.push(!context ? "Audio off" : streaming ? "Audio streaming" : "Audio waiting");
  }
  const text = parts.join(" · ");
  if ($("#health").textContent !== text) $("#health").textContent = text;
}

function status(label, message) {
  if ($("#signal").textContent === label && $("#message").textContent === (message || "")) return;
  const changed = live !== !message;
  live = !message;
  handoff.disabled = switching || (!grant && !live);
  if (!live) {
    presented = undefined;
    $("#signal").title = message;
    if (changed) clearKeys();
    $("img").removeAttribute("src");
  }
  if (changed && grant) showTurn();
  $("#signal").textContent = label;
  $("#signal").classList.toggle("live", !message);
  $("#message").textContent = message || "";
  $("#message").hidden = !message;
  $("img").hidden = !!message;
  health();
}

function disconnect(label = "Offline", message = "Waiting for a game. Leave this tab open to reconnect.") {
  connection++;
  epoch = undefined;
  capabilities.clear();
  simulation = "";
  mute();
  release().catch(() => {});
  $("#objective").textContent = "";
  status(label, message);
}

async function post(path, data = {}, token = session) {
  // Relative, because a shared page lives below /playrelay/.
  const response = await fetch(`.${path}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify(data),
    keepalive: path === "/release",
    credentials: "omit",
    redirect: "error",
    signal: AbortSignal.timeout(2500),
  });
  if (response.status === 403) {
    closed = true;
    disconnect("Closed", ended);
  }
  return response;
}

async function observe() {
  while (!closed) {
    if (document.hidden) {
      await pause(500);
      continue;
    }
    let current = connection;
    try {
      // Check attachment identity independently of fetching or decoding a JPEG.
      if (discover) {
        const info = await post("/features");
        if (!info.ok) throw new Error();
        const next = await info.json();
        if (closed || current !== connection) continue;
        if (next.epoch !== epoch) {
          disconnect("Waiting", "Connecting to the game…");
          current = connection;
          epoch = next.epoch;
          capabilities = new Set(next.capabilities);
          mute();
          handoff.hidden = !human || !has("takeover") || !has("frame");
          if (!has("frame")) status("Unavailable", "No video advertised. Start with streaming enabled.");
        }
      }
      const response = await post("/observe");
      if (!response.ok) throw new Error();
      const state = await response.json();
      if (closed || current !== connection) continue;
      observed = performance.now();
      simulation = state.tick === undefined ? "State received" : `Tick ${state.tick}`;
      if (!grant) {
        $("#driver").textContent = state.driver === "agent" ? "Agent driving" : "Human driving";
      }
      $("#objective").textContent = state.menu ? "Menu open" : state.objective;
    } catch {
      if (!closed && current === connection) disconnect();
    }
    await pause(500);
  }
}

async function present(image, deadline) {
  let timer;
  try {
    await Promise.race([
      image.decode().then(() => new Promise(requestAnimationFrame)),
      new Promise((_, reject) => { timer = setTimeout(reject, deadline - performance.now()); }),
    ]);
  } finally {
    clearTimeout(timer);
    URL.revokeObjectURL(image.src);
  }
}

async function stream() {
  let after = -1, previous;
  while (!closed) {
    if (document.hidden || (discover && !has("frame"))) {
      await pause(100);
      continue;
    }
    const current = connection;
    if (previous !== current) after = -1;
    previous = current;
    const started = performance.now();
    let reason = "Waiting for video…";
    try {
      const response = await post("/frame", { after, epoch });
      if (closed || current !== connection) continue;
      if (response.status === 200) {
        const number = Number(response.headers.get("X-Frame-Number"));
        const age = Number(response.headers.get("X-Frame-Age-Ms"));
        const deadline = started + 1500 - age;
        if (!Number.isSafeInteger(number) || number <= after || !Number.isSafeInteger(age) || age < 0) {
          throw new Error();
        }
        after = number;
        const blob = await response.blob();
        if (closed || current !== connection) continue;
        if (performance.now() >= deadline) throw new Error();
        const image = new Image();
        image.alt = "Live game view";
        image.src = URL.createObjectURL(blob);
        reason = "Video decode delayed. Waiting for a fresh frame…";
        await present(image, deadline);
        if (closed || current !== connection || document.hidden) continue;
        if (performance.now() >= deadline) throw new Error();
        if (live && !fresh()) status("Waiting", "Video paused.");
        $("img").replaceWith(image);
        presented = number;
        $("#signal").title = `Video frame ${number} decoded and presented`;
        validUntil = deadline;
        status("Live");
      } else if (response.status === 409) {
        disconnect();
      } else if (response.status === 202) {
        status("Waiting", after < 0 ? "Waiting for the first frame…" : "Video paused. Waiting for a fresh frame…");
        await pause(200);
      } else if (response.status === 501) {
        status("Unavailable", "This game does not support streaming.");
        await pause(1500);
      } else if (response.status !== 204) {
        throw new Error();
      }
      await pause(40);
    } catch {
      if (closed || current !== connection) continue;
      if (discover) status("Waiting", reason);
      else disconnect();
      await pause(200);
    }
  }
}

// Sound is local to this tab and attachment. One request at a time; don't
// ask for more PCM while there is already a useful playout lead.
const audio = $("#audio");
// An agent's automated browser hears the same samples without using this computer's speakers.
const speakers = navigator.webdriver ? { sinkId: { type: "none" } } : {};
let context;
function mute() {
  const previous = context;
  context = undefined;
  audioUntil = 0;
  if (previous) previous.close().catch(() => {});
  audio.setAttribute("aria-pressed", "false");
  audio.title = audio.ariaLabel = "Enable audio";
  audio.hidden = !has("audio") || !window.AudioContext || closed;
}

async function play(ctx) {
  await ctx.resume();
  if (ctx !== context) return;
  const output = ctx.createGain();
  output.connect(ctx.destination);
  let after = 0;
  let next = 0;
  while (ctx === context && !closed) {
    if (ctx.state !== "running") throw new Error();
    const lead = next - ctx.currentTime;
    if (lead > 0.1) {
      await pause((lead - 0.06) * 1000);
      continue;
    }
    const response = await post("/audio", { after, epoch });
    if (ctx !== context) return;
    if (response.status === 202 || response.status === 429) {
      await pause(response.status === 202 ? 45 : 180);
      continue;
    }
    if (response.status !== 200) throw new Error();
    const pcm = new DataView(await response.arrayBuffer());
    if (ctx !== context) return;
    const rate = Number(response.headers.get("X-Audio-Rate"));
    after = Number(response.headers.get("X-Audio-Number"));
    const buffer = ctx.createBuffer(2, pcm.byteLength / 4, rate);
    const left = buffer.getChannelData(0), right = buffer.getChannelData(1);
    for (let i = 0; i < buffer.length; i++) {
      left[i] = pcm.getInt16(i * 4, true) / 32768;
      right[i] = pcm.getInt16(i * 4 + 2, true) / 32768;
    }
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(output);
    if (next < ctx.currentTime + 0.003) next = ctx.currentTime + 0.04;
    source.start(next);
    next += buffer.duration;
    audioUntil = performance.now() + (next - ctx.currentTime) * 1000 + 500;
    await pause(16);
  }
}

audio.onclick = async event => {
  if (!event.isTrusted || !has("audio") || document.hidden || closed) return;
  if (context) return mute();
  let ctx;
  try {
    ctx = context = new AudioContext({ latencyHint: "interactive", ...speakers });
    audio.setAttribute("aria-pressed", "true");
    audio.title = audio.ariaLabel = "Mute audio";
    await play(ctx);
  } catch {
    if (ctx === context) {
      mute();
      $("#notice").textContent = "Sound interrupted. Enable audio to try again.";
    }
  }
};

$("#expand").onclick = async () => {
  if (document.fullscreenElement) await document.exitFullscreen();
  else await document.documentElement.requestFullscreen();
};
$("#expand").hidden = !document.fullscreenEnabled;
document.onfullscreenchange = () => {
  const label = document.fullscreenElement ? "Exit fullscreen" : "Enter fullscreen";
  $("#expand").ariaLabel = $("#expand").title = label;
};

let grant = null;
let seq = 0;
const handoff = $("#handoff");
const held = new Map();
const bindings = {
  KeyW: "up", ArrowUp: "up", KeyS: "down", ArrowDown: "down",
  KeyA: "left", ArrowLeft: "left", KeyD: "right", ArrowRight: "right",
  KeyE: "interact", KeyM: "menu", KeyR: "restart",
};

const extra = { KeyC: 1, Space: 2, ShiftLeft: 4, ShiftRight: 4 };

function showTurn(message = "") {
  stage.classList.toggle("aim", !!aiming());
  $("#first").hidden = $("#aux").hidden = !aiming();
  look.hidden = !aiming() || !stage.requestPointerLock;
  $("#notice").textContent = message;
  $("#driver").textContent = grant ? (live ? "You're driving" : "Seat held · controls paused") : "";
  $("#shortcuts").hidden = $("#pad").hidden = !grant || !live;
  for (const button of document.querySelectorAll("[data-key]")) button.classList.remove("active");
  handoff.classList.toggle("owned", !!grant);
  handoff.textContent = grant ? "Hand back" : "Take control";
  handoff.disabled = switching || (!grant && !fresh());
  health();
}

async function release() {
  const previous = grant;
  grant = null;
  clearKeys();
  showTurn();
  if (previous) {
    const response = await post("/release", { grant: previous, seq: ++seq });
    if (!response.ok) throw new Error();
  }
}

handoff.onclick = async () => {
  if (switching || (!grant && !fresh())) return;
  switching = true;
  handoff.disabled = true;
  try {
    if (grant) {
      await release();
    } else {
      const version = generation;
      const response = await post("/takeover", { seq: ++seq, epoch, presented });
      if (!response.ok) throw new Error();
      grant = (await response.json()).grant;
      neutral = false;
      acknowledged = performance.now();
      if (!fresh() || version !== generation) await release();
      showTurn();
    }
  } catch {
    showTurn("Handoff not confirmed. Check the connection and try again.");
  } finally {
    switching = false;
    handoff.disabled = !grant && !fresh();
  }
};

const stage = $("#stage");
const look = $("#look");
const aiming = () => grant && fresh() && has("first_person");
const locked = () => document.pointerLockElement === stage;
let drag;
let dx = 0, dy = 0, timer = 0;

// Coalesce high-rate movement, not button edges. Consume each delta only once.
function move(x, y) {
  dx = Math.max(-2048, Math.min(2048, dx + x));
  dy = Math.max(-2048, Math.min(2048, dy + y));
  if (!timer) timer = setTimeout(sendKeys, 20);
}
function resetLook() {
  clearTimeout(timer);
  dx = dy = timer = 0;
}
function unlock() {
  if (locked()) document.exitPointerLock();
  drag = null;
  resetLook();
}
function lockError() {
  if (aiming()) $("#notice").textContent = "Mouse lock unavailable. Click the view to retry.";
}
look.onclick = async () => {
  if (!aiming() || locked()) return;
  try { await stage.requestPointerLock(); } catch { lockError(); }
};
document.addEventListener("pointerlockerror", lockError);
document.addEventListener("pointerlockchange", () => {
  if (locked() && !aiming()) return unlock();
  look.disabled = locked();
  look.textContent = locked() ? "Esc to unlock" : "Lock mouse";
  if (locked()) $("#notice").textContent = "";
  else clearKeys();
});
stage.onclick = event => {
  if (event.pointerType === "mouse" && !locked()) look.onclick();
};
stage.oncontextmenu = event => { if (aiming()) event.preventDefault(); };
document.addEventListener("mousemove", event => {
  if (aiming() && locked()) move(event.movementX, event.movementY);
});
document.addEventListener("mousedown", event => {
  if (!aiming() || !locked() || ![0, 2].includes(event.button)) return;
  held.set("mouse" + event.button, event.button === 0 ? 8 : 16);
  sendKeys();
});
document.addEventListener("mouseup", event => {
  if (held.delete("mouse" + event.button)) sendKeys();
});
stage.onpointerdown = event => {
  if (!aiming() || drag || event.pointerType !== "touch") return;
  stage.setPointerCapture(event.pointerId);
  drag = event;
};
stage.onpointermove = event => {
  if (!aiming() || event.pointerId !== drag?.pointerId) return;
  move(event.clientX - drag.clientX, event.clientY - drag.clientY);
  drag = event;
};
stage.onpointerup = stage.onlostpointercapture = stage.onpointercancel = event => {
  if (event.pointerId === drag?.pointerId) drag = null;
};

// Preserve short press/release edges, but never replay queued movement after
// a focus change, a network stall or a handoff.
let queue = Promise.resolve();
let generation = 0;
let lastSent = 0;
let queued = 0;
function sendKeys() {
  const turn = grant;
  const version = generation;
  if (!turn) return;
  if (!fresh() && live) return status("Waiting", "Video paused. Waiting for a fresh frame…");
  if (queued >= 10) {
    release().catch(() => {});
    showTurn("Input delayed. Take control again when ready.");
    return;
  }
  const buttons = new Set(live ? held.values() : []);
  const frame = presented;
  const keys = [...buttons].filter(key => typeof key === "string");
  let aux = 0;
  for (const key of buttons) if (typeof key === "number") aux |= key;
  const axes = aiming() ? { dx: Math.round(dx), dy: Math.round(dy), aux } : {};
  resetLook();
  queued++;
  const now = performance.now();
  lastSent = now;
  queue = queue.then(async () => {
    if (version !== generation) return;
    queued--;
    if (turn !== grant || performance.now() - now > 250 || (frame !== undefined && !fresh())) return;
    try {
      const response = await post("/input", { grant: turn, seq: ++seq, keys, presented: frame, ...axes });
      if (turn !== grant || version !== generation) return;
      if (response.status === 412) return status("Waiting", "Video paused. Waiting for a fresh frame…");
      if (!response.ok) throw new Error();
      neutral = frame === undefined;
      acknowledged = performance.now();
    } catch {
      if (grant !== turn || version !== generation) return;
      release().catch(() => {});
      showTurn("Control lost. Take control again when ready.");
    }
  });
}

function clearKeys() {
  generation++;
  // Don't queue a stop behind a pending HTTP reply. The sequence fence also
  // rejects any superseded press that reaches the station after the stop.
  queue = Promise.resolve();
  queued = 0;
  unlock();
  for (const button of document.querySelectorAll("[data-key]")) button.classList.remove("active");
  held.clear();
  if (grant) sendKeys();
}

window.addEventListener("keydown", event => {
  const key = bindings[event.code] || (aiming() && extra[event.code]);
  if (!grant || !fresh() || !key || event.ctrlKey || event.metaKey || event.altKey) return;
  event.preventDefault();
  if (event.repeat) return;
  held.set(event.code, key);
  sendKeys();
});
window.addEventListener("keyup", event => {
  if (held.delete(event.code)) sendKeys();
});
for (const button of document.querySelectorAll("[data-key]")) {
  button.onpointerdown = event => {
    if (!grant || !fresh() || event.button !== 0) return;
    button.setPointerCapture(event.pointerId);
    button.classList.add("active");
    held.set(event.pointerId, Number(button.dataset.key) || button.dataset.key);
    sendKeys();
  };
  button.onlostpointercapture = button.onpointercancel = button.onpointerup = event => {
    button.classList.remove("active");
    if (held.delete(event.pointerId)) sendKeys();
  };
  button.oncontextmenu = event => event.preventDefault();
  // Screen readers and keyboard activation can click without a pointer.
  button.onclick = event => {
    if (!grant || !fresh() || event.detail !== 0) return;
    held.set(button, Number(button.dataset.key) || button.dataset.key);
    sendKeys();
    held.delete(button);
    sendKeys();
  };
}
window.addEventListener("blur", clearKeys);
document.addEventListener("visibilitychange", () => {
  if (document.hidden && !closed) disconnect();
});
window.addEventListener("pagehide", () => disconnect());
setInterval(() => {
  if (live && !fresh()) status("Waiting", "Video paused. Waiting for a fresh frame…");
  health();
  if (grant && (held.size || performance.now() - lastSent > 900)) sendKeys();
}, 90);

async function openStation() {
  try {
    let response;
    while (!response) {
      try {
        response = await post("/open", {}, invite);
      } catch (error) {
        // The reply may be lost on a slow link. Only a shared invitation can be sent again.
        if (!shared) throw error;
        status("Connecting", "Reaching the game's computer…");
        await pause(1000);
      }
    }
    if (!response.ok) throw new Error();
    const page = await response.json();
    session = page.session;
    $("#role").textContent = page.role === "human" ? "Co-op" : "Spectator";
    handoff.disabled = true;
    human = page.role === "human";
    discover = page.discover;
    handoff.hidden = !human || discover;
    observe();
    stream();
  } catch {
    status("Closed", shared ? "This link has expired. Ask for a new one." : ended);
  }
}
openStation();
