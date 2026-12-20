/* table.js: the Table, an entry of Explore's "Show as" (EXPLORE.drawing): the selection as rows with sortable
   columns, one type at a time (findings, questions, decisions, reports, sessions and helpers, checks, notes,
   references, files, then any other type of the record), with nothing selected everything Explore lists. A strip of
   the types the selection holds, with their counts, picks the table; a type the selection holds nothing of gives way
   to the first one it holds. A row opens its piece where it lives (CONTENT.placeOf: its article in the Wiki, a
   session's or a helper's record in Sessions, a check's or a figure's finding), and pointing at it shows its card
   (peek.js).

   A click on a column's header sorts by it, a second click reverses; the record's own order is the first. A window of
   rows is drawn, with "N more", started again when the selection changes. keep() and restore() hand the table's type,
   its sort and the rows shown to the page's history (Explore's). Actions: t-kind <type>, t-sort <column>, t-row <id>
   (where it lives), t-more. */
(function () {
  'use strict';
  var esc = CONTENT.esc, cap = CONTENT.cap, plain = CONTENT.plain;
  /* How many rows a draw formats, and how many more "N more" adds: the mock's value. A window keeps a type of
     thousands of rows (the files of a large record) from formatting them all at every draw. */
  var WIN = 100;
  var ORDER = ['finding', 'question', 'decision', 'report', 'worker', 'check', 'note', 'reference', 'file'];
  var UI = { kind: 'finding', sort: { key: '', dir: 1 }, win: WIN, stamp: -1 };
  var TYPEWORD = { worker: 'sessions and helpers' };

  /* the types the selection holds, in the strip's order, with how many of each */
  function typeCounts(ids) { var c = {}; ids.forEach(function (id) { var t = DB.type(id); c[t] = (c[t] || 0) + 1; }); return c; }
  function kinds(c) {
    return Object.keys(c).sort(function (a, b) { var i = ORDER.indexOf(a), j = ORDER.indexOf(b); return (i < 0 ? ORDER.length : i) - (j < 0 ? ORDER.length : j) || (a < b ? -1 : a > b ? 1 : 0); });
  }
  /* the table shown: the one picked, or, when the selection holds none of it, the first type it holds */
  function effKind(c) { return c[UI.kind] ? UI.kind : kinds(c)[0] || UI.kind; }

  /* ---------- columns: {key, label, get(id): what it sorts by, show(id): HTML, num} ---------- */
  function col(key, label, get, show, num) { return { key: key, label: label, get: get, show: show || function (id) { return esc(get(id)); }, num: !!num }; }
  function nm(id) { return id && DB.row(id) ? CONTENT.whoName(id) : ''; }   // a name in a cell (a worker's: what it was asked, cut)
  var C = {
    name: col('name', 'Name', function (id) { return plain(DB.name(id)).toLowerCase(); }, function (id) { return CONTENT.mark(CONTENT.markOf(id)) + esc(plain(DB.name(id))); }),
    kind: col('kind', 'Kind', function (id) { return DB.kind(id); }),
    state: col('state', 'State', function (id) { return DB.state(id); }, function (id) { return DB.type(id) === 'decision' && DB.state(id) === 'open' ? '<span class="tb-needs">' + esc(DB.state(id)) + '</span>' : esc(DB.state(id)); }),
    pkg: col('pkg', 'Package', function (id) { return nm(DB.scopeOf(id)); }),
    q: col('q', 'Question', function (id) { var q = DB.questionOf(id); return q === id ? '' : nm(q); }),
    level: col('level', 'Level', function (id) { return DB.level(id); }),
    standing: col('standing', 'Standing', function (id) { return DB.standing(id); }),
    by: col('by', 'By', function (id) { return nm(DB.actor(id)); }),
    when: col('when', 'When', function (id) { return DB.when(id); }, function (id) { return esc(CONTENT.day(DB.when(id))); }),
    n: col('n', 'Findings', function (id) { return DB.findingsOf(id, 'major').length; }, null, true),
    asked: col('asked', 'Asked by', function (id) { return nm(DB.actor(id)); }),
    session: col('session', 'Session', function (id) { return nm(DB.sessionOf(DB.actor(id))); }),   // the session of who recorded it (a helper's: the session that launched it)
    parent: col('parent', 'Launched by', function (id) { var w = DB.worker(id); return w ? nm(w.parent_id) : ''; }),
    outcome: col('outcome', 'Outcome', function (id) { return DB.data(id).outcome || ''; }),
    on: col('on', 'Finding', function (id) { return nm(DB.targets(id, 'checks')[0]); }),
    size: col('size', 'Size', function (id) { return +DB.data(id).size || 0; }, function (id) { var s = +DB.data(id).size; return s ? esc(CONTENT.bytes(s)) : ''; }, true)
  };
  /* the mock's columns per type, with the real record's where they differ: a check's state, a run's kind and state */
  var COLS = {
    finding: ['name', 'pkg', 'q', 'level', 'standing', 'when'], question: ['name', 'pkg', 'state', 'n', 'when'], decision: ['name', 'pkg', 'state', 'asked', 'when'],
    report: ['name', 'pkg', 'session', 'state', 'when'], worker: ['name', 'kind', 'state', 'pkg', 'parent', 'when'], check: ['name', 'kind', 'outcome', 'state', 'on', 'when'],
    run: ['name', 'kind', 'state', 'parent', 'when'], note: ['name', 'kind', 'pkg', 'by', 'when'], reference: ['name', 'kind', 'pkg', 'when'], file: ['name', 'kind', 'pkg', 'size', 'when']
  };
  function columns(kind) { return (COLS[kind] || ['name', 'kind', 'state', 'pkg', 'when']).map(function (k) { return C[k]; }); }
  function sorted(ids, cols) {
    var c = cols.filter(function (x) { return x.key === UI.sort.key; })[0], dir = UI.sort.dir;
    if (!c) return ids;
    var vals = {}; ids.forEach(function (id) { var v = c.get(id); vals[id] = v === null || v === undefined ? '' : v; });
    return ids.slice().sort(function (a, b) { var x = vals[a], y = vals[b]; if (typeof x === 'number' && typeof y === 'number') return (x - y) * dir; x = String(x); y = String(y); return (x < y ? -1 : x > y ? 1 : 0) * dir; });
  }
  function html(sel) {
    if (UI.stamp !== sel.stamp) { UI.stamp = sel.stamp; UI.win = WIN; }
    var kc = typeCounts(sel.ids), kind = effKind(kc), cols = columns(kind);
    var ids = sel.ids.filter(function (id) { return DB.type(id) === kind; });
    var h = '<div class="tb"><div class="tb-kinds" role="group" aria-label="Which table">';
    kinds(kc).forEach(function (k) { var n = kc[k] || 0, on = k === kind; h += '<button type="button" class="tb-k' + (on ? ' tb-on' : '') + (n ? '' : ' tb-zero') + '" data-a="t-kind" data-x="' + esc(k) + '" aria-pressed="' + on + '">' + esc(cap(TYPEWORD[k] || CONTENT.plural(k))) + ' <span class="c">' + n + '</span></button>'; });
    h += '</div>';
    var rows = sorted(ids, cols), win = UI.win;
    h += '<table class="tb-items" data-count="' + rows.length + '"><thead><tr>';
    cols.forEach(function (c) {
      var on = UI.sort.key === c.key;
      h += '<th class="tb-c-' + c.key + (c.num ? ' n' : '') + '" data-a="t-sort" data-x="' + esc(c.key) + '" role="button" tabindex="0" aria-sort="' + (on ? (UI.sort.dir > 0 ? 'ascending' : 'descending') : 'none') + '">' + esc(c.label) + (on ? (UI.sort.dir > 0 ? ' ▴' : ' ▾') : '') + '</th>';
    });
    h += '</tr></thead><tbody>';
    if (!rows.length) h += '<tr><td colspan="' + cols.length + '" class="tb-empty">' + (sel.active ? 'Nothing matches the selection.' : 'Nothing has been recorded in this project yet.') + '</td></tr>';
    rows.slice(0, win).forEach(function (id) {
      var to = CONTENT.placeOf(id);
      h += '<tr class="tb-row' + (to ? '' : ' tb-none') + '"' + (to ? ' data-a="t-row" data-x="' + esc(id) + '" data-peek="' + esc(id) + '" role="button" tabindex="0"' : '') + '>';
      cols.forEach(function (c) {
        if (c.key === 'name') { h += '<td class="tb-ct"' + (to ? '' : ' title="' + esc(plain(DB.name(id))) + '"') + '>' + c.show(id) + '</td>'; return; }
        var t = c.num ? '' : c.key === 'when' ? CONTENT.day(DB.when(id)) + ', ' + CONTENT.hm(DB.when(id)) : String(c.get(id));
        h += '<td class="tb-c-' + c.key + (c.num ? ' n' : '') + '"' + (t ? ' title="' + esc(t) + '"' : '') + '>' + c.show(id) + '</td>';
      });
      h += '</tr>';
    });
    h += '</tbody></table>';
    if (rows.length > win) h += '<button type="button" class="tb-more" data-a="t-more">' + Math.min(WIN, rows.length - win) + ' more</button>';
    return h + '</div>';
  }

  EXPLORE.drawing({
    name: 'table',
    label: 'Table',
    style: 'table.css',
    phone: true,   // it fits a phone's width (Explore offers it there)
    draw: function (sel) { return '<div class="tview">' + html(sel) + '</div>'; },
    keep: function () { return { kind: UI.kind, sort: { key: UI.sort.key, dir: UI.sort.dir }, win: UI.win }; },
    restore: function (k) { UI.kind = k.kind; UI.sort = { key: k.sort.key, dir: k.sort.dir }; UI.win = k.win; UI.stamp = FILTER.stamp(); },   // the rows shown as they were, with the selection put back
    act: function (a, x) {
      if (a === 't-kind') { UI.kind = x; UI.sort = { key: '', dir: 1 }; UI.win = WIN; return true; }
      if (a === 't-sort') { if (UI.sort.key === x) UI.sort.dir = -UI.sort.dir; else UI.sort = { key: x, dir: 1 }; return true; }
      if (a === 't-row') { var to = DB.row(x) ? CONTENT.placeOf(x) : ''; if (to) location.hash = '#' + to; return false; }   // the row's piece, where it lives
      if (a === 't-more') { UI.win += WIN; return true; }
      return false;
    }
  });
})();
