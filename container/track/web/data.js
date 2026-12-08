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
     rows(table), meta(), point(), now(), researcher(), loaded(), version() */
var DB = (function () {
  'use strict';
  var TABLES = ['vocabulary', 'work', 'link', 'blob', 'worker', 'message', 'event'];
  function byId(r) { return String(r.id); }
  var KEY = { vocabulary: function (r) { return r.type + '\u0000' + r.word; }, work: byId, link: byId, blob: function (r) { return r.hash; }, worker: byId, message: byId, event: byId };
  var RUNTIMES = { claude: 'Claude Code', pi: 'pi' };
  var D = null, AT = {}, VER = 0, MEMO = {};

  /* ---------- loading and folding ---------- */
  function check(answer) {   // an answer that is not the shape the service sends is an error, never half folded in
    var ok = answer && typeof answer === 'object' && answer.meta && typeof answer.meta.point === 'string' &&
      TABLES.every(function (t) { return Array.isArray(answer[t]); });
    if (!ok) throw new Error('The tracking service sent an answer that is not a record.');
  }
  function load(answer) {
    check(answer);
    D = { meta: {} }; AT = {};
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
    var first = String(w.brief || '').split('\n').map(function (l) { return l.trim(); }).filter(Boolean)[0];
    if (first) return first;
    // nothing was asked yet (a session whose first turn has not ended): its runtime and what it is
    return (runtimeName(id) ? runtimeName(id) + ' ' : '') + (w.mode === 'session' ? 'session' : 'helper');
  }
  function kind(id) { var r = worker(id) || work(id); return r ? r.kind : ''; }

  /* ---------- handles ---------- */
  function byHandle(h) {
    var m = /^w([0-9]+)$/.exec(String(h)); if (!m || !D) return null;
    var at = memo('handles', function () {   // the number of each `recorded` event: the piece it recorded
      var o = Object.create(null);
      D.event.forEach(function (e) { if (e.verb === 'recorded') o[String(e.id)] = e.work_id; });
      return o;
    });
    var id = at[String(Number(m[1]))];   // w012 reads as w12, as the service reads it
    return id === undefined ? null : work(id);
  }

  return { TABLES: TABLES, load: load, fold: fold, loaded: function () { return !!D; }, version: function () { return VER; },
    rows: rows, worker: worker, work: work, meta: meta, point: function () { return meta().point; }, now: function () { return meta().now; },
    researcher: function () { return meta().researcher_id; }, sessions: sessions, helpers: helpers, name: name, kind: kind, runtimeName: runtimeName, byHandle: byHandle };
})();
