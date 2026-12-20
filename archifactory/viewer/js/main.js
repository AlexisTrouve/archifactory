'use strict';
// =============================================================================
// main.js — boot: find a model (embedded bundle, ?model=, open / drop), build the scene, show it, time it.
// WHAT : the only place that chains the stages: load -> scene -> layout -> stations -> routing -> first frame.
// WHY  : the report needs the cost of a first render on a real-sized model (thousands of units): every stage is timed
//        into app.perf, read by window.__af.perf. A model that cannot be read is refused with its reason,
//        on screen, never half-drawn.
// HOW  : `?model=<url>` is fetched relative to the page (the serve command answers *.archifactory.json with a
//        bundle, so the code comes along); without it, a page served over http asks `api/session` (the edit
//        server of one model, phase 3); a dropped or opened file is read with FileReader (no network).
// =============================================================================
(function (AF) {
  const $ = id => document.getElementById(id);

  // Model -> drawable scene (tree, layout, stations, tracks), timed into perf. Also what an edit that changes the
  // map's structure (districts, chains, undo / redo) calls to rebuild it from the journal's materialisation.
  function sceneOf(model, code, perf = {}) {
    let t = performance.now();
    const scene = AF.model.buildScene(model, code);
    perf.sceneMs = performance.now() - t; t = performance.now();
    AF.layout.layoutAll(scene);
    AF.budget.prepare(scene);
    perf.layoutMs = performance.now() - t;
    AF.routing.buildStations(scene);
    perf.routeMs = AF.routing.relayoutAll(scene);
    return scene;
  }
  AF.main = { sceneOf };

  function start(raw, t0) {
    const perf = {};
    const loaded = AF.model.load(raw);
    const scene = sceneOf(loaded.model, loaded.code, perf);
    const t = performance.now();
    const app = AF.ui.createApp($('cv'), scene, { name: loaded.name, validation: loaded.validation, perf, edit: loaded.edit });
    AF.ui.show(app);
    perf.firstFrameMs = performance.now() - t;
    perf.firstRenderMs = performance.now() - t0;   // from the parsed document to the first drawn frame
    $('error').hidden = true;
  }
  function fail(err) {
    $('error').hidden = false;
    $('error').textContent = String(err && err.message ? err.message : err);
    console.warn('archifactory viewer:', err);
  }
  function fromText(text) {
    const t0 = performance.now();
    let raw;
    try { raw = JSON.parse(text); } catch (e) { fail('Fichier illisible : ce n’est pas du JSON (' + e.message + ')'); return; }
    try { start(raw, t0); } catch (e) { fail(e); }
  }
  function openFile(file) {
    const reader = new FileReader();
    reader.onload = () => fromText(reader.result);
    reader.onerror = () => fail('Lecture du fichier impossible : ' + file.name);
    reader.readAsText(file);
  }

  AF.ui.attach(openFile);
  const embedded = $('af-bundle').textContent.trim();
  const param = new URLSearchParams(location.search).get('model');
  if (embedded && embedded !== 'null') fromText(embedded);
  else if (param) fetch(param).then(r => { if (!r.ok) throw new Error(`?model=${param} : HTTP ${r.status}`); return r.text(); }).then(fromText).catch(fail);
  else if (location.protocol.startsWith('http')) {
    // served by `python -m archifactory.viewer serve MODEL`: the session is the edited model; any other server
    // (serve --root) answers 404 and the page waits for a file
    fetch('api/session').then(r => (r.ok ? r.text().then(fromText) : ($('empty').hidden = false))).catch(() => { $('empty').hidden = false; });
  } else $('empty').hidden = false;
})(window.AF = window.AF || {});
