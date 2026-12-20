'use strict';
// =============================================================================
// routing.js — stations (gares) on the edges, and orthogonal tracks between them, container by container.
// WHAT : buildStations(scene) once per model; relayoutAll at load, relayoutGroup / relayoutChanged after a move; ensureInterior(m)
//        routes a block's interior the first time it is drawn open; audit(scene) counts every segment.
// WHY  : a track is COMPUTED from the trains and the disposition, never stored (docs/langage.md §3 « Voie »);
//        it must be orthogonal (0/90/180/270), thicken with its trains, and split when the zoom opens what
//        it aggregates (board 7: « voies agrégées qui se séparent »).
// HOW  : - a station belongs to (box, partner, side) where partner is the sibling under the deepest common
//          ancestor: far away ONE district gate carries every train to the other district; open the
//          district and its inner tracks split towards each block's gares; open the block and they split
//          again towards the classes holding the station sites (the members that publish / listen);
//        - a gare's side is the stored one (`layout.portSides`), else the side facing its partner; a gare =
//          the ports of one block that share partner and side (the panel lists the ports one by one);
//        - each container routes on its OWN lattice (root 16, group 4, block 1 world unit) with a 4-direction
//          A* and a turn penalty: no diagonal can exist; a station sits on both lattices it joins;
//        - trains share segments cheaply (trunks form, thickness = flows on the segment), UML lines avoid them.
//        - after a drag the ROOT is re-routed incrementally (only the district pairs the move can have changed are
//          searched again); a load routes everything. On a 287-block map that took a drag from ~1 s to ~0.1 s.
// =============================================================================
(function (AF) {
  const DIRS = [[1, 0], [0, 1], [-1, 0], [0, -1]];            // E S W N — the only moves that exist
  const SIDE_DIR = { E: 0, S: 1, W: 2, N: 3 };
  const STEP = AF.layout.STEP;
  const center = r => ({ x: r.x + r.w / 2, y: r.y + r.h / 2 });

  // ---------- stations: membership is static, positions follow the geometry ----------
  function buildStations(scene) {
    const ST = new Map();
    scene.ST = ST;
    for (const n of [...scene.groups, ...scene.modules]) n.stations = [];
    const get = (key, make) => {
      let s = ST.get(key);
      if (!s) { s = Object.assign(make(), { key, rank: Infinity, ports: new Set(), flows: [], out: 0, in: 0 }); ST.set(key, s); s.X.stations.push(s); }
      return s;
    };
    const side = port => { const ps = scene.portSides.get(port.id); return ps ? ps : null; };
    const modSt = (m, partner, port) => {
      const ps = side(port), s = get(`${m.id}|${partner.id}|${ps ? ps.side : 'auto'}`, () => ({ X: m, partner, stored: ps ? ps.side : null }));
      s.ports.add(port);
      if (ps && ps.rank != null) s.rank = Math.min(s.rank, ps.rank);
      return s;
    };
    const gate = (g, partner) => get(`${g.id}|${partner.id}`, () => ({ X: g, partner, gate: true, stored: null }));
    for (const f of scene.flows) {
      const gA = f.ma.parent, gB = f.mb.parent, same = gA === gB;
      f.stA = modSt(f.ma, same ? f.mb : gB, f.from); f.stB = modSt(f.mb, same ? f.ma : gA, f.to);
      f.stA.flows.push(f); f.stA.out++; f.stB.flows.push(f); f.stB.in++;
      if (!same) { f.gA = gate(gA, gB); f.gB = gate(gB, gA); f.gA.flows.push(f); f.gA.out++; f.gB.flows.push(f); f.gB.in++; }
    }
    // Buffer stops: the ports whose other end is off the map (outsidePeers), or that no train uses.
    for (const m of scene.modules) for (const port of m.ports) {
      const peers = port.p.outsidePeers || [];
      if (!peers.length && port.flows.length) continue;
      const ps = side(port);
      const s = get(`${m.id}|outside|${ps ? ps.side : 'auto'}`, () => ({ X: m, partner: null, butoir: true, stored: ps ? ps.side : null, peers: new Set() }));
      s.ports.add(port); peers.forEach(p => s.peers.add(p)); s[port.p.direction]++;
      if (ps && ps.rank != null) s.rank = Math.min(s.rank, ps.rank);
    }
  }
  const gateOf = (scene, g, partner) => scene.ST.get(`${g.id}|${partner.id}`);

  // Station positions on the edges of P's children, on P's lattice, on the side facing the partner.
  function placeStations(scene, P) {
    const s = STEP[P.kind], rc = center(scene.root.r);
    for (const X of P.children) {
      const r = X.r, c = center(r);
      for (const st of X.stations) {
        let t;
        if (st.butoir) t = { x: c.x + ((c.x - rc.x) || 1) * 1e3, y: c.y + (c.y - rc.y) * 1e3 };   // away from the map
        else if (st.partner.parent === P) t = center(st.partner.r);
        else t = gateOf(scene, P, st.partner).pos;
        const dx = t.x - c.x, dy = t.y - c.y;
        st.side = st.stored || (Math.abs(dx) / r.w >= Math.abs(dy) / r.h ? (dx >= 0 ? 'E' : 'W') : (dy >= 0 ? 'S' : 'N'));
        st.k = st.side === 'N' || st.side === 'S' ? t.x : t.y;
      }
      const bySide = {};
      for (const st of X.stations) (bySide[st.side] = bySide[st.side] || []).push(st);
      for (const [side, list] of Object.entries(bySide)) {
        // a stored rank comes first along the edge (left to right, top to bottom); the others face their partner
        list.sort((a, b) => (isFinite(a.rank) ? 0 : 1) - (isFinite(b.rank) ? 0 : 1) || (isFinite(a.rank) ? a.rank - b.rank : a.k - b.k) || (a.key < b.key ? -1 : 1));
        const L = Math.round((side === 'N' || side === 'S' ? r.w : r.h) / s), n = list.length;
        const lo = L >= n + 4 ? 2 : 1, ks = [];
        // An E / W station never sits beside the box's title band: no track may run there (routeLevel blocks
        // it), so its inner end would be unreachable. Crowded sides (lo = 1) used to land in it on big blocks.
        const head = X.kind === 'm' ? AF.layout.M_HEAD : X.kind === 'q' && !X.solo ? AF.layout.Q_HEAD : 0;
        const top = side === 'E' || side === 'W' ? Math.max(lo, Math.ceil(head / s)) : lo;
        const usable = L - top - lo + 1;
        if (usable <= 0) for (let i = 0; i < n; i++) ks.push(Math.max(top, Math.floor(L / 2)));
        else if (n > usable) for (let i = 0; i < n; i++) ks.push(top + Math.floor(i * usable / n));   // crowded: shared slots
        else {
          const span = L - top - lo;
          for (let i = 0; i < n; i++) ks.push(top + Math.round(n === 1 ? span / 2 : i * span / (n - 1)));
          for (let i = 1; i < n; i++) ks[i] = Math.max(ks[i], ks[i - 1] + 1);
          for (let i = n - 1; i >= 0; i--) ks[i] = Math.min(ks[i], L - lo - (n - 1 - i));
        }
        list.forEach((st, i) => {
          const k = ks[i] * s, d = DIRS[SIDE_DIR[side]], si = STEP[X.kind];
          st.pos = side === 'N' ? { x: r.x + k, y: r.y } : side === 'S' ? { x: r.x + k, y: r.y + r.h }
                 : side === 'W' ? { x: r.x, y: r.y + k } : { x: r.x + r.w, y: r.y + k };
          st.out = SIDE_DIR[side];
          st.exit = { x: st.pos.x + d[0] * s, y: st.pos.y + d[1] * s };     // first point of the parent's lattice
          st.inner = { x: st.pos.x - d[0] * si, y: st.pos.y - d[1] * si };  // first point of the box's own lattice
        });
      }
    }
  }

  // ---------- items to route inside a container ----------
  const cardOf = (P, n) => { for (let x = n; x; x = x.dparent) if (x.dparent === P) return x; return null; };
  const UML_RANK = { inh: 0, own: 1, agg: 2, assoc: 3, uses: 4, call: 5 };
  function itemsOf(scene, P) {
    const items = new Map();
    const train = (key, A, B, f) => { let it = items.get(key); if (!it) items.set(key, it = { id: key, t: 'train', A, B, flows: [] }); it.flows.push(f); };
    const pair = (a, b) => (a.key < b.key ? a.key + '~' + b.key : b.key + '~' + a.key);
    if (P.kind === 'root') {
      for (const f of scene.flows) if (f.gA) train(pair(f.gA, f.gB), { st: f.gA }, { st: f.gB }, f);
    } else if (P.kind === 'q') {
      for (const f of scene.flows) {
        const a = f.ma.parent === P, b = f.mb.parent === P;
        if (a && b) train(pair(f.stA, f.stB), { st: f.stA }, { st: f.stB }, f);
        else if (a) train(f.stA.key + '>' + f.gA.key, { st: f.stA }, { st: f.gA }, f);
        else if (b) train(f.stB.key + '>' + f.gB.key, { st: f.stB }, { st: f.gB }, f);
      }
    } else {
      for (const f of scene.flows) for (const [m, st, port] of [[f.ma, f.stA, f.from], [f.mb, f.stB, f.to]]) {
        if (m !== P) continue;
        const cards = new Set();
        for (const site of port.p.sites) { const c = cardOf(P, scene.nodes.get(site.unit)); if (c) cards.add(c); }
        for (const c of cards) train(c.id + '>' + st.key, { cls: c }, { st }, f);
      }
      for (const rel of scene.model.extracted.relations) {
        const a = cardOf(P, scene.nodes.get(rel.from)), b = cardOf(P, scene.nodes.get(rel.to));
        if (!a || !b || a === b) continue;
        const key = a.id < b.id ? a.id + '~' + b.id : b.id + '~' + a.id;
        if (!items.has(key)) items.set(key, { id: key, t: 'uml', A: { cls: a }, B: { cls: b }, rel: [], flows: [] });
        items.get(key).rel.push(rel);
      }
      for (const it of items.values()) if (it.rel) it.rel.sort((x, y) => UML_RANK[x.kind] - UML_RANK[y.kind]);
    }
    return [...items.values()];
  }

  // ---------- A* on a lattice, 4 directions, turn penalty (board 6) ----------
  // A binary min-heap on (f, state) kept in two typed arrays: the searches of a 287-block map push millions of
  // entries, and one [f, s] array per push was most of the garbage collected during a drag. The sift order is
  // the one of the former array heap (same comparisons), so the routes it gives are the same, bit for bit.
  class Heap {
    constructor() { this.f = new Float64Array(1024); this.s = new Int32Array(1024); this.n = 0; }
    reset() { this.n = 0; }
    push(fv, sv) {
      if (this.n === this.f.length) {                 // grow ×2, keeping the content
        const f = new Float64Array(this.n * 2), s = new Int32Array(this.n * 2);
        f.set(this.f); s.set(this.s); this.f = f; this.s = s;
      }
      const F = this.f, S = this.s;
      let i = this.n++;
      F[i] = fv; S[i] = sv;
      while (i > 0) {
        const p = (i - 1) >> 1;
        if (F[p] <= F[i]) break;
        const tf = F[p]; F[p] = F[i]; F[i] = tf; const ts = S[p]; S[p] = S[i]; S[i] = ts;
        i = p;
      }
    }
    // Pops the smallest entry: its state is returned, its key left in this.topF.
    pop() {
      const F = this.f, S = this.s;
      this.topF = F[0]; const top = S[0];
      const last = --this.n;
      if (last > 0) {
        F[0] = F[last]; S[0] = S[last];
        let i = 0;
        for (;;) {
          const l = 2 * i + 1, r = l + 1; let m = i;
          if (l < last && F[l] < F[m]) m = l;
          if (r < last && F[r] < F[m]) m = r;
          if (m === i) break;
          const tf = F[m]; F[m] = F[i]; F[i] = tf; const ts = S[m]; S[m] = S[i]; S[i] = ts;
          i = m;
        }
      }
      return top;
    }
    get size() { return this.n; }
  }
  // `g` / `prev` are valid for a state only when stamp[state] === this search's generation, and a node is a
  // target when tstamp[node] === generation: no O(grid) fill and no Set lookup per search (the root lattice of
  // a 287-block map routes ~700 district pairs: fills, then Set lookups and heap garbage, were the cost).
  // `targets` is an array of lattice nodes. The step cost is inlined (no closure per neighbour), from `c`:
  //   c.used[segment]  a routed item already runs there: a train pays 0.6 (trunks form), a UML line 4 (avoids);
  //   c.mouth[node]    a station's mouth: +6 unless it is one of the item's own stations (c.own0 / c.own1).
  function astar(grid, starts, targets, c, turn) {
    const { gw, gh, blocked, g, prev, stamp, tstamp, heap } = grid, gen = ++grid.gen;
    const { used, mouth, own0, own1 } = c, shared = c.train ? 0.6 : 4;
    let tx0 = Infinity, tx1 = -Infinity, ty0 = Infinity, ty1 = -Infinity;
    for (const t of targets) {
      tstamp[t] = gen;
      const x = t % gw, y = (t / gw) | 0; tx0 = Math.min(tx0, x); tx1 = Math.max(tx1, x); ty0 = Math.min(ty0, y); ty1 = Math.max(ty1, y);
    }
    // h = lattice distance to the targets' bounding box
    const hx = x => (x < tx0 ? tx0 - x : x > tx1 ? x - tx1 : 0), hy = y => (y < ty0 ? ty0 - y : y > ty1 ? y - ty1 : 0);
    heap.reset();
    for (const s of starts) {
      const st = s.n * 4 + s.d;
      if (stamp[st] !== gen || g[st] > 0) { stamp[st] = gen; g[st] = 0; prev[st] = -1; heap.push(hx(s.n % gw) + hy((s.n / gw) | 0), st); }
    }
    while (heap.size) {
      const st = heap.pop(), n = st >> 2, d = st & 3, x = n % gw, y = (n / gw) | 0, gs = g[st];
      if (heap.topF - (hx(x) + hy(y)) > gs + 1e-9) continue;          // stale entry
      if (tstamp[n] === gen) { const path = []; let s = st; while (s >= 0) { path.push(s >> 2); s = prev[s]; } return path.reverse(); }
      const back = (d + 2) & 3;
      for (let nd = 0; nd < 4; nd++) {
        if (nd === back) continue;
        let m, seg;
        if (nd === 0) { if (x + 1 >= gw) continue; m = n + 1; seg = n * 2; }                 // E
        else if (nd === 1) { if (y + 1 >= gh) continue; m = n + gw; seg = n * 2 + 1; }       // S
        else if (nd === 2) { if (x === 0) continue; m = n - 1; seg = m * 2; }                // W
        else { if (y === 0) continue; m = n - gw; seg = m * 2 + 1; }                         // N
        if (blocked[m] && tstamp[m] !== gen) continue;
        let cost = used[seg] ? shared : 1;
        const o = mouth[m]; if (o >= 0 && o !== own0 && o !== own1) cost += 6;
        const ng = gs + cost + (nd !== d ? turn : 0), ns = m * 4 + nd;
        if (stamp[ns] !== gen || ng < g[ns]) {
          stamp[ns] = gen; g[ns] = ng; prev[ns] = st;
          const mx = nd === 0 ? x + 1 : nd === 2 ? x - 1 : x, my = nd === 1 ? y + 1 : nd === 3 ? y - 1 : y;
          heap.push(ng + (hx(mx) + hy(my)), ns);           // parenthesised: the same float sum as before
        }
      }
    }
    return null;
  }
  const segKey = (a, b, gw) => b === a + 1 ? a * 2 : b === a - 1 ? b * 2 : b === a + gw ? a * 2 + 1 : b * 2 + 1;

  // ---------- routing of ONE container on its own lattice ----------
  function routeLevel(scene, P, incremental = false) {
    const tStart = performance.now();
    const s = STEP[P.kind], r = P.r, kids = P.kind === 'm' ? P.kids : P.children;
    let x0, y0, x1, y1;
    if (P.kind === 'root') { x0 = r.x - 4 * s; y0 = r.y - 4 * s; x1 = r.x + r.w + 4 * s; y1 = r.y + r.h + 4 * s; }
    else { x0 = r.x + s; y0 = r.y + s; x1 = r.x + r.w - s; y1 = r.y + r.h - s; }
    const gw = Math.round((x1 - x0) / s) + 1, gh = Math.round((y1 - y0) / s) + 1, NN = gw * gh;
    const grid = { gw, gh, blocked: new Uint8Array(NN), g: new Float64Array(NN * 4), prev: new Int32Array(NN * 4),
                   stamp: new Uint32Array(NN * 4), tstamp: new Uint32Array(NN), heap: new Heap(), gen: 0 };
    const node = p => Math.round((p.y - y0) / s) * gw + Math.round((p.x - x0) / s);
    const inside = p => p.x >= x0 && p.y >= y0 && p.x <= x1 && p.y <= y1;
    for (const X of kids) {
      const q = X.r;
      const ax = Math.max(x0, x0 + Math.ceil((q.x - x0) / s) * s), ay = Math.max(y0, y0 + Math.ceil((q.y - y0) / s) * s);
      for (let y = ay; y <= Math.min(q.y + q.h, y1); y += s) for (let x = ax; x <= Math.min(q.x + q.w, x1); x += s) grid.blocked[node({ x, y })] = 1;
    }
    // The title band of an open district / block stays readable: no track runs in it, except straight down
    // from a gate of the top side (that column is the gate's only way in).
    if ((P.kind === 'q' && !P.solo) || P.kind === 'm') {
      const yHead = r.y + (P.kind === 'q' ? AF.layout.Q_HEAD : AF.layout.M_HEAD);
      const cols = new Set(P.stations.filter(g => g.side === 'N' && g.pos).map(g => g.pos.x));
      for (let y = y0; y < yHead; y += s) for (let x = x0; x <= x1; x += s) if (!cols.has(x)) grid.blocked[node({ x, y })] = 1;
    }
    // a track running over a foreign station's mouth would look connected to it: expensive
    // (typed table node -> station number, -1 = none: read for every neighbour of every search)
    // The numbering is kept from one pass to the next (scene.stNo): an incremental pass compares mouths by number.
    const stNo = scene.stNo || (scene.stNo = new Map()), stKeys = scene.stKeys || (scene.stKeys = []);
    const noOf = key => { let k = stNo.get(key); if (k === undefined) { k = stKeys.length; stNo.set(key, k); stKeys.push(key); } return k; };
    const stKey = k => stKeys[k];
    const mouth = new Int32Array(NN).fill(-1);
    if (P.kind !== 'm') for (const X of P.children) for (const st of X.stations) if (st.exit && inside(st.exit)) mouth[node(st.exit)] = noOf(st.key);
    for (const g of P.stations || []) if (g.pos && inside(g.inner)) mouth[node(g.inner)] = noOf(g.key);
    const ring = c => {
      const q = c.r, out = [];
      const xa = Math.ceil(q.x), xb = Math.floor(q.x + q.w), ya = Math.ceil(q.y), yb = Math.floor(q.y + q.h);
      for (let x = xa + 1; x < xb; x++) { out.push({ x, y: ya - 1, d: 3, b: { x, y: q.y } }); out.push({ x, y: yb + 1, d: 1, b: { x, y: q.y + q.h } }); }
      for (let y = ya + 1; y < yb; y++) { out.push({ x: xa - 1, y, d: 2, b: { x: q.x, y } }); out.push({ x: xb + 1, y, d: 0, b: { x: q.x + q.w, y } }); }
      return out.filter(p => inside(p) && !grid.blocked[node(p)]);
    };
    const ends = e => {
      if (e.st && e.st.X === P) return { keys: new Set([e.st.key]), pts: [{ n: node(e.st.inner), d: (e.st.out + 2) & 3, b: e.st.pos }] };
      if (e.st) return { keys: new Set([e.st.key]), pts: [{ n: node(e.st.exit), d: e.st.out, b: e.st.pos }] };
      return { keys: new Set(), pts: ring(e.cls).map(p => ({ n: node(p), d: p.d, b: p.b })) };
    };
    const tItems = performance.now();
    const items = itemsOf(scene, P).sort((a, b) => (a.t === 'uml') - (b.t === 'uml') || b.flows.length - a.flows.length || (a.id < b.id ? -1 : 1));
    // used[segment] = number of routed items running on it (a train pays less there, a UML line more). An item is
    // routed once, after its search, so a search never meets its own segments.
    // INCREMENTAL (the root after a drag, see relayoutChanged): an item whose ends did not move and whose former
    // path still runs on free lattice, over no foreign station mouth that was not there before, keeps that path;
    // only the others are searched again, in the same order, against the segments the kept ones use. A reload
    // routes everything from scratch (same quality: orthogonal by construction, every item routed or reported).
    const old = incremental && P.route && P.route.state;
    // The map's bounding box may grow or shrink with the drag: the old lattice is then shifted by whole steps, and
    // a kept path is re-indexed into the new one (a node falling outside it makes its item searched again).
    const ddx = old ? (old.x0 - x0) / s : 0, ddy = old ? (old.y0 - y0) / s : 0;
    const same = old && Number.isInteger(ddx) && Number.isInteger(ddy);
    const remap = n => { const x = n % old.gw + ddx, y = ((n / old.gw) | 0) + ddy; return x < 0 || y < 0 || x >= gw || y >= gh ? -1 : y * gw + x; };
    const used = new Uint16Array(NN * 2), paths = new Map();
    // an item's ends, in WORLD coordinates (lattice indexes shift with the map's box): equal = its ends did not move
    const wpt = q => `${x0 + (q.n % gw) * s},${y0 + ((q.n / gw) | 0) * s}:${q.d}@${q.b.x},${q.b.y}`;
    const endsOf = new Map(), sigOf = (A, B) => A.pts.map(wpt).join(';') + '>' + B.pts.map(wpt).join(';');
    const kept = new Map();
    for (const it of items) {
      const A = ends(it.A), B = ends(it.B), sig = sigOf(A, B);
      endsOf.set(it, { A, B, sig });
      const was = same && old.paths.get(it.id);
      if (!was || was.sig !== sig) continue;
      const path = was.path.map(remap);
      let ok = !path.includes(-1);
      for (let i = 0; ok && i + 1 < path.length; i++) {
        const n = path[i], o = mouth[n];
        if (grid.blocked[n] || (o !== old.mouth[was.path[i]] && o >= 0 && !A.keys.has(stKey(o)) && !B.keys.has(stKey(o)))) ok = false;
      }
      if (ok) {
        kept.set(it.id, { sig, path, pts: was.pts });
        for (let i = 0; i + 1 < path.length; i++) used[segKey(path[i], path[i + 1], gw)]++;
      }
    }
    const trains = [], uml = [], unrouted = [];
    let searched = 0;
    for (const it of items) {
      const { A, B, sig } = endsOf.get(it);
      if (!A.pts.length || !B.pts.length) { unrouted.push(it.id); continue; }
      const was = kept.get(it.id);
      if (was) {
        paths.set(it.id, was);
        (it.t === 'train' ? trains : uml).push({ it, pts: was.pts });
        continue;
      }
      const tmap = new Map(B.pts.map(q => [q.n, q.b]));
      const own = [...A.keys, ...B.keys].map(k => stNo.has(k) ? stNo.get(k) : -2);
      const cost = { used, mouth, train: it.t === 'train', own0: own.length > 0 ? own[0] : -2, own1: own.length > 1 ? own[1] : -2 };
      const path = astar(grid, A.pts.map(q => ({ n: q.n, d: q.d })), [...tmap.keys()], cost, P.kind === 'm' ? 1.5 : 2.5);
      searched++;
      if (!path) { unrouted.push(it.id); continue; }
      for (let i = 0; i + 1 < path.length; i++) used[segKey(path[i], path[i + 1], gw)]++;
      const s0 = A.pts.find(q => q.n === path[0]);
      const pts = dedupe([{ ...s0.b }, ...path.map(n => ({ x: x0 + (n % gw) * s, y: y0 + ((n / gw) | 0) * s })), { ...tmap.get(path[path.length - 1]) }]);
      paths.set(it.id, { sig, path, pts });
      (it.t === 'train' ? trains : uml).push({ it, pts });
    }
    const tSearch = performance.now();
    const runs = buildRuns(trains, s);
    // timing of the last routing of this container (read by the perf report: where a drag spends its time)
    const ms = { items: items.length, searched, prep: tItems - tStart, search: tSearch - tItems, runs: performance.now() - tSearch };
    // the root keeps what the next incremental pass needs (a block interior or a district is cheap to redo whole)
    const state = P.kind === 'root' ? { x0, y0, gw, gh, used, mouth, paths } : null;
    P.route = { s, trains, uml, unrouted, runs, maxG: P.kind === 'm' ? annotateGrowth(trains, runs) : 0, ms, state };
  }
  // consecutive equal points (a station whose exit is its first path point) would make a 0-length segment
  function dedupe(pts) { return pts.filter((p, i) => i === 0 || p.x !== pts[i - 1].x || p.y !== pts[i - 1].y); }

  // Board 8 — a block's inner tracks GROW out of its gares while the block opens: g0 / g1 = distance (along the
  // first train to reach the run) from the gare to the run's near / far end.
  function annotateGrowth(trains, runs) {
    const paths = new Map();
    let maxG = 0;
    for (const t of trains) {
      const pts = t.pts, d = new Array(pts.length);
      d[pts.length - 1] = 0;
      for (let i = pts.length - 2; i >= 0; i--) d[i] = d[i + 1] + Math.abs(pts[i + 1].x - pts[i].x) + Math.abs(pts[i + 1].y - pts[i].y);
      paths.set(t.it.id, { pts, d });
      maxG = Math.max(maxG, d[0]);
    }
    const arc = (P, p) => {
      for (let i = 0; i + 1 < P.pts.length; i++) {
        const a = P.pts[i], b = P.pts[i + 1];
        const on = a.x === b.x ? (p.x === a.x && p.y >= Math.min(a.y, b.y) && p.y <= Math.max(a.y, b.y))
                               : (p.y === a.y && p.x >= Math.min(a.x, b.x) && p.x <= Math.max(a.x, b.x));
        if (on) return P.d[i + 1] + Math.abs(b.x - p.x) + Math.abs(b.y - p.y);
      }
      return Infinity;
    };
    for (const r of runs) {
      let best = null;
      for (const it of r.items) {
        const P = paths.get(it.id), d1 = arc(P, { x: r.x1, y: r.y1 }), d2 = arc(P, { x: r.x2, y: r.y2 });
        if (!best || Math.min(d1, d2) < best.g0) best = { g0: Math.min(d1, d2), g1: Math.max(d1, d2), nearFirst: d1 <= d2 };
      }
      Object.assign(r, best);
    }
    return maxG;
  }

  // Lattice segments -> collinear runs carrying the SAME set of items: one drawn line each, its width = its trains.
  function buildRuns(trains, s) {
    const seg = new Map();
    for (const t of trains) for (let i = 0; i + 1 < t.pts.length; i++) {
      const a = t.pts[i], b = t.pts[i + 1];
      const hz = a.y === b.y, lo = hz ? Math.min(a.x, b.x) : Math.min(a.y, b.y), hi = hz ? Math.max(a.x, b.x) : Math.max(a.y, b.y);
      // every point of a container sits on its lattice, so a segment is a whole number of steps
      for (let v = lo; v < hi; v += s) {
        const k = hz ? `h|${v}|${a.y}` : `v|${a.x}|${v}`;
        (seg.get(k) || seg.set(k, new Set()).get(k)).add(t.it);
      }
    }
    const sig = new Map();
    for (const [k, set] of seg) sig.set(k, [...set].map(i => i.id).sort().join('§'));
    const done = new Set(), runs = [];
    for (const [k, set] of seg) {
      if (done.has(k)) continue;
      const [o, p1, p2] = k.split('|'), hz = o === 'h', a = +p1, b = +p2, sg = sig.get(k);
      const kk = v => hz ? `h|${v}|${b}` : `v|${a}|${v}`;
      let lo = hz ? a : b, hi = lo;
      while (sig.get(kk(lo - s)) === sg && !done.has(kk(lo - s))) lo -= s;
      while (sig.get(kk(hi + s)) === sg && !done.has(kk(hi + s))) hi += s;
      for (let v = lo; v <= hi; v += s) done.add(kk(v));
      const flows = new Set(); for (const it of set) for (const f of it.flows) flows.add(f);
      runs.push(hz ? { x1: lo, y1: b, x2: hi + s, y2: b, items: [...set], flows: [...flows] } : { x1: a, y1: lo, x2: a, y2: hi + s, items: [...set], flows: [...flows] });
    }
    return runs;
  }

  // ---------- passes ----------
  // Top-down: a gate must exist before what reaches it. Block interiors are routed lazily (ensureInterior),
  // the first time a block is drawn open: the first frame only pays for what it shows.
  function relayoutAll(scene) {
    const t0 = performance.now();
    placeStations(scene, scene.root); routeLevel(scene, scene.root);
    for (const g of scene.groups) relayoutGroup(scene, g);
    return performance.now() - t0;
  }
  function relayoutGroup(scene, g) {
    placeStations(scene, g); routeLevel(scene, g);
    for (const m of g.children) m.route = null;
  }
  // After a move that changed a district's frame: every station is re-placed (cheap), but a district is
  // re-ROUTED only if it moved or one of its stations or gates moved. On a 287-block private map (39 districts) a
  // drag re-routed all of them (1.4 s); most districts are untouched by a move far away.
  // The root itself is routed incrementally (routeLevel(…, true)): its ~700 district pairs were the last second.
  function relayoutChanged(scene, touched) {
    const t0 = performance.now();
    const sig = g => [...g.stations, ...g.children.flatMap(m => m.stations)]
      .map(st => st.pos ? `${st.key}@${st.side}:${st.pos.x},${st.pos.y}` : st.key).join('|');
    const before = new Map(scene.groups.map(g => [g, sig(g)]));
    placeStations(scene, scene.root); routeLevel(scene, scene.root, true);
    const rootMs = performance.now() - t0;
    let routed = 0;
    for (const g of scene.groups) {
      placeStations(scene, g);
      if (g === touched || !g.route || sig(g) !== before.get(g)) {
        routeLevel(scene, g);
        for (const m of g.children) m.route = null;
        routed++;
      }
    }
    return { ms: performance.now() - t0, rootMs, routed, rootSearched: scene.root.route.ms.searched, rootItems: scene.root.route.ms.items };
  }
  function ensureInterior(scene, m) { if (!m.route) routeLevel(scene, m); return m.route; }

  // Every segment of every container (interiors routed on demand): the proof hook of "no diagonal".
  function audit(scene) {
    let segs = 0, diag = 0;
    const unrouted = [];
    const chk = pts => { for (let i = 0; i + 1 < pts.length; i++) { segs++; if (pts[i].x !== pts[i + 1].x && pts[i].y !== pts[i + 1].y) diag++; } };
    for (const P of [scene.root, ...scene.groups, ...scene.modules]) {
      const R = P.kind === 'm' ? ensureInterior(scene, P) : P.route;
      for (const t of R.trains) chk(t.pts);
      for (const u of R.uml) chk(u.pts);
      for (const r of R.runs) { segs++; if (r.x1 !== r.x2 && r.y1 !== r.y2) diag++; }
      unrouted.push(...R.unrouted.map(u => P.name + ': ' + u));
    }
    return { segs, diag, unrouted: unrouted.length, unroutedList: unrouted.slice(0, 10) };
  }

  AF.routing = { DIRS, buildStations, relayoutAll, relayoutGroup, relayoutChanged, ensureInterior, audit };
})(window.AF = window.AF || {});
