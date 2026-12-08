/* data.js: the Research page's data layer. It holds the record as the tracking service sends it: the seven tables
   (vocabulary, work, link, blob, worker, message, event), each a list of rows keyed by the table's own columns (a
   row's `data` is an object), and `meta` (researcher_id: the user's worker id; project_id: the project's id; now:
   the service's time; point: where the record was read).
   load(answer) takes the answer of api/record. fold(answer) folds in an answer of api/changes by the rows' keys: a
   row whose key is held already replaces it, a new one is added; it returns {<table>: [keys of the rows added or
   changed]}, or null when nothing changed. Nothing here writes to the service.
   Lookups, for the views:
     sessions()          the sessions' ids, newest first
     helpers(id)         the ids of the helpers a session started, in the order they started
     worker(id)          a worker's row, or null; work(id) a piece of work's row, or null
     name(id)            what the page calls a worker: what it was asked (its brief's first line); "You" for the user
     kind(id)            its kind ("work session", or a helper's type), as the record words it
     runtimeName(id)     the runtime that ran it, as people name it ("Claude Code", "pi")
     byHandle(handle)    the row of the piece of work a handle names (w12: the piece whose `recorded` event is number
                         12, as the service prints it and rs-track reads it), or null when no piece of the record has it
     rows(table), meta(), point(), now(), researcher(), loaded(), version()
   The general reads of a piece (a row of work) or a worker, by id, for every view:
     row(id)             its row, a piece's or a worker's, or null
     type(id)            a piece's type (finding, question, ...); "worker" for a session, a helper or the user; "run"
                         for a worker of mode job (a check's run, a registered job)
     state(id), data(id) its state; its data (an object, {} when none)
     level(id)           a finding's level (minor, major); '' for anything else
     when(id)            when it was recorded (a piece) or started (a worker)
     scopeOf(id)         its package (or the project): a package is its own; '' when none
     questionOf(id)      its question: a question is its own; '' when none
     rec(id), actor(id)  a piece's `recorded` event, and the worker that recorded it
     sessionOf(id)       a worker's session: a session is its own, a helper or a run that of what launched it
     eventsOf(id)        a piece's events, oldest first; events() every event in time order
     links(id, rel), linksTo(id, rel)   the links from a piece and to it (of one relation, or all), in their order
     targets(id, rel), sources(id, rel) the pieces at their other ends
     tags(id)            the tags a piece carries; figure(id) a finding's figure; checks(id) a finding's checks
     typeInfo(type)      a type's row of the vocabulary: {main: its main text field or null, fields: {...}}
     readsBack(rel)      how a relation reads from its other end ("rests on": "what rests on this")
     root(), packages()  the project's scope row's id; the packages' ids, in the order they were recorded
     questions()         the questions' ids, oldest first; findingsOf(q, level) a question's findings (of a level)
     standing(id)        a finding's standing: withdrawn, not raised, checked, objected, being checked, not checked
     universe()          what the views list: every piece but the project, its packages and the tags, and every
                         worker but the user
   What depends on the links and the pieces is worked out once per version of the record and dropped when it moves;
   what depends on the events alone (written once, never changed) is kept by the number of events, since the version
   moves at every look that finds any worker row changed. */
var DB = (function () {
  'use strict';
  var TABLES = ['vocabulary', 'work', 'link', 'blob', 'worker', 'message', 'event'];
  function byId(r) { return String(r.id); }
  var KEY = { vocabulary: function (r) { return r.type + '\u0000' + r.word; }, work: byId, link: byId, blob: function (r) { return r.hash; }, worker: byId, message: byId, event: byId };
  var RUNTIMES = { claude: 'Claude Code', pi: 'pi' };
  var D = null, AT = {}, VER = 0, MEMO = {}, EMEMO = {}, ECOUNT = -1;

  /* ---------- loading and folding ---------- */
  function check(answer) {   // an answer that is not the shape the service sends is an error, never half folded in
    var ok = answer && typeof answer === 'object' && answer.meta && typeof answer.meta.point === 'string' &&
      TABLES.every(function (t) { return Array.isArray(answer[t]); });
    if (!ok) throw new Error('The tracking service sent an answer that is not a record.');
  }
  function load(answer) {
    check(answer);
    D = { meta: {} }; AT = {}; EMEMO = {}; ECOUNT = -1;
    TABLES.forEach(function (t) { D[t] = []; AT[t] = {}; });
    fold(answer);
  }
  function fold(answer) {
    check(answer);
    var changed = {}, any = false;
    TABLES.forEach(function (t) {
      var ks = [], at = AT[t], rows = D[t];
      answer[t].forEach(function (r) {
        var k = KEY[t](r), i = at[k];
        if (i === undefined) { at[k] = rows.length; rows.push(r); ks.push(k); }
        else if (JSON.stringify(rows[i]) !== JSON.stringify(r)) { rows[i] = r; ks.push(k); }
      });
      changed[t] = ks;
      if (ks.length) any = true;
    });
    D.meta = answer.meta;
    if (!any) return null;
    VER++; MEMO = {};
    return changed;
  }
  function memo(key, fn) { if (MEMO[key] === undefined) MEMO[key] = fn(); return MEMO[key]; }
  /* what depends on the events alone: kept while the number of events stays the same */
  function ememo(key, fn) {
    if (ECOUNT !== D.event.length) { EMEMO = {}; ECOUNT = D.event.length; }
    if (EMEMO[key] === undefined) EMEMO[key] = fn();
    return EMEMO[key];
  }
  function cmp(a, b) { return a < b ? -1 : a > b ? 1 : 0; }

  /* ---------- rows ---------- */
  function rows(t) { return D ? D[t] : []; }
  function find(t, k) { var i = D ? AT[t][k] : undefined; return i === undefined ? null : D[t][i]; }
  function worker(id) { return find('worker', id); }
  function work(id) { return find('work', id); }
  function meta() { return D ? D.meta : {}; }

  /* ---------- workers ---------- */
  function sessions() {
    return memo('sessions', function () {
      return D.worker.filter(function (w) { return w.mode === 'session'; })
        .sort(function (a, b) { return cmp(b.started_at, a.started_at) || cmp(b.id, a.id); })
        .map(function (w) { return w.id; });
    });
  }
  function helpers(id) {
    return memo('helpers|' + id, function () {
      return D.worker.filter(function (w) { return w.parent_id === id && w.mode === 'subagent'; })
        .sort(function (a, b) { return cmp(a.started_at, b.started_at) || cmp(a.id, b.id); })
        .map(function (w) { return w.id; });
    });
  }
  function runtimeName(id) { var w = worker(id); return w && w.runtime ? RUNTIMES[w.runtime] || w.runtime : ''; }
  function name(id) {
    var w = worker(id);
    if (!w) { var p = work(id); return p ? p.name : ''; }
    if (w.mode === 'researcher') return 'You';
    if (w.mode === 'job') return w.name;   // a check's run ("the referee", "the re-run") or a registered job: its row's name
    var first = String(w.brief || '').split('\n').map(function (l) { return l.trim(); }).filter(Boolean)[0];
    if (first) return first;
    // nothing was asked yet (a session whose first turn has not ended): its runtime and what it is
    return (runtimeName(id) ? runtimeName(id) + ' ' : '') + (w.mode === 'session' ? 'session' : 'helper');
  }
  function kind(id) { var r = worker(id) || work(id); return r ? r.kind : ''; }

  /* ---------- handles ---------- */
  function byHandle(h) {
    var m = /^w([0-9]+)$/.exec(String(h)); if (!m || !D) return null;
    var at = ememo('handles', function () {   // the number of each `recorded` event: the piece it recorded
      var o = Object.create(null);
      D.event.forEach(function (e) { if (e.verb === 'recorded') o[String(e.id)] = e.work_id; });
      return o;
    });
    var id = at[String(Number(m[1]))];   // w012 reads as w12, as the service reads it
    return id === undefined ? null : work(id);
  }

  /* ---------- a piece or a worker ---------- */
  function row(id) { return work(id) || worker(id); }
  function type(id) {
    var p = work(id); if (p) return p.type;
    var w = worker(id); return w ? (w.mode === 'job' ? 'run' : 'worker') : '';
  }
  function state(id) { var r = row(id); return r ? r.state : ''; }
  function data(id) { var r = row(id); return (r && r.data) || {}; }
  function level(id) { var p = work(id); return p && p.type === 'finding' ? (p.data && p.data.level) || '' : ''; }
  function when(id) { var r = row(id); return r ? (r.made_at || r.started_at || '') : ''; }
  function scopeOf(id) {
    var p = work(id); if (p) return p.type === 'scope' ? id : p.scope_id || '';
    var w = worker(id); return (w && w.scope_id) || '';
  }
  function questionOf(id) { var p = work(id); return p ? (p.type === 'question' ? id : p.question_id || '') : ''; }
  function sessionOf(id) {
    var w = worker(id), seen = {};
    while (w && w.mode !== 'session' && w.parent_id && !seen[w.id]) { seen[w.id] = 1; w = worker(w.parent_id); }
    return w && w.mode === 'session' ? w.id : '';
  }

  /* ---------- the events: in time order, and by piece ---------- */
  function events() {
    return ememo('events', function () {
      return D.event.slice().sort(function (a, b) { return cmp(a.at, b.at) || a.id - b.id; });
    });
  }
  function eventIndex() {
    return ememo('byPiece', function () {
      var by = Object.create(null), recd = Object.create(null);
      D.event.forEach(function (e) {
        if (!e.work_id) return;
        (by[e.work_id] = by[e.work_id] || []).push(e);
        if (e.verb === 'recorded' && !recd[e.work_id]) recd[e.work_id] = e;
      });
      Object.keys(by).forEach(function (k) { by[k].sort(function (a, b) { return a.id - b.id; }); });
      return { by: by, rec: recd };
    });
  }
  function eventsOf(id) { return eventIndex().by[id] || []; }
  function rec(id) { return eventIndex().rec[id] || null; }
  function actor(id) { var e = rec(id); return e ? e.actor_id : ''; }

  /* ---------- the links ---------- */
  function linkIndex() {
    return memo('links', function () {
      var from = Object.create(null), to = Object.create(null);
      D.link.forEach(function (l) { (from[l.from_id] = from[l.from_id] || []).push(l); (to[l.to_id] = to[l.to_id] || []).push(l); });
      function order(ls) { ls.sort(function (a, b) { return ((a.position === null || a.position === undefined ? 0 : a.position) - (b.position === null || b.position === undefined ? 0 : b.position)) || cmp(a.made_at, b.made_at) || cmp(a.id, b.id); }); }
      Object.keys(from).forEach(function (k) { order(from[k]); });
      Object.keys(to).forEach(function (k) { order(to[k]); });
      return { from: from, to: to };
    });
  }
  function links(id, rel) { return (linkIndex().from[id] || []).filter(function (l) { return !rel || l.relation === rel; }); }
  function linksTo(id, rel) { return (linkIndex().to[id] || []).filter(function (l) { return !rel || l.relation === rel; }); }
  function targets(id, rel) { return links(id, rel).map(function (l) { return l.to_id; }); }
  function sources(id, rel) { return linksTo(id, rel).map(function (l) { return l.from_id; }); }
  function tags(id) { return targets(id, 'tagged'); }
  function figure(id) { return targets(id, 'shows')[0] || ''; }
  function checks(id) { return sources(id, 'checks'); }

  /* ---------- the vocabulary ---------- */
  function typeInfo(t) {
    return memo('type|' + t, function () {
      var v = find('vocabulary', 'type\u0000' + t), f = null;
      try { f = v && v.fields ? JSON.parse(v.fields) : null; } catch (e) { f = null; SHELL.notice('This page cannot read how the record describes the type "' + t + '", so the texts of its pieces are left out of their cards.'); }
      return { main: f && f.main ? f.main : null, fields: (f && f.fields) || {} };
    });
  }
  function readsBack(rel) { var v = find('vocabulary', 'relation\u0000' + rel); return v && v.reads_back ? v.reads_back : rel; }

  /* ---------- the project, its packages and questions ---------- */
  function byTime(ids) { return ids.sort(function (a, b) { return cmp(when(a), when(b)) || cmp(a, b); }); }
  function root() { var r = work(meta().project_id); return r ? r.id : ''; }   // the project's scope row, as meta names it
  function packages() { return memo('packages', function () { return byTime(D.work.filter(function (p) { return p.type === 'scope' && p.id !== root(); }).map(function (p) { return p.id; })); }); }
  function questions() { return memo('questions', function () { return byTime(D.work.filter(function (p) { return p.type === 'question'; }).map(function (p) { return p.id; })); }); }
  function findingsOf(q, lvl) {
    return memo('fo|' + q + '|' + (lvl || ''), function () {
      return byTime(D.work.filter(function (p) { return p.type === 'finding' && p.question_id === q && (!lvl || p.data.level === lvl); }).map(function (p) { return p.id; }));
    });
  }

  /* ---------- a finding's standing ---------- */
  var MARKS = { checked: 1, objected: 1, 'being checked': 1 };   // the marks the service writes on a finding that has checks
  function standing(id) {
    var p = work(id); if (!p || p.type !== 'finding') return '';
    if (p.state === 'withdrawn') return 'withdrawn';
    if (level(id) !== 'major') return 'not raised';
    var m = p.data && p.data.mark;
    return MARKS[m] ? m : 'not checked';   // a finding never checked keeps no mark
  }

  /* ---------- what the views list ---------- */
  function universe() {
    return memo('universe', function () {
      var me = meta().researcher_id;
      return D.work.filter(function (p) { return p.type !== 'scope' && p.type !== 'tag'; }).map(function (p) { return p.id; })
        .concat(D.worker.filter(function (w) { return w.id !== me && w.mode !== 'researcher'; }).map(function (w) { return w.id; }));
    });
  }

  return { TABLES: TABLES, load: load, fold: fold, loaded: function () { return !!D; }, version: function () { return VER; },
    rows: rows, worker: worker, work: work, meta: meta, point: function () { return meta().point; }, now: function () { return meta().now; },
    researcher: function () { return meta().researcher_id; }, sessions: sessions, helpers: helpers, name: name, kind: kind, runtimeName: runtimeName, byHandle: byHandle,
    row: row, type: type, state: state, data: data, level: level, when: when, scopeOf: scopeOf, questionOf: questionOf, sessionOf: sessionOf,
    events: events, eventsOf: eventsOf, rec: rec, actor: actor, links: links, linksTo: linksTo, targets: targets, sources: sources, tags: tags,
    figure: figure, checks: checks, typeInfo: typeInfo, readsBack: readsBack, root: root, packages: packages, questions: questions,
    findingsOf: findingsOf, standing: standing, universe: universe };
})();
