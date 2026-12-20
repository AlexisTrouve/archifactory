'use strict';
// =============================================================================
// layout.js — the FIXED geometry of the map: where every group, block, class and member sits.
// WHAT : layoutAll(scene) gives every scene node a world rect `r`; tryMoveModule / tryMoveGroup / tryMoveClass move
//        a block, a district or a class inside its block (snapped, never onto a neighbour); modulePlacements /
//        classPlacement say what a move must store (phase 3 journal); exportDesigned(scene) writes the current
//        disposition back as a `designed` layer.
// WHY  : a map does not re-flow (board 7): zooming only changes what is DRAWN, so the point under the cursor
//        never runs away and a block's interior sits where its card was. The position is the data, the track
//        is the computation (docs/langage.md §4): a block placement is read from `designed.layout.placements`.
// HOW  : units — 1 map cell = CELL world units, the lattice of a group; the root lattice is 4 cells, a
//        block's interior lattice is 1 unit (board 7's 16 / 4 / 1). A placed block keeps its cells; blocks
//        without a placement are packed below; collisions are resolved by the smallest push right or down
//        (deterministic, never a reshuffle). A class placement is read as ORDER inside its block (rows by y,
//        then x): interior cells of the boards do not share a scale with the block, the order does — unless it
//        is `free` (phase 3): then it is a position in world units from the block's corner.
// =============================================================================
(function (AF) {
  const CELL = 4, STEP = { root: 16, q: 4, m: 1 };
  const Q_HEAD = 16, Q_PAD = 8, SOLO_PAD = 8;        // district title band and margins (world units)
  const M_HEAD = 6, M_PAD = 3, M_GAP = 3;            // block title band, margin, street between cards
  const MOD_GAP = 12, GROUP_GAP = 32;                // streets between blocks of a group, between groups
  const snapUp = (v, s) => Math.ceil(v / s) * s, snapDown = (v, s) => Math.floor(v / s) * s;

  // ---------- block size ----------
  function gridShape(k, aspect) {
    const C = Math.max(1, Math.min(k, Math.round(Math.sqrt(k * aspect)) || 1));
    return { C, R: Math.max(1, Math.ceil(k / C)) };
  }
  function minModuleSize(m) {
    const k = m.kids.length;
    if (!k) return { w: 24, h: 16 };
    const { C, R } = gridShape(k, 1.6);
    return { w: snapUp(Math.max(24, 2 * M_PAD + C * 8 + (C - 1) * M_GAP), CELL), h: snapUp(Math.max(16, M_HEAD + 2 + M_PAD + R * 5 + (R - 1) * M_GAP), CELL) };
  }
  function autoModuleSize(m) {
    const k = m.kids.length;
    if (!k) return { w: 32, h: 20 };
    const { C, R } = gridShape(k, 1.6);
    return { w: snapUp(2 * M_PAD + C * 20 + (C - 1) * 5, CELL), h: snapUp(M_HEAD + 2 + M_PAD + R * 10 + (R - 1) * 5, CELL) };
  }

  // ---------- collision push (shared by blocks in a group and groups on the map) ----------
  const overlaps = (a, b, gap) => a.x < b.x + b.w + gap && b.x < a.x + a.w + gap && a.y < b.y + b.h + gap && b.y < a.y + a.h + gap;
  function pushClear(r, accepted, gap, step) {
    // Move r by the smaller of "right of" / "below" the first rect it touches, until it touches none.
    for (let guard = 0; guard < 500; guard++) {
      const hit = accepted.find(a => overlaps(r, a, gap));
      if (!hit) return r;
      const dx = snapUp(hit.x + hit.w + gap - r.x, step), dy = snapUp(hit.y + hit.h + gap - r.y, step);
      if (dx <= dy) r.x += dx; else r.y += dy;
    }
    return r;
  }
  function shelf(rects, x0, y0, width, gap, step) {
    // Rows left to right, then down: the packing of whatever has no stored position.
    let x = x0, y = y0, rowH = 0;
    for (const r of rects) {
      if (x > x0 && x + r.w > x0 + width) { x = x0; y += rowH + gap; rowH = 0; }
      r.x = snapUp(x, step); r.y = snapUp(y, step); x = r.x + r.w + gap; rowH = Math.max(rowH, r.h);
    }
  }
  const bbox = rs => {
    const x = Math.min(...rs.map(r => r.x)), y = Math.min(...rs.map(r => r.y));
    return { x, y, w: Math.max(...rs.map(r => r.x + r.w)) - x, h: Math.max(...rs.map(r => r.y + r.h)) - y };
  };
  function frameOf(g) {
    // A district's frame wraps its blocks (plus its title band), snapped outward to the root lattice.
    const b = bbox(g.children.map(m => m.r)), pad = g.solo ? SOLO_PAD : Q_PAD, head = g.solo ? 0 : Q_HEAD;
    const x0 = snapDown(b.x - pad, STEP.root), y0 = snapDown(b.y - head - pad, STEP.root);
    return { x: x0, y: y0, w: snapUp(b.x + b.w + pad, STEP.root) - x0, h: snapUp(b.y + b.h + pad, STEP.root) - y0 };
  }

  // ---------- the whole map ----------
  function layoutAll(scene) {
    const P = scene.placements;
    for (const m of scene.modules) {
      const p = P.get(m.id), mn = minModuleSize(m), au = autoModuleSize(m);
      m.placed = !!p;
      m.r = p ? { x: p.x * CELL, y: p.y * CELL, w: Math.max(mn.w, (p.w || 0) * CELL || au.w), h: Math.max(mn.h, (p.h || 0) * CELL || au.h) }
              : { x: 0, y: 0, w: au.w, h: au.h };
    }
    const anchored = [], loose = [];
    for (const g of scene.groups) {
      const placed = g.children.filter(m => m.placed), free = g.children.filter(m => !m.placed);
      const acc = [];
      for (const m of placed) acc.push(pushClear(m.r, acc, MOD_GAP, CELL));
      const pb = acc.length ? bbox(acc) : { x: 0, y: 0, w: 0, h: -MOD_GAP };
      const area = g.children.reduce((a, m) => a + (m.r.w + MOD_GAP) * (m.r.h + MOD_GAP), 0);
      shelf(free.map(m => m.r), pb.x, pb.y + pb.h + MOD_GAP, Math.max(pb.w, Math.sqrt(area) * 1.4), MOD_GAP, CELL);
      g.r = frameOf(g);
      (placed.length ? anchored : loose).push(g);
    }
    const acc = [];
    for (const g of anchored) {
      const want = { ...g.r };
      pushClear(want, acc, GROUP_GAP, STEP.root);
      moveGroupBy(g, want.x - g.r.x, want.y - g.r.y);
      acc.push(g.r);
    }
    const ab = acc.length ? bbox(acc) : { x: 0, y: 0, w: 0, h: -GROUP_GAP };
    const area = loose.reduce((a, g) => a + (g.r.w + GROUP_GAP) * (g.r.h + GROUP_GAP), 0);
    const targets = loose.map(g => ({ g, x: 0, y: 0, w: g.r.w, h: g.r.h }));
    shelf(targets, ab.x, ab.y + ab.h + GROUP_GAP, Math.max(ab.w, Math.sqrt(area) * 1.5), GROUP_GAP, STEP.root);
    for (const t of targets) moveGroupBy(t.g, t.x - t.g.r.x, t.y - t.g.r.y);
    for (const m of scene.modules) layoutInterior(scene, m);
    updateRoot(scene);
  }
  function updateRoot(scene) { scene.root.r = bbox(scene.groups.map(g => g.r)); }

  // ---------- a block's interior: cards on its own lattice (1 unit) ----------
  function layoutInterior(scene, m) {
    const k = m.kids.length;
    if (!k) return;
    const r = m.r, x0 = r.x + M_PAD, y0 = r.y + M_HEAD + 2, W = r.w - 2 * M_PAD, H = r.h - M_HEAD - 2 - M_PAD;
    // stored class placements give the ORDER: rows by y, then x; the other cards fill after them. A FREE
    // placement (phase 3) is a position, not an order: it takes no part in the grid's order.
    const isFree = c => { const p = scene.placements.get(c.id); return !!(p && p.free); };
    const placed = m.kids.filter(c => scene.placements.has(c.id) && !isFree(c)).map(c => ({ c, p: scene.placements.get(c.id) }))
      .sort((a, b) => a.p.y - b.p.y || a.p.x - b.p.x);
    const free = m.kids.filter(isFree);
    const rest = m.kids.filter(c => !scene.placements.has(c.id));
    const rows = [];
    for (const { c, p } of placed) { const last = rows[rows.length - 1]; if (last && last.y === p.y) last.cs.push(c); else rows.push({ y: p.y, cs: [c] }); }
    let { C } = gridShape(k, (W / Math.max(1, H)) / 2);
    C = Math.max(C, ...rows.map(row => row.cs.length));
    const grid = rows.map(row => row.cs);
    for (const row of grid) while (row.length < C && rest.length) row.push(rest.shift());
    while (rest.length) grid.push(rest.splice(0, C));
    // the free cards keep their slots in the count (the cell size does not jump when one is freed)
    const R = Math.max(1, Math.ceil(k / C), grid.length);
    const cw = Math.max(2, Math.floor((W - M_GAP * (C - 1)) / C));
    const ch = Math.max(2, Math.min(Math.floor((H - M_GAP * (R - 1)) / R), Math.ceil(cw * 0.8)));
    const ox = x0 + Math.floor((W - (cw * C + M_GAP * (C - 1))) / 2), oy = y0 + Math.floor((H - (ch * R + M_GAP * (R - 1))) / 2);
    // phase 3: a card placed FREELY sits where the human dropped it, with its stored size — world units from the
    // block's corner, clamped inside the block
    const taken = free.map(c => {
      const p = scene.placements.get(c.id);
      c.r = { ...clampIn(m, { x: r.x + p.x, y: r.y + p.y, w: p.w || cw, h: p.h || ch }) };
      layoutTiles(c);
      return c.r;
    });
    // the others: their grid slot, or — in a block with free cards — the first slot (row-major) that touches no
    // card already set (buckets are not units: they cannot be stored, they must not land on a free card)
    const slots = [];
    for (let j = 0; oy + j * (ch + M_GAP) + ch <= y0 + H || j < R; j++) for (let i = 0; i < C; i++) slots.push({ x: ox + i * (cw + M_GAP), y: oy + j * (ch + M_GAP), w: cw, h: ch });
    grid.forEach((row, j) => row.forEach((c, i) => {
      let slot = slots[j * C + i];
      if (free.length && taken.some(t => overlaps(slot, t, M_GAP - 1))) slot = slots.find(sl => !taken.some(t => overlaps(sl, t, M_GAP - 1))) || slot;
      c.r = { ...slot };
      taken.push(c.r);
      layoutTiles(c);
    }));
  }
  // The room a card may occupy inside its block: below the title band, inside the margins.
  function interiorOf(m) { return { x: m.r.x + M_PAD, y: m.r.y + M_HEAD + 2, w: m.r.w - 2 * M_PAD, h: m.r.h - M_HEAD - 2 - M_PAD }; }
  function clampIn(m, c) {
    const box = interiorOf(m);
    return { x: Math.max(box.x, Math.min(c.x, box.x + box.w - c.w)), y: Math.max(box.y, Math.min(c.y, box.y + box.h - c.h)), w: c.w, h: c.h };
  }
  // Members and buckets: nested tiles with fractional coordinates — nothing is routed inside a class.
  function layoutTiles(n) {
    const k = (n.kids || []).length;
    if (!k) return;
    const r = n.r, head = r.h * 0.28, pad = r.h * 0.04;
    const x = r.x + pad, y = r.y + head, w = r.w - 2 * pad, h = r.h - head - pad;
    let best = null;
    for (let c = 1; c <= k; c++) {
      const rows = Math.ceil(k / c), cw = w / c, ch = h / rows, sc = Math.abs(Math.log((cw / ch) / 3.2));
      if (!best || sc < best.sc) best = { c, cw, ch, sc };
    }
    const gp = Math.min(best.cw, best.ch) * 0.08;
    n.kids.forEach((m, i) => {
      m.r = { x: x + (i % best.c) * best.cw + gp / 2, y: y + Math.floor(i / best.c) * best.ch + gp / 2, w: best.cw - gp, h: best.ch - gp };
      layoutTiles(m);
    });
  }

  // ---------- moves ----------
  function translate(n, dx, dy) {
    if ((!dx && !dy) || !n.r) return;                  // interiors are laid out after the map: nothing to carry yet
    n.r.x += dx; n.r.y += dy;
    for (const k of n.kids || []) translate(k, dx, dy);
  }
  function moveGroupBy(g, dx, dy) { g.r.x += dx; g.r.y += dy; for (const m of g.children) translate(m, dx, dy); }

  // A block follows the cursor on its group's lattice; refused (stays put) when it would touch a sibling, or
  // when the frame it gives its district would touch another group. Returns null (refused / no move) or
  // { frameChanged } — the routing redoes only what the move can have changed.
  function tryMoveModule(scene, m, wx, wy) {
    const nx = Math.round(wx / CELL) * CELL, ny = Math.round(wy / CELL) * CELL;
    if (nx === m.r.x && ny === m.r.y) return null;
    const cand = { x: nx, y: ny, w: m.r.w, h: m.r.h }, g = m.parent;
    if (g.children.some(o => o !== m && overlaps(cand, o.r, MOD_GAP))) return null;
    const old = { x: m.r.x, y: m.r.y };
    m.r.x = nx; m.r.y = ny;
    const frame = frameOf(g);
    m.r.x = old.x; m.r.y = old.y;
    // the same street as layoutAll's push between districts: a frame accepted here stays put at the next load
    if (scene.groups.some(o => o !== g && overlaps(frame, o.r, GROUP_GAP))) return null;
    translate(m, nx - old.x, ny - old.y);
    const frameChanged = frame.x !== g.r.x || frame.y !== g.r.y || frame.w !== g.r.w || frame.h !== g.r.h;
    g.r = frame;
    if (frameChanged) updateRoot(scene);
    return { frameChanged };
  }
  function tryMoveGroup(scene, g, wx, wy) {
    const nx = Math.round(wx / STEP.root) * STEP.root, ny = Math.round(wy / STEP.root) * STEP.root;
    if (nx === g.r.x && ny === g.r.y) return null;
    const cand = { x: nx, y: ny, w: g.r.w, h: g.r.h };
    if (scene.groups.some(o => o !== g && overlaps(cand, o.r, GROUP_GAP))) return null;
    moveGroupBy(g, nx - g.r.x, ny - g.r.y);
    updateRoot(scene);
    return { frameChanged: true };
  }

  // A class (or free function) card follows the cursor inside its block, on the block's lattice (1 unit). Past
  // the block's right or bottom edge the BLOCK GROWS to hold it (the grid fills a block: without room a card
  // could not go anywhere); a growth that would touch a sibling block or another district is refused, like a
  // block move. Refused when the card would touch another card. Returns null (no move), or { grew, frameChanged }.
  function tryMoveClass(scene, c, wx, wy) {
    const m = c.mod, box = interiorOf(m);
    const cand = { x: Math.max(box.x, Math.round(wx)), y: Math.max(box.y, Math.round(wy)), w: c.r.w, h: c.r.h };
    if (cand.x === c.r.x && cand.y === c.r.y) return null;
    if (m.kids.some(o => o !== c && o.r && overlaps(cand, o.r, M_GAP - 1))) return null;
    const w = Math.max(m.r.w, snapUp(cand.x + cand.w + M_PAD - m.r.x, CELL)), h = Math.max(m.r.h, snapUp(cand.y + cand.h + M_PAD - m.r.y, CELL));
    let res = { grew: false, frameChanged: false };
    if (w !== m.r.w || h !== m.r.h) {
      const g = m.parent, grown = { x: m.r.x, y: m.r.y, w, h };
      if (g.children.some(o => o !== m && overlaps(grown, o.r, MOD_GAP))) return null;
      const old = { w: m.r.w, h: m.r.h };
      m.r.w = w; m.r.h = h;
      const frame = frameOf(g);
      if (scene.groups.some(o => o !== g && overlaps(frame, o.r, GROUP_GAP))) { m.r.w = old.w; m.r.h = old.h; return null; }
      const frameChanged = frame.x !== g.r.x || frame.y !== g.r.y || frame.w !== g.r.w || frame.h !== g.r.h;
      g.r = frame;
      if (frameChanged) scene.root.r = bbox(scene.groups.map(q => q.r));
      res = { grew: true, frameChanged };
    }
    translate(c, cand.x - c.r.x, cand.y - c.r.y);
    return res;
  }

  // ---------- persistence (phase 3): what a move must store so that a reload draws the same map ----------
  // A module is written with its cells as drawn when no placement says so yet: the first move fixes the whole
  // map (an unplaced block's position depends on the others'), later moves only write what moved.
  const cellsOf = m => ({ unit: m.id, x: m.r.x / CELL, y: m.r.y / CELL, w: m.r.w / CELL, h: m.r.h / CELL });
  function modulePlacements(scene) {
    const out = [];
    for (const m of scene.modules) {
      const p = scene.placements.get(m.id), c = cellsOf(m);
      if (!p || p.x !== c.x || p.y !== c.y || p.w !== c.w || p.h !== c.h) out.push(c);
    }
    return out;
  }
  const classPlacement = c => ({ unit: c.id, x: c.r.x - c.mod.r.x, y: c.r.y - c.mod.r.y, w: c.r.w, h: c.r.h, free: true });
  // The first class moved in a block FREEZES every class card of that block where it is drawn: the grid's cell
  // size depends on the block's size, and a block grows to hold a moved card — without the freeze, the next
  // layout would slide the other cards under it. Returns the placements to store (the moved card included).
  function freezeClasses(scene, m) {
    return m.kids.filter(k => k.kind === 'c').map(classPlacement);
  }

  // ---------- export: the disposition as a designed layer ----------
  // Every block is written with its cells as drawn (so re-opening the export gives the same map); class
  // placements, port sides, pins, districts and decisions are kept as they were (phase 1 moves blocks only).
  function exportDesigned(scene) {
    const ds = JSON.parse(JSON.stringify(scene.model.designed));
    const cells = cellsOf;
    const done = new Set();
    ds.layout.placements = ds.layout.placements.map(p => {
      const m = scene.nodes.get(p.unit);
      if (m && m.kind === 'm') { done.add(m.id); return cells(m); }
      return p;
    });
    for (const m of scene.modules) if (!done.has(m.id)) ds.layout.placements.push(cells(m));
    return ds;
  }

  AF.layout = { CELL, STEP, Q_HEAD, M_HEAD, layoutAll, layoutInterior, layoutTiles, translate, tryMoveModule, tryMoveGroup, tryMoveClass,
    modulePlacements, classPlacement, freezeClasses, exportDesigned };
})(window.AF = window.AF || {});
