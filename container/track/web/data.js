/* data.js: the Research page's data layer. It holds the record as the tracking service sends it: the seven tables
   (vocabulary, work, link, blob, worker, message, event), each a list of rows keyed by the table's own columns (a
   row's `data` is an object), and `meta` (researcher_id: the user's worker id; project_id: the project's id; now:
   the service's time; point: where the record was read; api: the read interface's version, absent from a service
   before it (read as 0); live: false when the project is stopped and a read-only reader answers, absent or true while
   it runs). The meta kept is the latest answer's, whether or not its rows changed anything; the shell reads api and
   live from it (SHELL.live()).
   load(answer) takes the answer of api/record. fold(answer) folds in an answer of api/changes by the rows' keys: a
   row whose key is held already replaces it, a new one is added. A link taken off (an `unlinked` or `untagged`
   event) deletes its row in the record, and an answer only ever carries rows that exist: for each such event the
   answer carries every link row still holding its two ends and relation (the service reads the links an event names
   by those three), so a held row of those three that the answer does not carry is dropped. It returns {<table>:
   [keys of the rows added, changed or dropped]}, or null when nothing changed. Nothing here writes to the service.
   Lookups, for the views:
     sessions()          the sessions' ids, newest first, but the empty ones
     empty(id)           whether a session is one in which nothing happened (Claude Code started only to sign in, then
                         quit): it has ended, has no last message and an empty brief, and no event names it, as its
                         actor or as its session, but a take (its start takes the project or a package by itself). The
                         page leaves it out wherever it lists sessions: sessions(), workersIn(), the Agents level,
                         universe()
     helpers(id)         the ids of the helpers a session started, in the order they started
     worker(id)          a worker's row, or null; work(id) a piece of work's row, or null
     name(id)            what the page calls a worker: what it was asked (its brief's first line); "You" for the user;
                         a session the import rebuilt from a memory's journal (rebuilt), its kind and its dates
     rebuilt(id)         whether a session is one the import of a researcher project rebuilt from a memory's journal:
                         imported (data.imported) with no chat (no data.source_id, which a session imported from its
                         chat has), so nothing says what it was asked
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
     tags(id)            the tags a piece carries; checks(id) a finding's checks
     figures(id)         a finding's figures, in the order they were added; figure(id) the first of them ('' when none)
     typeInfo(type)      a type's row of the vocabulary: {main: its main text field or null, fields: {...}}
     readsBack(rel)      how a relation reads from its other end ("rests on": "what rests on this")
     root(), packages()  the project's scope row's id; the packages' ids, in the order they were recorded
     questions()         the questions' ids, oldest first; findingsOf(q, level) a question's findings (of a level)
     standing(id)        a finding's standing: withdrawn, not raised, checked, objected, being checked, not checked
     universe()          what the views list: every piece but the project, its packages and the tags, and every
                         worker but the user and the empty sessions
   The trees of the Graph (each read below is general; the trees are made of them):
     levels()            [[key, word]] of the three levels: agents, ontology, workflow
     treeFor(level)      the level's root node; a node is {key, ref, nk, level, kids(), label, n, xref, cont} (below)
     defaultOpen(level)  the paths open when the level is first shown ({r: 1, 'r/<id>': 1})
     childScopes(id)     the packages of the project; questionsOf(scope) its questions, oldest first
     kids(id)            the workers a worker launched; sessionsAt(id) the sessions that hang from it in the Agents level
     homeParent(id)      where a worker hangs there; continuesAbove(id) a session drawn right after the one it continues
     strays()            whether some sessions are placed under the user because the rule put them round a loop
     took(id)            the packages a session took; workersIn(scope) the workers of a package; planners() the
                         sessions that recorded packages; madeBy(worker, type) the pieces (of a type) it recorded
     shapeOf(id), markOf(id)   a box's outline and its one state mark; isWorker(id)
   What needs the user (an open decision; a session that waits):
     openDecisions()     the decisions still open, oldest first
     waiting()           the sessions whose turn ended and that wait for the user, oldest first
     askedBy(id)         the session that asked a decision: the worker of its `recorded` event
     decisionsOf(id, openOnly)   the decisions a session asked (only the open ones), oldest first
     holds(id)           whether a thing itself holds an open decision: the session that asked it, the decision, the
                         package (or the project) it was asked in
     handle(id)          a piece's handle, as the service reads it ("w" and the number of its `recorded` event); '' for
                         a piece with none. The page sends it in a button's words and never shows it.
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
    var gone = dropTakenOff(answer);
    if (gone.length) { changed.link = changed.link.concat(gone); any = true; }
    D.meta = answer.meta;
    if (!any) return null;
    VER++; MEMO = {};
    return changed;
  }
  /* the link rows an answer's `unlinked` and `untagged` events took off: a held row of an event's two ends and
     relation that the answer does not carry (it carries every row of those three still in the record). Returns
     their keys; the link table's places are counted again when any is dropped. */
  var TAKEN_OFF = { unlinked: 1, untagged: 1 };
  function triple(from, to, rel) { return from + '\u0000' + to + '\u0000' + rel; }
  function dropTakenOff(answer) {
    var off = Object.create(null), any = false, sent = Object.create(null), gone = [];
    answer.event.forEach(function (e) { if (TAKEN_OFF[e.verb] && e.work_id && e.other_id && e.field) { off[triple(e.work_id, e.other_id, e.field)] = 1; any = true; } });
    if (!any) return gone;
    answer.link.forEach(function (l) { sent[KEY.link(l)] = 1; });
    D.link = D.link.filter(function (l) {
      var k = KEY.link(l);
      if (off[triple(l.from_id, l.to_id, l.relation)] && !sent[k]) { gone.push(k); return false; }
      return true;
    });
    if (gone.length) { AT.link = {}; D.link.forEach(function (l, i) { AT.link[KEY.link(l)] = i; }); }
    return gone;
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
  var TOOK = 'took';   // the verb of a take (the service's TOOK): a session's start writes one by itself
  /* the workers an event other than a take names, as its actor or as its session (a helper's records name its session) */
  function acted() {
    return ememo('acted', function () {
      var o = Object.create(null);
      D.event.forEach(function (e) { if (e.verb === TOOK) return; o[e.actor_id] = 1; if (e.session_id) o[e.session_id] = 1; });
      return o;
    });
  }
  function empty(id) {
    var w = worker(id);
    return !!w && w.mode === 'session' && !!w.ended_at && !w.last_message && !String(w.brief || '').trim() && !acted()[id];
  }
  function sessions() {
    return memo('sessions', function () {
      return D.worker.filter(function (w) { return w.mode === 'session' && !empty(w.id); })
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
  function rebuilt(id) {
    var w = worker(id), d = (w && w.data) || {};
    return !!w && w.mode === 'session' && d.imported !== undefined && d.imported !== null && (d.source_id === undefined || d.source_id === null);
  }
  function spanWords(w) {   // when a worker ran, in the browser's time: "23 Nov 15:07 – 23:56", another day's end with its day
    var a = w.started_at, b = w.ended_at, out = CONTENT.day(a) + ' ' + CONTENT.hm(a);
    return b ? out + ' – ' + (CONTENT.day(b) === CONTENT.day(a) ? '' : CONTENT.day(b) + ' ') + CONTENT.hm(b) : out;
  }
  function name(id) {
    var w = worker(id);
    if (!w) { var p = work(id); return p ? p.name : ''; }
    if (w.mode === 'researcher') return 'You';
    if (w.mode === 'job') return w.name;   // a check's run ("the referee", "the re-run") or a registered job: its row's name
    if (rebuilt(id) && !String(w.brief || '').trim()) {   // nothing was asked of it: its kind and its dates say which it is
      var k = String(w.kind || 'session');
      return k.charAt(0).toUpperCase() + k.slice(1) + ' of ' + spanWords(w) + ', rebuilt from the journal';
    }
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
  function figures(id) { return targets(id, 'shows'); }   // in link order: the order they were added
  function figure(id) { return figures(id)[0] || ''; }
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

  /* ---------- what needs the user ---------- */
  var DECISION_OPEN = 'open';      // a decision's state while it waits for an answer (the service's DECISION_OPEN)
  var SESSION_WAITING = 'waiting'; // a session's state once its turn ended, until it runs again (the service's)
  function openDecisions() { return memo('opend', function () { return byTime(D.work.filter(function (p) { return p.type === 'decision' && p.state === DECISION_OPEN; }).map(function (p) { return p.id; })); }); }
  function waiting() { return memo('waiting', function () { return byTime(D.worker.filter(function (w) { return w.mode === 'session' && w.state === SESSION_WAITING; }).map(function (w) { return w.id; })); }); }
  function askedBy(id) { return type(id) === 'decision' ? actor(id) : ''; }
  function decisionsOf(wid, openOnly) { return byTime(madeBy(wid, 'decision').filter(function (d) { return !openOnly || state(d) === DECISION_OPEN; })); }
  function holds(id) {
    return memo('hold|' + id, function () {
      if (worker(id)) return decisionsOf(id, true).length > 0;
      var p = work(id); if (!p) return false;
      if (p.type === 'decision') return p.state === DECISION_OPEN;
      if (p.type === 'scope') return openDecisions().some(function (d) { return scopeOf(d) === id; });
      return false;
    });
  }
  function handle(id) { var e = work(id) ? rec(id) : null; return e ? 'w' + e.id : ''; }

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
        .concat(D.worker.filter(function (w) { return w.id !== me && w.mode !== 'researcher' && !empty(w.id); }).map(function (w) { return w.id; }));
    });
  }

  /* ---------- the three trees of the Graph ----------
     The project is the scope row meta names; a package is a scope of kind "package" whose own package column names
     the scope it belongs to (the project): packages have no parent column. A session is in every package it took
     (its `took` events), an empty one (empty) in none and nowhere in the Agents level; a helper, a check's run and a
     registered job are in the package their row names. A planning session is a session that recorded packages; a
     session hangs under the planning session that recorded a package it took, and otherwise under the worker its row
     names as its parent (the user). */
  var PACKAGE = 'package';
  function treeIndex() {   // what depends on the rows: worked out once per version of the record
    return memo('tree', function () {
      var kidsOf = Object.create(null), pkgs = Object.create(null), qs = Object.create(null), fs = Object.create(null), inPkg = Object.create(null);
      function push(m, k, v) { (m[k] = m[k] || []).push(v); }
      D.worker.forEach(function (w) {
        if (w.parent_id) push(kidsOf, w.parent_id, w.id);
        if (w.mode !== 'session' && w.mode !== 'researcher' && w.scope_id) push(inPkg, w.scope_id, w.id);
      });
      D.work.forEach(function (p) {
        if (p.type === 'scope' && p.kind === PACKAGE && p.scope_id) push(pkgs, p.scope_id, p.id);
        else if (p.type === 'question' && p.scope_id) push(qs, p.scope_id, p.id);
        else if (p.type === 'finding' && p.question_id) push(fs, p.question_id, p.id);
      });
      [kidsOf, pkgs, qs, fs].forEach(function (m) { Object.keys(m).forEach(function (k) { byTime(m[k]); }); });
      return { kids: kidsOf, pkgs: pkgs, qs: qs, fs: fs, inPkg: inPkg };
    });
  }
  function eventTrees() {   // what depends on the events alone: who recorded what, which packages each session took
    return ememo('trees', function () {
      var made = Object.create(null), took = Object.create(null), takers = Object.create(null);
      D.event.slice().sort(function (a, b) { return a.id - b.id; }).forEach(function (e) {
        if (e.verb === 'recorded' && e.work_id) (made[e.actor_id] = made[e.actor_id] || []).push(e.work_id);
        if (e.verb === 'took' && e.work_id) {
          var t = took[e.actor_id] = took[e.actor_id] || [];
          if (t.indexOf(e.work_id) < 0) { t.push(e.work_id); (takers[e.work_id] = takers[e.work_id] || []).push(e.actor_id); }
        }
      });
      return { made: made, took: took, takers: takers };
    });
  }
  function isWorker(id) { return !!worker(id); }
  function kids(id) { return treeIndex().kids[id] || []; }   // the workers a worker launched, in the order they started
  function childScopes(id) { return treeIndex().pkgs[id] || []; }
  function questionsOf(scope) { return treeIndex().qs[scope] || []; }
  function findingsUnder(q, lvl) { return (treeIndex().fs[q] || []).filter(function (f) { return (lvl === 'major') === (level(f) === 'major'); }); }
  function madeBy(wid, type) { return (eventTrees().made[wid] || []).filter(function (id) { var p = work(id); return p && (!type || p.type === type); }); }
  function took(sid) { return eventTrees().took[sid] || []; }   // the packages (or the project) a session took, in the order it first took each
  /* the workers of a package, in the order they started: the sessions that took it (but the empty ones), and the
     helpers, runs and jobs whose row names it */
  function workersIn(scope) {
    return memo('wi|' + scope, function () {
      var ss = (eventTrees().takers[scope] || []).filter(function (s) { return worker(s) && worker(s).mode === 'session' && !empty(s); });
      return byTime(ss.concat(treeIndex().inPkg[scope] || []));
    });
  }
  function planners() {
    return memo('planners', function () { return sessions().slice().reverse().filter(function (s) { return madeBy(s, 'scope').length > 0; }); });
  }
  function plannedHome(w) {   // a session's place by the rule: under the session that recorded a package it took, else its parent
    var ps = took(w.id);
    for (var i = 0; i < ps.length; i++) { var a = actor(ps[i]), aw = worker(a); if (a !== w.id && aw && aw.mode === 'session') return a; }
    return w.parent_id;
  }
  /* where every session hangs in the Agents level and the sessions under each worker (in the order they started, a
     continuation right after what it continues), worked out once per version of the record. A session that the rule
     would put under nothing (sessions that each recorded a package another of them took, round in a loop; sessions
     that continue each other in a loop) is placed under the user, and `stray` says that some were. */
  function placement() {
    return memo('placement', function () {
      var me = meta().researcher_id, home = Object.create(null), at = Object.create(null), walk = Object.create(null), stray = false;
      var ss = sessions().slice().reverse();
      ss.forEach(function (s) { var w = worker(s); if (w.parent_id) home[s] = plannedHome(w); });
      ss.forEach(function (s) {   // a loop of homes: each session on it is placed under the user
        var path = [], p = s;
        while (home[p] !== undefined && !walk[p]) { walk[p] = 1; path.push(p); p = home[p]; }
        if (walk[p] === 1) for (var i = path.indexOf(p); i < path.length; i++) { home[path[i]] = me; stray = true; }
        path.forEach(function (x) { walk[x] = 2; });
      });
      var by = Object.create(null), order = Object.create(null);
      ss.forEach(function (s, i) { order[s] = i; if (home[s] !== undefined) (by[home[s]] = by[home[s]] || []).push(s); });
      function chains(mine, loose) {   // a continuation right after what it continues; a loop of them goes to loose (or, with none, is drawn from the one that started first)
        var set = Object.create(null), next = Object.create(null), done = Object.create(null), out = [];
        mine.forEach(function (s) { set[s] = 1; });
        mine.forEach(function (s) { var p = worker(s).continues_id; if (p && set[p]) (next[p] = next[p] || []).push(s); });
        function add(s) { done[s] = 1; out.push(s); (next[s] || []).forEach(function (c) { if (!done[c]) add(c); }); }
        mine.forEach(function (s) { var p = worker(s).continues_id; if (!(p && set[p]) && !done[s]) add(s); });
        mine.forEach(function (s) { if (done[s]) return; stray = true; if (loose) loose.push(s); else add(s); });
        return out;
      }
      var moved = [];
      Object.keys(by).forEach(function (p) { if (p !== me) at[p] = chains(by[p], moved); });
      moved.forEach(function (s) { home[s] = me; });
      at[me] = chains((by[me] || []).concat(moved).sort(function (a, b) { return order[a] - order[b]; }), null);
      return { home: home, at: at, stray: stray };
    });
  }
  function homeParent(id) {   // where a worker hangs in the Agents level
    var w = worker(id); if (!w || !w.parent_id) return '';
    if (w.mode !== 'session') return w.parent_id;
    return placement().home[id];
  }
  function sessionsAt(id) { return placement().at[id] || []; }   // the sessions that hang from a worker
  function strays() { return placement().stray; }   // whether some sessions were placed under the user because of a loop
  function continuesAbove(id) { var w = worker(id); return !!(w && w.continues_id && worker(w.continues_id) && homeParent(w.continues_id) === homeParent(id)); }
  /* the outline of a box: the user, a session, a helper or a run (job); a major or minor finding, a figure, a package,
     a question, a decision, a report, a check; anything else plain */
  function shapeOf(id) {
    var w = worker(id); if (w) return w.mode === 'researcher' ? 'you' : w.mode;
    var p = work(id); if (!p) return 'plain';
    if (p.type === 'finding') return level(id) === 'major' ? 'major' : 'minor';
    if (p.type === 'file') return p.blob_hash ? 'figure' : 'plain';
    if (p.type === 'scope' || p.type === 'question' || p.type === 'decision' || p.type === 'report' || p.type === 'check') return p.type;
    return 'plain';
  }
  /* the one mark a box carries: a worker's (running, waiting), a finding's standing, a check's (CONTENT.markOf), and
     "dropped" for any other piece dropped or withdrawn (its name is struck through) */
  function markOf(id) {
    var w = worker(id); if (w && w.mode === 'researcher') return '';   // the user's row carries no state worth a mark
    var m = CONTENT.markOf(id); if (m) return m;
    var p = work(id); return p && (p.state === 'dropped' || p.state === 'withdrawn') ? 'dropped' : '';
  }
  /* A node: {key, ref (a row id, or null for a step), nk: root | row | step, level, kids() (every row below it: nothing
     is folded into a group), label (a step's word), n (a step's count), xref (a place that is not the row's home: not
     descended), cont (a session that continues the one drawn before it)}. What kind a node is, for its colour and its
     badge, is read from its row by the view. */
  var LEVELS = [['agents', 'Agents'], ['ontology', 'Ontology'], ['workflow', 'Workflow']];
  function leaf(lv, id, xref) { return { key: id, ref: id, nk: 'row', level: lv, xref: !!xref }; }
  function workerNode(lv, id, deep) {
    var w = worker(id), nd = { key: id, ref: id, nk: 'row', level: lv, cont: lv === 'agents' && w.mode === 'session' && continuesAbove(id) };
    if (deep) nd.kids = function () {   // the sessions that hang from it, the workers it launched, the findings it recorded
      var out = sessionsAt(id).map(function (s) { return workerNode(lv, s, true); });
      kids(id).forEach(function (k) { if (worker(k).mode !== 'session') out.push(workerNode(lv, k, true)); });
      byTime(madeBy(id, 'finding')).forEach(function (f) { out.push(leaf(lv, f)); });
      return out;
    };
    return nd;
  }
  function findingNode(lv, id) {
    var nd = leaf(lv, id);
    nd.kids = function () {   // its figures (in the order they were added), its checks, what it rests on (a finding there is a cross-reference)
      var out = [];
      figures(id).forEach(function (fg) { if (work(fg)) out.push(leaf(lv, fg)); });
      checks(id).forEach(function (c) { if (work(c)) out.push(leaf(lv, c)); });
      targets(id, 'rests on').forEach(function (t) { if (row(t)) out.push(leaf(lv, t, type(t) === 'finding')); });
      return out;
    };
    return nd;
  }
  function scopeNode(lv, id) {
    var nd = { key: id, ref: id, nk: id === root() ? 'root' : 'row', level: lv };
    if (lv === 'ontology') nd.kids = function () {   // its packages, then its questions, each with its findings (major, then minor)
      var out = childScopes(id).map(function (s) { return scopeNode(lv, s); });
      questionsOf(id).forEach(function (q) {
        var qn = leaf(lv, q);
        qn.kids = function () { return findingsUnder(q, 'major').concat(findingsUnder(q, 'minor')).map(function (f) { return findingNode(lv, f); }); };
        out.push(qn);
      });
      return out;
    };
    else nd.kids = function () {   // workflow: one step per kind of worker, in the order each kind first ran, then its packages
      var by = {}, order = [];
      workersIn(id).forEach(function (w) { var k = worker(w).kind; if (!by[k]) { by[k] = []; order.push(k); } by[k].push(w); });
      return order.map(function (k) {
        return { key: 's-' + k, ref: null, nk: 'step', level: lv, label: k, n: by[k].length, kids: function () { return by[k].map(function (w) { return workerNode(lv, w, false); }); } };
      }).concat(childScopes(id).map(function (s) { return scopeNode(lv, s); }));
    };
    return nd;
  }
  function treeFor(lv) {
    if (lv === 'agents') { var r = workerNode(lv, meta().researcher_id, true); r.nk = 'root'; return r; }
    return scopeNode(lv, root());
  }
  /* what is open when a level is first shown: the root, and on Agents the planning sessions under the user */
  function defaultOpen(lv) {
    var o = { r: 1 };
    if (lv === 'agents') planners().forEach(function (p) { if (homeParent(p) === meta().researcher_id) o['r/' + p] = 1; });
    return o;
  }

  return { TABLES: TABLES, load: load, fold: fold, loaded: function () { return !!D; }, version: function () { return VER; },
    rows: rows, worker: worker, work: work, meta: meta, point: function () { return meta().point; }, now: function () { return meta().now; },
    researcher: function () { return meta().researcher_id; }, sessions: sessions, empty: empty, helpers: helpers, name: name, rebuilt: rebuilt, kind: kind, runtimeName: runtimeName, byHandle: byHandle,
    row: row, type: type, state: state, data: data, level: level, when: when, scopeOf: scopeOf, questionOf: questionOf, sessionOf: sessionOf,
    events: events, eventsOf: eventsOf, rec: rec, actor: actor, links: links, linksTo: linksTo, targets: targets, sources: sources, tags: tags,
    figure: figure, figures: figures, checks: checks, typeInfo: typeInfo, readsBack: readsBack, root: root, packages: packages, questions: questions,
    findingsOf: findingsOf, standing: standing, universe: universe,
    levels: function () { return LEVELS; }, treeFor: treeFor, defaultOpen: defaultOpen, isWorker: isWorker, kids: kids, childScopes: childScopes,
    questionsOf: questionsOf, madeBy: madeBy, took: took, workersIn: workersIn, planners: planners, homeParent: homeParent, sessionsAt: sessionsAt, strays: strays,
    continuesAbove: continuesAbove, shapeOf: shapeOf, markOf: markOf,
    openDecisions: openDecisions, waiting: waiting, askedBy: askedBy, decisionsOf: decisionsOf, holds: holds, handle: handle };
})();
