'use strict';
// =============================================================================
// interact.js — the view (zoom, pan), the pointer (click, drag, wheel, pinch), the side panel, the proof hooks.
// WHAT : AF.ui.createApp(canvas, scene) returns the running app (view transform, frame scheduler, selection);
//        AF.ui.attach() wires the DOM once; AF.ui.show(app) swaps the model in place (drop / open / ?model=).
// WHY  : the wheel alone reaches every level (no click needed); a click selects, a double click flies to a box;
//        dragging a block re-routes its tracks, dragging a class moves it inside its open block; the chain list
//        lights a responsibility at every level; with the edit server (phase 3, edit.js) every gesture and form
//        is journaled, Ctrl+Z / Ctrl+Y undo and redo; without it the disposition still exports as a designed layer.
// HOW  : one requestAnimationFrame scheduler; a drag snaps through AF.layout.tryMove*, then re-routes only
//        what the move can change (its group, or everything when a district frame moved), timed for the
//        report; window.__af exposes measured state (never internals to mutate) to the E2E tests.
// =============================================================================
(function (AF) {
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const $ = id => document.getElementById(id);
  let app = null;                    // the app on screen; replaced when another model is opened

  function createApp(cv, scene, meta) {
    const a = {
      scene, meta, cv, ctx: cv.getContext('2d'), VW: 0, VH: 0, dpr: 1,
      view: { s: 1, tx: 0, ty: 0 }, anim: null, pending: false,
      lod: { open: new Set(), code: new Set(), snap: true, lastViewMove: 0, lastNow: 0, moving: false, trace: [] },
      sel: { chain: null, step: null, pick: null }, perf: meta.perf, fs: null, alpha: new Map(), hits: [], drawn: new Map(),
    };
    a.toScreen = r => ({ x: r.x * a.view.s + a.view.tx, y: r.y * a.view.s + a.view.ty, w: r.w * a.view.s, h: r.h * a.view.s });
    a.sx = x => x * a.view.s + a.view.tx;
    a.sy = y => y * a.view.s + a.view.ty;
    a.hit = (sr, pad = 0) => sr.x < a.VW + pad && sr.y < a.VH + pad && sr.x + sr.w > -pad && sr.y + sr.h > -pad;
    a.visible = (r, pad = 0) => a.hit(a.toScreen(r), pad);
    a.visArea = sr => { const w = Math.min(a.VW, sr.x + sr.w) - Math.max(0, sr.x), h = Math.min(a.VH, sr.y + sr.h) - Math.max(0, sr.y); return w > 0 && h > 0 ? w * h : 0; };
    // read through a.scene: an edit rebuilds the scene (rebuild), a closure on the first one would frame a stale map
    a.world = () => { const r = a.scene.root.r; return { x: r.x - 40, y: r.y - 40, w: r.w + 80, h: r.h + 80 }; };
    a.fitScale = () => { const W = a.world(); return Math.min(a.VW / W.w, a.VH / W.h); };
    AF.render.init(a);
    return a;
  }

  // ---------- frames ----------
  function schedule() { if (app && !app.pending) { app.pending = true; requestAnimationFrame(frame); } }
  function frame(now) {
    const a = app;
    if (!a) return;
    a.pending = false;
    if (a.anim && !a.anim(now)) a.anim = null;
    AF.render.draw(a, now);
    updateChrome(a);
    if (a.anim || a.lod.moving) schedule();
  }
  function drawNow() { AF.render.draw(app, performance.now()); updateChrome(app); }
  function resize() {
    if (!app) return;
    const r = app.cv.getBoundingClientRect();
    app.dpr = window.devicePixelRatio || 1; app.VW = r.width; app.VH = r.height;
    app.cv.width = Math.round(app.VW * app.dpr); app.cv.height = Math.round(app.VH * app.dpr);
    schedule();
  }

  // ---------- view moves ----------
  function viewMoved() { app.lod.lastViewMove = performance.now(); clearTimeout(viewMoved.t); viewMoved.t = setTimeout(schedule, AF.budget.IDLE_MS + 30); }
  function go(target, animate) {
    const a = app;
    if (!animate) { a.anim = null; Object.assign(a.view, target); schedule(); return; }
    const from = { ...a.view }, t0 = performance.now(), Dur = 520;
    const c0 = { x: (a.VW / 2 - from.tx) / from.s, y: (a.VH / 2 - from.ty) / from.s }, c1 = { x: (a.VW / 2 - target.tx) / target.s, y: (a.VH / 2 - target.ty) / target.s };
    a.anim = now => {
      let t = Math.min(1, (now - t0) / Dur); t = t < .5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
      const s = Math.exp(Math.log(from.s) + (Math.log(target.s) - Math.log(from.s)) * t);
      a.view.s = s; a.view.tx = a.VW / 2 - (c0.x + (c1.x - c0.x) * t) * s; a.view.ty = a.VH / 2 - (c0.y + (c1.y - c0.y) * t) * s;
      return t < 1;
    };
    schedule();
  }
  function home(animate) { const W = app.world(), s = app.fitScale(); go({ s, tx: (app.VW - W.w * s) / 2 - W.x * s, ty: (app.VH - W.h * s) / 2 - W.y * s }, animate); }
  function frameRect(r, fill = 1.08, animate = true) {
    const s = Math.min(app.VW / (r.w * fill), app.VH / (r.h * fill));
    go({ s, tx: app.VW / 2 - (r.x + r.w / 2) * s, ty: app.VH / 2 - (r.y + r.h / 2) * s }, animate);
  }
  function zoomAt(px, py, f) {
    const v = app.view, s = Math.max(app.fitScale() * 0.5, Math.min(4000, v.s * f)), k = s / v.s;
    v.tx = px - (px - v.tx) * k; v.ty = py - (py - v.ty) * k; v.s = s; app.anim = null; viewMoved(); schedule();
  }

  // ---------- picking ----------
  function onLine(h, px, py) {
    for (let k = 0; k + 1 < h.pts.length; k++) {
      const a = h.pts[k], b = h.pts[k + 1];
      if (px >= Math.min(a.x, b.x) - h.w && px <= Math.max(a.x, b.x) + h.w && py >= Math.min(a.y, b.y) - h.w && py <= Math.max(a.y, b.y) + h.w) return true;
    }
    return false;
  }
  function pick(px, py) {
    // stations and tracks above cards (they sit on card borders), then the topmost box
    const H = [...app.hits].reverse(), inR = h => px >= h.x && px <= h.x + h.w && py >= h.y && py <= h.y + h.h;
    return H.find(h => h.t === 'st' && inR(h)) || H.find(h => h.pts && onLine(h, px, py)) || H.find(h => !h.pts && h.t !== 'badge' && inR(h)) || null;
  }

  // ---------- drag: a block or a district moves, its tracks are recomputed ----------
  let drag = null, pinch = null, lastClick = {};
  const pointers = new Map();
  const local = e => { const r = app.cv.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
  function moveBy(n, wx, wy) {
    const t0 = performance.now(), sc = app.scene;
    if (n.kind === 'c') {                              // a class inside its block: that block's tracks change
      const res = AF.layout.tryMoveClass(sc, n, wx, wy);
      if (!res) return;
      n.mod.route = null;
      // a block that grew moved its own gares: its district is re-routed (and the map when its frame grew)
      if (res.frameChanged) AF.routing.relayoutChanged(sc, n.mod.parent); else if (res.grew) AF.routing.relayoutGroup(sc, n.mod.parent);
      app.perf.lastClassMoveMs = performance.now() - t0; app.lod.snap = true; schedule();
      return;
    }
    const res = n.kind === 'm' ? AF.layout.tryMoveModule(sc, n, wx, wy) : AF.layout.tryMoveGroup(sc, n, wx, wy);
    if (!res) return;
    // a frame that changed can move gates anywhere: re-place all, re-route only the districts it touched
    const changed = res.frameChanged ? AF.routing.relayoutChanged(sc, n.kind === 'm' ? n.parent : n) : null;
    if (!changed) AF.routing.relayoutGroup(sc, n.parent);
    app.perf.lastRelayoutMs = performance.now() - t0;
    app.perf.relayouts = (app.perf.relayouts || 0) + 1;
    app.perf.lastRelayoutScope = changed ? `changed (${changed.routed}/${sc.groups.length} districts, root ${changed.rootMs.toFixed(0)} ms, ${changed.rootSearched}/${changed.rootItems} pairs searched)` : 'group';
    app.lod.snap = true; schedule();
  }
  function onDown(e) {
    if (!app) return;
    app.cv.setPointerCapture(e.pointerId);
    const p = local(e); pointers.set(e.pointerId, p);
    if (pointers.size === 2) { const [a, b] = [...pointers.values()]; pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) }; drag = null; return; }
    const h = pick(p.x, p.y);
    drag = { sx: p.x, sy: p.y, moved: false, h, view0: { ...app.view } };
    const n = h && (h.t === 'card' || h.t === 'frame') ? h.n : null;
    if (n && (n.kind === 'm' || (n.kind === 'q' && !n.solo))) { drag.kind = 'node'; drag.n = n; drag.o = { x: n.r.x, y: n.r.y }; }
    // a class card moves freely inside its block once the block is open (its UML drawn, not half-way)
    else if (n && n.kind === 'c' && h.t === 'card' && n.mod.tShow >= 1) { drag.kind = 'node'; drag.n = n; drag.o = { x: n.r.x, y: n.r.y }; }
    else drag.kind = 'pan';
  }
  function onMove(e) {
    if (!app) return;
    const p = local(e);
    if (pointers.has(e.pointerId)) pointers.set(e.pointerId, p);
    if (pinch && pointers.size === 2) {
      const [a, b] = [...pointers.values()], d = Math.hypot(a.x - b.x, a.y - b.y);
      zoomAt((a.x + b.x) / 2, (a.y + b.y) / 2, d / pinch.d); pinch.d = d; return;
    }
    if (!drag) return;
    const dx = p.x - drag.sx, dy = p.y - drag.sy;
    if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
    if (!drag.moved) return;
    if (drag.kind === 'pan') { app.view.tx = drag.view0.tx + dx; app.view.ty = drag.view0.ty + dy; app.anim = null; viewMoved(); schedule(); return; }
    moveBy(drag.n, drag.o.x + dx / app.view.s, drag.o.y + dy / app.view.s);
  }
  function onUp(e) {
    if (!app) return;
    pointers.delete(e.pointerId);
    if (pinch) { if (pointers.size < 2) pinch = null; return; }
    if (!drag) return;
    const d = drag; drag = null;
    if (d.moved) {
      if (d.kind === 'node' && (d.n.r.x !== d.o.x || d.n.r.y !== d.o.y)) (d.n.kind === 'c' ? AF.edit.classMoved(d.n) : AF.edit.moved(d.n));
      renderPanel(); return;
    }
    const h = d.h, now = performance.now(), S = app.sel;
    if (AF.edit.picking && h && h.t !== 'dmark' && h.t !== 'badge') { AF.edit.pickElement(h); renderPanel(); schedule(); return; }
    if (!h) S.pick = null;
    else if (h.t === 'dmark') S.pick = { t: 'dec', dec: h.dec };
    else if (h.t === 'st') S.pick = { t: 'st', st: h.st, flows: h.st.flows };
    else if (h.t === 'run') S.pick = { t: 'run', P: h.P, flows: h.r.flows };
    else if (h.t === 'uml') S.pick = { t: 'uml', u: h.u };
    else {
      if (lastClick.n === h.n && now - lastClick.t < 400) { frameRect(h.n.r); lastClick = {}; }    // double click = fly to it
      else lastClick = { n: h.n, t: now };
      S.pick = { t: 'node', n: h.n };
    }
    renderPanel(); schedule();
  }

  // ---------- chrome ----------
  const LEVELS = ['Quartiers', 'Blocs', 'UML d’un bloc', 'Membres', 'Code'];
  function updateChrome(a) {
    const fs = a.fs;
    $('ladder').innerHTML = '<b>Palier</b>' + LEVELS.map((l, i) => `<span class="${i === fs.level ? 'on' : ''}">${l}</span>`).join('');
    $('status').textContent = `${fs.readable} lisibles (≤ ${AF.budget.BUDGET}) · ${fs.labels} étiquettes · ${fs.runs} voies · ${fs.pills} pastilles · ${fs.diag} diagonale · zoom ×${(a.view.s / a.fitScale()).toFixed(1)}`;
    const deep = [...a.lod.open].filter(n => n.kind !== 'root' && !n.solo).sort((x, y) => AF.model.dpath(y).length - AF.model.dpath(x).length)[0];
    $('crumb').textContent = deep ? AF.model.dpath(deep).filter(x => x.kind !== 'root' && !x.solo).map(x => x.name).join(' › ') : `${a.scene.root.name} — ${a.scene.groups.filter(g => !g.solo).length} quartiers, ${a.scene.modules.length} blocs`;
    const un = fs.unplaced || [];
    $('chainNote').hidden = !un.length;
    $('chainNote').textContent = un.length ? `Étape${un.length > 1 ? 's' : ''} ${[...new Set(un)].join(', ')} : ancre cassée, élément introuvable sur la carte` : '';
  }

  // ---------- panel ----------
  function flowList(fl) {
    return '<ul class="plist">' + fl.slice(0, 60).map(f => `<li><span class="k k-${f.kind}">${f.kind}</span> ${esc(f.carrier)}<br><span class="src">${esc(f.ma.name)} → ${esc(f.mb.name)} · ${esc(f.f.evidence[0].file)}:${f.f.evidence[0].line}</span></li>`).join('')
      + (fl.length > 60 ? `<li>… ${fl.length - 60} autres</li>` : '') + '</ul>';
  }
  function nodeInfo(n) {
    const kindFr = { q: 'Quartier', m: 'Bloc', c: n.fn ? 'Fonction libre' : 'Classe', x: 'Membre', b: 'Regroupement « … N autres »' }[n.kind];
    let h = `<p class="src">${kindFr}</p><h3>${esc(n.name)}</h3>`;
    if (n.kind === 'q') h += `<p>${esc(n.district.summary || '')}</p><p class="src">${n.district.status === 'validated' ? 'validé' : 'proposé'} · auteur ${esc(n.district.author)}</p>`;
    if (n.unit) {
      const u = n.unit;
      if (u.doc) h += `<p><i>${esc(u.doc)}</i></p>`;
      h += `<p class="src">${esc(u.origin.file)}:${u.origin.line}${u.origin.endLine ? '-' + u.origin.endLine : ''}${u.metrics ? ` · ${u.metrics.loc ?? '?'} lignes · ${u.metrics.files ?? '?'} fichiers` : ''}</p>`;
      if (u.signature) h += `<p class="src">${esc(u.signature)}${u.overloads > 1 ? ` · ${u.overloads} surcharges` : ''}</p>`;
      if (u.attachment === 'deduced') h += '<p class="warn">≈ rattachement déduit (par possession), pas déclaré par le code</p>';
      const fl = (app.scene.memberFlows.get(n.id) || []).map(o => o.f);
      if (fl.length) h += '<h4>Trains</h4>' + flowList(fl);
    }
    if (n.kind === 'b') h += `<p>${n.items.length} ${n.of === 'c' ? 'classes' : 'membres'} : ${esc(n.items.slice(0, 40).map(x => x.name).join(', '))}${n.items.length > 40 ? '…' : ''}</p>`;
    if (n.stations && n.stations.length) h += '<h4>Gares</h4><ul class="plist">' + n.stations.map(s => `<li>${stLabel(s)}</li>`).join('') + '</ul>';
    return h;
  }
  const stLabel = s => s.butoir ? `⊣ butoir — ${s.ports.size} port(s), hors carte : ${esc([...s.peers].join(', ') || '(aucun pair)')}`
    : `${s.out && s.in ? '⇄' : s.out ? '▸' : '◂'} ${esc(s.partner.name)} — ${s.flows.length} train(s)${s.stored ? ` · côté ${s.stored} (stocké)` : ''}`;
  function renderPanel() {
    if (!app) return;
    const S = app.sel, p = S.pick;
    let h = '';
    if (!p) h = `<p class="hint">Molette ou pincement : quartiers → blocs → UML → membres → code. Clic : détail ici ; double clic : y aller. Glisser un bloc ou un quartier : ses voies se recalculent (dernier calcul ${app.perf.lastRelayoutMs != null ? app.perf.lastRelayoutMs.toFixed(0) : '—'} ms).</p>`;
    else if (p.t === 'node') h = nodeInfo(p.n);
    else if (p.t === 'st') {
      const st = p.st;
      h = `<h3>Gare ${esc(st.X.name)}</h3><p>${stLabel(st)}</p><h4>Ports</h4><ul class="plist">` +
        [...st.ports].map(pr => `<li><span class="k k-${pr.p.kind}">${pr.p.direction}</span> ${esc(pr.p.carrier)}<br><span class="src">${pr.p.sites.map(s => esc(s.origin.file) + ':' + s.origin.line).slice(0, 3).join(' · ')}</span></li>`).join('') + '</ul>' + (st.flows.length ? flowList(st.flows) : '');
    } else if (p.t === 'run') h = `<h3>Voie (${p.P.kind === 'root' ? 'entre quartiers' : 'dans ' + esc(p.P.name)})</h3><p>${p.flows.length} train(s) — l’épaisseur les compte.</p>` + flowList(p.flows);
    else if (p.t === 'uml') h = `<h3>${esc(p.u.it.A.cls.name)} — ${esc(p.u.it.B.cls.name)}</h3><ul class="plist">` + p.u.it.rel.map(l => `<li><b>${l.kind}</b> ${esc(l.label || '')} <span class="src">${esc(l.origin.file)}:${l.origin.line}</span></li>`).join('') + '</ul>';
    else if (p.t === 'dec') h = AF.edit.decisionInfo(p.dec);
    $('info').innerHTML = h + AF.edit.nodePanel(p);
    renderChains();
    AF.edit.renderDecisions();
    AF.edit.renderProposals();
  }
  function renderChains() {
    const S = app.sel;
    $('chains').innerHTML = app.scene.chains.map(ch => {
      const broken = ch.steps.some(st => st.anchors.some(a => a.broken));
      const head = `<li class="chain${S.chain === ch.id ? ' on' : ''}" data-chain="${esc(ch.id)}"><b>${esc(ch.name)}</b>
        <span class="tag ${ch.c.status === 'validated' ? 't-real' : 't-agent'}">${ch.c.status === 'validated' ? 'validée' : 'proposée'}</span>${broken ? ' <span class="tag t-broken">ancre cassée</span>' : ''}
        <span class="src">${esc(ch.c.summary || '')}${ch.steps.length ? '' : 'aucune étape'}</span>${S.chain === ch.id ? AF.edit.chainControls(ch) : ''}</li>`;
      if (S.chain !== ch.id) return head;
      return head + ch.steps.map(st => {
        const bad = st.anchors.filter(a => a.broken);
        return `<li class="step${S.step === st.n ? ' on' : ''}${bad.length ? ' broken' : ''}" data-step="${st.n}"><b>${st.n}. ${esc(st.s.title)}</b>${AF.edit.stepControls(ch, st)}` +
          st.anchors.map(a => `<span class="anchor${a.broken ? ' bad' : ''}">${a.broken ? '⚠' : '✓'} ${esc(a.a.element)} <span class="src">${esc(a.a.code.file)}:${a.a.code.line} ${esc(a.a.code.symbol)}</span>${a.broken ? ` — cassée (${esc(a.reason)})${a.badge ? '' : ', introuvable sur la carte'}` : ''}</span>`).join('') + '</li>';
      }).join('');
    }).join('') || '<li class="hint">Aucune chaîne dans ce modèle.</li>';
    $('chainTools').innerHTML = AF.edit.chainTools();
  }
  function selectChain(id, step) {
    const S = app.sel;
    if (step != null) S.step = S.step === step ? null : step;
    else { S.chain = S.chain === id ? null : id; S.step = null; }
    S.pick = null; renderPanel(); schedule();
  }
  function renderMeta() {
    const m = app.meta, sc = app.scene, src = sc.model.extracted.source, v = m.validation;
    $('model').innerHTML = `<h3>${esc(m.name)}</h3><p class="src">${esc(src.repository)} @${esc(src.commit.slice(0, 9))} · ${sc.modules.length} blocs · ${sc.model.extracted.units.length} unités · ${sc.ports.size} ports · ${sc.flows.length} trains</p>`
      + (v ? `<p class="${v.errors.length ? 'warn' : 'src'}">validation : ${v.errors.length} erreur(s), ${v.warnings.length} avertissement(s)</p>` : '<p class="src">validation : non faite (fichier ouvert sans bundle)</p>')
      + `<p class="${sc.code.status === 'ok' ? 'src' : 'warn'}">code : ${sc.code.status === 'ok' ? 'embarqué au commit ' + esc(sc.code.commit.slice(0, 9)) : esc(sc.code.reason)}</p>`;
  }

  // ---------- export ----------
  function exportDesigned() { return AF.layout.exportDesigned(app.scene); }
  function downloadDesigned() {
    const blob = new Blob([JSON.stringify(exportDesigned(), null, 1)], { type: 'application/json' });
    const url = URL.createObjectURL(blob), link = document.createElement('a');
    link.href = url; link.download = app.meta.name.replace(/\.archifactory\.json$|\.json$/, '') + '.designed.json';
    document.body.appendChild(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // ---------- wiring (once) ----------
  function attach(onOpen) {
    const cv = $('cv');
    cv.addEventListener('pointerdown', onDown);
    cv.addEventListener('pointermove', onMove);
    cv.addEventListener('pointerup', onUp);
    cv.addEventListener('pointercancel', onUp);
    cv.addEventListener('wheel', e => { if (!app) return; e.preventDefault(); const p = local(e); zoomAt(p.x, p.y, Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015))); }, { passive: false });
    $('homeBtn').onclick = () => app && home(true);
    $('exportBtn').onclick = () => app && downloadDesigned();
    $('openBtn').onclick = () => $('file').click();
    $('file').onchange = e => { const f = e.target.files[0]; if (f) onOpen(f); e.target.value = ''; };
    $('chains').addEventListener('click', e => {
      const li = e.target.closest('li'); if (!li || !app) return;
      if (li.dataset.chain) selectChain(li.dataset.chain); else if (li.dataset.step) selectChain(null, +li.dataset.step);
    });
    AF.edit.wire();
    window.addEventListener('keydown', e => {
      if (!app) return;
      if (e.key === 'Escape') { AF.edit.stopPicking(); app.sel.pick = null; app.sel.step = null; renderPanel(); schedule(); return; }
      // Ctrl+Z / Ctrl+Y (and Ctrl+Shift+Z) are journal lines; inside a text field they stay the field's own
      const typing = e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA' || e.target.tagName === 'SELECT');
      if (!(e.ctrlKey || e.metaKey) || typing || !AF.edit.enabled) return;
      const k = e.key.toLowerCase();
      if (k === 'z' && !e.shiftKey) { e.preventDefault(); AF.edit.undo(); }
      else if (k === 'y' || (k === 'z' && e.shiftKey)) { e.preventDefault(); AF.edit.redo(); }
    });
    window.addEventListener('resize', resize);
    window.addEventListener('dragover', e => { e.preventDefault(); document.body.classList.add('dropping'); });
    window.addEventListener('dragleave', () => document.body.classList.remove('dropping'));
    window.addEventListener('drop', e => { e.preventDefault(); document.body.classList.remove('dropping'); const f = e.dataTransfer.files[0]; if (f) onOpen(f); });
  }

  // An edit changed the map's structure: rebuild the scene from the journal's materialisation, keep the view and
  // what can still be selected (by id). This is what a reload would draw.
  function rebuild(model) {
    const old = app.scene, S = app.sel, t0 = performance.now();
    const scene = AF.main.sceneOf(model, old.code, {});
    app.scene = scene;
    if (S.pick && S.pick.t === 'node') { const n = scene.nodes.get(S.pick.n.id); S.pick = n ? { t: 'node', n } : null; }
    else if (S.pick && S.pick.t === 'dec') { const d = scene.decisions.find(x => x.id === S.pick.dec.id); S.pick = d ? { t: 'dec', dec: d } : null; }
    else S.pick = null;
    if (S.chain && !scene.chains.some(c => c.id === S.chain)) { S.chain = null; S.step = null; }
    app.perf.lastRebuildMs = performance.now() - t0;
    app.lod.snap = true;
    drawNow(); renderMeta(); renderPanel();
  }
  function refresh() { if (app) { renderPanel(); schedule(); } }

  function show(a) {
    app = a;
    AF.edit.bind(a);
    $('empty').hidden = true;
    resize();
    const r = a.cv.getBoundingClientRect();
    a.VW = r.width; a.VH = r.height;
    home(false); a.lod.snap = true;
    drawNow();
    renderMeta(); renderPanel();
  }

  // ---------- proof hooks (E2E tests, capture) ----------
  const fsCopy = () => ({ ...app.fs, names: app.fs.names.slice(0, 40) });
  window.__af = {
    get ready() { return !!app; },
    get perf() { return app && app.perf; },
    frame: () => fsCopy(),
    audit: () => ({ all: AF.routing.audit(app.scene), frame: fsCopy(), zoom: +(app.view.s / app.fitScale()).toFixed(3) }),
    probe: ids => ({ s: app.view.s, ...fsCopy(), items: Object.fromEntries(ids.map(id => { const n = app.scene.nodes.get(id); return [id, { rect: app.toScreen(n.r), t: n.tShow, ...(app.alpha.get(id) || {}) }]; })) }),
    centerAt: (id, s) => { const r = app.scene.nodes.get(id).r; app.anim = null; Object.assign(app.view, { s, tx: app.VW / 2 - (r.x + r.w / 2) * s, ty: app.VH / 2 - (r.y + r.h / 2) * s }); app.lod.snap = true; drawNow(); },
    frameNode: (id, fill) => { app.anim = null; frameRect(app.scene.nodes.get(id).r, fill || 1.08, false); app.lod.snap = true; drawNow(); },
    home: () => { home(false); app.lod.snap = true; drawNow(); },
    sOpen: id => app.scene.nodes.get(id).sOpen,
    scale: () => app.view.s,
    // what a click at this stage point would hit (a test aims its real click with it)
    hitAt: (x, y) => { const h = pick(x, y); return h ? { t: h.t, id: h.n ? h.n.id : h.dec ? h.dec.id : null } : null; },
    settled: () => !app.lod.moving && !app.anim && !app.pending,
    screenRect: id => app.toScreen(app.scene.nodes.get(id).r),
    worldRect: id => ({ ...app.scene.nodes.get(id).r }),
    open: () => [...app.lod.open].map(n => n.id),
    code: () => [...app.lod.code].map(n => n.id),
    lod: () => app.lod.trace,
    nodes: kind => [...app.scene.nodes.values()].filter(n => n.kind === kind).map(n => ({ id: n.id, name: n.name, kids: (n.kids || []).length, solo: !!n.solo, parent: n.dparent ? n.dparent.id : n.parent ? n.parent.id : null })),
    chains: () => app.scene.chains.map(c => ({ id: c.id, steps: c.steps.map(s => ({ n: s.n, broken: s.anchors.filter(a => a.broken).map(a => ({ element: a.a.element, badge: a.badge ? a.badge.id : null })) })) })),
    routes: id => { const n = id === 'root' ? app.scene.root : app.scene.nodes.get(id); return n.route ? n.route.runs.map(r => [r.x1, r.y1, r.x2, r.y2, r.flows.length]) : null; },
    routeMs: id => { const n = id === 'root' ? app.scene.root : app.scene.nodes.get(id); return n.route ? n.route.ms : null; },
    stations: id => app.scene.nodes.get(id).stations.map(s => ({ key: s.key, side: s.side, stored: s.stored, pos: s.pos, butoir: !!s.butoir, ports: s.ports.size })),
    selection: () => ({ chain: app.sel.chain, step: app.sel.step, pick: app.sel.pick ? app.sel.pick.t : null }),
    exportDesigned,
    // phase 3: the edited state as the page holds it (compared before / after a reload), and the edit wire's state
    designed: () => JSON.parse(JSON.stringify({ designed: app.scene.model.designed, chains: app.scene.model.chains })),
    edit: () => AF.edit.status(),
    decisions: () => app.scene.decisions.map(d => ({ id: d.id, kind: d.kind, status: d.d.status, gone: d.d.gone || null, hosts: d.hosts.map(n => n.id) })),
    decisionsExport: () => AF.edit.decisionsExport(),
    picked: () => { const p = app.sel.pick; return !p ? null : p.t === 'node' ? p.n.id : p.t === 'dec' ? p.dec.id : p.t; },
    // the gares drawn in the last frame (screen centre, block, trains): what a test clicks to select a gare
    gares: () => app.hits.filter(h => h.t === 'st' && h.st.flows.length).map(h => ({ x: h.x + h.w / 2, y: h.y + h.h / 2, X: h.st.X.id, flows: h.st.flows.map(f => f.id) })),
  };

  // a gesture is under way (a poll of the journal waits: rebuilding the scene would drop the dragged block)
  const busy = () => !!(drag || pinch);
  AF.ui = { createApp, attach, show, schedule, rebuild, refresh, busy };
})(window.AF = window.AF || {});
