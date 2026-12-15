// Jewel palettes run from shadow through the luminous edge to the core.
const colors = [
    ['#035982', '#03daba', '#71ffdd', '#e3fffc'],
    ['#a54218', '#ff9123', '#ffda54', '#fff6b8'],
    ['#772288', '#ee57c4', '#ff94d4', '#ffe8fb'],
];
const gold = ['#a26326', '#ffc350', '#ffefac', '#ffffe4'];
const metal = () => linear(-39, 0, 40, 0, '#9d5929', '#ffdf86', '#fff2b0', '#edb255', '#884421', '#ffc865');
function platform(size, light) {
    glow(8, 12, size*1.6, size, '#00161fe8');
    oval(0, 5, size, size*.64, '#4a3926', '#1d3430', 2);
    oval(0, 0, size, size*.64, metal());
    oval(0, -4, size-2, size*.64-3, '#0f4347', '#ffe496', 2);
    oval(0, -4, size*.86, size*.52, '#12343a', light, 2.5);
    oval(0, -6, size*.55, size*.32, radial(0, -6, size*.43, light, '#07323a'), '#e7ac49', 3);
    for (let i = 0; i < 10; i++) {
        const a = i*TAU/10;
        gem(size*.73*cos(a), size*.44*sin(a)-6, 3.8, 2.5, brass);
    }
}
function jewel(x, y, s, palette) {
    const [dark, mid, light, high] = palette;
    at(x, y, 0, s);
    line([0,-34, 22,-6, 15,14, 0,32, -15,14, -22,-6], high, 1.8,
         linear(-22,-7,22,10, mid,light,mid,dark));
    line([0,-34, -22,-6, -8,-9], null, 0, high);
    line([0,-34, 8,-9, 22,-6], null, 0, mid);
    line([-8,-9, 0,-34, 8,-9, 0,19], null, 0, light);
    line([-8,-9, 0,19, -15,14], null, 0, mid);
    line([8,-9, 15,14, 0,19], null, 0, dark+'a0');
    line([-15,14, 0,19, 0,32], null, 0, light);
    line([-22,-6, -8,-9, 8,-9, 22,-6], '#ffffffac', 1);
    star(-5, -12, 12, '#ffffff');
    end();
}
function beacon(i, x, y, t) {
    at(x, y);
    const palette = colors[i], active = lit(i), selected = next() === i;
    const [,mid,light,high] = palette;
    const pulse = sin(3*t+i);
    const bob = -41+4*pulse;
    if (selected) {
        const extent = 65+5*pulse;
        oval(0, 0, extent, extent*.78, null, '#feefadbd', 2.5);
        oval(0, 0, extent+6, extent*.78+6, null, '#ffe6ad74', 1.2);
    }
    if (active) {
        glow(0, -8, 154, 145, light+'aa');
        box(-25, -180, 50, 180, linear(0, -180, 0, 0, light+'00',light+'43',high+'bb'));
        for (const sign of [-1, 1]) {
            box(sign*19, -160, 1.8, 160, linear(0,-160,0,0, light+'00', high));
        }
    }
    platform(51, active ? high : mid);
    // Scalloped brass leaves cradle the stone.
    for (const direction of [-1, 1]) {
        at(0, -3, 0, direction, 1);
        for (const [u,v] of [[39,-48], [46,-26], [31,-8]]) {
            ctx.beginPath(); ctx.moveTo(6, 11);
            ctx.quadraticCurveTo(u, 5, u, v);
            ctx.quadraticCurveTo(u-13, v+19, 6, 11);
            paint(linear(0,v,0,8,'#fff5b2','#ffbc48','#90502a'), '#704328', 1.6);
            line([9,9, u-6,v+15], cream, 1.4);
        }
        end();
    }
    glow(0, bob, 60, 65, mid+(active ? 'c9' : '5c'));
    if (active) {
        ring(0, bob, 39+2*pulse, high, 2);
        glow(0, bob, 49, 56, high+'e5');
    }
    jewel(0, bob, 1, palette);
    for (let k = 0; k < (active ? 14 : 2); k++) {
        const age = (t*.52+k*.382)%1;
        star(44*sin(k*33+i+t*.4), -8-age*(active ? 145 : 74), sin(PI*age)*6, high);
    }
    if (selected) {
        const d = bob-50+3*pulse;
        line([-11,d, 0,d+8, 11,d], '#704821', 7);
        line([-11,d, 0,d+8, 11,d], '#ffec9e', 4.5);
    }
    end();
}
function arch(r, color, weight) {
    ctx.beginPath(); ctx.moveTo(-r, 1); ctx.lineTo(-r, -37);
    ctx.arc(0, -37, r, PI, TAU); ctx.lineTo(r, 1);
    paint(null, color, weight);
}
function portal(x, y, t) {
    at(x, y+14);
    const ready = next() === gate, open = game.open();
    const hue = ready ? '#8effdc' : '#fabb61';
    if (ready) glow(0, -37, 155, 155, '#71ffe598');
    platform(75, hue);
    box(-48, -83, 96, 95, linear(0, -86, 0, 10, '#0e273b', '#164453', '#09292f'), [49,49,6,6]);
    if (ready) {
        glow(0, -35, 44, 58, '#adffef');
        for (let i = 0; i < 5; i++) {
            const a = i + t;
            oval(0, -31, 26+6*sin(a), 35+6*sin(a), null, '#baffea8e', 1.5);
        }
        if (open) glow(0, -33, 40, 60, '#fffde4');
        star(0, -35, 25+3*sin(3*t), cream);
    } else {
        line([0,-68, 0,10], '#5c7e71', 2);
        for (let i = -3; i <= 3; i++) {
            line([0, -32, i*12, -60+Math.abs(i)*4], '#bda76790', 1.4);
        }
        gem(0, -29, 24, 30, '#12313b', '#dbac60', 2);
        ring(0, -35, 7, brass, 4);
        box(-11,-34,22,16, brass, 3);
        oval(0, -26, 2.5, 3.6, '#734622');
    }
    arch(49, '#593e28', 23);
    arch(49, metal(), 19);
    arch(49, '#164347', 11);
    arch(49, '#eab95b', 2);
    arch(38, hue, 2);
    for (const side of [-1, 1]) {
        for (const v of [-40, -5, 3]) box(49*side-14,v,28,8,metal(),3,'#764620',1.5);
        gem(49*side,-18,4,9,brass);
    }
    for (const i of beacons) {
        at(0,-37,(i-1)*.68);
        gem(0, -50, 12, 16, '#14313b', '#f7cd77', 2);
        if (lit(i)) glow(0, -50, 25, 28, colors[i][2]);
        gem(0, -50, 7, 10, lit(i) ? colors[i][2] : '#153642', colors[i][2], 1.3);
        end();
    }
    end();
}

let prevX, prevY, face = 0;
function courier(x, y, t) {
    const dx = x-prevX, dy = y-prevY;
    const moving = !!(dx || dy);
    prevX = x; prevY = y;
    face += ((moving ? Math.sign(dx) : 0)-face)*.22;
    const bob = sin(t*3)*2.1, step = moving ? sin(t*19) : 0;
    const ceramic = (u, v, r) => radial(u, v, r, '#fffffa', '#fff8df', '#f8d597', '#ae713f');
    at(x, y);
    glow(3, 6, 55, 33, '#001621d9');
    oval(0, 9, 24, 8, '#09283266');
    glow(0, 4, 25, 13, '#78ffe5ae');
    at(0, bob-10-Math.abs(step)*2, face*.07, scale < .5 ? 1.33 : 1.16);
    // Little boots, brass ear cups and enamel flippers.
    for (const sign of [-1,1]) {
        oval(sign*12, 14+sign*step*4, 8, 6, '#142f37', '#da953c', 2);
        at(sign*23, 3+sign*step*4, -sign*.54);
        oval(0,0,7,12,ceramic(-2,-4,18),'#613920',1.6);
        end();
    }
    oval(0, 2, 20, 16, ceramic(0, -1, 24), '#805030', 1.8);
    gem(face*3, 7, 6, 6, '#19bfaa', '#b06323', 2);
    at(0, -18, face*.045);
    for (const sign of [-1,1]) oval(sign*28,-1,6,10,metal(),'#67371f',2);
    oval(0,-4,29,25,ceramic(-9,-16,48),'#643f27',2);
    oval(-9,-23,10,3,'#ffffffaa');
    at(face*5, 0);
    box(-22, -13, 44, 27, '#754820', 14, '#fffbd5', 1.8);
    box(-20,-12,40,24,linear(0,-12,0,12,'#07162b','#153949','#185a58'),12);
    for (const sign of [-1,1]) {
        const u = sign*8+face*2;
        glow(u,0,9,10,'#22ffce9c');
        oval(u,0,3.3,sin(t*2.6)>.987 ? 1 : 5.7,'#adfff2');
        oval(sign*15,5,2.4,1.3,'#ffa576');
    }
    end();
    oval(0,-28,7,3,metal(),'#936829',1);
    at(0,-30,sin(t*3.1)*.13-face*.17);
    line([0,0, -1,-10], '#204a32', 3);
    leaf(-1,-6,-1.13,18,foliage[3],.44);
    leaf(0,-7,.74,15,foliage[1],.48);
    end(); end(); end(); end();
}

function tag(i, x, y, px, py) {
    const near = game.inReach(i), usable = !auto && game.ready(i);
    const charged = i === gate ? game.open() : lit(i);
    const color = usable ? cream : i === gate ? brass : colors[i][2];
    const size = Math.min(2.4, Math.max(1, .73/scale));
    let title = label(i);
    if (usable) {
        title = i !== gate ? 'Light' : !game.open() ? 'Open' : game.round() === game.rounds() ? 'Play again' : 'Enter';
        if (!matchMedia('(pointer: coarse)').matches) title = 'E · ' + title;
    }
    ctx.font = '600 17px system-ui, sans-serif';
    const half = ctx.measureText(title).width/2+17+(charged ? 10 : 0);
    const u = Math.max(half*size, Math.min(W-half*size, x));
    let v = y + (i === gate ? 76 : 45) + size*16;
    if (Math.abs(px-u) < half*size+40 && py > v-20-size*16 && py < v+86+size*16) {
        v = Math.max(0, y-88-size*16);
    }
    at(u, v, 0, size);
    box(-half, -16, half*2, 32, usable ? '#ffe4a3' : '#06252eea', 16, color, near ? 2 : 1.3);
    if (charged) line([-half+12,0, -half+16,4, -half+23,-5], usable ? ink : color, 2.5);
    ctx.fillStyle = usable ? ink : '#fff8df';
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText(title, charged ? 8 : 0, 0);
    end();
}
function effects(t) {
    for (let i = 0; i < 94; i++) {
        const x = ((i*837.5)%(W+200))-100+15*sin(t*.71+i*6);
        const y = ((i*471.2)%(H+170))-85+21*cos(t*.64+i*4);
        const strength = .5+.5*sin(t*(1.1+i%4*.3)+i*31.7);
        const size = (i%5 ? 2.7 : 6)*strength;
        if (size < .5) continue;
        glow(x, y, size*3, size*3, '#ffde6055');
        star(x, y, size, '#fff5a2');
    }
    if (game.open()) {
        const [u,v] = targets[gate];
        for (let k = 0; k < 70; k++) {
            const d = (t*.64+k/70)%1, a = k*2.4;
            star(u+150*d*cos(a), v-20+150*d*sin(a)-d*40, 7*sin(d*PI), k%2 ? cream : '#95ffcd');
        }
    }
}
function mapView(x, y) {
    box(-W*3,-H*3,W*7,H*7,'#021823df');
    terrace(0, 0, '#123b42', '#ffd688', 4);
    ctx.save(); ctx.clip();
    for (let i = 0; i < W; i+=64) line([i,0,i,H], '#fff0c51a', 1.25);
    for (let i = 0; i < H; i+=64) line([0,i,W,i], '#fff0c51a', 1.25);
    end();
    for (const bed of beds) box(...bed,'#377b69',8,'#89c2a8',2);
    ctx.font = `500 ${Math.max(23, Math.min(42, 12/scale))}px system-ui, sans-serif`;
    ctx.textAlign = 'center';
    for (const [i,[u,v]] of targets.entries()) {
        const hue = i === gate ? gold : colors[i];
        const done = i === gate ? game.open() : lit(i);
        ring(u,v,38,hue[2],done ? 7 : 2);
        if (done) line([u-16,v, u-4,v+12, u+16,v-14], hue[2], 6);
        else jewel(u,v,.7,hue);
        ctx.fillStyle = cream;
        ctx.fillText(label(i), Math.max(u,92), v+(i === gate ? -60 : 74));
    }
    ring(x,y,25,cream,3);
    oval(x,y,17,17,cream);
    ctx.fillStyle = cream;
    ctx.fillText('You', Math.min(W-48,Math.max(x,48)), y < 82 ? y+68 : y-40);
}
