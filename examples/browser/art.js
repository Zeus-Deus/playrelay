// Drawing coordinates are relative to the playable floor, not the window.
const canvas = document.querySelector('canvas');
const backdrop = document.createElement('canvas');
const display = canvas.getContext('2d', {alpha: false});
const background = backdrop.getContext('2d', {alpha: false});
const {sin, cos, PI} = Math, TAU = 2 * PI;
const ink = '#082a30', cream = '#fff4cc', brass = '#ffc66a';
let ctx, W, H, scale, vertical, view, targets, beds, sceneKey, seed;
const fronds = [];
const motion = matchMedia('(prefers-reduced-motion: reduce)');

// A stable seed keeps the plantings still when the window changes size.
function rand(n = 1) {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296 * n;
}
function pick(values) { return values[Math.floor(rand(values.length))]; }
function at(x, y, angle = 0, sx = 1, sy = sx) {
    ctx.save();
    ctx.translate(x, y);
    if (angle) ctx.rotate(angle);
    ctx.scale(sx, sy);
}
function end() { ctx.restore(); }
function stops(gradient, colors) {
    colors.forEach((c, i) => gradient.addColorStop(i / (colors.length - 1), c));
    return gradient;
}
function linear(x, y, u, v, ...colors) { return stops(ctx.createLinearGradient(x, y, u, v), colors); }
function radial(x, y, r, ...colors) { return stops(ctx.createRadialGradient(x, y, 0, x, y, r), colors); }
function paint(fill, stroke, weight = 1) {
    if (fill) { ctx.fillStyle = fill; ctx.fill(); }
    if (stroke) { ctx.lineWidth = weight; ctx.strokeStyle = stroke; ctx.stroke(); }
}
function box(x, y, w, h, fill, r = 0, stroke, weight) {
    ctx.beginPath(); ctx.roundRect(x, y, w, h, r); paint(fill, stroke, weight);
}
function oval(x, y, w, h, fill, stroke, weight) {
    ctx.beginPath(); ctx.ellipse(x, y, w, h, 0, 0, TAU); paint(fill, stroke, weight);
}
function ring(x, y, r, stroke, weight = 1) { oval(x, y, r, r, null, stroke, weight); }
function line(points, stroke, weight = 1, fill) {
    ctx.beginPath(); ctx.moveTo(points[0], points[1]);
    for (let i = 2; i < points.length; i += 2) ctx.lineTo(points[i], points[i+1]);
    if (fill) ctx.closePath();
    paint(fill, stroke, weight);
}
function gem(x, y, w, h, color, stroke, weight) {
    line([x, y-h, x+w, y, x, y+h, x-w, y], stroke, weight, color);
}
function star(x, y, size, color) {
    at(x, y, 0, size);
    ctx.beginPath(); ctx.moveTo(0, -1);
    for (let i = 0; i < 4; i++) {
        ctx.quadraticCurveTo(.075, -.075, .77, 0);
        ctx.rotate(PI / 2);
    }
    paint(color); end();
}
function glow(x, y, w, h, color) {
    at(x, y, 0, w, h);
    oval(0, 0, 1, 1, radial(0, 0, 1, color, color.slice(0, 7) + '00'));
    end();
}
function project(x, y) {
    x -= game.left(-1); y -= game.top(-1);
    return vertical ? [y, x] : [x, y];
}
function layout() {
    vertical = portrait();
    const area = $('stage').getBoundingClientRect();
    const ratio = Math.min(2, devicePixelRatio, 2880 / Math.max(innerWidth, innerHeight));
    const key = [innerWidth, innerHeight, area.width, area.height, ratio, game.round()].join(':');
    if (sceneKey === key) return;
    sceneKey = key;
    [W, H] = project(game.right(-1), game.bottom(-1));
    targets = [...beacons, gate].map(i => project(game.targetX(i), game.targetY(i)));
    beds = Array.from({length: game.count()}, (_, i) => {
        const [x, y] = project(game.left(i), game.top(i));
        const [r, b] = project(game.right(i), game.bottom(i));
        return [x, y, r-x, b-y];
    });
    canvas.width = backdrop.width = Math.round(innerWidth * ratio);
    canvas.height = backdrop.height = Math.round(innerHeight * ratio);
    scale = Math.min(area.width / (W + 104), area.height / (H + 88));
    const x = area.x + (area.width - W * scale)/2;
    const y = area.y + (area.height - H * scale)/2 - 5 * scale;
    view = [scale*ratio, 0, 0, scale*ratio, x*ratio, y*ratio];
    ctx = background;
    ctx.setTransform(...view);
    ctx.lineJoin = ctx.lineCap = 'round';
    fronds.length = 0;
    scenery(-x/scale, -y/scale, innerWidth/scale, innerHeight/scale);
    ctx = display;
    ctx.lineJoin = ctx.lineCap = 'round';
}

function draw(now) {
    layout();
    ctx.resetTransform();
    ctx.drawImage(backdrop, 0, 0);
    ctx.setTransform(...view);
    const t = motion.matches ? 0 : now;
    const [x, y] = project(game.x(), game.y());
    if (game.menu()) {
        mapView(x, y);
        return;
    }
    breeze(t);
    for (const i of beacons) beacon(i, ...targets[i], t);
    portal(...targets[gate], t);
    courier(x, y, t);
    for (let i = 0; i <= gate; i++) tag(i, ...targets[i], x, y);
    effects(t);
}
