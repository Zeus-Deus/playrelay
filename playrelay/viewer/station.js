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

function status(label, message) {
  if ($("#signal").textContent === label && $("#message").textContent === (message || "")) return;
  live = !message;
  handoff.disabled = !live || switching;
  if (!live && grant) release().catch(() => {});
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
    status("Closed", "Start the viewer again for a new link.");
  }
  return response;
}

async function observe() {
  while (!closed) {
    try {
      const response = await post("/observe");
      if (!response.ok) throw new Error();
      const state = await response.json();
      if (!grant) {
        $("#driver").textContent = state.driver === "human" ? "Human driving" : "Agent driving";
      }
      $("#objective").textContent = state.menu ? "Menu open" : state.objective;
    } catch {
      $("#driver").textContent = "";
      $("#objective").textContent = "";
    }
    await pause(500);
  }
}

async function stream() {
  let after = -1;
  let received = 0;
  while (!closed) {
    try {
      const response = await post("/frame", { after });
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
      } else if (response.status === 202) {
        status("Waiting", "Waiting for the first frame…");
        await pause(500);
      } else if (response.status === 501) {
        status("Unavailable", "This game does not support streaming.");
        await pause(3000);
      } else if (response.status === 204) {
        if (performance.now() - received > 1800) status("Waiting", "Waiting for a new frame…");
      } else {
        throw new Error();
      }
      await pause(40);
    } catch {
      if (closed) return;
      status("Offline", "Stream interrupted. Reconnecting…");
      await pause(800);
    }
  }
}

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

function showTurn(message = "") {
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
  held.clear();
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
      const response = await post("/takeover", { seq: ++seq });
      if (!response.ok) throw new Error();
      grant = (await response.json()).grant;
      if (!live) await release();
      showTurn();
    }
  } catch {
    showTurn("Handoff not confirmed. Check the connection and try again.");
  } finally {
    switching = false;
    handoff.disabled = !live;
  }
};

// Preserve short press/release edges, but never replay queued movement after
// a focus change, a network stall or a handoff.
let queue = Promise.resolve();
let generation = 0;
let lastSent = 0;
function sendKeys() {
  const turn = grant;
  const version = generation;
  const keys = [...new Set(held.values())];
  const now = performance.now();
  lastSent = now;
  queue = queue.then(async () => {
    if (!turn || turn !== grant || version !== generation || performance.now() - now > 250) return;
    try {
      const response = await post("/input", { grant: turn, seq: ++seq, keys });
      if (!response.ok) throw new Error();
    } catch {
      if (grant !== turn) return;
      grant = null;
      held.clear();
      showTurn("Control lost. Take control again when ready.");
    }
  });
}

function clearKeys() {
  generation++;
  for (const button of document.querySelectorAll("[data-key]")) button.classList.remove("active");
  held.clear();
  if (grant) sendKeys();
}

window.addEventListener("keydown", event => {
  const key = bindings[event.code];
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
    held.set(event.pointerId, button.dataset.key);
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
    held.set(button, button.dataset.key);
    sendKeys();
    held.delete(button);
    sendKeys();
  };
}
window.addEventListener("blur", clearKeys);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) clearKeys();
});
window.addEventListener("pagehide", () => release().catch(() => {}));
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
    handoff.hidden = page.role !== "human";
    observe();
    stream();
  } catch {
    status("Closed", "Start the viewer again for a new link.");
  }
}
openStation();
