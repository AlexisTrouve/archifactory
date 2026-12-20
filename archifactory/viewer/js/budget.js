'use strict';
// =============================================================================
// budget.js — what the zoom opens, under the readability budget (« règle des 15 »).
// WHAT : computeLOD(app, now) decides, for the current view, which boxes are open (their children drawn),
//        which members show their code, and how far each block is in its card -> UML passage (tShow in [0,1]).
//        phases(m) turns tShow into the opacities of the passage — continuous for geometry, 0/1 for text.
// WHY  : never more than ~15 readable things on screen (board 7); a block opens on the spot, continuously,
//        with the wheel (board 8); TEXT is never faded (design rule: texts switch instantly): a text
//        layer flips at a threshold, with a little hysteresis so a one-notch jitter cannot make it blink.
// HOW  : board 2's loop — open the biggest visible card whose children would be readable, as long as cards +
//        titles of open frames stay <= BUDGET. A block's reveal t is linear in log(zoom) between
//        REVEAL_FROM * sOpen and sOpen (the scale at which its classes are readable); when the budget refuses
//        it, it waits as a card (ghosted interior) and then opens WITH the wheel from where it was released.
// =============================================================================
(function (AF) {
  const BUDGET = 15;
  const MINK = { q: [170, 70], m: [150, 60], c: [150, 58], x: [128, 32], b: [128, 32] };   // readable card, px
  const CODE_MIN = [420, 150];          // a member / function tile shows its code from this size on
  const REVEAL_FROM = 0.4;              // the passage spans x2.5 of zoom
  const PREVIEW = 0.15;                 // card still readable, interior ghosted: "there is something inside"
  const TWEEN_MS = 240, FOLLOW = 0.08, IDLE_MS = 700;
  const HYST = 0.012;
  // cardOff == name: the card text and the class names swap on the SAME wheel step (board 8, « on colle les deux »)
  const TEXT_TH = { cardOff: 0.40, name: 0.40, title: 0.55, det: 0.75, pill: 0.80 };

  const ss = (a, b, t) => { const x = Math.max(0, Math.min(1, (t - a) / (b - a))); return x * x * (3 - 2 * x); };
  function gate(m, key, t) {
    const g = m.gates || (m.gates = {}), th = TEXT_TH[key];
    if (g[key] === undefined) g[key] = t >= th;          // first sight (teleport): plain threshold
    else if (g[key]) { if (t < th - HYST) g[key] = false; }
    else if (t >= th) g[key] = true;
    return g[key] ? 1 : 0;
  }
  function phases(m) {
    const t = m.tShow;
    return {
      box: ss(0.08, 0.5, t), grow: ss(0.1, 0.75, t), uml: ss(0.25, 0.7, t), title: ss(0.45, 0.85, t),   // geometry
      card: 1 - gate(m, 'cardOff', t), name: gate(m, 'name', t), titleTxt: gate(m, 'title', t),          // text: 0 or 1
      det: gate(m, 'det', t), pill: gate(m, 'pill', t),
    };
  }

  function prepare(scene) {
    for (const m of scene.modules) {
      m.tShow = 0; m.relS = null; m.gates = undefined;
      m.sOpen = m.kids.length ? Math.max(...m.kids.map(k => { const [w, h] = MINK[k.kind] || MINK.c; return Math.max(w / k.r.w, h / k.r.h); })) : Infinity;
    }
  }
  const revealGeo = (app, m) => {
    const s0 = m.sOpen * REVEAL_FROM;
    return Math.max(0, Math.min(1, Math.log(app.view.s / s0) / Math.log(m.sOpen / s0)));
  };
  const codeable = n => (n.kind === 'x' || (n.kind === 'c' && n.fn)) && !!n.unit.origin;
  function canOpen(app, n, sr) {
    if (codeable(n) && !(n.kids && n.kids.length)) return sr.w >= CODE_MIN[0] && sr.h >= CODE_MIN[1] && (n.kind !== 'c' || n.mod.tShow >= 1);
    if (!n.kids || !n.kids.length) return false;
    if (n.kind === 'm') return revealGeo(app, n) > 0;
    if (n.kind === 'c' && (sr.w < 380 || n.mod.tShow < 1)) return false;    // members once the block's UML is fully in
    if (n.kind === 'b' && n.mod.kind === 'm' && n.mod.tShow < 1) return false;
    return n.kids.every(k => { const [mw, mh] = MINK[k.kind] || MINK.x; return k.r.w * app.view.s >= mw && k.r.h * app.view.s >= mh; });
  }
  const headBand = (n, s) => ({ q: AF.layout.Q_HEAD * 0.7, m: AF.layout.M_HEAD, c: n.r.h * 0.28, b: n.r.h * 0.28 }[n.kind] || 0) * s;

  function computeLOD(app, now) {
    const { scene, view } = app, L = app.lod;
    L.trace = [];
    L.open = new Set([scene.root]); L.code = new Set();
    const target = new Map(), closed = new Set();
    // solo groups are transparent: always open, no title, their block counts as a root-level card
    for (const g of scene.root.kids) {
      if (g.solo) { L.open.add(g); for (const m of g.kids) if (app.visible(m.r)) closed.add(m); }
      else if (app.visible(g.r)) closed.add(g);
    }
    let count = closed.size;
    const tried = new Set();
    for (;;) {
      let best = null, ba = 0;
      for (const n of closed) {
        if (tried.has(n)) continue;
        const sr = app.toScreen(n.r), a = app.visArea(sr);
        if (a > ba && canOpen(app, n, sr)) { best = n; ba = a; }
      }
      if (!best) break;
      tried.add(best);
      if (codeable(best) && !(best.kids && best.kids.length)) { closed.delete(best); L.code.add(best); continue; }
      const kids = best.kids.filter(c => app.visible(c.r));
      // opening trades one card for its visible children + its title when the title band is on screen
      const sr = app.toScreen(best.r), band = headBand(best, view.s);
      const cost = kids.length - 1 + (app.hit({ x: sr.x, y: sr.y, w: sr.w, h: band }) ? 1 : 0);
      if (count + cost <= BUDGET) {
        closed.delete(best); kids.forEach(k => closed.add(k)); count += cost;
        if (best.kind === 'm') {
          // Released by the budget at scale relS: from there t climbs from PREVIEW with the passage's slope, so
          // a block that had to wait still opens WITH the zoom; a teleport or a still view finishes by tween.
          best.relS = L.snap || now - L.lastViewMove > IDLE_MS ? 0 : Math.min(best.relS ?? view.s, view.s);
          const ramp = PREVIEW + (1 - PREVIEW) * Math.max(0, Math.min(1, Math.log(view.s / best.relS) / Math.log(1 / REVEAL_FROM)));
          target.set(best, Math.min(revealGeo(app, best), ramp));
        } else L.open.add(best);
      } else if (best.kind === 'm') { best.relS = null; target.set(best, Math.min(PREVIEW, revealGeo(app, best))); }
      L.trace.push({ id: best.id, count, cost, admitted: target.get(best) ?? L.open.has(best) });
    }
    L.trace.push({ closed: [...closed].map(n => n.id), count });
    // ease t: small zoom steps follow at once; a larger jump is spread over TWEEN_MS — never a cut
    const dt = L.lastNow ? Math.max(0, now - L.lastNow) : 16;
    L.lastNow = now; L.moving = false;
    for (const m of scene.modules) {
      const tg = target.get(m) || 0;
      if (!target.has(m)) m.relS = null;
      if (L.snap || !app.visible(m.r, 4)) m.tShow = tg;
      else { const d = tg - m.tShow, mx = Math.max(FOLLOW, dt / TWEEN_MS); m.tShow += Math.sign(d) * Math.min(Math.abs(d), mx); }
      if (Math.abs(m.tShow - tg) < 1e-6) m.tShow = tg; else L.moving = true;
      if (m.tShow >= 1) L.open.add(m);
    }
    L.snap = false;
  }

  AF.budget = { BUDGET, MINK, IDLE_MS, TEXT_TH, prepare, computeLOD, phases, codeable };
})(window.AF = window.AF || {});
