/* Vyasa hex hive renderer (shared by the face, the desktop shell and the design references).
   VyasaHive.mount(canvas, {transparent: true, palette: {idle: [r,g,b], ...}, band: 'r,g,b'})
     -> { setState(name), setLevel(0..1), stop() }. palette/band recolour the states (e.g. the Horizon theme).
   Canvas is 680x680 logical. transparent: no background (sits on any surface). */
(function () {
  'use strict';
  window.VyasaHive = { mount: function (cv, opts) {
    opts = opts || {};
    var running = true;
    cv.width = 680; cv.height = 680;
  // ---------- hex hive face: raised hexagon prisms, data band, two satellite orbits ----------
  const TAU = Math.PI * 2, c = cv.getContext('2d');
  const W = 680, CX = 340, CY = 340, K = 2.2;
  const cells = [];
  for (let i = 1; i < 13; i++) {
    const ph = i / 13 * Math.PI, n = Math.max(4, Math.round(24 * Math.sin(ph)));
    for (let j = 0; j < n; j++) cells.push([j / n * TAU + (i % 2) * Math.PI / n, ph]);
  }
  const sph = (th, ph) => [Math.sin(ph) * Math.cos(th), Math.cos(ph), Math.sin(ph) * Math.sin(th)];
  function rot(p, ay, ax) {
    const [x, y, z] = p, cy = Math.cos(ay), sy = Math.sin(ay), x1 = x * cy + z * sy, z1 = -x * sy + z * cy;
    const cx = Math.cos(ax), sx = Math.sin(ax);
    return [x1, y * cx - z1 * sx, y * sx + z1 * cx];
  }
  const P = (p) => { const f = 900 / (900 - p[2] * .5); return [CX + p[0] * f, CY + p[1] * f, p[2]]; };
  function hexPath(x, y, s, r = Math.PI / 6) {
    c.beginPath();
    for (let k = 0; k < 6; k++) { const u = k / 6 * TAU + r; c.lineTo(x + Math.cos(u) * s, y + Math.sin(u) * s); }
    c.closePath();
  }

  // ---------- states (spec from the plan doc) ----------
  const STYLE = {
    idle:      { speed: .08, col: [60,255,150] },
    listening: { speed: .40, col: [60,255,150] },
    thinking:  { speed: .60, col: [60,255,150] },
    speaking:  { speed: .30, col: [60,255,150] },
    acting:    { speed: .35, col: [60,255,150] },
    confirm:   { speed: 0,   col: [255,176,32] },
    error:     { speed: .10, col: [255,77,77] },
    muted:     { speed: 0,   col: [107,114,128] },
  };
  if (opts.palette) for (const k in opts.palette) if (STYLE[k]) STYLE[k].col = opts.palette[k].slice(0, 3);
  let state = 'idle', target = STYLE.idle, speed = .08, col = STYLE.idle.col.slice(), level = 0, lvlTarget = 0;
  let angle = 0, errorAt = 0, last = performance.now();
  const lerp = (a, b, k) => a + (b - a) * k;

  function setState(s) {
    if (!STYLE[s]) return;
    state = s; target = STYLE[s];
    if (s === 'error') errorAt = performance.now();
  }

  function brightness(th, ph, t, front) {
    switch (state) {
      case 'idle': { const breath = Math.max(0, Math.sin((t % 6) / 6 * TAU - Math.PI / 2)) ** 3;
        return .14 + .4 * breath * (.5 + .5 * Math.sin(ph * 6 - t * 2)); }
      case 'listening': return .28 + level * 1.3 * front * (.6 + .4 * Math.sin(ph * 6 + th * 2 - t * 4));
      case 'thinking': { const band = (t * .6) % 1 * Math.PI; return .22 + .85 * Math.exp(-((ph - band) ** 2) * 40); }
      case 'speaking': { const d = Math.abs(ph - Math.PI / 2) + Math.abs(Math.sin(th / 2));
        return .28 + level * 1.4 * Math.max(0, Math.sin(d * 7 - t * 9)); }
      case 'acting': { const eq = Math.exp(-((ph - Math.PI / 2) ** 2) * 18);
        return .2 + .95 * eq * (Math.cos(th - t * 3) > .7 ? 1 : 0); }
      case 'confirm': { const p = t % 1.6;
        return .25 + .6 * (Math.exp(-((p - .2) ** 2) * 60) + Math.exp(-((p - .55) ** 2) * 60)); }
      case 'error': return .3 + .7 * Math.max(0, 1 - (performance.now() - errorAt) / 300);
      default: return .1;
    }
  }

  function draw(now) {
    const dt = Math.min(.05, (now - last) / 1000); last = now; const t = now / 1000;
    speed = lerp(speed, target.speed, .05);
    col = col.map((v, i) => lerp(v, target.col[i], .08));
    level = lerp(level, lvlTarget, lvlTarget > level ? .5 : .12);   // fast attack, slow release
    angle += speed * dt;
    if (state === 'error' && now - errorAt > 1400) setState('idle');
    const [r, g, b] = col.map(Math.round), C = `${r},${g},${b}`;
    const C2 = `${Math.min(255, r + 60)},${g},${Math.min(255, b + 40)}`;
    const tinted = state === 'confirm' || state === 'error' || state === 'muted';
    const BAND = tinted ? C2 : (opts.band || '80,230,255');
    const still = state === 'muted' || state === 'confirm';

    c.globalCompositeOperation = 'source-over';
    if (opts.transparent) c.clearRect(0, 0, W, W); else { c.fillStyle = '#04080a'; c.fillRect(0, 0, W, W); }
    c.globalCompositeOperation = 'lighter';

    // 1. raised hexagon prisms: outer face, inner face, and the six edges between them
    const R = 98 * K, R2 = 86 * K;
    for (const [th, ph] of cells) {
      const v = sph(th, ph), p = P(rot([v[0] * R, v[1] * R, v[2] * R], angle, .35));
      const q = P(rot([v[0] * R2, v[1] * R2, v[2] * R2], angle, .35)), zn = p[2] / R;
      if (zn < -.1) continue;
      const front = Math.max(0, zn), sz = 10 * K * (.35 + .65 * front), sz2 = sz * .9;
      const br = Math.min(1.2, brightness(th + angle, ph, t, front)) * (.25 + .75 * front);
      const A = [], B = [];
      for (let k = 0; k < 6; k++) {
        const u = k / 6 * TAU + Math.PI / 6;
        A.push([p[0] + Math.cos(u) * sz, p[1] + Math.sin(u) * sz]);
        B.push([q[0] + Math.cos(u) * sz2, q[1] + Math.sin(u) * sz2]);
      }
      c.lineWidth = 1;
      c.strokeStyle = `rgba(${C},${(br * .35 + .04).toFixed(3)})`;
      c.beginPath(); for (let k = 0; k < 6; k++) { c.moveTo(A[k][0], A[k][1]); c.lineTo(B[k][0], B[k][1]); } c.stroke();
      c.beginPath(); B.forEach(([x, y], k) => k ? c.lineTo(x, y) : c.moveTo(x, y)); c.closePath();
      c.strokeStyle = `rgba(${C},${(br * .25).toFixed(3)})`; c.stroke();
      c.beginPath(); A.forEach(([x, y], k) => k ? c.lineTo(x, y) : c.moveTo(x, y)); c.closePath();
      c.fillStyle = `rgba(${C},${(br * .4).toFixed(3)})`; c.fill();
      c.strokeStyle = `rgba(${C2},${(br * .95 + .06).toFixed(3)})`; c.lineWidth = 1.6; c.stroke();
      if (br > .6) { hexPath(p[0], p[1], sz * .45); c.strokeStyle = `rgba(220,255,235,${((br - .6) * 1.4).toFixed(3)})`; c.lineWidth = 1; c.stroke(); }
    }

    // 2. data band around the equator (races while acting, stops when muted or confirming)
    const bandSpeed = state === 'acting' ? 4 : still ? 0 : 1.8, blink = state === 'acting' ? 14 : 6;
    for (let i = 0; i < 72; i++) {
      const u = i / 72 * TAU + t * bandSpeed * .6, on = (i + Math.floor(t * blink)) % 5 === 0;
      const p = P(rot([Math.cos(u) * 112 * K, Math.sin(i * 1.7) * 3 * K, Math.sin(u) * 112 * K], 0, .35));
      const z = (p[2] / (112 * K) + 1) / 2, k = state === 'muted' ? .4 : .7 + .3 * level;
      c.fillStyle = `rgba(${BAND},${((on ? .9 : .22) * (.2 + .8 * z) * k).toFixed(2)})`;
      c.fillRect(p[0] - 5, p[1] - 2, 10, 4);
    }

    // 3. two satellite orbits with a hexagon node each
    for (const [rad, tilt, yaw, sp] of [[132, 1, .4, .9], [150, -.7, 1.1, -.6]]) {
      const RR = rad * K; let prev = null;
      for (let i = 0; i <= 120; i++) {
        const u = i / 120 * TAU, p = P(rot(rot([Math.cos(u) * RR, 0, Math.sin(u) * RR], yaw, tilt), angle * .3, .2));
        if (prev) { c.strokeStyle = `rgba(${C2},${(.08 + .4 * ((p[2] / RR + 1) / 2)).toFixed(2)})`; c.lineWidth = 1.2;
          c.beginPath(); c.moveTo(prev[0], prev[1]); c.lineTo(p[0], p[1]); c.stroke(); }
        prev = p;
      }
      const uu = still ? sp : t * sp, q = P(rot(rot([Math.cos(uu) * RR, 0, Math.sin(uu) * RR], yaw, tilt), angle * .3, .2));
      hexPath(q[0], q[1], (5 + level * 1.5) * K, t);
      c.fillStyle = `rgba(220,255,235,${state === 'muted' ? .3 : .85})`; c.fill();
    }

    // 4. rim (gap when muted) + dashed ring
    const rim = 300;
    c.strokeStyle = `rgba(${C},.35)`; c.lineWidth = 2;
    c.beginPath(); state === 'muted' ? c.arc(CX, CY, rim, .35, TAU - .35) : c.arc(CX, CY, rim, 0, TAU); c.stroke();
    c.setLineDash([4, 12]); c.beginPath(); c.arc(CX, CY, 318, angle * 3, angle * 3 + TAU); c.stroke(); c.setLineDash([]);
    if (running) requestAnimationFrame(draw);
  }
  requestAnimationFrame(draw);
    return { setState: setState, setLevel: function (v) { lvlTarget = Math.max(0, Math.min(1, v)); },
             stop: function () { running = false; } };
  } };
})();
