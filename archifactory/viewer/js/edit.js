'use strict';
// =============================================================================
// edit.js — phase 3: what the human does on the map is sent to the edit server and journaled.
// WHAT : AF.edit.bind(app) when a model is shown; the gestures call moved(n) / classMoved(c) (end of a drag),
//        pickElement(hit) (a click while a chain is collecting steps), undo() / redo() (Ctrl+Z / Ctrl+Y); the
//        panel asks nodePanel(pick) for the edit forms of the selection, chainTools() / chainControls(ch) /
//        stepControls(ch, st) for the chain list, renderDecisions() fills the « Décisions » panel and
//        renderProposals() the « Propositions » panel (phase 5: what an agent proposed, accepted or rejected per item).
// WHY  : the journal (archifactory/journal.py) is the truth; the page only proposes ops and redraws what the
//        server answers. Without a server (a built page opened from file://) the map is read-only: a drag still
//        moves blocks locally and « Exporter la disposition » still works, nothing else is offered.
// HOW  : ops go out one request at a time through a promise queue (a drag's line never overtakes a district op);
//        the answer's designed / chains replace the page's copy: a move only updates the stored placements (the
//        map is already drawn), a decision only re-resolves its marks, anything else (districts, chains, undo,
//        redo) rebuilds the scene from the answer — the same thing a reload would draw. Forms are plain DOM
//        inputs and buttons (keyboard and mouse), wired by delegation on the side panel.
//        Phase 5: an agent writes the same journal from another process (python -m archifactory.mcp). The page polls
//        api/poll with the number of journal lines it has drawn (append-only: a line count is a version) every
//        POLL_MS, and rebuilds from the answer when it moved — never while an op of its own is in flight or a pointer
//        is down. A review is an ordinary human op: Accepter = validate / accept, Rejeter = remove / reject.
// =============================================================================
(function (AF) {
  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const GLYPH = { rename: '✎', move: '⇢', cut: '✂', note: '✱' };
  const KIND_FR = { rename: 'renommer', move: 'déplacer', cut: 'couper', note: 'note' };
  let app = null, queue = Promise.resolve();
  const E = { pending: 0, error: null, picking: null, sent: 0, polled: 0, pollTimer: null, polling: false };
  const POLL_MS = 1000;

  const on = () => !!(app && app.meta.edit);
  function bind(a) {
    app = a; E.picking = null; E.error = null; renderState();
    if (E.pollTimer) clearInterval(E.pollTimer);
    E.pollTimer = on() ? setInterval(poll, POLL_MS) : null;
  }

  // ---------- the journal written by someone else (the MCP server of an agent) ----------
  async function poll() {
    if (!on() || E.polling || E.pending || document.hidden || AF.ui.busy()) return;
    E.polling = true;
    try {
      const r = await fetch('api/poll?lines=' + (app.meta.edit.lines || 0), { cache: 'no-store' });
      if (!r.ok) return;
      const j = await r.json();
      if (!j.changed || E.pending || AF.ui.busy()) return;   // an op of ours started meanwhile: its answer wins
      Object.assign(app.meta.edit, { canUndo: j.canUndo, canRedo: j.canRedo, conflicts: j.conflicts, lines: j.lines });
      E.polled++;
      AF.ui.rebuild({ ...app.scene.model, designed: j.designed, chains: j.chains });
      renderState();
    } catch (e) {
      /* the server went away: the next op says so in the state chip */
    } finally { E.polling = false; }
  }

  // ---------- the wire ----------
  function send(path, body, effect) {
    if (!on()) return Promise.resolve(null);
    E.pending++; renderState();
    queue = queue.then(async () => {
      try {
        const r = await fetch('api/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ author: 'human', ...body }) });
        const j = await r.json();
        if (j && 'canUndo' in j) Object.assign(app.meta.edit, { canUndo: j.canUndo, canRedo: j.canRedo, conflicts: j.conflicts, lines: j.lines });
        if (!r.ok) { E.error = j.error || `HTTP ${r.status}`; return null; }
        E.error = null; E.sent++;
        apply(j, effect);
        return j;
      } catch (e) {
        E.error = 'serveur injoignable : ' + e.message;
        return null;
      } finally {
        E.pending--; renderState(); AF.ui.refresh();
      }
    });
    return queue;
  }
  const ops = (list, effect) => send('ops', { ops: list }, effect);
  function apply(j, effect) {
    const sc = app.scene;
    if (effect === 'layout') {                       // already drawn where the human dropped it
      sc.model.designed = j.designed;
      sc.placements = new Map(j.designed.layout.placements.map(p => [p.unit, p]));
    } else if (effect === 'decisions') {
      sc.model.designed = j.designed;
      AF.model.setDecisions(sc, j.designed);
    } else AF.ui.rebuild({ ...sc.model, designed: j.designed, chains: j.chains });
  }

  // ---------- gestures ----------
  function moved() {
    const placements = AF.layout.modulePlacements(app.scene);
    if (placements.length) ops([{ op: 'layout.place', placements }], 'layout');
  }
  // The class (with the other cards of its block, frozen where they are) and its block when it grew: one line,
  // one undo. The block is laid out again at once from those placements: what is drawn is what a reload draws.
  function classMoved(c) {
    const sc = app.scene, m = c.mod;
    const placements = [...AF.layout.modulePlacements(sc), ...AF.layout.freezeClasses(sc, m)];
    for (const p of placements) sc.placements.set(p.unit, p);
    AF.layout.layoutInterior(sc, m);
    m.route = null;
    AF.ui.refresh();
    ops([{ op: 'layout.place', placements }], 'layout');
  }
  const undo = () => send('undo', {}, 'rebuild');
  const redo = () => send('redo', {}, 'rebuild');

  // The extracted element a click designates (a step's anchor is taken from it by the server).
  function elementOf(h) {
    if (!h) return null;
    if ((h.t === 'card' || h.t === 'frame') && ['m', 'c', 'x'].includes(h.n.kind)) return h.n.id;
    if (h.t === 'st') { const f = [...h.st.flows].sort((a, b) => (a.id < b.id ? -1 : 1))[0]; return f ? f.id : [...h.st.ports][0].id; }
    if (h.t === 'run') return [...h.r.flows].sort((a, b) => (a.id < b.id ? -1 : 1))[0].id;
    if (h.t === 'uml') return h.u.it.rel[0].id;
    return null;
  }
  // true when the click was taken as a step (the caller then does not change the selection)
  function pickElement(h) {
    if (!E.picking) return false;
    const el = elementOf(h);
    if (!el) { E.error = 'cet élément ne peut pas porter une étape (un quartier n’est pas du code)'; renderState(); return true; }
    ops([{ op: 'chain.step.add', chain: E.picking, element: el }], 'rebuild');
    return true;
  }

  // ---------- panel: the forms of the selection ----------
  const blockOptions = (sel, except) => app.scene.modules.filter(m => m !== except).sort((a, b) => a.name.localeCompare(b.name))
    .map(m => `<option value="${esc(m.id)}"${m.id === sel ? ' selected' : ''}>${esc(m.name)}</option>`).join('');
  function nodePanel(p) {
    if (!on() || !p) return '';
    let h = '<div class="edit"><h4>Édition</h4>';
    if (p.t === 'node') {
      const n = p.n, ds = app.scene.model.designed.districts;
      if (n.kind === 'm') {
        const cur = ds.find(d => d.members.includes(n.id));
        h += `<div class="row"><label for="edDistrict">Quartier</label><select id="edDistrict"><option value="">— aucun —</option>${ds.map(d => `<option value="${esc(d.id)}"${cur === d ? ' selected' : ''}>${esc(d.name)}</option>`).join('')}</select>`
          + `<button data-act="assign">Mettre</button>${cur ? '<button data-act="unassign">Retirer</button>' : ''}</div>`
          + `<div class="row"><input id="edDistrictName" placeholder="nom du nouveau quartier" data-enter="newDistrict"><button data-act="newDistrict">Nouveau quartier</button></div>`;
      }
      if (n.kind === 'q' && !n.solo) {
        const d = n.district;
        h += `<div class="row"><input id="edDistrictRename" value="${esc(d.name)}" data-enter="renameDistrict"><button data-act="renameDistrict">Renommer</button></div><div class="row">`
          + (d.status === 'proposed' ? '<button data-act="validateDistrict">Valider le quartier</button>' : '')
          + '<button data-act="deleteDistrict">Supprimer le quartier</button></div>';
      }
      if (['m', 'c', 'x'].includes(n.kind)) {
        h += `<h4>Décision</h4><div class="row"><input id="edRename" placeholder="nouveau nom voulu" data-enter="decRename"><button data-act="decRename">Renommer</button></div>`;
        if (n.kind === 'c') h += `<div class="row"><select id="edMoveTo">${blockOptions(null, n.mod)}</select><button data-act="decMove">Déplacer vers ce bloc</button></div>`;
        h += `<div class="row"><input id="edNote" placeholder="note d’architecture" data-enter="decNote"><button data-act="decNote">Noter</button></div>`;
      }
    } else if (p.flows && p.flows.length) {
      h += '<h4>Décision : couper un train</h4><ul class="plist">' + p.flows.slice(0, 40).map(f =>
        `<li><button class="mini" data-act="decCut" data-flow="${esc(f.id)}" title="Décider de couper ce train">✂</button> <span class="k k-${f.kind}">${f.kind}</span> ${esc(f.carrier)} <span class="src">${esc(f.ma.name)} → ${esc(f.mb.name)}</span></li>`).join('') + '</ul>';
    } else if (p.t === 'dec') {
      const d = p.dec.d;
      h += `<div class="row">${d.status !== 'accepted' ? '<button data-act="decAccept">Accepter</button>' : ''}${d.status !== 'rejected' ? '<button data-act="decReject">Rejeter</button>' : ''}<button data-act="decRemove">Supprimer</button></div>`;
    }
    return h + '</div>';
  }
  function decisionInfo(dec) {
    const d = dec.d;
    return `<p class="src">Décision · ${KIND_FR[dec.kind]}</p><h3>${GLYPH[dec.kind]} ${esc(d.title)}</h3>${d.text ? `<p>${esc(d.text)}</p>` : ''}`
      + `<p class="src">${esc(d.status)} · ${esc(d.author)}${d.date ? ' · ' + esc(d.date) : ''}</p><ul class="plist">${d.about.map(a => `<li>${esc(a)}</li>`).join('')}</ul>`
      + (d.to ? `<p>→ ${esc(d.to)}</p>` : '') + (d.gone ? `<p class="warn">⚠ élément disparu : ${esc(d.gone.join(', '))}</p>` : '');
  }

  // Delegated clicks / Enter of the edit forms (the side panel is re-rendered: listeners live on its parents).
  function act(name, el) {
    const sc = app.scene, p = app.sel.pick, n = p && p.n, val = id => ($(id) ? $(id).value.trim() : '');
    switch (name) {
      case 'assign': { const d = val('edDistrict'); if (d) ops([{ op: 'district.assign', id: d, module: n.id }], 'rebuild'); else ops([{ op: 'district.unassign', module: n.id }], 'rebuild'); break; }
      case 'unassign': ops([{ op: 'district.unassign', module: n.id }], 'rebuild'); break;
      case 'newDistrict': { const name2 = val('edDistrictName'); if (name2) ops([{ op: 'district.create', name: name2, members: [n.id] }], 'rebuild'); break; }
      case 'renameDistrict': { const name2 = val('edDistrictRename'); if (name2) ops([{ op: 'district.rename', id: n.id, name: name2 }], 'rebuild'); break; }
      case 'validateDistrict': ops([{ op: 'district.validate', id: n.id }], 'rebuild'); break;
      case 'deleteDistrict': ops([{ op: 'district.delete', id: n.id }], 'rebuild'); break;
      case 'decRename': { const to = val('edRename'); if (to) ops([{ op: 'decision.add', decision: { kind: 'rename', about: [n.id], to } }], 'decisions'); break; }
      case 'decMove': ops([{ op: 'decision.add', decision: { kind: 'move', about: [n.id], to: val('edMoveTo') } }], 'decisions'); break;
      case 'decNote': { const t = val('edNote'); if (t) ops([{ op: 'decision.add', decision: { kind: 'note', about: [n.id], title: t } }], 'decisions'); break; }
      case 'decCut': ops([{ op: 'decision.add', decision: { kind: 'cut', about: [el.dataset.flow] } }], 'decisions'); break;
      case 'decAccept': case 'decReject':
        ops([{ op: 'decision.status', id: p.dec.id, status: name === 'decAccept' ? 'accepted' : 'rejected' }], 'decisions'); break;
      case 'decRemove': ops([{ op: 'decision.remove', id: p.dec.id }], 'decisions').then(() => { app.sel.pick = null; AF.ui.refresh(); }); break;
      case 'decExport': downloadDecisions(); break;
      case 'chainNew': { const name2 = val('edChainName'); if (name2) ops([{ op: 'chain.create', name: name2 }], 'rebuild').then(j => {
        if (j) { const c = j.chains[j.chains.length - 1]; app.sel.chain = c.id; E.picking = c.id; AF.ui.refresh(); } }); break; }
      case 'chainPick': E.picking = E.picking === el.dataset.chain ? null : el.dataset.chain; E.error = null; renderState(); AF.ui.refresh(); break;
      case 'chainValidate': ops([{ op: 'chain.validate', chain: el.dataset.chain }], 'rebuild'); break;
      case 'chainRemove': ops([{ op: 'chain.remove', id: el.dataset.chain }], 'rebuild'); break;
      case 'stepUp': case 'stepDown': {
        const ch = sc.chains.find(c => c.id === el.dataset.chain), i = +el.dataset.n - 1;
        const j = name === 'stepUp' ? i - 1 : i + 1;
        if (j >= 0 && j < ch.steps.length) ops([{ op: 'chain.step.move', chain: ch.id, step: ch.steps[i].s.id, index: j }], 'rebuild');
        break;
      }
      case 'propAccept': case 'propReject': review(name === 'propAccept', el.dataset); break;
      case 'stepRemove': { const ch = sc.chains.find(c => c.id === el.dataset.chain); ops([{ op: 'chain.step.remove', chain: ch.id, step: ch.steps[+el.dataset.n - 1].s.id }], 'rebuild'); break; }
      default: break;
    }
  }
  function wire() {
    const handler = e => {
      const b = e.target.closest('[data-act]');
      if (!b || !app) return;
      e.preventDefault(); e.stopPropagation();
      act(b.dataset.act, b);
    };
    for (const id of ['info', 'chains', 'chainTools', 'decisions', 'proposals']) $(id).addEventListener('click', handler);
    for (const id of ['info', 'chainTools']) $(id).addEventListener('keydown', e => {
      if (e.key === 'Enter' && e.target.dataset && e.target.dataset.enter) { e.preventDefault(); act(e.target.dataset.enter, e.target); }
    });
  }

  // ---------- chains ----------
  function chainTools() {
    if (!on()) return '';
    return `<div class="row"><input id="edChainName" placeholder="nom de la nouvelle chaîne" data-enter="chainNew"><button data-act="chainNew">Nouvelle chaîne</button></div>`
      + (E.picking ? `<p class="picking">Cliquez des éléments de la carte : chacun devient une étape de « ${esc((app.scene.chains.find(c => c.id === E.picking) || {}).name || E.picking)} ». Échap pour finir.</p>` : '');
  }
  function chainControls(ch) {
    if (!on()) return '';
    return `<span class="ctl"><button class="mini${E.picking === ch.id ? ' on' : ''}" data-act="chainPick" data-chain="${esc(ch.id)}" title="Ajouter des étapes en cliquant la carte">＋ étapes</button>`
      + (ch.c.status !== 'validated' && ch.steps.length ? `<button class="mini" data-act="chainValidate" data-chain="${esc(ch.id)}">Valider</button>` : '')
      + `<button class="mini" data-act="chainRemove" data-chain="${esc(ch.id)}" title="Supprimer la chaîne">✕</button></span>`;
  }
  function stepControls(ch, st) {
    if (!on()) return '';
    const a = `data-chain="${esc(ch.id)}" data-n="${st.n}"`;
    return `<span class="ctl"><button class="mini" data-act="stepUp" ${a} title="Monter">↑</button><button class="mini" data-act="stepDown" ${a} title="Descendre">↓</button><button class="mini" data-act="stepRemove" ${a} title="Retirer l’étape">✕</button></span>`;
  }

  // ---------- decisions panel + export ----------
  function renderDecisions() {
    if (!app) return;
    const list = app.scene.decisions;
    $('decisions').innerHTML = (list.length ? '<ul id="decList">' + list.map(dec => {
      const d = dec.d;
      return `<li class="dec${d.gone ? ' gone' : ''} st-${esc(d.status)}" data-dec="${esc(d.id)}"><b>${GLYPH[dec.kind]} ${esc(d.title)}</b>`
        + `<span class="src">${KIND_FR[dec.kind]} · ${esc(d.status)} · ${esc(d.author)}${d.to ? ' · → ' + esc(d.to) : ''}</span>`
        + (d.gone ? `<span class="anchor bad">⚠ élément disparu : ${esc(d.gone.join(', '))}</span>` : '') + '</li>';
    }).join('') + '</ul>' : '<p class="hint">Aucune décision.</p>')
      + (list.length ? '<button data-act="decExport">Exporter les décisions</button>' : '');
  }
  function decisionsExport() {
    const m = app.scene.model;
    return { format: 'archifactory-decisions/1', model: app.meta.name, repository: m.extracted.source.repository,
      commit: m.extracted.source.commit, decisions: m.designed.decisions };
  }
  function downloadDecisions() {
    const blob = new Blob([JSON.stringify(decisionsExport(), null, 1)], { type: 'application/json' });
    const url = URL.createObjectURL(blob), link = document.createElement('a');
    link.href = url; link.download = app.meta.name.replace(/\.archifactory\.json$|\.json$/, '') + '.decisions.json';
    document.body.appendChild(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // ---------- proposals: what a non-human author proposed, waiting for the human ----------
  // A chain proposed by an agent / a script, or any chain holding steps still marked proposedBy; a pending step;
  // a proposed decision; a district proposed by a non-human author. Keys (data-prop) are stable ids, read by tests.
  function proposals() {
    const m = app.scene.model, out = [];
    for (const c of m.chains) {
      const steps = c.steps.filter(s => s.proposedBy);
      const mine = c.status === 'proposed' && c.provenance.proposedBy !== 'human';
      if (mine || steps.length) out.push({ t: 'chain', c, steps, mine });
    }
    for (const d of m.designed.decisions) if (d.status === 'proposed') out.push({ t: 'decision', d });
    for (const d of m.designed.districts) if (d.status === 'proposed' && d.author !== 'human') out.push({ t: 'district', d });
    return out;
  }
  const btns = (data, canAccept = true, canReject = true) =>
    `<span class="ctl">${canAccept ? `<button class="mini ok" data-act="propAccept" ${data}>Accepter</button>` : ''}`
    + `${canReject ? `<button class="mini no" data-act="propReject" ${data}>Rejeter</button>` : ''}</span>`;
  function renderProposals() {
    const el = $('proposals');
    if (!el || !app) return;
    if (!on()) { el.innerHTML = '<p class="hint">Revue possible quand le modèle est servi (python -m archifactory.viewer serve MODELE).</p>'; return; }
    const list = proposals();
    if (!list.length) { el.innerHTML = '<p class="hint">Aucune proposition en attente.</p>'; return; }
    el.innerHTML = '<ul id="propList">' + list.map(p => {
      if (p.t === 'chain') {
        const c = p.c, data = `data-kind="chain" data-chain="${esc(c.id)}"`;
        return `<li data-prop="chain:${esc(c.id)}">${btns(data, c.steps.length > 0 && c.status !== 'validated', p.mine)}`
          + `<b>⛓ ${esc(c.name)}</b><span class="src">chaîne · ${esc(c.provenance.proposedBy)} · ${c.steps.length} étape(s)${c.steps.length ? '' : ' — rien à accepter'}</span>`
          + (p.steps.length ? '<ul>' + p.steps.map(st => {
            const sd = `data-kind="step" data-chain="${esc(c.id)}" data-step="${esc(st.id)}"`;
            return `<li data-prop="step:${esc(c.id)}:${esc(st.id)}">${btns(sd)}<b>${c.steps.indexOf(st) + 1}. ${esc(st.title)}</b>`
              + `<span class="src">étape · ${esc(st.proposedBy)}</span>`
              + st.anchors.map(a => `<span class="anchor${a.status === 'broken' ? ' bad' : ''}">${esc(a.element)} — ${esc(a.code.file)}:${a.code.line} ${esc(a.code.symbol)}</span>`).join('') + '</li>';
          }).join('') + '</ul>' : '') + '</li>';
      }
      const d = p.d;
      if (p.t === 'decision') return `<li data-prop="decision:${esc(d.id)}">${btns(`data-kind="decision" data-id="${esc(d.id)}"`)}`
        + `<b>${GLYPH[d.kind || 'note']} ${esc(d.title)}</b><span class="src">décision · ${KIND_FR[d.kind || 'note']} · ${esc(d.author)}</span></li>`;
      return `<li data-prop="district:${esc(d.id)}">${btns(`data-kind="district" data-id="${esc(d.id)}"`)}`
        + `<b>▦ ${esc(d.name)}</b><span class="src">quartier · ${esc(d.author)} · ${d.members.length} bloc(s)</span></li>`;
    }).join('') + '</ul>';
  }
  // Accepter / Rejeter: the human op that settles one proposal.
  function review(accept, ds) {
    switch (ds.kind) {
      case 'chain': ops([accept ? { op: 'chain.validate', chain: ds.chain } : { op: 'chain.remove', id: ds.chain }], 'rebuild'); break;
      case 'step': ops([{ op: accept ? 'chain.step.accept' : 'chain.step.remove', chain: ds.chain, step: ds.step }], 'rebuild'); break;
      case 'decision': ops([{ op: 'decision.status', id: ds.id, status: accept ? 'accepted' : 'rejected' }], 'decisions'); break;
      case 'district': ops([accept ? { op: 'district.validate', id: ds.id } : { op: 'district.delete', id: ds.id }], 'rebuild'); break;
      default: break;
    }
  }

  // ---------- state chip ----------
  function renderState() {
    const el = $('saveState');
    if (!el || !app) return;
    if (!on()) { el.textContent = 'lecture seule — python -m archifactory.viewer serve MODELE pour éditer'; el.className = 'state ro'; return; }
    const ed = app.meta.edit;
    el.className = 'state' + (E.error ? ' err' : E.pending ? ' busy' : '');
    el.textContent = E.error ? '⚠ ' + E.error
      : E.pending ? 'enregistrement…'
      : `journal ${ed.journal} · ${ed.lines || 0} lignes${ed.conflicts && ed.conflicts.length ? ` · ${ed.conflicts.length} conflit(s)` : ''} · Ctrl+Z / Ctrl+Y`;
  }

  AF.edit = { bind, wire, moved, classMoved, pickElement, undo, redo, nodePanel, decisionInfo, chainTools, chainControls, stepControls,
    renderDecisions, renderProposals, decisionsExport, renderState, stopPicking: () => { E.picking = null; renderState(); },
    get enabled() { return on(); }, get picking() { return E.picking; },
    status: () => ({ pending: E.pending, error: E.error, picking: E.picking, sent: E.sent, polled: E.polled, ...(app && app.meta.edit ? app.meta.edit : {}) }) };
})(window.AF = window.AF || {});
