/* filter.js: Explore's selection (FILTER): which pieces of the record the filter column selects, the badges' groups
   with their values and counts, the views (one-click selections), and the chips that name what is set.

   What Explore lists (universe()): every piece of DB.universe() with a kind below: the project, its packages and the
   tags are not pieces of a selection (a package is a badge), nor are the runs of checks and the registered jobs (a
   check is shown as a check, under what it checked or who raised it; a registered job under its session's record).

   A selection is a plain object: one list of values per group, the groups the filter column draws as badges
     kind      what a piece is (KINDS: question, major finding, minor finding, decision, note, figure, source, check,
               session, helper, report; definition and file only while the record holds one)
     standing  a major finding's standing: checked, objected, kept over objection (drawn only while the record holds
               one), being checked, not checked (DB.standing)
     state     a piece's or a worker's state as the record words it, but "kept" (it says nothing)
     pkg       its package, or the project itself: a piece's (DB.scopeOf), a session's the packages it took and the one
               its row names, a helper's the one its row names
     session   the session it was done in: a piece's, the session of the worker that recorded it (a helper's: the
               session that started the helper); a session's itself, a helper's its session
     when      new (recorded since your last visit: below), today, this week (the last WEEK_DAYS days, today in it),
               older; by the record's own time (DB.now()) and the reader's local days
   and the lists no badge draws, each shown as a chip while it is set: note (a note's kind: the view "Dead ends and
   surprises"), id (one piece alone: "Show in Explore" on a Wiki page). Besides the lists: a range of days (d0, d1:
   yyyy-mm-dd, the reader's local days; the Timeline's chart picks them) and words (text: the search box).
   A piece is selected when, for every list that has values, one of its values is among them (several badges of one
   group widen the selection, badges of different groups narrow it), the day it was recorded is in the range, and
   every word of the text is in its name or in one of its texts (any case).

   "Your last visit": when this browser first showed Explore on this record in the page load before this one (kept in
   the browser per record, VISIT_KEY: <root>); read and moved once per page load, at Explore's first draw. With none
   kept, nothing is new.

   The values of each piece, the selection and the counts are worked out once per version of the record and state of
   the filter (and per day of the record's time and last visit, which the "when" group reads), never per row.

   What Explore calls:
     FILTER.universe()          the ids Explore lists
     FILTER.pieces(skip)        the ids the selection holds (skip 'range': without the range of days, for the Timeline)
     FILTER.counts()            {group: {value: n}}: how many pieces the selection would hold with that badge added or kept
                                (every other filter as it is, that group's own badges left out)
     FILTER.groups()            [{key, label, values: [[value, label, title]]}]: the badges, in their order
     FILTER.views()             [{key, name, n, on}]: the views with their counts and the one the selection is
     FILTER.chips()             [{label, x}]: what is set, each with its f-unchip value
     FILTER.name()              the selection in words: its view's name, else its chips' (for the path and "Back to")
     FILTER.active(f, skip)     whether anything is set (skip 'range': the range left out)
     FILTER.get(), set(f), clear(), same(a, b), stamp(), matches(id, f, skip), valuesOf(id, group), kindOf(id),
     kindWord(kind, n), pickDay(d), setDays(d0, d1), visit(), isNew(id)
   Actions: f-view <key> (the active view again clears), f-val <group|value>, f-unchip <list|value> (text| the words,
   range| the days), f-clear. */
var FILTER = (function () {
  'use strict';
  var C = CONTENT, plain = C.plain, cut = C.cut;
  var GROUPS = [['kind', 'Kind'], ['standing', 'Standing of a finding'], ['state', 'State'], ['pkg', 'Package'], ['session', 'Session'], ['when', 'When']];
  var HIDDEN = [['note', 'Notes'], ['id', 'Shown from its page']];   // lists no badge draws: their chips only
  var LISTS = GROUPS.map(function (g) { return g[0]; }).concat(HIDDEN.map(function (g) { return g[0]; }));
  /* the kinds, in the column's order, with their words (one, many); EXTRA ones are drawn only while the record holds one */
  var KINDS = [['question', 'question', 'questions'], ['major finding', 'major finding', 'major findings'], ['minor finding', 'minor finding', 'minor findings'],
    ['decision', 'decision', 'decisions'], ['note', 'note', 'notes'], ['figure', 'figure', 'figures'], ['source', 'source', 'sources'], ['check', 'check', 'checks'],
    ['session', 'session', 'sessions'], ['helper', 'helper', 'helpers'], ['report', 'report', 'reports'], ['definition', 'definition', 'definitions'], ['file', 'file', 'other files']];
  var EXTRA = { definition: 1, file: 1 };
  var KW = {}; KINDS.forEach(function (k) { KW[k[0]] = k; });
  var STANDINGS = ['checked', 'objected', 'kept over objection', 'being checked', 'not checked'];   // DB.standing's words for a major finding
  /* A standing drawn as a badge only while the record holds a finding of it; a chip of it is left out while none holds
     it and other standings are set beside it (a view's list: it selects nothing more there). */
  var RARE_STANDING = { 'kept over objection': 1 };
  /* the states in the column's order (what waits for the user first); any other state of the record after them */
  var STATES = ['open', 'waiting', 'running', 'answered', 'closed', 'dropped', 'withdrawn', 'done', 'no result'];
  var STATE_WORD = { waiting: 'waits for you' };
  var NOT_A_STATE = { kept: 1, 'in use': 1 };   // the state every kept piece has: as a badge it would select nearly all
  var WHEN = [['new', 'new since your last visit'], ['today', 'today'], ['week', 'this week'], ['older', 'older']];
  /* "this week": the last seven days, today among them */
  var WEEK_DAYS = 7, DAY_MS = 86400000;
  /* a session's name on its badge: its first words, cut; the whole name is the badge's title. About two badges of this
     length fit a row of the column at its default width (208 px). */
  var SESSION_CUT = 34;
  /* a package's or a piece's name in a chip: a chip in the toolbar stays on one line beside the other controls */
  var CHIP_CUT = 40;
  /* the note kinds of "Dead ends and surprises" (the agents' instructions: rs-track add note --kind dead-end | surprise) */
  var DEAD_ENDS = ['dead-end', 'surprise'];
  var VIEWS = [
    { key: 'needs', name: 'Needs you', f: { kind: ['decision'], state: ['open'] } },
    { key: 'waiting', name: 'Waiting', f: { kind: ['session'], state: ['waiting'] } },
    { key: 'objected', name: 'Objected findings', f: { standing: ['objected'] } },
    { key: 'new', name: 'New since your last visit', f: { when: ['new'] } },
    { key: 'found', name: 'What was found (major findings)', f: { kind: ['major finding'], standing: STANDINGS.slice() } },   // not withdrawn: a withdrawn one has no standing of these
    { key: 'openq', name: 'Open questions', f: { kind: ['question'], state: ['open'] } },
    { key: 'dead', name: 'Dead ends and surprises', f: { kind: ['note'], note: DEAD_ENDS.slice() } }
  ];
  var VISIT_KEY = 'research-explore-visit';

  function empty() { var o = { d0: '', d1: '', text: '' }; LISTS.forEach(function (k) { o[k] = []; }); return o; }
  function words(t) { return String(t || '').toLowerCase().split(/\s+/).filter(Boolean); }
  function norm(f) {
    var o = empty(); f = f || {};
    LISTS.forEach(function (k) { if (Array.isArray(f[k]) && f[k].length) o[k] = f[k].map(String); });
    o.d0 = f.d0 || ''; o.d1 = f.d1 || f.d0 || '';
    o.text = words(f.text).join(' ');
    return o;
  }
  function active(f, skip) { f = f || F; return LISTS.some(function (k) { return f[k] && f[k].length; }) || !!f.text || (skip !== 'range' && !!f.d0); }
  function same(a, b) { return JSON.stringify(norm(a)) === JSON.stringify(norm(b)); }
  var F = empty(), STAMP = 0;
  function changed(f) { var n = norm(f); if (JSON.stringify(n) !== JSON.stringify(F)) STAMP++; F = n; }

  /* ---------- your last visit ---------- */
  var VISIT = { done: false, prev: '' };
  function visit() {
    if (VISIT.done || !DB.loaded()) return;
    var key = VISIT_KEY + ':' + DB.root();
    VISIT.prev = SHELL.stored(key); VISIT.done = true;
    if (DB.now()) SHELL.store(key, DB.now());
  }
  function isNew(id) { return !!VISIT.prev && DB.when(id) > VISIT.prev; }

  /* ---------- what a piece is, and its values ---------- */
  function kindOf(id) {
    var w = DB.worker(id);
    if (w) return w.mode === 'session' ? 'session' : w.mode === 'subagent' ? 'helper' : '';
    var p = DB.work(id); if (!p) return '';
    if (p.type === 'finding') return DB.level(id) === 'major' ? 'major finding' : 'minor finding';
    if (p.type === 'file') return DB.sources(id, 'shows').length || (p.data && C.IMAGE_TYPE.test(String(p.data.media_type || ''))) ? 'figure' : 'file';
    if (p.type === 'reference') return p.kind === 'definition' ? 'definition' : 'source';
    if (p.type === 'scope' || p.type === 'tag') return '';
    return p.type;
  }
  function kindWord(k, n) { var w = KW[k]; return w ? (n === 1 ? w[1] : w[2]) : (n === 1 ? k : C.plural(k)); }
  /* the time words of one moment: the record's now and the last visit; the day boundaries are the reader's */
  function clock() {
    var now = DB.now() || '', t = now ? new Date(now).getTime() : 0;
    return { key: C.dayKey(now) + '|' + VISIT.prev, today: C.dayKey(now), weekFrom: t ? C.dayKey(new Date(t - (WEEK_DAYS - 1) * DAY_MS)) : '' };
  }
  function computeValues(id, ck) {
    var k = kindOf(id), w = DB.worker(id), v = { kind: k ? [k] : [] };
    v.standing = k === 'major finding' && STANDINGS.indexOf(DB.standing(id)) >= 0 ? [DB.standing(id)] : [];
    var st = DB.state(id); v.state = st && !NOT_A_STATE[st] ? [st] : [];
    var pk = [];
    if (w) { if (w.scope_id) pk.push(w.scope_id); if (w.mode === 'session') DB.took(id).forEach(function (s) { if (pk.indexOf(s) < 0) pk.push(s); }); }
    else if (DB.scopeOf(id)) pk.push(DB.scopeOf(id));
    v.pkg = pk.filter(function (s) { return !!DB.work(s); });
    var s = w ? DB.sessionOf(id) : DB.sessionOf(DB.actor(id));
    v.session = s ? [s] : [];
    var d = C.dayKey(DB.when(id)), wh = [];
    if (isNew(id)) wh.push('new');
    if (d && d === ck.today) wh.push('today');
    if (d && ck.weekFrom && d >= ck.weekFrom && d <= ck.today) wh.push('week');
    if (d && ck.weekFrom && d < ck.weekFrom) wh.push('older');
    v.when = wh;
    var p = DB.work(id);
    v.note = p && p.type === 'note' ? [p.kind] : [];
    v.id = [id];
    v.day = d;
    return v;
  }
  /* every piece's values: once per version of the record and moment (clock) */
  var VAL = { at: '', by: null, uni: null };
  function index() {
    var ck = clock(), at = DB.version() + '|' + ck.key;
    if (VAL.at === at) return VAL;
    var uni = DB.universe().filter(function (id) { return !!kindOf(id); }), by = Object.create(null);
    uni.forEach(function (id) { by[id] = computeValues(id, ck); });
    var held = Object.create(null);
    uni.forEach(function (id) { by[id].standing.forEach(function (s) { held[s] = 1; }); });
    VAL = { at: at, by: by, uni: uni, hay: null, held: held };
    return VAL;
  }
  function universe() { return index().uni; }
  function valuesOf(id, g) { var v = index().by[id]; return v ? v[g] || [] : []; }
  /* a piece's name and texts, lower case, for the search box: built once per version, when a search is set */
  function hay(id) {
    var x = index();
    if (!x.hay) x.hay = Object.create(null);
    if (x.hay[id] !== undefined) return x.hay[id];
    var p = DB.work(id), out = [plain(DB.name(id))];
    if (p) {
      var f = DB.typeInfo(p.type).fields, d = p.data || {};
      Object.keys(f).forEach(function (k) { if (f[k].json === 'text' && typeof d[k] === 'string') out.push(plain(d[k])); });
      if (Array.isArray(d.options)) d.options.forEach(function (o) { if (o && typeof o.text === 'string') out.push(plain(o.text)); });
    }
    return (x.hay[id] = out.join('\n').toLowerCase());
  }

  /* ---------- matching ---------- */
  /* the lists of a selection a piece fails (by key), the range and the words counted as 'range' and 'text' */
  function fails(id, f, stopAt) {
    var v = index().by[id], out = [];
    if (!v) return ['kind'];
    for (var i = 0; i < LISTS.length && out.length < stopAt; i++) {
      var k = LISTS[i], sel = f[k]; if (!sel.length) continue;
      var vs = v[k], hit = false;
      for (var j = 0; j < vs.length && !hit; j++) if (sel.indexOf(vs[j]) >= 0) hit = true;
      if (!hit) out.push(k);
    }
    if (out.length < stopAt && f.d0 && !(v.day >= f.d0 && v.day <= (f.d1 || f.d0))) out.push('range');
    if (out.length < stopAt && f.text) { var h = hay(id), ws = words(f.text); if (!ws.every(function (x) { return h.indexOf(x) >= 0; })) out.push('text'); }
    return out;
  }
  function ok(id, f, skip) { var fl = fails(id, f, 2); return !fl.length || (fl.length === 1 && fl[0] === skip); }
  var MEMO = { at: '', v: {} };
  function memo(k, fn) {
    var at = index().at + '|' + JSON.stringify(F);
    if (MEMO.at !== at) MEMO = { at: at, v: {} };
    if (MEMO.v[k] === undefined) MEMO.v[k] = fn();
    return MEMO.v[k];
  }
  function pieces(skip) {
    return memo('pieces|' + (skip || ''), function () {
      if (!active(F, skip)) return universe();
      return universe().filter(function (id) { return ok(id, F, skip); });
    });
  }
  /* the badges' counts, in one pass: a piece that fails nothing counts for each of its values; one that fails one group
     only counts for that group's values (with that group's own badges left out it is selected) */
  function counts() {
    return memo('counts', function () {
      var c = {};
      GROUPS.forEach(function (g) { c[g[0]] = {}; });
      var by = index().by;
      universe().forEach(function (id) {
        var fl = fails(id, F, 2), v = by[id];
        if (fl.length > 1 || (fl.length === 1 && !c[fl[0]])) return;
        GROUPS.forEach(function (g) {
          if (fl.length && fl[0] !== g[0]) return;
          v[g[0]].forEach(function (x) { c[g[0]][x] = (c[g[0]][x] || 0) + 1; });
        });
      });
      return c;
    });
  }
  /* ---------- the groups, their values in order ---------- */
  var GV = { at: '', v: null };
  function groups() {
    var x = index();
    if (GV.at === x.at) return GV.v;
    var seen = {}; GROUPS.forEach(function (g) { seen[g[0]] = {}; });
    x.uni.forEach(function (id) { var v = x.by[id]; GROUPS.forEach(function (g) { v[g[0]].forEach(function (y) { seen[g[0]][y] = 1; }); }); });
    function names(ids) { return ids.map(function (s) { var n = plain(DB.name(s)); return [s, cut(n, SESSION_CUT), n]; }); }
    var out = GROUPS.map(function (g) {
      var k = g[0], vals;
      if (k === 'kind') vals = KINDS.filter(function (kd) { return !EXTRA[kd[0]] || seen.kind[kd[0]]; }).map(function (kd) { return [kd[0], C.cap(kd[2]), '']; });
      else if (k === 'standing') vals = STANDINGS.filter(function (s) { return !RARE_STANDING[s] || seen.standing[s]; }).map(function (s) { return [s, s, '']; });
      else if (k === 'state') {
        var st = STATES.filter(function (s) { return seen.state[s]; }).concat(Object.keys(seen.state).filter(function (s) { return STATES.indexOf(s) < 0; }).sort());
        vals = st.map(function (s) { return [s, STATE_WORD[s] || s, '']; });
      } else if (k === 'pkg') {
        var ps = DB.packages().slice(); if (DB.root() && seen.pkg[DB.root()]) ps.push(DB.root());
        vals = names(ps.filter(function (p) { return DB.work(p); }));
      } else if (k === 'session') vals = names(DB.sessions().filter(function (s) { return seen.session[s]; }));
      else vals = WHEN.map(function (w) { return [w[0], w[1], '']; });
      return { key: k, label: g[1], values: vals };
    });
    GV = { at: x.at, v: out };
    return out;
  }
  function valueLabel(g, v) {
    if (g === 'kind') return C.cap(kindWord(v, 2));
    if (g === 'pkg' || g === 'session' || g === 'id') return cut(plain(DB.name(v)), CHIP_CUT);
    if (g === 'state') return STATE_WORD[v] || v;
    if (g === 'when') { var w = WHEN.filter(function (x) { return x[0] === v; })[0]; return w ? w[1] : v; }
    if (g === 'note') return v.replace(/-/g, ' ') + 's';
    return v;
  }

  /* ---------- views, chips, the selection's name ---------- */
  var VC = { at: '', v: null };
  function viewCounts() {
    var x = index();
    if (VC.at === x.at) return VC.v;
    var o = {};
    VIEWS.forEach(function (vw) { var f = norm(vw.f); o[vw.key] = x.uni.filter(function (id) { return !fails(id, f, 1).length; }).length; });
    VC = { at: x.at, v: o };
    return o;
  }
  function views() { var n = viewCounts(); return VIEWS.map(function (v) { return { key: v.key, name: v.name, n: n[v.key], on: same(v.f, F) }; }); }
  function chips() {
    var out = [];
    var held = index().held;
    LISTS.forEach(function (k) {
      F[k].forEach(function (v) {
        if (k === 'standing' && RARE_STANDING[v] && !held[v] && F[k].length > 1) return;
        out.push({ label: valueLabel(k, v), x: k + '|' + v });
      });
    });
    if (F.d0) out.push({ label: C.day(F.d0 + 'T12:00:00') + (F.d1 && F.d1 !== F.d0 ? ' to ' + C.day(F.d1 + 'T12:00:00') : ''), x: 'range|' });   // noon of that local day: its date where the reader is
    if (F.text) out.push({ label: '“' + F.text + '”', x: 'text|' });
    return out;
  }
  function name() {
    var v = VIEWS.filter(function (x) { return same(x.f, F); })[0];
    if (v) return v.name;
    return chips().map(function (c) { return c.label; }).join(', ');
  }

  /* ---------- changes ---------- */
  function toggle(g, v) { var f = norm(F), i = f[g].indexOf(v); if (i >= 0) f[g].splice(i, 1); else f[g].push(v); changed(f); }
  function pickDay(d) {
    var f = norm(F);
    if (!f.d0) { f.d0 = d; f.d1 = d; } else if (d >= f.d0 && d <= f.d1) { f.d0 = ''; f.d1 = ''; } else { f.d0 = d < f.d0 ? d : f.d0; f.d1 = d > f.d1 ? d : f.d1; }
    changed(f);
  }
  function setDays(d0, d1) { var f = norm(F); f.d0 = d0 || ''; f.d1 = d1 || d0 || ''; changed(f); }
  function setText(t) { var f = norm(F); f.text = t; changed(f); }
  function unchip(x) {
    var i = x.indexOf('|'), k = x.slice(0, i), v = x.slice(i + 1), f = norm(F);
    if (k === 'range') { f.d0 = ''; f.d1 = ''; } else if (k === 'text') f.text = ''; else if (f[k]) f[k] = f[k].filter(function (y) { return y !== v; });
    changed(f);
  }
  function act(a, x) {
    if (a === 'f-val') { var i = x.indexOf('|'), g = x.slice(0, i); if (i < 0 || !GROUPS.some(function (y) { return y[0] === g; })) return false; toggle(g, x.slice(i + 1)); return true; }
    if (a === 'f-unchip') { if (x.indexOf('|') < 0) return false; unchip(x); return true; }
    if (a === 'f-clear') { changed(empty()); return true; }
    if (a === 'f-view') { var v = VIEWS.filter(function (y) { return y.key === x; })[0]; if (!v) return false; changed(same(v.f, F) ? empty() : v.f); return true; }
    return false;
  }

  return { universe: universe, pieces: pieces, counts: counts, groups: groups, views: views, chips: chips, name: name, active: active,
    get: function () { return norm(F); }, set: changed, clear: function () { changed(empty()); }, same: same, stamp: function () { return STAMP; },
    matches: function (id, f, skip) { return !!index().by[id] && ok(id, f ? norm(f) : F, skip); }, valuesOf: valuesOf, kindOf: kindOf, kindWord: kindWord,
    pickDay: pickDay, setDays: setDays, setText: setText, text: function () { return F.text; }, visit: visit, isNew: isNew, act: act,
    dayOf: function (id) { var v = index().by[id]; return v ? v.day : ''; }, KINDS: KINDS, VIEWS: VIEWS };
})();
