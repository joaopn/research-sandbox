/* parts.js: the left column the Graph, the Timeline and the Table share (PARTS): the Find box, the project tree, then
   the filter's panel (FILTER.panelHTML) behind its button.

   Find: names only, as the page shows them; every word of the box (any case) must be in the name. The hits are, in this
   order, the packages, the sessions (newest first), then every other piece and worker of DB.universe(), at most
   FIND_HITS of them, each with its kind; a last line sets the filter to "names with these words" (FILTER's text facet,
   the action f-text <words>, with its chip) and says how many things the filter would then keep. ArrowDown and
   ArrowUp move the highlight, Enter chooses the highlighted line, Escape clears the box while it has the focus.
   The tree: the project and its packages; an opened one lists its sessions with their state marks (the package of
   what is selected is open until folded). A session that asked an open decision carries the dot of what needs the
   user, and so does a folded package that lists such a session. A hit or a tree entry opens its thing where it lives,
   as every name does (CONTENT.go: a piece's article in the Wiki, a session's record in Sessions), with its card on
   pointing. On a narrow page (the
   page's phone breakpoint, parts.css) the tree is folded behind a "Project" button, as the filters are behind theirs,
   so that the view is on the first screen.

   What a view calls:
     PARTS.side(view, current)   the column's HTML; view: 'graph', 'timeline' or 'table' (the Timeline's filter counts
                                 events); current: what the Graph has selected ('' elsewhere)
     PARTS.act(a, x)             its actions: p-tree <package> (fold or unfold), p-show (the tree on a narrow page);
                                 true: draw again
     PARTS.after()               from the view's after hook: the Find box that had the focus when the column was drawn
                                 again gets it back, with its caret
     PARTS.keep(), restore(k)    which packages of the tree are folded or unfolded and whether the tree is shown on a
                                 narrow page, for the page's history (a view's keep and restore hand them on)
   What a module adds under the filters (needs.js: Take a backup) it registers with PARTS.under({html(), act(a, x)}):
   html() is drawn there, and act is asked for the column's actions this file does not know (true: draw again).
   What is typed is answered here, without drawing the page: the box's own listeners (registered once, on the document)
   write its hits in place. */
var PARTS = (function () {
  'use strict';
  var esc = CONTENT.esc, plain = CONTENT.plain;
  /* The most hits the Find box lists: the mock's number. Eight lines fit under the box in the left column at 768 px
     high with the tree's first packages still in view; a name not among them is narrowed by another word, or listed
     whole by the filter line. */
  var FIND_HITS = 8;
  var Q = '', HI = 0, CUR = '', TREE = {}, SHOWTREE = false, REFOCUS = null;
  /* what goes under the filters, from the module that offers it (needs.js: Take a backup): {html(), act(a, x)}, or null */
  var UNDER = null;

  /* ---------- Find ---------- */
  function words(t) { return String(t || '').toLowerCase().split(/\s+/).filter(Boolean); }
  function has(id, ws) { var t = plain(DB.name(id)).toLowerCase(); return ws.every(function (w) { return t.indexOf(w) >= 0; }); }
  function hits(text) {
    var ws = words(text); if (!ws.length) return [];
    var ss = DB.sessions(), isS = Object.create(null), out = [];
    ss.forEach(function (x) { isS[x] = 1; });
    var pool = DB.packages().concat(ss).concat(DB.universe().filter(function (x) { return !isS[x]; }));
    for (var i = 0; i < pool.length && out.length < FIND_HITS; i++) if (has(pool[i], ws)) out.push(pool[i]);
    return out;
  }
  function kindOf(id) { return DB.isWorker(id) || DB.type(id) === 'scope' ? DB.kind(id) : DB.type(id); }
  /* how many things the filter keeps with these words added */
  function filtered(text) { var f = FILTER.get(); f.text = text; return DB.universe().filter(function (id) { return FILTER.matches(id, f); }).length; }
  function place() { return {}; }   // a name opens its thing where it lives (CONTENT.go)
  function resultsHTML() {
    if (!words(Q).length) return '';
    var hs = hits(Q), ui = place();
    return hs.map(function (id, i) {
      return CONTENT.go(id, ui, '<span class="kw">' + esc(kindOf(id)) + '</span>' + esc(plain(DB.name(id))), 'r' + (i === HI ? ' hi' : ''), plain(DB.name(id)));
    }).join('') + '<button type="button" class="r' + (HI === hs.length ? ' hi' : '') + '" data-a="f-text" data-x="' + esc(words(Q).join(' ')) + '"><span class="kw">filter</span>names with these words · ' + filtered(Q) + '</button>';
  }
  function paint() { var r = document.getElementById('qsres'); if (r) r.innerHTML = resultsHTML(); }
  function clear(input) { Q = ''; HI = 0; if (input) input.value = ''; paint(); }

  /* ---------- the project tree ---------- */
  function needDot(on) { return on ? '<i class="nd" role="img" aria-label="Needs you"></i>' : ''; }
  function treeHTML() {
    var cur = CUR && DB.row(CUR) ? DB.scopeOf(CUR) : '', ui = place(), h = '';
    [DB.root()].concat(DB.packages()).forEach(function (s) {
      if (!s) return;
      var ss = DB.workersIn(s).filter(function (w) { return DB.worker(w).mode === 'session'; }), open = TREE[s] !== undefined ? TREE[s] : s === cur, nm = plain(DB.name(s));
      h += '<div class="tr">' + (ss.length ? '<span class="tw" data-a="p-tree" data-x="' + esc(s) + '" role="button" tabindex="0" aria-expanded="' + open + '" aria-label="' + esc((open ? 'Fold ' : 'Unfold ') + nm) + '">' + (open ? '▾' : '▸') + '</span>' : '<span class="tw"></span>') +
        CONTENT.go(s, ui, needDot(!open && ss.some(DB.holds)) + esc(nm), 'lv1' + (CUR === s ? ' on' : ''), nm) + '</div>';
      if (open) ss.forEach(function (w) { var wn = plain(DB.name(w)); h += CONTENT.go(w, ui, needDot(DB.holds(w)) + CONTENT.mark(CONTENT.markOf(w)) + esc(wn), 'lv2' + (CUR === w ? ' on' : ''), wn); });
    });
    return '<div class="ptree' + (SHOWTREE ? ' shown' : '') + '"><button type="button" class="pbtn" data-a="p-show" aria-expanded="' + SHOWTREE + '">' + (SHOWTREE ? '▾ ' : '▸ ') + 'Project</button><div class="tree">' + h + '</div></div>';
  }

  /* ---------- the column ---------- */
  function side(view, current) {
    CUR = current || '';
    var a = typeof document !== 'undefined' ? document.activeElement : null;
    REFOCUS = a && a.id === 'qsin' ? { s: a.selectionStart, e: a.selectionEnd } : null;   // the column is drawn again: the box keeps the focus (after)
    return '<div class="find"><input id="qsin" type="text" placeholder="Find" autocomplete="off" spellcheck="false" aria-label="Find a thing by its name" value="' + esc(Q) + '">' +
      '<div class="qsr" id="qsres">' + resultsHTML() + '</div></div>' + treeHTML() + FILTER.panelHTML(view === 'timeline') + (UNDER ? UNDER.html() : '');
  }
  function act(a, x) {
    if (a === 'p-tree') { var cur = CUR && DB.row(CUR) ? DB.scopeOf(CUR) : '', now = TREE[x] !== undefined ? TREE[x] : x === cur; TREE[x] = !now; return true; }
    if (a === 'p-show') { SHOWTREE = !SHOWTREE; return true; }
    return !!(UNDER && UNDER.act(a, x));
  }
  function after() {
    var r = REFOCUS; REFOCUS = null;
    var q = r && document.getElementById('qsin');
    if (!q || document.activeElement === q) return;
    q.focus({ preventScroll: true });
    try { q.setSelectionRange(r.s, r.e); } catch (e) { /* a box that holds no selection keeps its caret at the end */ }
  }

  /* ---------- the box's own listeners: on the document, once ---------- */
  function listen() {
    document.addEventListener('input', function (ev) { if (ev.target && ev.target.id === 'qsin') { Q = ev.target.value; HI = 0; paint(); } });
    document.addEventListener('keydown', function (ev) {
      var t = ev.target; if (!t || t.id !== 'qsin') return;
      var n = words(Q).length ? hits(Q).length + 1 : 0;
      if (ev.key === 'ArrowDown' && n) { HI = Math.min(n - 1, HI + 1); paint(); ev.preventDefault(); }
      else if (ev.key === 'ArrowUp' && n) { HI = Math.max(0, HI - 1); paint(); ev.preventDefault(); }
      else if (ev.key === 'Enter' && n) { var el = document.querySelector('#qsres .r.hi'); ev.preventDefault(); if (el) el.click(); }
      else if (ev.key === 'Escape') { clear(t); }
    });
    /* a hit chosen: the box is emptied before the view draws again, its hits once the click has reached the view (a
       hit taken out of the page before that would no longer be in the left column for the shell's listener) */
    document.addEventListener('click', function (ev) {
      for (var el = ev.target; el && el !== document; el = el.parentNode) if (el.id === 'qsres') {
        Q = ''; HI = 0; var q = document.getElementById('qsin'); if (q) q.value = '';
        window.setTimeout(paint, 0);
        return;
      }
    }, true);
  }
  if (typeof document !== 'undefined' && document.addEventListener && document.querySelector) listen();

  function keep() { return { tree: JSON.parse(JSON.stringify(TREE)), show: SHOWTREE }; }
  function restore(k) { if (!k) return; TREE = JSON.parse(JSON.stringify(k.tree || {})); SHOWTREE = !!k.show; }

  return { FIND_HITS: FIND_HITS, side: side, act: act, after: after, hits: hits, filtered: filtered, under: function (spec) { UNDER = spec; }, keep: keep, restore: restore,
    set: function (text, hi) { Q = String(text || ''); HI = hi || 0; } };   // set: what the box holds, for a reader of the column with no document
})();
