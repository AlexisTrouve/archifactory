'use strict';
// =============================================================================
// model.js — load a document and turn it into the SCENE TREE the other modules draw.
// WHAT : AF.model.load(raw) accepts a bundle (python -m archifactory.viewer) or a bare model file;
//        AF.model.buildScene(model, code) builds root -> group (district or solo) -> block -> class -> member,
//        the display children under the rule of 15 (« … N autres » buckets), the flows between ports, and
//        the chains resolved against the tree (an anchor that resolves nowhere is BROKEN, and says so).
// WHY  : every later stage (layout, routing, budget, render) reads only this tree: nothing is hard-coded
//        for one model. The zoom levels are not stored (docs/langage.md §4): they ARE this containment tree.
// HOW  : a block outside every district is wrapped in an invisible "solo" group, so every block sits at
//        the same depth (root/group/block): the gates and lattices then work the same for all of them.
// =============================================================================
(function (AF) {
  const MOD_SHOW = 6;     // classes drawn by name inside a block; the rest fold into alphabetical buckets
  const MOD_BUCKETS = 3;  // … into at most this many buckets (opening a block costs <= 9 readable cards)
  const MEM_MAX = 10;     // children of a class or a bucket
  const IMP_MAX = 6;      // members kept by name when a class is folded (trains, pins, chain first)

  // ---------- loading ----------
  function load(raw) {
    const isBundle = raw && typeof raw === 'object' && raw.bundle && raw.model;
    const model = isBundle ? raw.model : raw;
    const problems = [];
    if (!model || typeof model !== 'object') problems.push('le fichier ne contient pas un objet JSON');
    else {
      if (model.format !== 'archifactory/0') problems.push(`format « ${model.format} » (attendu archifactory/0)`);
      const ex = model.extracted;
      if (!ex) problems.push('couche extracted absente');
      else for (const k of ['units', 'carriers', 'ports', 'flows', 'relations']) if (!Array.isArray(ex[k])) problems.push(`extracted.${k} absent`);
      if (!model.designed || !model.designed.layout) problems.push('couche designed absente');
      if (!Array.isArray(model.chains)) problems.push('chains absent');
    }
    if (problems.length) throw new Error('Modèle refusé : ' + problems.join(' ; '));
    const code = isBundle ? raw.code : { status: 'absent', reason: 'modèle chargé sans bundle : le code n’est pas embarqué (python -m archifactory.viewer build MODELE --source-root CHECKOUT).' };
    // `edit` is present when the bundle comes from the edit server (python -m archifactory.viewer serve MODEL)
    return { model, code, validation: isBundle ? raw.validation : null, name: isBundle ? raw.name : 'modèle', edit: isBundle ? raw.edit || null : null };
  }

  // ---------- scene ----------
  function buildScene(model, code) {
    const ex = model.extracted, ds = model.designed;
    const nodes = new Map();
    const add = n => { n.children = n.children || []; nodes.set(n.id, n); return n; };
    const root = add({ id: 'root', kind: 'root', name: ex.source.repository, parent: null });

    // blocks, classes / free functions, members — the parent tree of the extracted layer
    const modules = [];
    for (const u of ex.units) if (u.kind === 'module') modules.push(add({ id: u.id, kind: 'm', unit: u, name: u.name, stations: [], ports: [] }));
    for (const u of ex.units) if (u.kind === 'class' || u.kind === 'function') {
      const m = nodes.get(u.parent);
      if (!m || m.kind !== 'm') continue;
      const c = add({ id: u.id, kind: 'c', fn: u.kind === 'function', unit: u, name: u.name, parent: m, mod: m });
      m.children.push(c);
    }
    for (const u of ex.units) if (u.kind === 'member') {
      const c = nodes.get(u.parent);
      if (!c || c.kind !== 'c') continue;
      c.children.push(add({ id: u.id, kind: 'x', unit: u, name: u.name, parent: c, mod: c.mod, cls: c }));
    }

    // districts, then a solo group for every block no district claims
    const groups = [], inGroup = new Set();
    for (const d of ds.districts) {
      const members = d.members.map(id => nodes.get(id)).filter(m => m && m.kind === 'm' && !inGroup.has(m.id));
      if (!members.length) continue;
      const g = add({ id: d.id, kind: 'q', name: d.name, district: d, parent: root, children: members, stations: [] });
      members.forEach(m => { m.parent = g; inGroup.add(m.id); });
      groups.push(g);
    }
    for (const m of modules) if (!inGroup.has(m.id)) {
      const g = add({ id: 'solo:' + m.id, kind: 'q', solo: true, name: m.name, parent: root, children: [m], stations: [] });
      m.parent = g; groups.push(g);
    }
    root.children = groups;

    // ports and flows
    const ports = new Map(), flows = [];
    for (const p of ex.ports) {
      const m = nodes.get(p.unit);
      if (!m) continue;
      const rec = { id: p.id, p, mod: m, flows: [] };
      ports.set(p.id, rec); m.ports.push(rec);
    }
    for (const f of ex.flows) {
      const a = ports.get(f.from), b = ports.get(f.to);
      if (!a || !b || a.mod === b.mod) continue;
      const rec = { id: f.id, f, kind: f.kind, carrier: f.carrier, from: a, to: b, ma: a.mod, mb: b.mod };
      a.flows.push(rec); b.flows.push(rec); flows.push(rec);
    }
    const flowById = new Map(flows.map(f => [f.id, f]));

    // what touches a member / a class: the station sites are what ties a gare to the UML (docs/langage.md §3)
    const classOf = n => !n ? null : n.kind === 'x' ? n.cls : n.kind === 'c' ? n : null;
    const memberFlows = new Map(), classSites = new Map();
    for (const rec of ports.values()) for (const s of rec.p.sites) {
      const n = nodes.get(s.unit), c = classOf(n);
      if (c) classSites.set(c.id, (classSites.get(c.id) || 0) + 1);
      if (n && n.kind === 'x') for (const f of rec.flows) {
        if (!memberFlows.has(n.id)) memberFlows.set(n.id, []);
        memberFlows.get(n.id).push({ f, dir: rec.p.direction });
      }
    }

    const chains = resolveChains(model, nodes, ports, flowById, flows);
    const pinned = new Set(ds.layout.pins || []);
    const chainIds = new Set();
    for (const ch of chains) for (const st of ch.steps) for (const a of st.anchors) for (const n of a.nodes) chainIds.add(n.id);

    // ---------- display children under the rule of 15 ----------
    const placements = new Map(ds.layout.placements.map(p => [p.unit, p]));
    const memberScore = x => (pinned.has(x.id) ? 1000 : 0) + (chainIds.has(x.id) ? 300 : 0) + 10 * (memberFlows.get(x.id) || []).length;
    const classScore = c => (c.unit.stereotype === 'module' || c.name === c.mod.name ? 1e4 : 0) + (placements.has(c.id) ? 2000 : 0)
      + (pinned.has(c.id) || c.children.some(x => pinned.has(x.id)) ? 1000 : 0)
      + (chainIds.has(c.id) || c.children.some(x => chainIds.has(x.id)) ? 300 : 0) + 10 * (classSites.get(c.id) || 0) + 0.01 * c.children.length;
    let bucketSeq = 0;
    function makeBucket(owner, items, of) {
      const b = { id: `bucket:${owner.id}#${bucketSeq++}`, kind: 'b', of, items, owner, mod: owner.mod || owner,
        name: items[0].name + ' … ' + items[items.length - 1].name, children: [] };
      nodes.set(b.id, b);
      b.kids = items.length <= MEM_MAX ? items : bucketize(b, items, MEM_MAX, of);
      for (const k of b.kids) k.dparent = b;
      return b;
    }
    function bucketize(owner, list, slots, of) {
      if (list.length <= slots) return list;
      const sorted = [...list].sort((a, b) => a.name.localeCompare(b.name));
      const size = Math.ceil(sorted.length / Math.max(1, slots)), out = [];
      for (let i = 0; i < sorted.length; i += size) out.push(makeBucket(owner, sorted.slice(i, i + size), of));
      return out;
    }
    root.kids = groups;
    for (const g of groups) { g.kids = g.children; g.children.forEach(m => { m.dparent = g; }); }
    for (const m of modules) {
      const cs = [...m.children].sort((a, b) => classScore(b) - classScore(a) || a.name.localeCompare(b.name));
      if (cs.length <= MOD_SHOW + MOD_BUCKETS) m.kids = cs;
      else m.kids = [...cs.slice(0, MOD_SHOW), ...bucketize(m, cs.slice(MOD_SHOW), MOD_BUCKETS, 'c')];
      m.kids.forEach(k => { k.dparent = m; });
    }
    for (const n of nodes.values()) if (n.kind === 'c') {
      const imp = n.children.filter(x => memberScore(x) > 0).sort((a, b) => memberScore(b) - memberScore(a)).slice(0, IMP_MAX);
      const rest = n.children.filter(x => !imp.includes(x));
      n.kids = n.children.length <= MEM_MAX ? [...imp, ...rest] : [...imp, ...bucketize(n, rest, MEM_MAX - imp.length, 'x')];
      n.kids.forEach(k => { if (!k.dparent) k.dparent = n; });
    }
    for (const n of nodes.values()) if (n.kind === 'x') n.kids = [];

    const scene = { model, code, root, nodes, modules, groups, ports, flows, flowById, memberFlows, classSites, chains, pinned,
      placements, portSides: new Map(ds.layout.portSides.map(s => [s.port, s])) };
    resolveDecisions(scene);
    return scene;
  }

  // ---------- decisions (phase 3) ----------
  // What each decision marks on the map: the boxes and the tracks it is about (and, for a move, the target
  // block). A decision whose elements are gone (`gone`, set by the materialisation) is kept and listed, marked.
  // Rejected / superseded decisions are listed, not drawn. scene.cutFlows = trains a decision wants cut.
  const DRAWN = new Set(['proposed', 'accepted']);
  function resolveDecisions(scene) {
    const { nodes, ports, flowById, flows } = scene;
    scene.cutFlows = new Set();
    scene.decisions = scene.model.designed.decisions.map(d => {
      const out = { d, id: d.id, kind: d.kind || 'note', nodes: [], flows: [], drawn: DRAWN.has(d.status) };
      for (const ref of d.about) {
        const kind = ref.split(':')[0];
        if (nodes.has(ref)) out.nodes.push(nodes.get(ref));
        else if (kind === 'flow' && flowById.has(ref)) out.flows.push(flowById.get(ref));
        else if (kind === 'port' && ports.has(ref)) { const p = ports.get(ref); out.nodes.push(p.mod); out.flows.push(...p.flows); }
        else if (['topic', 'view', 'packet', 'call', 'include'].includes(kind)) out.flows.push(...flows.filter(f => f.carrier === ref));
      }
      if (out.kind === 'cut' && out.drawn) out.flows.forEach(f => scene.cutFlows.add(f.id));
      // the badge of a flow sits on its receiving block, like a chain step's
      out.hosts = [...out.nodes, ...out.flows.map(f => f.mb)];
      return out;
    });
  }
  // A light refresh after a decision op: no layout, no routing — only what the decisions mark.
  function setDecisions(scene, designed) {
    scene.model.designed.decisions = designed.decisions;
    resolveDecisions(scene);
  }

  // The display path of a node: root ... node, through buckets (what the zoom opens, in order).
  function dpath(n) { const o = []; for (let x = n; x; x = x.dparent || (x.kind === 'root' ? null : x.parent)) o.push(x); return o.reverse(); }

  // ---------- chains ----------
  // Each anchor resolves to what it lights: nodes (blocks, classes, members), flows, ports. An anchor whose
  // element is not on the map is broken even if the document still says ok (it was written for another
  // extraction); its badge then goes to the unit that holds the anchor's code line, if one does.
  function resolveChains(model, nodes, ports, flowById, flows) {
    const byFile = new Map();
    for (const u of model.extracted.units) if (u.kind !== 'module' && nodes.has(u.id)) {
      if (!byFile.has(u.origin.file)) byFile.set(u.origin.file, []);
      byFile.get(u.origin.file).push(u);
    }
    const rels = new Map(model.extracted.relations.map(r => [r.id, r]));
    return model.chains.map(c => ({
      c, id: c.id, name: c.name,
      steps: c.steps.map((s, i) => ({ s, n: i + 1, anchors: s.anchors.map(a => {
        const el = a.element, kind = el.split(':')[0], out = { a, nodes: [], flows: [], ports: [], badge: null };
        if (kind === 'module' || kind === 'class' || kind === 'function' || kind === 'member') { const n = nodes.get(el); if (n) out.nodes.push(n); }
        else if (kind === 'port') { const p = ports.get(el); if (p) { out.ports.push(p); out.nodes.push(p.mod); } }
        else if (kind === 'flow') { const f = flowById.get(el); if (f) { out.flows.push(f); out.nodes.push(f.ma, f.mb); } }
        else if (kind === 'rel') { const r = rels.get(el); if (r) for (const id of [r.from, r.to]) if (nodes.has(id)) out.nodes.push(nodes.get(id)); }
        else { const fl = flows.filter(f => f.carrier === el); out.flows.push(...fl); fl.forEach(f => out.nodes.push(f.ma, f.mb));
               for (const p of ports.values()) if (p.p.carrier === el && !out.nodes.includes(p.mod)) out.nodes.push(p.mod); }
        out.resolved = out.nodes.length > 0 || out.flows.length > 0;
        out.broken = a.status === 'broken' || !out.resolved;
        out.reason = a.status === 'broken' ? (a.reason || 'broken') : !out.resolved ? 'element-gone' : null;
        // badge target: the element itself (a flow badges its receiving block), else the unit holding the code line
        out.badge = out.flows.length && kind === 'flow' ? out.flows[0].mb : out.nodes[out.nodes.length - 1] || null;
        if (!out.badge) {
          const cands = (byFile.get(a.code.file) || []).slice().sort((x, y) => Math.abs(x.origin.line - a.code.line) - Math.abs(y.origin.line - a.code.line));
          if (cands.length) { out.badge = nodes.get(cands[0].id); out.fallback = true; }
        }
        return out;
      }) })),
    }));
  }

  AF.model = { load, buildScene, dpath, setDecisions, MEM_MAX };
})(window.AF = window.AF || {});
