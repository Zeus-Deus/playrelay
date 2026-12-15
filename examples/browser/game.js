const $ = id => document.getElementById(id);
const strings = new Map();
function text(ptr) {
    if (!strings.has(ptr)) {
        const bytes = new Uint8Array(game.memory.buffer);
        strings.set(ptr, new TextDecoder().decode(bytes.subarray(ptr, bytes.indexOf(0, ptr))));
    }
    return strings.get(ptr);
}

const gate = game.gate();
const beacons = Array.from({length: gate}, (_, i) => i);
const lit = i => Boolean(game.powered() & (1 << i));
const next = () => beacons.find(i => !lit(i)) ?? gate;
const label = i => text(game.label(i));
const portrait = () => matchMedia('(max-aspect-ratio: 1/1)').matches;
let auto = true, wait = 48, noticeUntil = 0;

function updateHud() {
    $('score').textContent = game.score().toLocaleString('en-US');
    $('round').textContent = `Courtyard ${game.round()} / ${game.rounds()}`;
    const count = beacons.filter(lit).length;
    const won = game.round() === game.rounds();
    let goal = `Light the beacons · ${count} / ${gate}`;
    if (next() === gate) goal = 'Open the departure gate';
    if (game.open()) goal = won ? 'Garden restored!' : 'Gate open · Step through';
    $('objective').textContent = game.menu() ? 'Garden map' : goal;
    $('chart').hidden = !game.menu();
    $('showMap').hidden = Boolean(game.menu());
    $('map').setAttribute('aria-pressed', Boolean(game.menu()));
    $('pilot').textContent = auto ? 'Local autopilot' : 'You’re driving';
    $('seat').querySelector('span').textContent = auto ? 'Take over' : 'Hand back';
    document.body.classList.toggle('manual', !auto);
}

function notify(message) {
    $('notice').textContent = message;
    noticeUntil = game.tick() + 85;
}

function event(ptr) {
    if (!ptr) return;
    switch (text(ptr)) {
        case 'arrived': wait = 26; break;
        case 'activated': wait = 45; break;
        case 'gate_opened': wait = game.round() === game.rounds() ? 240 : 130; break;
        case 'round_started': case 'restarted': wait = 48; break;
        case 'map_closed': wait = 18; break;
        case 'out_of_reach': notify('Move closer to interact'); break;
        case 'already_active': notify('Already lit'); break;
        case 'beacons_required': notify('Light all the beacons first'); break;
    }
    updateHud();
}

const held = new Map();
function release() {
    held.clear();
    game.cancel();
    wait = 18;
}

function handoff(automatic) {
    release();
    auto = automatic;
    notify('');
    updateHud();
}

// Track physical sources, not just directions: W and Up can be held together.
const directions = {KeyW: 1, ArrowUp: 1, KeyS: 2, ArrowDown: 2,
                    KeyA: 4, ArrowLeft: 4, KeyD: 8, ArrowRight: 8};
function mask() {
    let result = 0;
    for (const bit of held.values()) result |= bit;
    return result;
}
function press(source, bit) {
    if (game.menu()) return;
    if (auto) handoff(false);
    // The tall layout transposes the garden, including the direction of travel.
    held.set(source, portrait() ? (bit < 4 ? bit << 2 : bit >> 2) : bit);
    event(game.input(mask()));
}
function lift(source) {
    if (held.delete(source)) event(game.input(mask()));
}
function button(bit) {
    if (bit === 32) {
        release();
    } else {
        if (game.menu()) return;
        if (auto) handoff(false);
        if (bit === 64) release();
    }
    notify('');
    event(game.input(mask() | bit));
    event(game.input(mask()));
}
$('seat').onclick = () => handoff(!auto);
$('map').onclick = () => button(32);
$('action').onclick = () => button(16);
$('restart').onclick = () => button(64);
window.addEventListener('keydown', e => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const bit = directions[e.code];
    const action = {KeyE: 16, KeyM: 32, KeyR: 64}[e.code];
    if (!bit && !action) return;
    e.preventDefault();
    if (e.repeat) return;
    if (bit) press(e.code, bit);
    else button(action);
});
window.addEventListener('keyup', e => lift(e.code));
for (const arrow of document.querySelectorAll('#pad button')) {
    arrow.onpointerdown = e => {
        arrow.setPointerCapture(e.pointerId);
        press(e.pointerId, directions[arrow.dataset.key]);
    };
    arrow.onpointerup = arrow.onlostpointercapture = arrow.onpointercancel = e => lift(e.pointerId);
}
window.addEventListener('blur', release);
window.addEventListener('resize', release);
document.addEventListener('visibilitychange', release);

// Choose a destination, never a path. Garden owns routing and arrival.
function tick() {
    if (auto && !game.menu() && game.goal() < 0 && --wait <= 0) {
        const i = next();
        event(game.ready(i) ? game.interact(i) : game.approach(i));
    }
    event(game.step());
    if (game.tick() === noticeUntil) $('notice').textContent = '';
}

let last = performance.now(), owed = 0;
function frame(now) {
    owed += Math.min(0.1, (now - last) / 1000);
    last = now;
    while (owed >= 1 / 60) {
        tick();
        owed -= 1 / 60;
    }
    $('action').classList.toggle('ready', Boolean(game.ready(game.nearest())));
    draw(now / 1000);
    requestAnimationFrame(frame);
}
updateHud();
requestAnimationFrame(frame);
