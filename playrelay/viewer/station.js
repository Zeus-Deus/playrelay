"use strict";

// Keep both capabilities out of URLs, storage and other windows.
const invite = location.hash.slice(1);
history.replaceState(null, "", "/");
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

function status(label, message) {
  if ($("#signal").textContent === label && $("#message").textContent === (message || "")) return;
  live = !message;
  handoff.disabled = !live || switching;
  if (!live) {
    if (grant || switching) release().catch(() => {});
    $("img").removeAttribute("src");
  }
  $("#signal").textContent = label;
  $("#signal").classList.toggle("live", !message);
  $("#message").textContent = message || "";
  $("#message").hidden = !message;
  $("img").hidden = !!message;
}

async function post(path, data = {}, token = session) {
  const response = await fetch(path, {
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
    mute();
    status("Closed", "Start the viewer again for a new link.");
  }
  return response;
}

async function observe() {
  while (!closed) {
    if (document.hidden || (discover && epoch === undefined)) {
      await pause(500);
      continue;
    }
    const current = epoch;
    try {
      const response = await post("/observe");
      if (!response.ok) throw new Error();
      const state = await response.json();
      if (closed || current !== epoch) continue;
      if (!grant) {
        $("#driver").textContent = state.driver === "human" ? "Human driving" : "Agent driving";
      }
      $("#objective").textContent = state.menu ? "Menu open" : state.objective;
    } catch {
      if (!grant) $("#driver").textContent = "";
      $("#objective").textContent = "";
    }
    await pause(500);
  }
}

async function stream() {
  let after = -1;
  let received = 0;
  let check = 0;
  while (!closed) {
    if (document.hidden) {
      await pause(500);
      continue;
    }
    try {
      if (discover && performance.now() >= check) {
        const info = await post("/features");
        if (!info.ok) throw new Error();
        const next = await info.json();
        if (closed) return;
        if (next.epoch !== epoch) {
          status("Waiting", "Connecting to the game…");
          after = -1;
          epoch = next.epoch;
          capabilities = new Set(next.capabilities);
          mute();
          handoff.hidden = !human || !has("takeover");
        }
        check = performance.now() + (has("frame") ? 4000 : 1000);
      }
      if (discover && !has("frame")) {
        status("Unavailable", "No video advertised. Start the game with streaming enabled.");
        await pause(500);
        continue;
      }
      const response = await post("/frame", { after, epoch });
      if (closed) return;
      if (response.status === 200) {
        const image = new Image();
        image.alt = "Live game view";
        image.src = URL.createObjectURL(await response.blob());
        try {
          await image.decode();
          if (closed) return;
          $("img").replaceWith(image);
          after = Number(response.headers.get("X-Frame-Number"));
          received = performance.now();
          status("Live");
        } finally {
          URL.revokeObjectURL(image.src);
        }
      } else if (response.status === 409) {
        mute();
        after = -1;
        check = 0;
        status("Waiting", "Connecting to the game…");
      } else if (response.status === 202) {
        status("Waiting", "Waiting for the first frame…");
        await pause(500);
      } else if (response.status === 501) {
        status("Unavailable", "This game does not support streaming.");
        await pause(1500);
      } else if (response.status === 204) {
        if (performance.now() - received > 1800) status("Waiting", "Waiting for a new frame…");
      } else {
        throw new Error();
      }
      await pause(40);
    } catch {
      if (closed) return;
      after = -1;
      check = 0;
      epoch = undefined;
      capabilities.clear();
      mute();
      $("#objective").textContent = "";
      $("#driver").textContent = "";
      status("Offline", "Waiting for a game. Leave this tab open to reconnect.");
      await pause(800);
    }
  }
}

// Sound is local to this tab and attachment. One request at a time; don't
// ask for more PCM while there is already a useful playout lead.
const audio = $("#audio");
let context;
function mute() {
  const previous = context;
  context = undefined;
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
    await pause(16);
  }
}

audio.onclick = async event => {
  if (!event.isTrusted || !has("audio") || document.hidden || closed) return;
  if (context) return mute();
  let ctx;
  try {
    ctx = context = new AudioContext({ latencyHint: "interactive" });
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
  $("#driver").textContent = grant ? "You're driving" : "";
  $("#shortcuts").hidden = !grant;
  $("#pad").hidden = !grant;
  for (const button of document.querySelectorAll("[data-key]")) button.classList.remove("active");
  handoff.classList.toggle("owned", !!grant);
  handoff.textContent = grant ? "Hand back" : "Take control";
}

async function release() {
  const previous = grant;
  grant = null;
  generation++;
  held.clear();
  unlock();
  showTurn();
  if (previous) {
    const response = await post("/release", { grant: previous, seq: ++seq });
    if (!response.ok) throw new Error();
  }
}

handoff.onclick = async () => {
  switching = true;
  handoff.disabled = true;
  try {
    if (grant) {
      await release();
    } else {
      const version = generation;
      const response = await post("/takeover", { seq: ++seq, epoch });
      if (!response.ok) throw new Error();
      grant = (await response.json()).grant;
      if (!live || version !== generation || document.hidden) await release();
      showTurn();
    }
  } catch {
    showTurn("Handoff not confirmed. Check the connection and try again.");
  } finally {
    switching = false;
    handoff.disabled = !live;
  }
};

const stage = $("#stage");
const look = $("#look");
const aiming = () => grant && has("first_person");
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
  if (queued >= 10) {
    release().catch(() => {});
    showTurn("Input delayed. Take control again when ready.");
    return;
  }
  const buttons = new Set(held.values());
  const keys = [...buttons].filter(key => typeof key === "string");
  let aux = 0;
  for (const key of buttons) if (typeof key === "number") aux |= key;
  const axes = aiming() ? { dx: Math.round(dx), dy: Math.round(dy), aux } : {};
  resetLook();
  queued++;
  const now = performance.now();
  lastSent = now;
  queue = queue.then(async () => {
    queued--;
    if (turn !== grant || version !== generation || performance.now() - now > 250) return;
    try {
      const response = await post("/input", { grant: turn, seq: ++seq, keys, ...axes });
      if (!response.ok) throw new Error();
    } catch {
      if (grant !== turn) return;
      release().catch(() => {});
      showTurn("Control lost. Take control again when ready.");
    }
  });
}

function clearKeys() {
  generation++;
  unlock();
  for (const button of document.querySelectorAll("[data-key]")) button.classList.remove("active");
  held.clear();
  if (grant) sendKeys();
}

window.addEventListener("keydown", event => {
  const key = bindings[event.code] || (aiming() && extra[event.code]);
  if (!grant || !key || event.ctrlKey || event.metaKey || event.altKey) return;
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
    if (!grant || event.button !== 0) return;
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
    if (!grant || event.detail !== 0) return;
    held.set(button, Number(button.dataset.key) || button.dataset.key);
    sendKeys();
    held.delete(button);
    sendKeys();
  };
}
window.addEventListener("blur", clearKeys);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    mute();
    release().catch(() => {});
  }
});
window.addEventListener("pagehide", () => {
  mute();
  release().catch(() => {});
});
setInterval(() => {
  if (grant && (held.size || performance.now() - lastSent > 900)) sendKeys();
}, 90);

async function openStation() {
  try {
    const response = await post("/open", {}, invite);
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
    status("Closed", "Start the viewer again for a new link.");
  }
}
openStation();
