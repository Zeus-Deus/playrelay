// The terrace, water and most foliage are painted once per layout.
const foliage = [
    ['#023b39', '#118d6c', '#66dab0'], ['#04403d', '#2b9970', '#b6df67'],
    ['#0b4544', '#248686', '#69d3bc'], ['#125345', '#6daa45', '#e3ef8c'],
    ['#053133', '#0a6159', '#42a47c'], ['#194032', '#478943', '#a8d24a'],
];
const petals = [
    ['#9b2861', '#ff7793', '#ffdbbf'], ['#d34a29', '#ff943e', '#fff4af'],
    ['#7664c4', '#c590ff', '#fff2ff'], ['#b2a670', '#ffedb9', '#ffffed'],
];
function leaf(x, y, angle, size, colors, width = .34) {
    at(x, y, angle, size);
    ctx.beginPath(); ctx.moveTo(0, 0);
    ctx.bezierCurveTo(-width, -.23, -width, -.67, .1, -1);
    ctx.bezierCurveTo(width, -.6, width, -.28, 0, 0);
    paint(linear(0, 0, -.2, -1, ...colors));
    ctx.beginPath(); ctx.moveTo(0, 0);
    ctx.bezierCurveTo(width, -.28, width, -.6, .1, -1);
    ctx.quadraticCurveTo(-.02, -.48, 0, 0);
    paint('#00182631');
    if (size > 14) {
        ctx.beginPath(); ctx.moveTo(0, -.06); ctx.quadraticCurveTo(-.01, -.54, .1, -.96);
        paint(null, '#eeffb957', .025);
        for (let k = 1; k < 4; k++) {
            line([.008*k, -.16*k, width*.52, -.16*k-.14], '#f7ffcd32', .017);
        }
    }
    end();
}
function flower(x, y, size, palette) {
    at(x, y, rand(TAU), size);
    for (let i = 0; i < 6; i++) {
        ctx.rotate(TAU/6);
        oval(0, -.47, .28, .54, linear(0, 0, 0, -1, ...palette));
    }
    oval(0, 0, .28, .28, '#a8471d');
    oval(0, -.05, .23, .23, '#ffd151');
    oval(-.07, -.11, .11, .11, cream);
    end();
}
function rosette(x, y, r, colors, sway = false) {
    glow(x + 5, y + 8, r*1.38, r*1.28, '#00161eea');
    for (let j = 0; j < 11; j++) {
        const angle = j * 2.4 + rand(.2), size = r*(1-j*.048);
        if (sway && j > 8) fronds.push([x, y, angle, size, colors]);
        else leaf(x, y, angle, size, colors);
    }
}
function fern(x, y, angle, length) {
    at(x, y, angle, length/70);
    ctx.beginPath(); ctx.moveTo(0, 0); ctx.quadraticCurveTo(-4, -40, 16, -70);
    paint(null, '#a6d78e', 1);
    for (let k = 1; k <= 10; k++) {
        const u = k/11;
        for (const sign of [-1, 1]) {
            leaf(-8*u+24*u*u, -80*u+10*u*u, sign*(1.15-.42*u)+.5*u,
                 7+sin(u*PI)*11, foliage[k > 6 ? 3 : 1], .23);
        }
    }
    end();
}
function lotus(x, y, size) {
    at(x, y, 0, size, size*.84);
    const palette = pick([petals[0], petals[3]]);
    glow(0, 0, 1.65, 1.65, '#ffb75988');
    for (let i = 0; i < 14; i++) leaf(0, 0, 2.4*i, 1-.038*i, palette, .36);
    oval(0, 0, .28, .28, '#ffcf44', cream, .06);
    end();
}
function pond(x, y, w, h) {
    box(x, y, w, h, radial(W/2, H/2, Math.max(w, h)*.63, '#0f716a', '#0b5557', '#063945', '#021722'));
    for (let i = 0; i < 1900; i++) {
        const u = x+rand(w), v = y+rand(h), width = 8+rand(86);
        oval(u, v, width, 1+rand(6), pick(['#001b3040', '#0b879528', '#4df9db12']));
        if (i%3 === 0) line([u, v, u+width*.62, v], '#77ffec36', rand(2));
    }
    for (let i = 0; i < 56; i++) {
        const u = x+rand(w), v = y+rand(h);
        if (u > 80 && u < W-80 && v > 80 && v < H-80) continue;
        oval(u, v, 80, 31, null, '#81f4d328', 2);
        oval(u, v, 89, 36, null, '#81f4d31a', 1);
        for (let j = 0; j < 4; j++) {
            const size = 14 + rand(34), px = u+rand(110)-55, py = v+rand(88)-44;
            at(px, py, rand(TAU), size, size*.89);
            ctx.beginPath(); ctx.moveTo(.12, 0); ctx.arc(0, 0, 1, .16, TAU-.16); ctx.closePath();
            paint(linear(-.5, -1, .5, 1, pick(['#4d9763', '#269271', '#79a966']), '#126155', '#003037'), '#062e37', .05);
            for (let k = 1; k < 10; k++) line([0, 0, cos(k*.62)*.91, sin(k*.62)*.91], '#a4ffb51e', .027);
            end();
            if (j === 3 && rand() < .71) lotus(px, py, size*.64);
        }
    }
    // Overhanging leaves along the banks frame the island, not the HUD.
    for (let i = 0; i < 72; i++) {
        const u = i%2 ? x+rand(50) : x+w-rand(50), v = y+rand(h);
        rosette(u, v, 29+rand(96), pick(foliage));
        if (i%4 === 1) fern(u, v, rand(TAU), 108);
    }
    box(x, y, w, h, radial(W/2, H/2, Math.max(w,h)*.61, '#00152200', '#00152215', '#00152232', '#001522cd'));
    for (const [pos, sign] of [[y, 1], [y+h, -1]]) {
        const depth = sign*(Math.abs(y)+25);
        ctx.fillStyle = linear(0, pos, 0, pos+depth, '#031721ff', '#041c25ea', '#041c2599', '#041c2500');
        ctx.fillRect(x, pos, w, depth);
    }
}

function terrace(margin, drop, fill, edge, weight) {
    const l = -margin, r = W+margin, t = drop-margin, b = H+drop+margin;
    const cut = 58+margin*.57;
    line([l+cut,t, r-cut,t, r,t+cut, r,b-cut, r-cut,b, l+cut,b, l,b-cut, l,t+cut, l+cut,t], edge, weight, fill);
}
function medallion() {
    at(W/2, H/2);
    const gold = '#eaca8795';
    for (const [r, w] of [[204,2],[193,1],[147,3],[140,1],[82,3],[72,1],[34,2]]) ring(0, 0, r, gold, w);
    for (let i = 0; i < 64; i++) {
        ctx.rotate(TAU/64);
        if (i%8 === 0) continue;
        if (i%4 === 0) gem(0, -174, 7, 14, '#fff3b665', gold, 1);
        else line([0, -194, 0, -182-i%2*6], gold, 1.6);
    }
    for (let i = 0; i < 8; i++) {
        ctx.rotate(TAU/8);
        ctx.beginPath(); ctx.moveTo(0, -30);
        ctx.bezierCurveTo(-4, -68, -87, -72, 0, -162);
        ctx.bezierCurveTo(87, -72, 4, -68, 0, -30);
        paint('#073f492a', gold, 1.6);
        const length = i%2 ? 226 : 173;
        line([0,-26, -19,-96, 0,-length, 19,-96, 0,-26], gold, 2, '#fff5ba25');
        line([0,-26, 19,-96, 0,-length], null, 0, '#fff5ba55');
        gem(0, -length, 4, 8, '#ffe4a8cc');
    }
    end();
}
function paving() {
    const stone = [
        ['#619e87', '#479384', '#247875', '#256f6b'],
        ['#87a080', '#699887', '#33767a', '#225d65'],
        ['#73a4ac', '#5a92a2', '#396981', '#294e63'],
    ][game.round()-1];
    const gold = '#eed89b99';
    terrace(0, 0, '#193d40');
    ctx.save(); ctx.clip();
    box(0, 0, W, H, radial(W*.44, H*.38, 860, ...stone));
    // Marble panels, alternating bevels and subtle mineral streaks.
    for (let i = -10; i <= 10; i++) for (let j = -10; j <= 10; j++) {
        const x = W/2 + i*88-44, y = H/2 + j*88-44;
        if (x > W || y > H || x < -88 || y < -88) continue;
        box(x, y, 88, 88, pick(['#e4ffed0e','#ffdfb012','#0036400b','#11454017']), 5, '#06474754', 2);
        line([x+2,y+80, x+2,y+3, x+81,y+3], '#c4f7c536', 1.5);
        gem(x,y,5,5,'#193d3b64','#dcffc832');
        if (rand()<.3) {
            for (let k = 0; k < 3; k++) oval(x+rand(56), y+rand(70), rand(18), 1.5, '#f2ffd411');
        }
    }
    for (let i = 0; i < 120; i++) {
        glow(rand(W), rand(H), 25+rand(160), 18+rand(94), pick(['#f8ffae24','#0b474729','#1c464525']));
    }
    // Gilt rails meet at the central eight-petal sun dial.
    for (const angle of [0, PI/2, PI, 3*PI/2]) {
        at(W/2, H/2, angle);
        const length = (angle%PI ? H : W)/2;
        for (const sign of [-1, 1]) {
            line([199,sign*42, 244,sign*42, 268,sign*18, length-48,sign*18, length-30,sign*36], gold, 2.4);
            line([204,sign*49, 247,sign*49, 271,sign*25, length-56,sign*25], gold, 1.2);
        }
        for (let i = 266; i < length-42; i+=68) gem(i, 0, 12, 5, '#ffd6874d', gold, 1);
        end();
    }
    medallion();
    for (const margin of [-9,-15,-30]) terrace(margin, 0, null, gold, margin === -15 ? 3 : 1.5);
    for (const [x,y,a] of [[0,0,0],[W,0,PI/2],[W,H,PI],[0,H,-PI/2]]) {
        at(x, y, a);
        for (const r of [184,196,224,233]) {
            ctx.beginPath(); ctx.arc(0, 0, r, .17, PI/2-.17); paint(null, gold, r===196 ? 3 : 1.2);
        }
        for (let i = 0; i < 13; i++) {
            at(0, 0, .215+i*.095);
            gem(210, 0, i%3 ? 5 : 10, i%3 ? 2 : 5, gold);
            end();
        }
        end();
    }
    for (let i = 0; i < 12000; i++) {
        ctx.fillStyle = i%2 ? '#f5f8c113' : '#0a29371a';
        ctx.fillRect(rand(W), rand(H), rand(3), rand(2));
    }
    for (let i = 0; i < 4; i++) {
        const length = i%2 ? H : W;
        const depth = 74;
        at(i === 1 || i === 2 ? W : 0, i >= 2 ? H : 0, i*PI/2);
        box(0, 0, length, depth, linear(0, 0, 0, depth, '#052b3580', '#07364700'));
        end();
    }
    end();
}
function rim() {
    terrace(27, 24, '#021923', '#041921', 6);
    terrace(26, 18, '#ae7238', '#eda648', 3);
    terrace(27, 11, '#0b363f', '#072a32', 4);
    for (let i = 70; i < W-60; i+=42) gem(i, H+30, 7, 9, '#dea755', '#6d4527', 2);
    terrace(28, 0, '#133e40', '#e7aa56', 3);
    terrace(22, 0, '#216057', '#814623', 2);
    terrace(17, 0, '#143a37', '#fff0ad', 2);
    terrace(6, 0, '#ad723d', '#f4c778', 4);
    for (let i = 0; i < 4; i++) {
        const length = i%2 ? H : W;
        at(i === 1 || i === 2 ? W : 0, i >= 2 ? H : 0, i*PI/2);
        for (let k = 63; k < length-54; k+=24) gem(k, -11, 6, 3, '#fbce75');
        end();
    }
}
function planter(x, y, w, h) {
    const area = w*h;
    at(x,y);
    for (let k = 1; k <= 18; k++) box(8-k, 14-k, w+2*k, h+2*k, '#00242b11', 9+k);
    box(0, 0, w, h, '#06272b', 14, '#5e4227', 2);
    box(0, -6, w, h, linear(0,0,w,h,'#ffecaa','#996632','#ffc361'), 13);
    box(3, -9, w-6, h, '#154349', 10, '#ffe8a5', 2);
    box(8, -5, w-16, h-9, '#062e2a', 6, '#c18e50', 2);
    for (let i = 0; i < area/710; i++) {
        const u = 12+rand(w-24), v = 9+rand(h-25);
        rosette(u, v, 15+rand(18), pick(foliage));
    }
    const accent = pick(petals);
    for (let i = 0; i < area/3200; i++) {
        const u = 10+rand(w-20), v = 8+rand(h-24);
        fern(u, v, rand(TAU), 40+rand(42));
        rosette(u, v, 23+rand(23), pick(foliage), true);
        for (let j = 0; j < 3; j++) {
            flower(u+rand(32)-16, v+rand(36)-18, 5+rand(6), j ? accent : petals[3]);
        }
    }
    for (const u of [4, w-4]) for (const v of [-5, h-14]) {
        oval(u, v+3, 6, 6, '#663c22');
        oval(u, v, 5, 5, radial(u-2, v-2, 8, cream, brass, '#90552a'));
    }
    end();
}
function lantern(x, y) {
    at(x, y);
    glow(4, 8, 42, 32, '#041d22eb');
    oval(0, 0, 20, 17, '#172a2c', '#b98140', 4);
    oval(0, -6, 16, 13, '#965229', '#ffd577', 4);
    oval(0, -13, 12, 14, radial(-3, -15, 17, '#ffffef', '#ffeca0', '#ff932e'));
    glow(0, -13, 60, 60, '#ffbd47a0');
    star(0, -14, 14, '#fffad0');
    end();
}
function borderGarden() {
    for (let i = 0; i < 4; i++) {
        at(i === 1 || i === 2 ? W : 0, i >= 2 ? H : 0, i*PI/2);
        for (let k = 0; k < 14; k++) {
            const u = rand(137)-32, v = rand(51)-40;
            const x = k%2 ? v : u, y = k%2 ? u : v;
            rosette(x, y, 19+rand(37), pick(foliage));
            if (k%3 === 0) fern(x, y, rand(TAU), 82);
            if (k%3 === 1) flower(x, y, rand(7)+6, petals[0]);
        }
        for (let k = 0; k < 3; k++) flower(22+rand(35), 16+rand(24), rand(9)+7, petals[1]);
        const length = i%2 ? H : W;
        for (const u of [.31, .69]) {
            for (let j = 0; j < 9; j++) {
                const px = length*u+rand(140)-70, py = -27+rand(17);
                rosette(px, py, 18+rand(26), pick(foliage));
                if (j%3 === 1) flower(px, py, 6+rand(6), petals[3]);
            }
        }
        end();
    }
    for (const x of [25,W-25]) for (const y of [26,H-26]) lantern(x, y);
    for (const x of [.31*W,.69*W]) for (const y of [-12,H+14]) lantern(x, y);
    if (!vertical) for (const x of [-14,W+14]) lantern(x, H/2);
}
function scenery(x, y, width, height) {
    seed = 54911;
    pond(x, y, width, height);
    seed = 22715 + game.round();
    rim();
    paving();
    borderGarden();
    for (const bed of beds) planter(...bed);
}
function breeze(t) {
    for (const [x, y, a, r, colors] of fronds) {
        leaf(x, y, a+.18*sin(2*t+x*.17+y*.11), r, colors);
    }
}
