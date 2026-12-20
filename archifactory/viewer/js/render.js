'use strict';
// =============================================================================
// render.js — one canvas frame of the map, from the scene and the level of detail.
// WHAT : draw(app, now) paints districts, blocks (card, half-open, open), classes, members, code, tracks,
//        gares and buffer stops, and the highlighted chain with its step badges. It also fills app.fs (what
//        the frame drew: readable count, segments, diagonals, lit elements, text opacities) and app.alpha
//        (the opacity of each text / geometry layer of the block passage) — the proof hooks of the E2E tests.
// WHY  : the tests must measure what was DRAWN, not what the code intends: « ≤ 15 lisibles », « 0 diagonale »,
//        « opacités de texte ∈ {0,1} » are read from these counters, frame by frame.
// HOW  : walk the display tree; an open box draws its frame, its tracks, then its children; a closed one draws
//        its card. Text is only ever drawn at globalAlpha 1: a dimmed element (outside the lit chain) gets a
//        muted COLOUR, never a translucent text — fillText is instrumented to record every alpha it sees.
// =============================================================================
(function (AF) {
  const GOLD = '#ffd166', RED = '#ff5c5c', BG = '#1b1f24';
  // decisions (phase 3): violet, a diamond (chain steps are gold circles) — never confused with a chain
  const DECISION = '#c084fc', DGLYPH = { rename: '✎', move: '⇢', cut: '✂', note: '✱' };
  const FONT = '"Segoe UI", system-ui, sans-serif', MONO = 'Consolas, "Cascadia Mono", monospace';
  // include (generic C++ adapter): a compile-time dependency, green — not a grey that would read as a buffer stop
  const KIND = { topic: '#f0a43a', view: '#52aee8', packet: '#b991f5', call: '#ff6b6b', include: '#5fc98a' };
  const KORDER = ['topic', 'view', 'packet', 'call', 'include'];
  const QCOL = ['#e0a43a', '#5fb56f', '#4f9bd9', '#d0553d', '#9a72d6', '#2aa198', '#b8952f', '#6f8fd0', '#8a95a2', '#c76fa8'];
  const LABEL_CAP = 12;
  const LEVEL_OF = { root: 0, q: 1, m: 2, c: 3, b: 3 };
  const { DIRS } = AF.routing;

  // ---------- small helpers ----------
  const lerpHex = (a, b, t) => '#' + [1, 3, 5].map(i => Math.round(parseInt(a.substr(i, 2), 16) * (1 - t) + parseInt(b.substr(i, 2), 16) * t).toString(16).padStart(2, '0')).join('');
  const ink = (col, dim) => (dim ? lerpHex(col, '#2a3038', 0.6) : col);
  const fmt = v => String(v).replace(/\B(?=(\d{3})+(?!\d))/g, '\u202f');
  const shortName = n => n.kind === 'q' ? n.name : n.name.replace(/Module$/, '');
  const qColor = (scene, g) => QCOL[Math.max(0, scene.groups.filter(x => !x.solo).indexOf(g)) % QCOL.length];

  function init(app) {
    // Instrument text drawing: every fillText / strokeText records the alpha it is drawn with.
    const ctx = app.ctx, ft = ctx.fillText.bind(ctx), st = ctx.strokeText.bind(ctx);
    ctx.fillText = (...a) => { if (app.fs) app.fs.textAlpha.add(+ctx.globalAlpha.toFixed(3)); if (ctx.globalAlpha > 0) ft(...a); };
    ctx.strokeText = (...a) => { if (app.fs) app.fs.textAlpha.add(+ctx.globalAlpha.toFixed(3)); if (ctx.globalAlpha > 0) st(...a); };
  }

  function rr(ctx, x, y, w, h, r) { ctx.beginPath(); ctx.roundRect(x, y, w, h, Math.max(0, Math.min(r, w / 2, h / 2))); }
  function fit(ctx, t, maxW) {
    t = String(t); if (maxW <= 8) return '';
    if (ctx.measureText(t).width <= maxW) return t;
    let lo = 0, hi = t.length;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (ctx.measureText(t.slice(0, m) + '…').width <= maxW) lo = m; else hi = m - 1; }
    return t.slice(0, lo) + '…';
  }
  function wrap(ctx, t, maxW, maxL) {
    const words = String(t).split(/\s+/), out = []; let cur = '';
    if (maxL <= 0) return out;                     // no room: no line (a pushed line would overprint what follows)
    for (const w of words) { const c = cur ? cur + ' ' + w : w; if (ctx.measureText(c).width <= maxW) cur = c; else { if (cur) out.push(cur); cur = w; if (out.length >= maxL) break; } }
    if (cur && out.length < maxL) out.push(cur);
    if (out.length === maxL && words.join(' ').length > out.join(' ').length) out[maxL - 1] = fit(ctx, out[maxL - 1] + '…', maxW);
    return out;
  }
  function tag(ctx, x, y, text, col, dashed) {
    ctx.font = `600 10px ${FONT}`; const w = ctx.measureText(text).width + 10;
    rr(ctx, x, y, w, 15, 3); ctx.fillStyle = '#14181d'; ctx.fill(); ctx.setLineDash(dashed ? [3, 2] : []); ctx.strokeStyle = col; ctx.lineWidth = 1; ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = col; ctx.fillText(text, x + 5, y + 11); return w;
  }

  // ---------- what is lit (a chain, one of its steps, or a selected track / gare) ----------
  function litState(app) {
    const S = app.sel, scene = app.scene;
    if (S.pick && S.pick.flows) return { flows: new Set(S.pick.flows.map(f => f.id)), nodes: null, ports: new Set(), anchors: [] };
    const ch = S.chain && scene.chains.find(c => c.id === S.chain);
    if (!ch) return null;
    const out = { flows: new Set(), nodes: new Set(), ports: new Set(), anchors: [] };
    const mark = n => AF.model.dpath(n).forEach(x => out.nodes.add(x.id));
    for (const st of ch.steps) {
      if (S.step && S.step !== st.n) continue;
      for (const a of st.anchors) {
        a.nodes.forEach(mark);
        a.flows.forEach(f => { out.flows.add(f.id); mark(f.ma); mark(f.mb); });
        a.ports.forEach(p => out.ports.add(p.id));
        out.anchors.push({ step: st.n, a });
      }
    }
    return out;
  }

  // ---------- frame ----------
  function draw(app, now) {
    AF.budget.computeLOD(app, now);
    const ctx = app.ctx;
    app.alpha = new Map();
    app.fs = { readable: 0, cards: 0, titles: 0, code: 0, labels: 0, pills: 0, segs: 0, diag: 0, runs: 0, level: 0, lit: 0, codeAbsent: false, names: [], textAlpha: new Set(),
      // segments drawn per carrier kind, with the colour used: lets a test prove a red call train is ON SCREEN
      kinds: { topic: 0, view: 0, packet: 0, call: 0, include: 0 }, colors: KIND, decisionMarks: 0, cutRuns: 0 };
    app.hits = []; app.drawn = new Map();
    ctx.setTransform(app.dpr, 0, 0, app.dpr, 0, 0);
    ctx.fillStyle = BG; ctx.fillRect(0, 0, app.VW, app.VH);
    const lit = litState(app), stations = [];
    drawLattice(app, app.scene.root, '#222830');
    walk(app, app.scene.root, lit, stations);
    drawStations(app, stations, lit);
    drawStationLabels(app, stations, lit);
    if (lit) drawBadges(app, lit);
    drawDecisionMarks(app);
    app.fs.textAlpha = [...app.fs.textAlpha];
  }

  function count(app, kind, n) { app.fs.readable++; app.fs[kind]++; app.fs.names.push(n.name); }
  function isDim(lit, n) { return !!(lit && lit.nodes && !lit.nodes.has(n.id) && n.kind !== 'b'); }
  function isLit(lit, n) { return !!(lit && lit.nodes && lit.nodes.has(n.id)); }

  function walk(app, n, lit, stations) {
    const { scene } = app, L = app.lod;
    if (n !== scene.root && !app.visible(n.r, 4)) return;
    app.drawn.set(n.id, app.toScreen(n.r));
    const dim = isDim(lit, n);
    if (n.kind === 'm' && n.tShow > 0 && n.tShow < 1) { drawBlock(app, n, dim, lit, stations); return; }
    if (L.open.has(n)) {
      if (n !== scene.root && !n.solo) drawFrame(app, n, dim, lit);
      if (n.kind === 'm') AF.routing.ensureInterior(scene, n);
      if (n.route) drawRoute(app, n, lit);
      if (n.kind === 'root') { for (const g of n.children) if (!g.solo) stations.push(...g.stations.map(st => ({ st, P: n }))); }
      else if (n.kind === 'q') for (const m of n.children) stations.push(...m.stations.map(st => ({ st, P: n })));
      for (const k of n.kids) walk(app, k, lit, stations);
      if (!n.solo) app.fs.level = Math.max(app.fs.level, LEVEL_OF[n.kind]);
    } else if (L.code.has(n)) { drawCode(app, n, lit); app.fs.level = 4; }
    else drawCard(app, n, dim, lit);
  }

  function drawLattice(app, P, col) {
    // The street grid of an open container, drawn when its step is wide enough to be seen: Factorio's floor.
    const ctx = app.ctx, step = AF.layout.STEP[P.kind], s = step * app.view.s;
    if (s < 9) return;
    const sr = P.kind === 'root' ? { x: 0, y: 0, w: app.VW, h: app.VH } : app.toScreen(P.r);
    const cx0 = Math.max(0, sr.x), cy0 = Math.max(0, sr.y), cx1 = Math.min(app.VW, sr.x + sr.w), cy1 = Math.min(app.VH, sr.y + sr.h);
    if (cx1 <= cx0 || cy1 <= cy0) return;
    ctx.save(); ctx.beginPath(); ctx.rect(cx0, cy0, cx1 - cx0, cy1 - cy0); ctx.clip();
    ctx.strokeStyle = col; ctx.lineWidth = 1; ctx.beginPath();
    const ox = P.kind === 'root' ? 0 : P.r.x, oy = P.kind === 'root' ? 0 : P.r.y, v = app.view;
    const k0 = Math.floor((-v.tx / v.s - ox) / step), k1 = Math.ceil(((app.VW - v.tx) / v.s - ox) / step);
    for (let k = k0; k <= k1; k++) { const x = Math.round(app.sx(ox + k * step)) + .5; ctx.moveTo(x, cy0); ctx.lineTo(x, cy1); }
    const j0 = Math.floor((-v.ty / v.s - oy) / step), j1 = Math.ceil(((app.VH - v.ty) / v.s - oy) / step);
    for (let j = j0; j <= j1; j++) { const y = Math.round(app.sy(oy + j * step)) + .5; ctx.moveTo(cx0, y); ctx.lineTo(cx1, y); }
    ctx.stroke(); ctx.restore();
  }

  // ---------- open boxes ----------
  function drawFrame(app, n, dim, lit) {
    const ctx = app.ctx, sr = app.toScreen(n.r), on = isLit(lit, n);
    if (on) app.fs.lit++;
    if (n.kind === 'q') {
      const col = qColor(app.scene, n);
      ctx.globalAlpha = dim ? 0.45 : 1;
      rr(ctx, sr.x, sr.y, sr.w, sr.h, 6); ctx.fillStyle = '#1e2329'; ctx.fill();
      drawLattice(app, n, '#262d35');
      rr(ctx, sr.x, sr.y, sr.w, sr.h, 6); ctx.lineWidth = on ? 3.5 : 2.5; ctx.strokeStyle = on ? GOLD : col; ctx.setLineDash([10, 5]); ctx.stroke(); ctx.setLineDash([]);
      ctx.globalAlpha = 1;
      const hh = AF.layout.Q_HEAD * app.view.s * 0.7;
      if (app.hit({ x: sr.x, y: sr.y, w: sr.w, h: hh })) {
        // sticky title: the room is what is left of the frame right of the (possibly clamped) text start
        const tx = Math.max(sr.x + 14, 14), ty = Math.max(sr.y + 24, 62), tw = sr.x + sr.w - 14 - tx;
        ctx.fillStyle = ink(col, dim); ctx.font = `700 16px ${FONT}`;
        const title = fit(ctx, 'QUARTIER ' + n.name, tw);
        ctx.fillText(title, tx, ty);
        const w = ctx.measureText(title).width;
        if (tw - w > 110) statusTag(ctx, n, tx + w + 10, ty - 12);
        if (n.district.summary) { ctx.font = `12px ${FONT}`; ctx.fillStyle = ink('#9aa4ae', dim); ctx.fillText(fit(ctx, n.district.summary, tw - 12), tx, ty + 17); }
        count(app, 'titles', n);
      }
      app.hits.push({ t: 'frame', n, x: sr.x, y: sr.y, w: sr.w, h: Math.max(40, hh) });
    } else if (n.kind === 'm') {
      ctx.globalAlpha = dim ? 0.45 : 1;
      rr(ctx, sr.x, sr.y, sr.w, sr.h, 4); ctx.fillStyle = '#20262d'; ctx.fill();
      drawLattice(app, n, '#272e36');
      ctx.lineWidth = 3; ctx.strokeStyle = on ? GOLD : '#6b7887'; rr(ctx, sr.x, sr.y, sr.w, sr.h, 4); ctx.stroke();
      const hh = AF.layout.M_HEAD * app.view.s;
      ctx.fillStyle = '#2c343d'; ctx.fillRect(sr.x + 1.5, sr.y + 1.5, sr.w - 3, hh);
      ctx.globalAlpha = 1;
      if (blockTitle(app, n, sr, dim)) count(app, 'titles', n);
      app.hits.push({ t: 'frame', n, x: sr.x, y: sr.y, w: sr.w, h: Math.max(30, hh) });
      app.alpha.set(n.id, { t: 1, card: 0, title: 1 });
    } else {                                        // open class (members) or open bucket
      const isC = n.kind === 'c', hh = n.r.h * 0.28 * app.view.s;
      if (isC) app.alpha.set(n.id, { box: 1, name: 1, det: 1 });
      ctx.globalAlpha = dim ? 0.45 : 1;
      rr(ctx, sr.x, sr.y, sr.w, sr.h, 4); ctx.fillStyle = isC ? '#f4f1e8' : '#e9e4d6'; ctx.fill();
      ctx.lineWidth = on ? 3 : 1.2; ctx.strokeStyle = on ? GOLD : '#8a8370'; if (isC && n.unit.attachment === 'deduced') ctx.setLineDash([6, 3]); ctx.stroke(); ctx.setLineDash([]);
      ctx.fillStyle = isC ? '#e6dfcb' : '#ddd5c0'; ctx.fillRect(sr.x + 1, sr.y + 1, sr.w - 2, hh - 1);
      ctx.globalAlpha = 1;
      if (app.hit({ x: sr.x, y: sr.y, w: sr.w, h: hh })) {
        // the title sticks to the screen edge when the frame starts off-screen: its width is what is LEFT of
        // the frame from there, else it would run over the neighbouring frame
        const tx = Math.max(sr.x + 10, 10), ty = Math.max(sr.y + 20, 62), tw = sr.x + sr.w - 10 - tx;
        ctx.font = `700 15px ${FONT}`; ctx.fillStyle = ink('#111111', dim);
        ctx.fillText(fit(ctx, isC ? n.name : `${n.owner.name} · ${n.name}`, tw), tx, ty);
        ctx.font = `11px ${MONO}`; ctx.fillStyle = ink('#6b6555', dim);
        ctx.fillText(fit(ctx, isC ? `«${n.unit.stereotype || n.unit.kind}» ${n.unit.origin.file}${n.unit.attachment === 'deduced' ? ' · ≈ rattachement déduit' : ''}`
          : `${n.items.length} ${n.of === 'c' ? 'classes' : 'membres'} regroupés par ordre alphabétique`, tw), tx, ty + 16);
        count(app, 'titles', n);
      }
      app.hits.push({ t: 'frame', n, x: sr.x, y: sr.y, w: sr.w, h: Math.max(24, hh) });
    }
  }
  function statusTag(ctx, n, x, y) {
    const d = n.district;
    return d.status === 'validated' ? tag(ctx, x, y, '✓ validé', '#7ee2a8', false) : tag(ctx, x, y, `✦ proposé (${d.author})`, '#c9a8ff', true);
  }
  // The open block's title band text. Returns true when drawn (it then counts as one readable title).
  function blockTitle(app, n, sr, dim) {
    const ctx = app.ctx, hh = AF.layout.M_HEAD * app.view.s;
    if (!app.hit({ x: sr.x, y: sr.y, w: sr.w, h: hh })) return false;
    // sticky title: its room ends at the frame's right edge, not one frame-width after the clamped start
    const tx = Math.max(sr.x + 12, 12), ty = Math.max(sr.y + Math.min(hh, 44) / 2 + 6, 62), tw = sr.x + sr.w - 12 - tx;
    ctx.font = `700 15px ${FONT}`; ctx.fillStyle = ink('#ffffff', dim);
    const title = fit(ctx, 'BLOC ' + n.name, tw);
    ctx.fillText(title, tx, ty);
    const w = ctx.measureText(title).width;
    ctx.font = `11.5px ${FONT}`; ctx.fillStyle = ink('#9aa4ae', dim);
    ctx.fillText(fit(ctx, `UML : ${n.children.length} classes · ${n.ports.length} ports · ${n.stations.length} gares`, tw - w - 14), tx + w + 14, ty);
    return true;
  }

  // ---------- board 8: a block half-way between its card and its UML ----------
  function drawBlock(app, n, dim, lit, stations) {
    const ctx = app.ctx, ph = AF.budget.phases(n), sr = app.toScreen(n.r), base = dim ? 0.4 : 1, on = isLit(lit, n);
    app.alpha.set(n.id, { t: n.tShow, card: ph.card, title: ph.titleTxt });
    ctx.globalAlpha = base;
    rr(ctx, sr.x, sr.y, sr.w, sr.h, 4); ctx.fillStyle = lerpHex('#272e36', '#20262d', ph.title); ctx.fill();
    const hh = AF.layout.M_HEAD * app.view.s;
    if (ph.title > 0) { ctx.globalAlpha = base * ph.title; ctx.fillStyle = '#2c343d'; ctx.fillRect(sr.x + 1.5, sr.y + 1.5, sr.w - 3, hh); }
    ctx.globalAlpha = 1;
    AF.routing.ensureInterior(app.scene, n);
    drawRoute(app, n, lit, ph);
    for (const k of n.kids) if (app.visible(k.r, 4)) { app.drawn.set(k.id, app.toScreen(k.r)); drawCard(app, k, isDim(lit, k), lit, ph); }
    // the border thickens from the card's 2 px to the open block's 3 px: the outline never blinks
    ctx.globalAlpha = base; ctx.lineWidth = 2 + ph.title; ctx.strokeStyle = on ? GOLD : '#6b7887'; rr(ctx, sr.x, sr.y, sr.w, sr.h, 4); ctx.stroke();
    ctx.globalAlpha = 1;
    if (on) app.fs.lit++;
    if (ph.card) { blockCardText(app, n, sr, dim); count(app, 'cards', n); }
    if (ph.titleTxt && blockTitle(app, n, sr, dim)) count(app, 'titles', n);
    app.hits.push(ph.title < 0.5 ? { t: 'card', n, x: sr.x, y: sr.y, w: sr.w, h: sr.h } : { t: 'frame', n, x: sr.x, y: sr.y, w: sr.w, h: Math.max(30, hh) });
    if (ph.title >= 0.5) app.fs.level = Math.max(app.fs.level, 2);
  }

  // ---------- tracks ----------
  const runWidth = (app, n, s) => Math.max(2, Math.min(3 + 2.4 * Math.sqrt(n), s * app.view.s * 0.8, 22));
  function drawRoute(app, P, lit, ph) {
    const ctx = app.ctx, R = P.route, s = R.s, sx = app.sx, sy = app.sy;
    for (const u of R.uml) {
      if (ph && ph.uml <= 0) break;
      const top = u.it.rel[0], dashed = top.kind === 'call' || top.kind === 'uses';
      ctx.strokeStyle = dashed ? '#9aa4ae' : '#c9d1d9'; ctx.lineWidth = 1.4; ctx.setLineDash(dashed ? [5, 3] : []);
      ctx.globalAlpha = (lit ? 0.3 : 1) * (ph ? ph.uml : 1);
      ctx.beginPath(); u.pts.forEach((p, i) => (i ? ctx.lineTo(sx(p.x), sy(p.y)) : ctx.moveTo(sx(p.x), sy(p.y)))); ctx.stroke(); ctx.setLineDash([]);
      for (let i = 0; i + 1 < u.pts.length; i++) { app.fs.segs++; if (u.pts[i].x !== u.pts[i + 1].x && u.pts[i].y !== u.pts[i + 1].y) app.fs.diag++; }
      const a = u.pts[0], b = u.pts[1], e = u.pts[u.pts.length - 1], f = u.pts[u.pts.length - 2];
      if (b && (top.kind === 'own' || top.kind === 'agg')) diamond(ctx, sx(a.x), sy(a.y), sx(b.x) - sx(a.x), sy(b.y) - sy(a.y), top.kind === 'own');
      else if (f) arrowHead(ctx, sx(e.x), sy(e.y), sx(e.x) - sx(f.x), sy(e.y) - sy(f.y), top.kind === 'inh');
      ctx.globalAlpha = 1;
      app.hits.push({ t: 'uml', P, u, pts: u.pts.map(p => ({ x: sx(p.x), y: sy(p.y) })), w: 6 });
    }
    // board 8: while the block opens, a run is drawn up to the distance its trains have "grown" from the gare
    const G = ph && ph.grow < 1 ? ph.grow * R.maxG : Infinity;
    for (const r of R.runs) {
      let wx1 = r.x1, wy1 = r.y1, wx2 = r.x2, wy2 = r.y2;
      if (G !== Infinity) {
        if (!(r.g0 < G)) continue;
        const Lr = r.g1 - r.g0, k = Lr > 0 ? Math.min(1, (G - r.g0) / Lr) : 1;
        const [nx, ny, fx, fy] = r.nearFirst ? [r.x1, r.y1, r.x2, r.y2] : [r.x2, r.y2, r.x1, r.y1];
        wx1 = nx; wy1 = ny; wx2 = nx + (fx - nx) * k; wy2 = ny + (fy - ny) * k;
      }
      const x1 = sx(wx1), y1 = sy(wy1), x2 = sx(wx2), y2 = sy(wy2);
      if (Math.max(x1, x2) < -30 || Math.min(x1, x2) > app.VW + 30 || Math.max(y1, y2) < -30 || Math.min(y1, y2) > app.VH + 30) continue;
      app.fs.runs++; app.fs.segs++; if (wx1 !== wx2 && wy1 !== wy2) app.fs.diag++;
      const n = r.flows.length, w = runWidth(app, n, s), horiz = r.y1 === r.y2;
      const on = lit && r.flows.some(f => lit.flows.has(f.id));
      ctx.globalAlpha = lit && !on ? 0.22 : 1;
      ctx.lineCap = 'round'; ctx.strokeStyle = '#0b0d10'; ctx.lineWidth = w + 2;
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      const kinds = KORDER.filter(k => r.flows.some(f => f.kind === k)), K = kinds.length, gap = Math.min(3.2, (w - 1) / (K + 0.5));
      kinds.forEach((k, i) => {
        const off = (i - (K - 1) / 2) * gap, dx = horiz ? 0 : off, dy = horiz ? off : 0;
        app.fs.kinds[k]++;
        ctx.strokeStyle = KIND[k]; ctx.lineWidth = Math.max(1.2, Math.min(2.4, gap * 0.75));
        ctx.beginPath(); ctx.moveTo(x1 + dx, y1 + dy); ctx.lineTo(x2 + dx, y2 + dy); ctx.stroke();
      });
      if (app.scene.cutFlows.size && r.flows.some(f => app.scene.cutFlows.has(f.id))) {
        // a decision wants this train cut: violet ties across the track (the train still runs: the code says so)
        app.fs.cutRuns++;
        ctx.strokeStyle = DECISION; ctx.lineWidth = Math.max(3, w * 0.6); ctx.setLineDash([2, 6]);
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke(); ctx.setLineDash([]);
      }
      if (on) {                                     // the lit trains: a gold strand, wagons as dashes
        app.fs.lit++;
        ctx.strokeStyle = GOLD; ctx.lineWidth = 3; ctx.shadowColor = 'rgba(255,209,102,.8)'; ctx.shadowBlur = 6;
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke(); ctx.shadowBlur = 0;
        ctx.strokeStyle = BG; ctx.lineWidth = 2; ctx.setLineDash([3, 13]);
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke(); ctx.setLineDash([]);
      }
      ctx.lineCap = 'butt'; ctx.globalAlpha = 1;
      app.hits.push({ t: 'run', P, r, pts: [{ x: x1, y: y1 }, { x: x2, y: y2 }], w: Math.max(7, w / 2 + 2) });
      const len = Math.abs(x2 - x1) + Math.abs(y2 - y1);
      if (n >= 2 && len >= 54 && (!ph || ph.pill > 0)) {
        app.fs.pills++;
        const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
        ctx.beginPath(); ctx.arc(mx, my, 9, 0, 7); ctx.fillStyle = '#0b0d10'; ctx.fill(); ctx.strokeStyle = on ? GOLD : '#6b7682'; ctx.lineWidth = 1.2; ctx.stroke();
        ctx.fillStyle = lit && !on ? '#6b7682' : '#ffffff'; ctx.font = `700 10px ${MONO}`; ctx.textAlign = 'center'; ctx.fillText(String(n), mx, my + 3.5); ctx.textAlign = 'left';
      }
    }
  }
  function diamond(ctx, x, y, dx, dy, filled) {
    const L = Math.hypot(dx, dy) || 1, ux = dx / L, uy = dy / L, k = 6;
    ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + ux * k - uy * 4, y + uy * k + ux * 4); ctx.lineTo(x + ux * 2 * k, y + uy * 2 * k); ctx.lineTo(x + ux * k + uy * 4, y + uy * k - ux * 4); ctx.closePath();
    ctx.fillStyle = filled ? '#c9d1d9' : '#20262d'; ctx.fill(); ctx.strokeStyle = '#c9d1d9'; ctx.lineWidth = 1.2; ctx.stroke();
  }
  function arrowHead(ctx, x, y, dx, dy, tri) {
    const L = Math.hypot(dx, dy) || 1, ux = dx / L, uy = dy / L, k = tri ? 10 : 8;
    ctx.beginPath(); ctx.moveTo(x - ux * k - uy * 5, y - uy * k + ux * 5); ctx.lineTo(x, y); ctx.lineTo(x - ux * k + uy * 5, y - uy * k - ux * 5);
    if (tri) { ctx.closePath(); ctx.fillStyle = '#20262d'; ctx.fill(); }
    ctx.strokeStyle = '#c9d1d9'; ctx.lineWidth = 1.3; ctx.stroke();
  }

  // ---------- gares and buffer stops ----------
  const stColor = st => st.butoir ? '#9aa4ae' : KIND[KORDER.find(k => st.flows.some(f => f.kind === k))];
  const stLit = (lit, st) => !!lit && (st.flows.some(f => lit.flows.has(f.id)) || [...st.ports].some(p => lit.ports.has(p.id)));
  function drawStations(app, list, lit) {
    const ctx = app.ctx;
    for (const { st, P } of list) {
      if (!st.pos || !app.visible(st.X.r, 10)) continue;
      const x = app.sx(st.pos.x), y = app.sy(st.pos.y), g = Math.max(4.5, Math.min(AF.layout.STEP[P.kind] * app.view.s * 0.32, 7));
      if (x < -10 || y < -10 || x > app.VW + 10 || y > app.VH + 10) continue;
      const on = stLit(lit, st), col = on ? GOLD : stColor(st);
      if (on) app.fs.lit++;
      ctx.globalAlpha = lit && !on ? 0.3 : 1;
      if (st.butoir) {
        // a short stub leaving the block, ended by a bar: the track goes on off the map
        const d = DIRS[st.out], L = g * 2.2;
        ctx.strokeStyle = col; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + d[0] * L, y + d[1] * L); ctx.stroke();
        ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(x + d[0] * L - d[1] * g, y + d[1] * L - d[0] * g); ctx.lineTo(x + d[0] * L + d[1] * g, y + d[1] * L + d[0] * g); ctx.stroke();
      } else {
        ctx.fillStyle = st.out && !st.in ? col : '#14181d'; ctx.fillRect(x - g, y - g, 2 * g, 2 * g);
        if (st.out && st.in) { ctx.fillStyle = col; ctx.beginPath(); ctx.moveTo(x - g, y + g); ctx.lineTo(x + g, y - g); ctx.lineTo(x + g, y + g); ctx.closePath(); ctx.fill(); }
        ctx.strokeStyle = col; ctx.lineWidth = 2; ctx.strokeRect(x - g, y - g, 2 * g, 2 * g);
      }
      ctx.globalAlpha = 1;
      app.hits.push({ t: 'st', st, x: x - g - 3, y: y - g - 3, w: 2 * g + 6, h: 2 * g + 6 });
    }
  }
  function drawStationLabels(app, list, lit) {
    // Labels are aggregated like the rest: biggest boxes first, LABEL_CAP at most; a closed block says where its
    // tracks go by the tracks themselves (names on click). A half-open block names its gares with its title.
    const ctx = app.ctx;
    const labA = X => X.kind === 'm' && X.tShow > 0 && X.tShow < 1 ? AF.budget.phases(X).titleTxt : app.lod.open.has(X) ? 1 : 0;
    const cand = list.filter(({ st }) => st.pos && labA(st.X) > 0 && app.visible(st.X.r))
      .map(o => { const r = app.toScreen(o.st.X.r); return { ...o, sc: r.w * r.h * 4 + (stLit(lit, o.st) ? 1e9 : 0) }; })
      .sort((a, b) => b.sc - a.sc).slice(0, LABEL_CAP);
    ctx.font = `10.5px ${MONO}`;
    for (const { st } of cand) {
      const x = app.sx(st.pos.x), y = app.sy(st.pos.y);
      if (x < 0 || y < 0 || x > app.VW || y > app.VH) continue;
      const arrow = st.butoir ? '⊣' : st.out && st.in ? '⇄' : st.out ? '▸' : '◂';
      const txt = st.butoir ? `${arrow} ${st.ports.size} port${st.ports.size > 1 ? 's' : ''} hors carte` : `${arrow} ${shortName(st.partner)} ${st.flows.length}`;
      const d = DIRS[st.out], w = ctx.measureText(txt).width;
      let lx = x - d[0] * 11, ly = y - d[1] * 11;
      if (d[0] > 0) lx -= w;
      if (d[0] === 0) lx = x - w / 2;
      ly += d[1] !== 0 ? (d[1] < 0 ? 12 : -4) : 4;
      if (st.side === 'N') ly = app.sy(st.X.r.y + (st.X.kind === 'q' ? AF.layout.Q_HEAD : AF.layout.M_HEAD)) + 13;
      // a label landing on a child card would garble that card's own text: the gare keeps its square instead
      const lr = { x: lx - 2, y: ly - 11, w: w + 4, h: 14 };
      const kids = st.X.kind === 'm' ? st.X.kids : st.X.children;
      if (kids.some(k => { const s = app.toScreen(k.r); return lr.x < s.x + s.w && s.x < lr.x + lr.w && lr.y < s.y + s.h && s.y < lr.y + lr.h; })) continue;
      ctx.lineWidth = 3; ctx.strokeStyle = BG; ctx.strokeText(txt, lx, ly);
      ctx.fillStyle = stLit(lit, st) ? GOLD : lit ? '#6b7682' : '#c9d1d9'; ctx.fillText(txt, lx, ly);
      app.fs.labels++;
    }
  }

  // ---------- cards ----------
  function blockCardText(app, n, sr, dim) {
    const ctx = app.ctx, pad = 12, maxW = sr.w - 2 * pad;
    let y = sr.y + 20;
    ctx.font = `600 10px ${FONT}`; ctx.fillStyle = ink('#8b949e', dim); ctx.fillText('BLOC', sr.x + pad, y);
    y += 19; ctx.font = `700 15px ${FONT}`; ctx.fillStyle = ink('#ffffff', dim); ctx.fillText(fit(ctx, n.name, maxW), sr.x + pad, y);
    const mt = n.unit.metrics || {};
    const facts = [mt.loc != null ? `${fmt(mt.loc)} lignes` : null, mt.files != null ? `${mt.files} fich.` : null, `${n.children.length} classes`, `${n.stations.filter(s => !s.butoir).length} gares`].filter(Boolean).join(' · ');
    ctx.font = `11px ${FONT}`; ctx.fillStyle = ink('#9aa4ae', dim); ctx.fillText(fit(ctx, facts, maxW), sr.x + pad, y + 16);
    const lines = Math.floor((sr.h - (y + 26 - sr.y) - 8) / 14);
    if (lines > 0 && n.unit.doc) { ctx.font = `italic 11.5px ${FONT}`; ctx.fillStyle = ink('#c4cbd3', dim); wrap(ctx, '« ' + n.unit.doc + ' »', maxW, Math.min(lines, 4)).forEach((l, i) => ctx.fillText(l, sr.x + pad, y + 34 + i * 14)); }
  }

  // ph: the phases of the block this class is emerging in; null = fully there.
  function drawCard(app, n, dim, lit, ph) {
    const ctx = app.ctx, sr = app.toScreen(n.r);
    if (!app.hit(sr)) return;
    const base = dim ? 0.35 : 1, on = isLit(lit, n);
    if (on) app.fs.lit++;
    if (!ph || ph.name >= 0.5) count(app, 'cards', n);     // a class still emerging (name not readable) is not counted
    app.hits.push({ t: 'card', n, x: sr.x, y: sr.y, w: sr.w, h: sr.h });
    const pad = 12, maxW = sr.w - 2 * pad, scene = app.scene;
    ctx.globalAlpha = base;
    if (n.kind === 'q') {
      const col = qColor(scene, n);
      rr(ctx, sr.x, sr.y, sr.w, sr.h, 6); ctx.fillStyle = '#232931'; ctx.fill();
      ctx.lineWidth = on ? 3 : 2; ctx.strokeStyle = on ? GOLD : col; ctx.setLineDash([10, 5]); ctx.stroke(); ctx.setLineDash([]);
      ctx.fillStyle = col; ctx.fillRect(sr.x, sr.y + 6, 5, sr.h - 12);
      ctx.globalAlpha = 1;
      let y = sr.y + 22;
      ctx.font = `600 10px ${FONT}`; ctx.fillStyle = ink(col, dim); ctx.fillText('QUARTIER', sr.x + pad + 4, y);
      statusTag(ctx, n, sr.x + pad + 66, y - 11);
      y += 22; ctx.font = `700 18px ${FONT}`; ctx.fillStyle = ink('#ffffff', dim); ctx.fillText(fit(ctx, n.name, maxW), sr.x + pad + 4, y);
      ctx.font = `12px ${FONT}`; ctx.fillStyle = ink('#b4bcc6', dim);
      if (n.district.summary) wrap(ctx, n.district.summary, maxW - 4, 2).forEach((l, i) => { if (y + 20 + i * 15 < sr.y + sr.h - 28) ctx.fillText(l, sr.x + pad + 4, y + 20 + i * 15); });
      ctx.fillStyle = ink('#9aa4ae', dim); ctx.font = `11.5px ${FONT}`;
      // the block list only takes the lines left above the footer (a short card shows none rather than overprint)
      const blocL = Math.max(0, Math.min(3, Math.floor((sr.y + sr.h - 30 - (y + 58)) / 15)));
      wrap(ctx, 'Blocs : ' + n.children.map(shortName).join(' · '), maxW - 4, blocL).forEach((l, i) => ctx.fillText(l, sr.x + pad + 4, y + 58 + i * 15));
      const nc = n.children.reduce((a, m) => a + m.children.length, 0), loc = n.children.reduce((a, m) => a + ((m.unit.metrics || {}).loc || 0), 0);
      ctx.fillStyle = ink('#7c8794', dim);
      ctx.fillText(fit(ctx, `${n.children.length} blocs · ${nc} classes${loc ? ` · ${fmt(loc)} lignes` : ''} · ${n.stations.length} portes`, maxW), sr.x + pad + 4, sr.y + sr.h - 12);
    } else if (n.kind === 'm') {
      app.alpha.set(n.id, { t: 0, card: 1, title: 0 });
      rr(ctx, sr.x, sr.y, sr.w, sr.h, 4); ctx.fillStyle = '#272e36'; ctx.fill();
      ctx.lineWidth = on ? 3 : 2; ctx.strokeStyle = on ? GOLD : '#6b7887'; ctx.stroke();
      ctx.globalAlpha = 1;
      blockCardText(app, n, sr, dim);
    } else if (n.kind === 'c') {
      // three layers while the block opens: silhouette (geometry, continuous), name and contents (text, 0/1)
      const A = ph || { box: 1, name: 1, det: 1 };
      app.alpha.set(n.id, { box: A.box, name: A.name, det: A.det });
      ctx.globalAlpha = base * A.box;
      rr(ctx, sr.x, sr.y, sr.w, sr.h, 4); ctx.fillStyle = n.fn ? '#eef3ea' : '#f4f1e8'; ctx.fill();
      ctx.lineWidth = on ? 3 : 1.2; ctx.strokeStyle = on ? GOLD : '#8a8370';
      if (n.unit.attachment === 'deduced') ctx.setLineDash([6, 3]);
      ctx.stroke(); ctx.setLineDash([]);
      const hh = Math.min(36, sr.h * 0.45);
      ctx.fillStyle = '#e6dfcb'; ctx.fillRect(sr.x + 1, sr.y + 1, sr.w - 2, hh);
      ctx.globalAlpha = 1;
      if (A.name) { ctx.font = `700 13px ${FONT}`; ctx.fillStyle = ink('#111111', dim); ctx.fillText(fit(ctx, n.name + (n.fn ? '()' : ''), maxW), sr.x + pad, sr.y + 17); }
      if (!A.det) return;
      const u = n.unit;
      ctx.font = `10px ${MONO}`; ctx.fillStyle = ink('#6b6555', dim);
      ctx.fillText(fit(ctx, `«${n.fn ? 'function' : u.stereotype || 'class'}» ${u.origin.file}`, maxW), sr.x + pad, sr.y + 30);
      let y = sr.y + hh + 15;
      const nm = n.children.filter(x => x.unit.memberKind === 'method').length, nf = n.children.length - nm;
      ctx.font = `11px ${FONT}`; ctx.fillStyle = ink('#333333', dim);
      if (y < sr.y + sr.h - 4) ctx.fillText(fit(ctx, n.fn ? (u.signature || '') : `${nm} méthodes · ${nf} champs`, maxW), sr.x + pad, y);
      if (u.attachment === 'deduced' && y + 14 < sr.y + sr.h - 4) { ctx.fillStyle = ink('#a06a2a', dim); ctx.fillText(fit(ctx, '≈ rattachement déduit', maxW), sr.x + pad, y + 14); y += 14; }
      const room = Math.floor((sr.y + sr.h - 6 - (y + 14)) / 13);
      if (room > 0) {
        ctx.font = `10.5px ${MONO}`;
        n.kids.slice(0, room).forEach((k, i) => {
          ctx.fillStyle = ink(isLit(lit, k) ? '#a35a00' : '#444444', dim);
          ctx.fillText(fit(ctx, k.kind === 'b' ? `… ${k.items.length} : ${k.name}` : k.name + (k.unit.memberKind === 'method' ? '()' : ''), maxW), sr.x + pad, y + 15 + i * 13);
        });
      }
    } else if (n.kind === 'b') {
      const A = ph || { box: 1, name: 1 };
      ctx.globalAlpha = base * A.box;
      rr(ctx, sr.x, sr.y, sr.w, sr.h, 3); ctx.fillStyle = '#e9e4d6'; ctx.fill(); ctx.strokeStyle = on ? GOLD : '#a69f8a'; ctx.setLineDash([4, 3]); ctx.lineWidth = on ? 2.4 : 1; ctx.stroke(); ctx.setLineDash([]);
      ctx.globalAlpha = 1;
      if (!A.name) return;
      ctx.font = `600 11.5px ${MONO}`; ctx.fillStyle = ink('#333333', dim); ctx.fillText(fit(ctx, `… ${n.items.length} autres ${n.of === 'c' ? 'classes' : 'membres'}`, sr.w - 16), sr.x + 8, sr.y + 15);
      ctx.font = `10.5px ${MONO}`; ctx.fillStyle = ink('#6b6555', dim); if (sr.h > 30) ctx.fillText(fit(ctx, n.name, sr.w - 16), sr.x + 8, sr.y + 29);
    } else {                                        // member tile
      const fl = scene.memberFlows.get(n.id) || [], u = n.unit, pinned = scene.pinned.has(n.id);
      rr(ctx, sr.x, sr.y, sr.w, sr.h, 3); ctx.fillStyle = '#fbf9f3'; ctx.fill();
      ctx.lineWidth = on || pinned ? 2.4 : 1; ctx.strokeStyle = on ? GOLD : pinned ? '#c9a8ff' : '#c2baa3'; ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.font = `700 11.5px ${MONO}`; ctx.fillStyle = ink(on ? '#a35a00' : '#111111', dim);
      ctx.fillText(fit(ctx, (u.memberKind === 'field' ? '◦ ' : '') + n.name + (u.memberKind === 'method' ? '()' : '') + (pinned ? ' 📌' : ''), sr.w - 16), sr.x + 8, sr.y + 15);
      ctx.font = `10px ${MONO}`; ctx.fillStyle = ink('#6b6555', dim);
      if (sr.h > 30) ctx.fillText(fit(ctx, `${u.signature || ''}${u.overloads > 1 ? ` ×${u.overloads}` : ''} · ${u.origin.file}:${u.origin.line}`, sr.w - 16), sr.x + 8, sr.y + 28);
      if (sr.h > 44 && fl.length) {
        let x = sr.x + 8;
        for (const { f, dir } of fl.slice(0, 3)) {
          const t = (dir === 'out' ? '▸ ' : '◂ ') + f.carrier;
          ctx.font = `10px ${MONO}`; const w = Math.min(ctx.measureText(t).width + 8, sr.x + sr.w - x - 6); if (w < 30) break;
          rr(ctx, x, sr.y + 34, w, 13, 2); ctx.fillStyle = KIND[f.kind]; ctx.fill(); ctx.fillStyle = '#111111'; ctx.fillText(fit(ctx, t, w - 8), x + 4, sr.y + 44); x += w + 4;
        }
      }
      if (sr.h > 30 && AF.budget.codeable(n)) { ctx.font = `10px ${FONT}`; ctx.fillStyle = ink('#8a8370', dim); ctx.textAlign = 'right'; ctx.fillText(`${(u.origin.endLine || u.origin.line) - u.origin.line + 1} l. · zoomer → code`, sr.x + sr.w - 8, sr.y + 15); ctx.textAlign = 'left'; }
    }
    ctx.globalAlpha = 1;
  }

  // ---------- code: the last level ----------
  function codeLines(scene, file, a, b) {
    const code = scene.code;
    if (!code || code.status !== 'ok') return { why: code ? code.reason : 'aucun code' };
    if (code.missing && code.missing[file]) return { why: `${file} : ${code.missing[file]}` };
    const runs = (code.files || {})[file];
    if (!runs) return { why: `${file} : lignes non embarquées par le build` };
    const out = [];
    for (const [start, lines] of runs) for (let i = 0; i < lines.length; i++) { const no = start + i; if (no >= a && no <= b) out.push({ no, text: lines[i] }); }
    return out.length ? { lines: out } : { why: `${file}:${a} : lignes non embarquées par le build` };
  }
  function drawCode(app, n, lit) {
    const ctx = app.ctx, sr = app.toScreen(n.r), u = n.unit, scene = app.scene, on = isLit(lit, n);
    count(app, 'code', n);
    if (on) app.fs.lit++;
    app.hits.push({ t: 'card', n, x: sr.x, y: sr.y, w: sr.w, h: sr.h });
    rr(ctx, sr.x, sr.y, sr.w, sr.h, 5); ctx.fillStyle = '#12161b'; ctx.fill(); ctx.lineWidth = on ? 3 : 1.5; ctx.strokeStyle = on ? GOLD : '#4a5562'; ctx.stroke();
    ctx.save(); ctx.beginPath(); ctx.rect(sr.x, sr.y, sr.w, sr.h); ctx.clip();
    const x = Math.max(sr.x + 14, 14); let y = Math.max(sr.y + 22, 62);
    const a = u.origin.line, b = u.origin.endLine || u.origin.line;
    ctx.font = `600 10px ${FONT}`; ctx.fillStyle = '#8b949e';
    ctx.fillText(`${n.kind === 'x' ? (u.memberKind === 'method' ? 'MÉTHODE' : 'CHAMP') : 'FONCTION'} · CODE @${(scene.model.extracted.source.commit || '').slice(0, 9)}`, x, y);
    y += 20; ctx.font = `650 15px ${MONO}`; ctx.fillStyle = '#ffffff';
    // a method's signature follows its name « (args) »; a field's signature is its TYPE, written « name : type »
    const sig = u.signature ? (u.memberKind === 'field' ? ' : ' + u.signature : u.signature) : '';
    ctx.fillText(fit(ctx, `${n.cls ? n.cls.name + '::' : ''}${n.name}${sig}`, sr.w - 28), x, y);
    y += 17; ctx.font = `11px ${MONO}`; ctx.fillStyle = '#8b949e';
    ctx.fillText(fit(ctx, `${u.origin.file}:${a}${b > a ? '-' + b : ''}${u.overloads > 1 ? ` · ${u.overloads} surcharges` : ''}`, sr.w - 28), x, y);
    const got = codeLines(scene, u.origin.file, a, b);
    y += 12;
    if (got.why) {
      ctx.font = `italic 12px ${FONT}`; ctx.fillStyle = '#ffb86b';
      wrap(ctx, 'Code absent — ' + got.why, sr.w - 40, 6).forEach((l, i) => ctx.fillText(l, x, y + 18 + i * 16));
      app.fs.codeAbsent = true;
    } else {
      // station sites in this body, and the lit chain's anchor lines, are marked in the margin
      const marks = new Map();
      for (const p of scene.ports.values()) for (const s of p.p.sites) if (s.unit === n.id) marks.set(s.origin.line, { col: KIND[p.p.kind], txt: (p.p.direction === 'out' ? '▸ ' : '◂ ') + p.p.carrier });
      if (lit) for (const { a: an, step } of lit.anchors) if (an.a.code.file === u.origin.file) marks.set(an.a.code.line, { col: an.broken ? RED : GOLD, txt: `étape ${step}${an.broken ? ' (cassée)' : ''}`, lit: true });
      const lh = 15, bottom = Math.min(sr.y + sr.h, app.VH) - 22, room = Math.max(1, Math.floor((bottom - y) / lh));
      const shown = got.lines.slice(0, room);
      ctx.font = `12.5px ${MONO}`;
      shown.forEach((l, i) => {
        const yy = y + 14 + i * lh, m = marks.get(l.no);
        if (m) { ctx.fillStyle = m.lit ? 'rgba(255,209,102,.16)' : 'rgba(240,164,58,.12)'; ctx.fillRect(sr.x + 2, yy - 11, sr.w - 4, lh); ctx.fillStyle = m.col; ctx.textAlign = 'right'; ctx.fillText(m.txt, sr.x + sr.w - 12, yy); ctx.textAlign = 'left'; if (m.lit) app.fs.lit++; }
        ctx.fillStyle = '#5c6670'; ctx.fillText(String(l.no).padStart(5), x - 6, yy);
        ctx.fillStyle = '#d7dde4'; ctx.fillText(l.text.replace(/\t/g, '    '), x + 44, yy);
      });
      const more = (b - a + 1) - shown.length;
      if (more > 0) { ctx.font = `italic 11.5px ${FONT}`; ctx.fillStyle = '#8b949e'; ctx.fillText(`… ${more} lignes de plus — zoomez encore`, x + 44, y + 14 + shown.length * lh + 4); }
    }
    ctx.restore();
  }

  // ---------- chain step badges, at every level ----------
  // A badge sits on the deepest DRAWN box that holds the anchor: on a district card far away, on the block,
  // then the class, the member. A broken anchor is red with « ! » — validated chains stay validated AND broken.
  function drawBadges(app, lit) {
    const ctx = app.ctx, per = new Map();
    app.fs.unplaced = [];
    for (const { step, a } of lit.anchors) {
      if (!a.badge) { app.fs.unplaced.push(step); continue; }
      const path = AF.model.dpath(a.badge);
      let host = null;
      for (let i = path.length - 1; i >= 0; i--) if (app.drawn.has(path[i].id) && path[i].kind !== 'root' && !path[i].solo) { host = path[i]; break; }
      if (!host) continue;
      const list = per.get(host.id) || per.set(host.id, []).get(host.id);
      if (!list.some(o => o.step === step && o.broken === a.broken)) list.push({ step, broken: a.broken });
    }
    ctx.font = `700 11px ${FONT}`; ctx.textAlign = 'center';
    for (const [id, list] of per) {
      const r = app.drawn.get(id);
      list.forEach((o, i) => {
        const cx = Math.min(app.VW - 12, Math.max(12, r.x + r.w - 10 - i * 22)), cy = Math.min(app.VH - 12, Math.max(12, r.y + 10));
        ctx.beginPath(); ctx.arc(cx, cy, 10, 0, 7); ctx.fillStyle = o.broken ? RED : GOLD; ctx.fill();
        ctx.strokeStyle = '#0b0d10'; ctx.lineWidth = 1.5; ctx.stroke();
        ctx.fillStyle = '#111111'; ctx.fillText(o.broken ? `${o.step}!` : String(o.step), cx, cy + 4);
        app.fs.lit++; if (o.broken) app.fs.brokenBadges = (app.fs.brokenBadges || 0) + 1;
        app.hits.push({ t: 'badge', step: o.step, x: cx - 10, y: cy - 10, w: 20, h: 20 });
      });
    }
    ctx.textAlign = 'left';
  }

  // ---------- decision marks (phase 3), at every level ----------
  // A diamond per (decision, deepest drawn box holding what it is about), at the box's bottom-right corner;
  // dashed outline while the decision is only proposed. Clicking one selects the decision.
  function drawDecisionMarks(app) {
    const ctx = app.ctx, per = new Map();
    for (const dec of app.scene.decisions) {
      if (!dec.drawn) continue;
      for (const n of dec.hosts) {
        const path = AF.model.dpath(n);
        let host = null;
        for (let i = path.length - 1; i >= 0; i--) if (app.drawn.has(path[i].id) && path[i].kind !== 'root' && !path[i].solo) { host = path[i]; break; }
        if (!host) continue;
        const list = per.get(host.id) || per.set(host.id, []).get(host.id);
        if (!list.includes(dec)) list.push(dec);
      }
    }
    ctx.font = `700 11px ${FONT}`; ctx.textAlign = 'center';
    for (const [id, list] of per) {
      const r = app.drawn.get(id);
      list.slice(0, 4).forEach((dec, i) => {
        const cx = Math.min(app.VW - 12, Math.max(12, r.x + r.w - 12 - i * 24)), cy = Math.min(app.VH - 12, Math.max(12, r.y + r.h - 12));
        ctx.beginPath(); ctx.moveTo(cx, cy - 11); ctx.lineTo(cx + 11, cy); ctx.lineTo(cx, cy + 11); ctx.lineTo(cx - 11, cy); ctx.closePath();
        ctx.fillStyle = dec.d.status === 'proposed' ? '#2a1f38' : DECISION; ctx.fill();
        ctx.strokeStyle = DECISION; ctx.lineWidth = 1.5; ctx.setLineDash(dec.d.status === 'proposed' ? [3, 2] : []); ctx.stroke(); ctx.setLineDash([]);
        ctx.fillStyle = dec.d.status === 'proposed' ? DECISION : '#111111'; ctx.fillText(DGLYPH[dec.kind] || '✱', cx, cy + 4);
        app.fs.decisionMarks++;
        app.hits.push({ t: 'dmark', dec, x: cx - 11, y: cy - 11, w: 22, h: 22 });
      });
    }
    ctx.textAlign = 'left';
  }

  AF.render = { init, draw, KIND, GOLD, DECISION, codeLines };
})(window.AF = window.AF || {});
