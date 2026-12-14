/* graph.js: the Graph tab of the Research page, its first tab. The project drawn as a tree, top-down (or left to
   right), at one of three levels: Agents (you, the sessions, the helpers and runs each started, what each found),
   Ontology (the project, its packages, their questions, the findings under each with their figures, their checks and
   what they rest on), Workflow (each package's work by kind of worker, in the order the kinds first ran). The trees are
   DB.treeFor's; this file lays them out, draws them as SVG and moves the drawing.

   A box opens and closes (a click; it keeps its place on the screen); a badge per kind of box switches that kind off
   or on (off removes its boxes and what hangs only from them; the Agents level starts with findings off); Depth opens
   to a depth, Collapse closes all; the drawing is dragged, zoomed with the wheel (about the pointer), the "−" and "+"
   buttons and the keys (+ − 0 and the arrows while it has the focus), and put back by "Reset view" (all of it, never
   above 100 %). The pane at the right reads what is selected (PANE.html; nothing selected: the project's current
   report); a name in it selects that thing (the action sel <id>, CONTENT.go), opening the way to its box; a thing on
   no tree (a note, a decision) reads in the pane with no box selected. The left column is the one the three views
   share (PARTS: Find, the project tree, the filters); a hit or a tree entry selects too. The filter (FILTER) dims a
   box when neither it nor anything under it matches. Address: #graph; #graph/<id> selects that thing, at the level
   where it sits, and is then replaced by #graph. A piece selected has "Open as page" above the pane's content, a link
   to its article in the Wiki. One current piece with the Wiki (the shell's hooks): the Graph says which piece is
   selected (piece), and its tab, from an article, selects that article's piece (tab); canShow(id) says whether the
   Graph can show a piece (the Wiki's "Show on the graph"). The level, the direction, the open boxes, the badges, the selection
   and the view are kept in memory here, not in the address.

   While agents work the record changes every few seconds: the drawing's text is made again only when what it shows
   changed (its memo is keyed on the signature below, which leaves out a session's mark of what it has seen and the
   events the trees do not read: a note, a report's update line, a tag, while no filter is set); the
   shell then leaves the region as it is. The pan and zoom are not in the text: the after-draw hook puts the view back
   (the live one while a drag or a wheel turn is under way), restores the focus, and keeps the selected box at its place
   on the screen when the layout moved it. The pointer, wheel and focus listeners are on the document, registered once
   (the drawing's element is replaced at a redraw, and a listener on it would be lost with a drag under way).

   What needs the user, on the tree: the box that itself holds an open decision (the session that asked it; in the
   Ontology level, where decisions have no box, the package it was asked in) is outlined; a box with such a box below
   it that is not drawn (the box is closed, or that kind is switched off) carries a dot. The Key has both. #graph/needs
   and #graph/waiting (the bar's doors) select those two lists, read in the pane, and show the pane if it was hidden.

   A second drawing (the seam for drawing decisions on the graph): a module registers itself with GRAPH.second(spec),
   spec = {view(id, area) -> null, or {key, label, html, w, h} (its drawing for the thing selected, laid out for the
   area {w, h}); pane(id, ui) -> the pane's html for id, or '' (PANE asks it first: ui.needs is spec); inReport(session,
   ui), inScope(package, ui) -> what a session's report and a package's card add; act(a, x) for its actions (n-...);
   after() (may be left out), called after each draw of the Graph}.
   While view gives a drawing, it takes the drawing area in place of the tree, under one row with "Back to the tree",
   its label and the zoom; it is moved and zoomed as the tree is, with a view of its own (the tree's is kept, so the
   tree comes back as it was left). Back (gback) shows the tree again with the thing still selected, until it is
   selected again; selecting anything shows that thing's second drawing, if it has one. The pane's ui then carries
   drawn: true. What the second drawing is drawn with is the tree's own, exported by name on GRAPH: boxFor (a box for
   a row, as a level draws it), boxSVG (its drawing), outline (its shape), estWidth, fitText and wrap2 (its text) and GL
   (its sizes).
   Actions: glevel, gclick, galso, gdepth, gcollapse, gdir, gzoom, gview, gpan, gkind, gkey, gback, esc, tog (a fold of
   the pane), sel <id> (select a thing), save <report> (the report saved as a page), open <session> (its Open session,
   shell.js), chat <helper> and closebox (below),
   the left column's (p-...), the filter's (f-...) and the second drawing's (n-...).

   A helper's full chat: the pane's door "Open the full chat" (chat <helper>) opens one centred box over the dimmed page
   (the shell's box region): a header with the helper's name, as the page names it, its kind and the ×, and under it its
   record, as the Sessions tab draws one (RECORD, in the box's own place: its checkboxes and folds are not the tab's),
   in a scroller of its own. Only a helper has one: a session's record is a page of the Sessions tab (the pane's door to
   it is a link), and a check's run or a registered job has none. The box closes by the dimmed page, its × or Escape
   (act closebox, esc), and when the selection changes; when its helper's row is gone it closes and the pane says so.
   While it is open the record is read again when the helper's row changes (RECORD.read, at each draw); the shell
   rewrites the box only when its text changed, and the after-draw hook puts the scroller back where it was read and
   the focus where it was. */
var GRAPH = (function () {
  'use strict';
  var esc = CONTENT.esc, plain = CONTENT.plain, cap = CONTENT.cap;

  /* ---------- sizes (the mock's values) ---------- */
  var GL = { R: 5, PAD: 8, BADGE: 9,
    lr: { BW: 190, BH: 30, GAP: 5, LINK: 30 },                         // GAP: between siblings; LINK: between a box and its children
    td: { BW: 116, BH: 38, GAP: 8, LINK: 28, GUT: 14, WRAP: 660 } };   // GUT: the trunk beside wrapped rows; WRAP: the widest row when no area is known
  /* The drawing area before it is measured (in the engine of the tests, and the first draw before the area exists):
     the mock's area at 1366 x 768. */
  var AREA0 = { w: 676, h: 581 };
  /* The most boxes a drawing holds: the mock's limit (it stopped counting there silently). A drawing cut there says
     so in a line above it. Read from the view's object, so that a test can lower it. */
  var BOX_LIMIT = 50000;

  /* ---------- kinds: what a box is, for its colour and its badge ----------
     A worker's kind is the record's word. A piece is named by its type, with the splits the levels show: a finding is
     major or minor in the Ontology level and one kind elsewhere; a file that holds a figure is a figure; a reference is
     a definition or a source. This table gives the kinds a place in the palette (graph.css: .k-<look>) and their order
     in the badge row: the mock's words, and the real record's for the same things (planning and work sessions, the
     helper, the job); any other word gets the neutral look, after them. */
  var KINDS = [['package', 'slate'], ['step', 'mist'], ['question', 'mist'], ['major finding', 'cyan'], ['minor finding', 'ice'], ['check', 'green'], ['figure', 'sand'], ['source', 'olive'], ['definition', 'pink'],
    ['planning session', 'slate'], ['work session', 'mist'], ['helper', 'teal'], ['analyst', 'teal'], ['surveyor', 'green'], ['librarian', 'olive'], ['referee', 'pink'], ['re-runner', 'sand'], ['job', 'stone'], ['build job', 'stone'], ['finding', 'cyan'],
    ['consolidator', 'rose'], ['checker', 'lilac']];
  var LOOK = {}, ORDER = {};
  KINDS.forEach(function (k, i) { LOOK[k[0]] = k[1]; ORDER[k[0]] = i; });
  /* the words of the marks, as the cards word them (content.js) */
  var MARKWORD = { running: 'running', waiting: 'waiting', checked: 'checked', checking: 'being checked', objected: 'objected', withdrawn: 'withdrawn' };

  /* ---------- the view's state, in memory ---------- */
  var S = null;
  function st() {
    if (!S) S = { level: 'agents', dir: 'td', open: {}, off: {}, sel: {}, selId: '', missing: false, said: '', key: false, gv: null, keep: null, scrollTo: '', folds: {}, box: null, back: '', nv: null };
    if (!S.open[S.level]) { S.open[S.level] = DB.defaultOpen(S.level); S.off[S.level] = defaultOff(S.level); S.sel[S.level] = ''; }
    return S;
  }
  function defaultOff(level) { return level === 'agents' ? { finding: true } : {}; }   // a worker's findings are a kind too, off until asked for

  /* ---------- what the trees and the drawing read: signatures ---------- */
  var EV = { n: -1, top: 0, drawn: 0 }, WS = { ver: -1, sig: '' };
  /* What the trees read of the events: who took what (took), who recorded what, and the pieces the levels draw, with
     their names, states and data, and the links they follow. An event counts when it is a `took`, changes a name, is
     on a piece of a type the levels draw (but for a tag put on it or taken off), or is on a piece something rests on (a
     box of the Ontology level, whatever its type); a link's event (made or taken off) is on the piece it starts from,
     with the relation as its field, so the links the levels follow (shows, checks, rests on) are among these. A
     decision's events count too: whether it is open outlines the session that asked it and its package. A note, a
     report and its update lines, a tag count for nothing. */
  var DRAWN = { scope: 1, question: 1, finding: 1, file: 1, check: 1, reference: 1, decision: 1 };
  function drawnEvent(e) {
    if (e.verb === 'took' || e.field === 'name') return true;
    if (!e.work_id || e.verb === 'tagged' || e.verb === 'untagged') return false;
    return !!DRAWN[DB.type(e.work_id)] || DB.sources(e.work_id, 'rests on').length > 0;
  }
  function latestEvent() {   // the numbers of the latest event and of the latest the trees read (events are only ever added)
    var evs = DB.rows('event');
    if (EV.n !== evs.length) { var t = 0, d = 0; evs.forEach(function (e) { if (e.id > t) t = e.id; if (e.id > d && drawnEvent(e)) d = e.id; }); EV = { n: evs.length, top: t, drawn: d }; }
    return EV;
  }
  /* the columns of the workers the trees and the boxes read; not seen_event (a session's mark of what it has seen moves
     at each of its calls), nor its last message, its end or its data: of those, only whether a session is empty
     (DB.empty), which leaves it out of the trees */
  var WCOLS = ['id', 'mode', 'state', 'parent_id', 'scope_id', 'holds_id', 'continues_id', 'kind', 'brief', 'name'];
  function workersSig() {
    if (WS.ver !== DB.version()) WS = { ver: DB.version(), sig: DB.rows('worker').map(function (w) { return WCOLS.map(function (c) { return w[c] === null || w[c] === undefined ? '' : String(w[c]); }).join('\u0001') + (DB.empty(w.id) ? '\u0001empty' : ''); }).join('\u0002') };
    return WS.sig;
  }
  /* with a filter set, the newest event of all: a tag or a note can change what matches, and the dimming is kept on the
     trees' nodes */
  function treeSig() { var ev = latestEvent(); return (FILTER.isEmpty(FILTER.get()) ? ev.drawn : ev.top) + '\u0003' + workersSig(); }

  /* the trees, made once per state of what they read */
  var TREES = { sig: null, roots: {}, kinds: {} };
  function fresh() { var s = treeSig(); if (TREES.sig !== s) TREES = { sig: s, roots: {}, kinds: {} }; }
  function root(level) { fresh(); return TREES.roots[level] || (TREES.roots[level] = DB.treeFor(level)); }

  function kindOf(nd) {
    if (nd.nk === 'root') return '';
    if (nd.nk === 'step') return 'step';
    var r = nd.ref; if (!r) return '';
    if (DB.isWorker(r)) return DB.kind(r);
    var t = DB.type(r), p = DB.work(r);
    if (t === 'scope') return 'package';
    if (t === 'finding') return nd.level === 'ontology' ? (DB.level(r) === 'major' ? 'major finding' : 'minor finding') : 'finding';
    if (t === 'file') return p.blob_hash ? 'figure' : p.kind;
    if (t === 'reference') return p.kind === 'definition' ? 'definition' : 'source';
    return t;
  }
  function lookOf(kind) { return LOOK[kind] || 'plain'; }
  function kindLabel(kind, n) { return cap(n === 1 ? kind : CONTENT.plural(kind)); }
  function rawKids(nd) { if (!nd.kids) return []; if (!nd._kids) nd._kids = nd.kids() || []; return nd._kids; }
  function shapeOf(nd) { return nd.nk === 'step' ? 'step' : nd.ref ? DB.shapeOf(nd.ref) : 'plain'; }
  function boxName(nd) { return nd.ref ? plain(DB.name(nd.ref)) : cap(nd.label || ''); }
  /* the kinds present in a level, each with how many things of it the level holds: [{key, n, look, shape}] */
  function kindsIn(level) {
    fresh();
    if (TREES.kinds[level]) return TREES.kinds[level];
    var by = {}, list = [], seen = 0, lim = SPEC.BOX_LIMIT;
    (function walk(nd, path) {
      if (seen++ >= lim) { list.cut = true; return; }
      var k = kindOf(nd);
      if (k) { if (!by[k]) { by[k] = { key: k, ids: {}, n: 0, look: lookOf(k), shape: shapeOf(nd), at: list.length }; list.push(by[k]); } var id = nd.ref || path; if (!by[k].ids[id]) { by[k].ids[id] = 1; by[k].n++; } }
      if (!nd.xref) rawKids(nd).forEach(function (c) { walk(c, path + '/' + c.key); });
    })(root(level), 'r');
    list.sort(function (a, b) { var i = ORDER[a.key], j = ORDER[b.key]; return (i === undefined ? 1000 + a.at : i) - (j === undefined ? 1000 + b.at : j); });
    TREES.kinds[level] = list;
    return list;
  }
  function drawnKids(nd, off) { var raw = rawKids(nd); return off ? raw.filter(function (c) { return !off[kindOf(c)]; }) : raw; }
  /* the filter: a box is dimmed when neither it nor anything below it matches (a cross-reference is not descended) */
  function selfMatch(nd, test) { if (!test) return true; if (!nd.ref || nd.nk === 'root') return false; return test(nd.ref); }
  function subMatch(nd, test, fkey) {
    if (!test) return true;
    nd._sub = nd._sub || {};
    if (nd._sub[fkey] !== undefined) return nd._sub[fkey];
    nd._sub[fkey] = false;
    var kids = nd.xref ? [] : rawKids(nd), r = false;
    for (var i = 0; i < kids.length && !r; i++) if (!kids[i].xref && (selfMatch(kids[i], test) || subMatch(kids[i], test, fkey))) r = true;
    nd._sub[fkey] = r;
    return r;
  }

  /* ---------- what needs the user, on the tree ----------
     holds: the box itself holds an open decision (the session that asked it; a package only in the Ontology level,
     where decisions have no box); has: it does, or something below it does, drawn or not (a cross-reference is not
     descended) */
  function holds(nd) { return !!nd.ref && (DB.type(nd.ref) === 'scope' ? nd.level === 'ontology' && DB.holds(nd.ref) : DB.holds(nd.ref)); }
  function has(nd) {
    if (nd._has !== undefined) return nd._has;
    nd._has = false;
    var r = holds(nd), kids = nd.xref ? [] : rawKids(nd);
    for (var i = 0; i < kids.length && !r; i++) if (!kids[i].xref && has(kids[i])) r = true;
    nd._has = r;
    return r;
  }

  /* ---------- layout ---------- */
  /* open: {path: 1}; opts: {dir: 'lr' | 'td', off: {kind: true}, wrapW (top-down: the widest a row of children may
     get), test(id) -> bool (the filter; null for none), fkey}. Linear in the boxes shown. */
  function layout(level, open, opts) {
    opts = opts || {};
    var dir = opts.dir === 'lr' ? 'lr' : 'td', G = GL[dir], off = opts.off || null, test = opts.test || null, fkey = opts.fkey || '', lim = SPEC.BOX_LIMIT;
    var top = root(level), boxes = [], byPath = {}, cursor = GL.PAD, cut = false;
    function build(nd, path, depth) {
      var all = nd.xref ? [] : drawnKids(nd, off), n = all.length, isOpen = !!open[path] && n > 0;
      var b = { node: nd, path: path, depth: depth, x: 0, y: 0, w: G.BW, h: G.BH, n: n, open: isOpen, kids: [], rows: null };
      b.kind = kindOf(nd); b.look = lookOf(b.kind);
      b.need = holds(nd);   // the outline: only the box that itself holds an open decision
      /* the dot: a box that holds one is below this box and not drawn (this box is closed, or its kind is switched off);
         one that is drawn leaves the boxes above it unmarked */
      b.hint = !b.need && !nd.xref && rawKids(nd).some(function (c) { return (!isOpen || all.indexOf(c) < 0) && has(c); });
      byPath[path] = b; boxes.push(b);
      if (isOpen) for (var i = 0; i < all.length; i++) {
        if (boxes.length >= lim) { cut = true; break; }
        b.kids.push(build(all[i], path + '/' + all[i].key, depth + 1));
      }
      return b;
    }
    /* left to right: a tidy tree in columns; every open leaf a row, a parent at the middle of its children */
    function shift(b, dy) { b.y += dy; b.kids.forEach(function (c) { shift(c, dy); }); }
    function place(b) {
      var start = cursor;
      b.x = GL.PAD + b.depth * (G.BW + G.LINK);
      if (b.kids.length) {
        b.kids.forEach(place);
        var f = b.kids[0], l = b.kids[b.kids.length - 1];
        b.y = Math.round((f.y + f.h / 2 + l.y + l.h / 2) / 2 - b.h / 2);
        if (b.y < start) { var d = start - b.y; b.kids.forEach(function (c) { shift(c, d); }); b.y = start; cursor += d; }
        cursor = Math.max(cursor, b.y + b.h + G.GAP);
      } else { b.y = cursor; cursor += b.h + G.GAP; }
    }
    /* top-down: a parent above its children; the children sit in rows no wider than the drawing area, each row as
       high as its tallest subtree; with more than one row a trunk runs down the left of the block */
    function measure(b, W) {   // W: the room this box's block may take; its rows leave the trunk's width free
      if (!b.kids.length) { b.sw = b.w; b.sh = b.h; b.bx = 0; return; }
      W = Math.max(W - G.GUT, G.BW * 3 + G.GAP * 2);
      b.kids.forEach(function (c) { measure(c, W); });
      var total = -G.GAP;
      b.kids.forEach(function (c) { total += c.sw + G.GAP; });
      var R = Math.ceil(total / W), even = b.kids.every(function (c) { return c.sw === b.kids[0].sw; }), limit = R > 1 && even ? Math.min(W, total / R + G.BW * 0.6) : W, rows = [[]], rw = [0];   // boxes of one size: rows of about the same length
      b.kids.forEach(function (c, j) {   // a child whose own children fill several rows takes a row of its own
        var i = rows.length - 1, add = (rows[i].length ? G.GAP : 0) + c.sw, big = function (k) { return !!k && !!k.rows && k.rows.length > 1; };
        if (rows[i].length && (rw[i] + add > limit || big(c) || big(b.kids[j - 1]))) { rows.push([c]); rw.push(c.sw); } else { rows[i].push(c); rw[i] += add; }
      });
      var gut = rows.length > 1 ? G.GUT : 0, sw = Math.max(b.w, gut + Math.max.apply(null, rw)), y = b.h + G.LINK;
      rows.forEach(function (row, i) {
        var x = rows.length > 1 ? gut : (sw - rw[i]) / 2, hmax = 0;
        row.forEach(function (c) { c.rx = x; c.ry = y; x += c.sw + G.GAP; hmax = Math.max(hmax, c.sh); });
        y += hmax + G.LINK;
      });
      b.rows = rows; b.sw = sw; b.sh = y - G.LINK;
      if (rows.length === 1) { var f = rows[0][0], l = rows[0][rows[0].length - 1]; b.bx = Math.max(0, Math.min(sw - b.w, (f.rx + f.bx + l.rx + l.bx + l.w) / 2 - b.w / 2)); }
      else b.bx = (sw - b.w) / 2;
    }
    function settle(b, ox, oy) { b.ox = Math.round(ox); b.x = Math.round(ox + b.bx); b.y = Math.round(oy); b.kids.forEach(function (c) { settle(c, ox + c.rx, oy + c.ry); }); }
    var rb = build(top, 'r', 0), w, h;
    if (dir === 'td') { measure(rb, opts.wrapW || G.WRAP); settle(rb, GL.PAD, GL.PAD); w = rb.sw + 2 * GL.PAD; h = rb.sh + 2 * GL.PAD + GL.BADGE + 4; }
    else { place(rb); w = 0; boxes.forEach(function (b) { w = Math.max(w, b.x + b.w + GL.BADGE); }); w += GL.PAD; h = Math.max(cursor - G.GAP + GL.PAD, G.BH + 2 * GL.PAD); }
    boxes.forEach(function (b) {
      b.dim = test ? !(selfMatch(b.node, test) || subMatch(b.node, test, fkey)) : false;
      b.shape = shapeOf(b.node);
      b.mark = b.node.ref ? DB.markOf(b.node.ref) : '';
      b.name = boxName(b.node);
    });
    return { level: level, dir: dir, boxes: boxes, byPath: byPath, w: Math.ceil(w), h: Math.ceil(h), cut: cut };
  }

  /* ---------- drawing ---------- */
  /* a rough width of a text in px (system sans), to cut or wrap a name that would overflow its box */
  function estWidth(s, size) {
    var w = 0;
    for (var i = 0; i < s.length; i++) { var c = s.charAt(i); w += /[iljtfr .,:;'|!-]/.test(c) ? 0.36 : /[A-Z0-9mwMW_…%]/.test(c) ? 0.74 : 0.6; }
    return w * size;
  }
  function fitText(s, px, size) { var n = s.length; while (n > 4 && estWidth(s, size) > px) { n--; s = CONTENT.cut(s, n); } return s; }
  /* a name on at most two lines: broken at a space or after a hyphen, the second line cut with an ellipsis */
  function wrap2(s, px, size) {
    if (estWidth(s, size) <= px) return [s];
    var bits = [];
    s.split(' ').forEach(function (w) { var ps = w.split('-'); ps.forEach(function (p, j) { var t = p + (j < ps.length - 1 ? '-' : ''); if (t) bits.push({ t: t, sp: j === 0 }); }); });
    if (!bits.length) return [fitText(s, px, size)];
    var l1 = '', i = 0;
    while (i < bits.length) { var cand = l1 + (l1 && bits[i].sp ? ' ' : '') + bits[i].t; if (estWidth(cand, size) > px) break; l1 = cand; i++; }
    if (!l1) { var n = bits[0].t.length; while (n > 3 && estWidth(bits[0].t.slice(0, n), size) > px) n--; l1 = bits[0].t.slice(0, n); bits[0] = { t: bits[0].t.slice(n), sp: false }; }
    var rest = '';
    bits.slice(i).forEach(function (b, j) { rest += (j && b.sp ? ' ' : '') + b.t; });
    return rest ? [l1, fitText(rest, px, size)] : [l1];
  }
  /* the outline of a box by its shape; small: a badge's swatch */
  function outline(shape, x, y, w, h, small) {
    var rx = shape === 'you' ? h / 2 : shape === 'step' ? 2 : shape === 'job' ? 0 : small ? 3 : GL.R, fo = small ? 5 : 9, s;
    if (shape === 'figure') s = '<path class="bx" d="M' + x + ',' + y + ' H' + (x + w - fo) + ' L' + (x + w) + ',' + (y + fo) + ' V' + (y + h) + ' H' + x + ' Z"></path><path class="fold" d="M' + (x + w - fo) + ',' + y + ' V' + (y + fo) + ' H' + (x + w) + '"></path>';
    else s = '<rect class="bx" x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" rx="' + rx + '"></rect>';
    if (shape === 'session') s += '<line class="band" x1="' + (x + 1) + '" y1="' + (y + (small ? 3.5 : 4.5)) + '" x2="' + (x + w - 1) + '" y2="' + (y + (small ? 3.5 : 4.5)) + '"></line>';
    if (shape === 'question') s += '<line class="qe" x1="' + (x + 1.5) + '" y1="' + (y + 1) + '" x2="' + (x + 1.5) + '" y2="' + (y + h - 1) + '"></line>';
    if (small) return s;
    var cx = x + 11, cy = y + h / 2;
    if (shape === 'decision') s += '<path class="gly" d="M' + cx + ',' + (cy - 4.5) + ' L' + (cx + 4.5) + ',' + cy + ' L' + cx + ',' + (cy + 4.5) + ' L' + (cx - 4.5) + ',' + cy + ' Z"></path>';
    if (shape === 'report') s += '<path class="glyl" d="M' + (cx - 4) + ',' + (cy - 3.5) + ' H' + (cx + 4) + ' M' + (cx - 4) + ',' + cy + ' H' + (cx + 4) + ' M' + (cx - 4) + ',' + (cy + 3.5) + ' H' + (cx + 1) + '"></path>';
    return s;
  }
  function hasGlyph(shape) { return shape === 'decision' || shape === 'report'; }
  /* the dot on a box that holds a box that needs the user, below it and not drawn: the mock's place (on the box's top
     edge, 14 px in from its right end, clear of the state mark below it and the "+N" mark) and size (3.6 px) */
  var HINT_IN = 14, HINT_R = 3.6;
  /* a state mark, about 11 px across, centred on (cx, cy): the cards' own drawing of it */
  function markAt(m, cx, cy) { return '<g class="gm" transform="translate(' + (cx - 5.5) + ',' + (cy - 5.5) + ')">' + CONTENT.mark(m) + '</g>'; }
  /* one box. b: {x, y, w, h, name, shape, look, kind, mark, need, hint, dim, n, open, path, node: {xref, ref}};
     o: {dir, sel (this box is the selection), a, x (its click target; default gclick <path>)} */
  function boxSVG(b, o) {
    o = o || {};
    var nd = b.node || {}, x = b.x, y = b.y, w = b.w, hh = b.h, td = o.dir === 'td', badge = !!b.n, gl = hasGlyph(b.shape), mk = b.mark && MARKWORD[b.mark] ? b.mark : '';
    var bl = badge ? (b.open ? '–' : '+' + b.n) : '', br = td ? 8 : GL.BADGE, bw = Math.max(2 * br, 7 + bl.length * 5.6);   // the "+N" mark: a pill as wide as its number
    var cls = 'gb s-' + b.shape + ' k-' + (b.look || 'plain') + (o.sel ? ' sel' : '') + (b.need ? ' need' : '') + (b.mark === 'objected' ? ' obj' : '') + (b.mark === 'withdrawn' || b.mark === 'dropped' ? ' gone' : '') + (b.dim ? ' dim' : '');
    var xr = nd.xref && nd.ref ? 15 : 0, band = b.shape === 'session' ? 1.5 : 0, tx = x + (td ? 7 : 9) + (gl ? 13 : 0);
    var room = w - (td ? 7 : 9) - (gl ? 13 : 0) - (mk ? 15 : 0) - xr - (badge && !td ? bw / 2 + 3 : 0) - (td ? 5 : 7), bold = b.shape === 'you' || b.shape === 'scope';
    var tip = b.name + (b.kind ? ' · ' + b.kind : '');
    var h = '<g class="' + cls + '" data-a="' + (o.a || 'gclick') + '" data-x="' + esc(o.x === undefined ? b.path : o.x) + '" tabindex="0" role="button" aria-label="' + esc(b.name + (mk ? ', ' + MARKWORD[mk] : '')) + '"' + (badge ? ' aria-expanded="' + !!b.open + '"' : '') + '><title>' + esc(tip) + '</title>';
    h += outline(b.shape, x, y, w, hh);
    if (td) {
      var ls = wrap2(b.name, bold ? room / 1.12 : room, 11);
      ls.forEach(function (t, i) { h += '<text class="gn gn2" x="' + tx + '" y="' + (y + hh / 2 + band + (ls.length === 1 ? 0.5 : i ? 7 : -6)) + '" dominant-baseline="central">' + esc(t) + '</text>'; });
    } else h += '<text class="gn" x="' + tx + '" y="' + (y + hh / 2 + band + 0.5) + '" dominant-baseline="central">' + esc(fitText(b.name, bold ? room / 1.12 : room, 12)) + '</text>';
    if (mk) h += markAt(mk, x + w - (badge && !td ? bw / 2 + 12 : 12) - xr, y + hh / 2 + band);
    if (xr) h += '<g class="ga" data-a="galso" data-x="' + esc(b.path) + '" role="button" aria-label="Go to its own place"><title>Go to its own place</title><rect x="' + (x + w - 17) + '" y="' + (y + hh / 2 - 8) + '" width="15" height="16" rx="2"></rect><text x="' + (x + w - 9.5) + '" y="' + (y + hh / 2) + '" text-anchor="middle" dominant-baseline="central">↗</text></g>';
    if (b.hint) h += '<circle class="hint" cx="' + (x + w - HINT_IN) + '" cy="' + y + '" r="' + HINT_R + '"><title>Needs you, inside</title></circle>';
    if (badge) { var bx = td ? x + w / 2 : x + w, by = td ? y + hh + 5 : y + hh / 2; h += '<g class="bdg"><rect x="' + (bx - bw / 2) + '" y="' + (by - br) + '" width="' + bw + '" height="' + 2 * br + '" rx="' + br + '"></rect><text x="' + bx + '" y="' + by + '" text-anchor="middle" dominant-baseline="central">' + bl + '</text></g>'; }
    return h + '</g>';
  }
  /* a box for a row outside any tree, looking as it does in a level's tree (its outline if it holds an open decision):
     set its x, y (and w, h) and hand it to boxSVG */
  function boxFor(ref, level, dir) {
    var nd = { key: ref, ref: ref, nk: 'row', level: level || 'ontology' }, k = kindOf(nd), G = GL[dir === 'lr' ? 'lr' : 'td'];
    return { node: nd, path: '', x: 0, y: 0, w: G.BW, h: G.BH, n: 0, open: false, kids: [], kind: k, look: lookOf(k), shape: shapeOf(nd), mark: DB.markOf(ref), name: boxName(nd), need: holds(nd), hint: false, dim: false };
  }
  function dimOf(a, b) { return a.dim && b.dim ? ' dim' : ''; }
  /* the links: a bus below a box (top-down), curves from a box's right edge (left to right); and the thick stroke
     that joins a session to the one it continues */
  function linksSVG(L) {
    var h = '', G = GL[L.dir];
    L.boxes.forEach(function (b) {
      if (!b.kids.length) return;
      if (L.dir === 'td') {
        var tx = b.x + Math.round(b.w / 2), rows = b.rows, multi = rows.length > 1, gx = b.ox + Math.round(G.GUT / 2), alld = b.dim && b.kids.every(function (c) { return c.dim; });
        var busY = rows.map(function (row) { return row[0].y - 9; }), d = 'M' + tx + ',' + (b.y + b.h) + ' V' + busY[0];
        rows.forEach(function (row, i) {
          var c0 = row[0].x + Math.round(row[0].w / 2), c1 = row[row.length - 1].x + Math.round(row[row.length - 1].w / 2);
          var x0 = multi ? gx : Math.min(c0, tx), x1 = i === 0 ? Math.max(c1, tx) : c1;
          d += ' M' + x0 + ',' + busY[i] + ' H' + x1;
          row.forEach(function (c) { h += '<path class="ge' + dimOf(b, c) + '" d="M' + (c.x + Math.round(c.w / 2)) + ',' + busY[i] + ' V' + c.y + '"></path>'; });
        });
        if (multi) d += ' M' + gx + ',' + busY[0] + ' V' + busY[busY.length - 1];
        h += '<path class="ge' + (alld ? ' dim' : '') + '" d="' + d + '"></path>';
        rows.forEach(function (row) { row.forEach(function (c, i) {   // a continuation: joined to the box before it; at the start of a row, a stub
          if (c.node.cont) h += '<path class="gc' + (i ? dimOf(row[i - 1], c) : c.dim ? ' dim' : '') + '" d="M' + (i ? row[i - 1].x + row[i - 1].w : c.x - 6) + ',' + (c.y + 11) + ' H' + c.x + '"></path>';
        }); });
      } else {
        b.kids.forEach(function (c, i) {
          var x1 = b.x + b.w, y1 = b.y + b.h / 2, x2 = c.x, y2 = c.y + c.h / 2, mx = (x1 + x2) / 2;
          h += '<path class="ge' + dimOf(b, c) + '" d="M' + x1 + ',' + y1 + ' C' + mx + ',' + y1 + ' ' + mx + ',' + y2 + ' ' + x2 + ',' + y2 + '"></path>';
          if (i > 0 && c.node.cont) h += '<path class="gc' + dimOf(b.kids[i - 1], c) + '" d="M' + (c.x + 14) + ',' + (b.kids[i - 1].y + b.kids[i - 1].h) + ' V' + c.y + '"></path>';
        });
      }
    });
    return h;
  }
  var LEVELWORD = { agents: 'Agents', ontology: 'Ontology', workflow: 'Workflow' };
  function svg(L, sel) {   // drawn at 100 %: the view moves and zooms it
    var h = '<svg class="gr gr-' + L.dir + '" viewBox="0 0 ' + L.w + ' ' + L.h + '" width="' + L.w + '" height="' + L.h + '" role="img" aria-label="' + esc('The ' + LEVELWORD[L.level] + ' level') + '">' + linksSVG(L);
    L.boxes.forEach(function (b) { h += boxSVG(b, { dir: L.dir, sel: b.path === sel }); });
    return h + '</svg>';
  }

  /* ---------- the badges: one per kind present in the level, with its colour, its shape and its count; a switch ---------- */
  function swatch(look, shape, on) { return '<svg class="gr ksw" viewBox="0 0 18 13" width="18" height="13" aria-hidden="true"><g class="gb s-' + shape + ' k-' + (on ? look : 'none') + '">' + outline(shape, 1, 1.5, 16, 10, true) + '</g></svg>'; }
  function badgesHTML(level, off) {
    off = off || {};
    var ks = kindsIn(level), cut = ks.cut ? ' title="' + esc('Counted in the first ' + SPEC.BOX_LIMIT.toLocaleString('en') + ' boxes only: the level holds more') + '"' : '';   // the count stopped at the box limit
    return '<div class="gkinds" role="group" aria-label="Kinds shown">' + ks.map(function (k) {
      var on = !off[k.key];
      return '<button type="button" class="kb' + (on ? ' on' : '') + '" data-a="gkind" data-x="' + esc(k.key) + '" aria-pressed="' + on + '" title="' + (on ? 'Hide' : 'Show') + ' ' + esc(CONTENT.plural(k.key)) + '">' + swatch(k.look, k.shape, on) + '<span class="kn">' + esc(kindLabel(k.key, k.n)) + '</span> <span class="c"' + cut + '>' + k.n + (cut ? '+' : '') + '</span></button>';
    }).join('') + '</div>';
  }
  /* ---------- the key: the state marks and the outlines (the badges are the legend of the kinds) ---------- */
  function keyHTML() {
    function shape(s, cls) { return '<svg class="gr" viewBox="0 0 40 20" width="40" height="20"><g class="gb s-' + s + ' k-plain' + (cls ? ' ' + cls : '') + '">' + outline(s, 1, 2, 38, 16) + '</g></svg>'; }
    function mk(m) { return '<svg class="gr" viewBox="0 0 40 20" width="40" height="20">' + markAt(m, 20, 10) + '</svg>'; }
    var rows = [[mk('running'), 'running'], [mk('waiting'), 'waiting in the terminal'], [mk('checked'), 'checked'], [mk('checking'), 'being checked'], [mk('objected'), 'objected'],
      [shape('session', 'need'), 'needs you'],
      ['<svg class="gr" viewBox="0 0 40 20" width="40" height="20"><g class="gb k-plain">' + outline('subagent', 1, 3, 38, 16) + '</g><circle class="hint" cx="27" cy="3" r="3.2"></circle></svg>', 'needs you, inside'],
      [shape('major', 'obj'), 'objected'], [shape('subagent', 'sel'), 'selected'],
      ['<svg class="gr" viewBox="0 0 40 20" width="40" height="20"><path class="gc" d="M20,2 V18"></path></svg>', 'continues the one before']];
    return '<div class="gkey">' + rows.map(function (r) { return '<span class="gk">' + r[0] + esc(r[1]) + '</span>'; }).join('') + '</div>';
  }

  /* ---------- finding a row's place; opening to a depth (both leave out what is switched off) ---------- */
  function find(level, ref, off) {   // {path} of the row's home place (a cross-reference place only if it has no home), or null; FOUND.cut: the search stopped at the box limit
    var q = [[root(level), 'r']], seen = 0, xrefHit = null, lim = SPEC.BOX_LIMIT;
    FOUND.cut = false;
    while (seen < q.length) {
      if (seen >= lim) { FOUND.cut = true; break; }
      var cur = q[seen++], nd = cur[0], path = cur[1];
      if (nd.ref === ref) { if (!nd.xref) return { path: path }; if (!xrefHit) xrefHit = { path: path }; }
      if (nd.xref) continue;
      drawnKids(nd, off).forEach(function (c) { q.push([c, path + '/' + c.key]); });
    }
    return xrefHit;
  }
  var FOUND = { cut: false };
  function openDepth(level, n, off) {
    var open = {};
    function walk(nd, path, depth) {
      if (depth >= n || nd.xref) return;
      var kids = drawnKids(nd, off); if (!kids.length) return;
      open[path] = 1;
      kids.forEach(function (c) { walk(c, path + '/' + c.key, depth + 1); });
    }
    walk(root(level), 'r', 0);
    return open;
  }
  function openPathTo(open, path) { var parts = path.split('/'); for (var i = 1; i < parts.length; i++) open[parts.slice(0, i).join('/')] = 1; return open; }

  /* ---------- the view: the drawing is a canvas moved and zoomed (the mock's arithmetic) ----------
     A view is {k, x, y}: a point (px, py) of the drawing shows at (x + k px, y + k py) of the drawing area. d: the
     drawing's size {w, h} at 100 %; a: the area's size {w, h}; r: a box {x, y, w, h} in the drawing's px. */
  var ZMIN = 0.2;   // the lowest zoom: at a fifth a box's name is about 2 px high, nothing left to read or aim at
  var ZMAX = 3;     // the highest zoom: at three times a name reads at about 35 px; closer only crops the box
  var ZSTEP = 1.2;  // one notch of the wheel (100 px of its turn) or one press of "−" / "+": a fifth closer or farther
  var VPAD = 6;     // the room the reset view and "show this box" leave between the drawing and the area's edge
  function fitK(d, a) { return Math.min(1, (a.w - 2 * VPAD) / Math.max(1, d.w), (a.h - 2 * VPAD) / Math.max(1, d.h)); }
  function clampK(k, d, a) { var lo = d && a ? Math.min(ZMIN, fitK(d, a)) : ZMIN; return Math.max(lo, Math.min(ZMAX, k)); }
  /* the whole drawing visible, never above 100 %; top-down: centred across, at the top; left to right: at the left, centred down */
  function resetView(d, a, dir) {
    var k = Math.max(fitK(d, a), 1e-3), w = d.w * k, h = d.h * k;
    return dir === 'td' ? { k: k, x: (a.w - w) / 2, y: VPAD } : { k: k, x: VPAD, y: (a.h - h) / 2 };
  }
  function zoomAt(v, px, py, k2, d, a) { k2 = clampK(k2, d, a); return { k: k2, x: px - (px - v.x) * k2 / v.k, y: py - (py - v.y) * k2 / v.k }; }
  function zoomBy(v, f, px, py, d, a) { return zoomAt(v, px, py, v.k * f, d, a); }
  function panBy(v, dx, dy) { return { k: v.k, x: v.x + dx, y: v.y + dy }; }
  function showBox(v, r, a) {   // move just enough that r shows whole; a box already in view leaves the view alone
    var x = v.x, y = v.y, x0 = x + r.x * v.k, x1 = x + (r.x + r.w) * v.k, y0 = y + r.y * v.k, y1 = y + (r.y + r.h) * v.k;
    if (x1 > a.w - VPAD) x -= x1 - (a.w - VPAD); if (x0 + (x - v.x) < VPAD) x = VPAD - r.x * v.k;
    if (y1 > a.h - VPAD) y -= y1 - (a.h - VPAD); if (y0 + (y - v.y) < VPAD) y = VPAD - r.y * v.k;
    return { k: v.k, x: x, y: y };
  }
  function keepBox(v, old, now) { return { k: v.k, x: v.x - (now.x - old.x) * v.k, y: v.y - (now.y - old.y) * v.k }; }   // a box that was at old shows at the same place on screen at now

  /* ---------- the page around the drawing ---------- */
  var DRAG = 4;        // px: a press that moves less than this is still a click (the mock's value)
  var WHEEL_END = 200; // ms: a pause this long ends a turn of the wheel, and the view is kept (the mock's value)
  var PAN = 60;        // px: what an arrow key moves the drawing, about one row of boxes top-down (the mock's value)
  var GBOX_PAD = 22;   // px the drawing area is narrower than the view area: the padding around it (10 + 10) and its border (1 + 1), graph.css
  var AREA = { w: AREA0.w, h: AREA0.h }, LAST = null, MEMO = { sig: null, html: '' }, LIVE = null, G = null, NOCLICK = false, FOCUS = '', READ = null;
  /* the second drawing: the module that draws one (GRAPH.second), and the one shown at the last draw ({key, w, h, area:
     the area it was laid out for}), null while the tree is shown */
  var SECOND = null, OWN = null;
  function second(spec) { SECOND = spec; }
  /* the bar's two doors: what #graph/<door> selects, read in the pane (SECOND.pane), and the word of its step in the path */
  var DOORS = { needs: 'Needs you', waiting: 'Waiting' };
  function isDoor(id) { return Object.prototype.hasOwnProperty.call(DOORS, id); }
  function hasDom() { return typeof document !== 'undefined' && !!document.querySelector; }
  function $(id) { return hasDom() ? document.getElementById(id) : null; }
  function inBox(el) { for (; el && el !== document; el = el.parentNode) if (el.id === 'gbox') return el; return null; }
  function measureArea() {   // the drawing area: measured where it is; before it exists, the view area less its padding
    var g = $('gbox'), v = $('view');
    if (g && g.clientWidth > 0) AREA = { w: g.clientWidth, h: g.clientHeight };
    else if (v && v.clientWidth > 0) AREA = { w: v.clientWidth - GBOX_PAD, h: AREA.h };
  }
  function ftest() { return FILTER.isEmpty(FILTER.get()) ? null : function (id) { return FILTER.matches(id); }; }

  /* the signature of what the drawing shows; its memo is kept while it stays the same */
  function drawSig() {
    var lv = S.level;
    return [treeSig(), AREA.w, lv, JSON.stringify(S.open[lv]), JSON.stringify(S.off[lv]), S.dir, JSON.stringify(FILTER.get()), S.sel[lv], SPEC.BOX_LIMIT].join('\u0004');
  }
  function drawing() {
    var sig = drawSig();
    if (sig === MEMO.sig) return MEMO.html;
    var lv = S.level, old = LAST, L = layout(lv, S.open[lv], { dir: S.dir, off: S.off[lv], wrapW: AREA.w - 2 * GL.PAD - 4, test: ftest(), fkey: JSON.stringify(FILTER.get()) });
    /* the layout moved the selected box (a change of the record, a resize): it stays where it was on the screen */
    var sp = S.sel[lv];
    if (!S.keep && S.gv && old && old.level === lv && old.dir === L.dir && sp && old.byPath[sp] && L.byPath[sp]) S.keep = { path: sp, at: { x: old.byPath[sp].x, y: old.byPath[sp].y } };
    LAST = L;
    var cut = L.cut ? '<p class="gcut">This drawing stops at ' + SPEC.BOX_LIMIT.toLocaleString('en') + ' boxes; the rest is not drawn. Close boxes or switch kinds off to see it.</p>' : '';
    if (lv === 'agents' && DB.strays()) cut += '<p class="gcut">Some sessions could not be placed by who planned their package or by the session they continue (they go round in a loop), so they are drawn under you.</p>';
    MEMO = { sig: sig, w: AREA.w, html: cut + '<div class="gbox" id="gbox" tabindex="0" aria-label="The drawing: drag to move it, turn the wheel to zoom"><div class="gcv" id="gcv">' + svg(L, S.sel[lv]) + '</div></div>' };
    return MEMO.html;
  }
  function seg(a, x, on, label, tip) { return '<button type="button" data-a="' + a + '" data-x="' + x + '"' + (on ? ' class="on" aria-pressed="true"' : ' aria-pressed="false"') + (tip ? ' title="' + tip + '" aria-label="' + tip + '"' : '') + '>' + label + '</button>'; }
  function controlsHTML() {
    var lv = S.level;
    var h = '<div class="glvl"><span class="dens" role="group" aria-label="Level">' + DB.levels().map(function (l) { return seg('glevel', l[0], lv === l[0], l[1]); }).join('') + '</span>';
    h += '<span class="gdep" title="Open to depth">Depth <span class="dens">' + [1, 2, 3].map(function (n) { return '<button type="button" data-a="gdepth" data-x="' + n + '" title="Open to depth ' + n + '">' + n + '</button>'; }).join('') + '</span></span>';
    h += '<button type="button" data-a="gcollapse">Collapse</button>';
    h += '<span class="gkeyw"><button type="button" data-a="gkey" aria-expanded="' + S.key + '"' + (S.key ? ' class="on"' : '') + '>Key</button>' + (S.key ? '<div class="gkeyp">' + keyHTML() + '</div>' : '') + '</span>';
    h += '<span class="dens gdir" role="group" aria-label="Direction of the tree">' + seg('gdir', 'td', S.dir === 'td', '↓', 'Top-down') + seg('gdir', 'lr', S.dir === 'lr', '→', 'Left to right') + '</span>';
    return h + zoomHTML() + '</div>';
  }
  function zoomHTML() {   // the same for the tree and the second drawing
    return '<span class="gzm"><span class="dens" role="group" aria-label="Zoom"><button type="button" data-a="gzoom" data-x="out" title="Zoom out" aria-label="Zoom out">−</button><button type="button" data-a="gzoom" data-x="in" title="Zoom in" aria-label="Zoom in">+</button></span>' +
      '<button type="button" data-a="gview" title="Show the whole drawing">Reset view</button></span>';
  }

  /* ---------- the pane: what is selected, read (PANE); a name in it selects that thing (the action sel) ---------- */
  function paneHTML() {
    if (S.missing) return '<div class="read"><p class="empty">There is nothing at this address in the record. Pick a box in the drawing.</p></div>';
    var id = S.selId && (DB.row(S.selId) || isDoor(S.selId)) ? S.selId : '', ui = { open: S.folds, key: 'pane:' + id, sel: true };
    if (SECOND) { ui.needs = SECOND; ui.drawn = !!OWN; }
    var h = PANE.html(id, ui);
    var page = id && DB.work(id) ? '<div class="opage"><a href="#wiki/' + esc(id) + '">Open as page</a></div>' : '';   // a piece has an article in the Wiki; a worker or a list has none
    return '<div class="read">' + (S.said ? '<p class="say">' + esc(S.said) + '</p>' : '') + page + (h || '<p class="empty">Nothing is recorded yet.</p>') + '</div>';
  }
  /* ---------- one current piece across the Graph and the Wiki (the shell's piece and tab hooks) ---------- */
  function selectedPiece() { return S && S.selId && DB.work(S.selId) ? S.selId : ''; }
  /* the Graph's tab, from the Wiki's article of a piece: that piece selected (a piece already selected stays as it is) */
  function tabFrom(left) { return left.view === 'wiki' && left.piece && DB.work(left.piece) && left.piece !== selectedPiece() ? 'graph/' + left.piece : ''; }
  /* whether the Graph can show a piece: a decision in its own drawing, or a box in some level with the kinds switched
     on there now (a level not yet shown, with its kinds as it starts). Each piece's answer is kept while what the
     trees read (treeSig) and the kinds switched off are the same: the Wiki asks it at every draw of an article, and a
     walk of the three trees of a large record takes some milliseconds. */
  var SHOWN = { key: null, by: null };
  function canShow(id) {
    if (!DB.work(id)) return false;
    if (SECOND && SECOND.view && DB.type(id) === 'decision') return true;
    st();
    var key = treeSig() + '\u0004' + JSON.stringify(S.off);
    if (SHOWN.key !== key) SHOWN = { key: key, by: Object.create(null) };
    if (SHOWN.by[id] === undefined) SHOWN.by[id] = DB.levels().some(function (l) { var lv = l[0]; return !!find(lv, id, S.off[lv] || defaultOff(lv)); });
    return SHOWN.by[id];
  }
  /* ---------- a helper's full chat, in the centred box ---------- */
  function inChat(el) { for (; el && el !== document; el = el.parentNode) if (el.id === 'box') return true; return false; }
  function boxHTML() {
    var b = S.box; if (!b) return '';
    if (!DB.worker(b.id)) { S.box = null; S.said = 'The full chat was closed: its helper is no longer in the record.'; return ''; }
    if (hasDom() && !b.opened) {   // before the shell may rewrite the box: where its scroller is read, and what has the focus in it
      var sc = document.querySelector('#box .cbb'), ae = document.activeElement;
      if (sc) b.top = sc.scrollTop;
      b.focus = ae && inChat(ae) ? (ae.getAttribute && ae.getAttribute('data-a') ? ae.getAttribute('data-a') + '\u0001' + (ae.getAttribute('data-x') || '') : 'scroller') : '';
    }
    RECORD.read(b.id, b.opened); b.opened = false;
    var name = plain(RECORD.label(b.id));
    return '<div class="cbox cb-chat" role="dialog" aria-modal="true" aria-label="' + esc('Chat of ' + name) + '"><div class="cbh"><b title="' + esc(name) + '">' + esc(name) + '</b><span class="quiet">' + esc(DB.kind(b.id)) + '</span>' +
      '<button type="button" class="fx" data-a="closebox" aria-label="Close">×</button></div>' + RECORD.html('box', b.id, DB.sessionOf(b.id)) + '</div>';
  }
  function afterBox() {   // the box drawn again: its scroller where it was read, the focus where it was (on opening: the scroller)
    var bx = S.box && $('box'), sc = bx && bx.querySelector('.cbb'); if (!sc) return;
    if (sc.scrollTop !== S.box.top) sc.scrollTop = S.box.top;
    var f = S.box.focus, fe = sc;
    if (!f || inChat(document.activeElement)) return;
    if (f !== 'scroller') { var els = bx.querySelectorAll('[data-a]'); for (var i = 0; i < els.length; i++) if (els[i].getAttribute('data-a') + '\u0001' + (els[i].getAttribute('data-x') || '') === f) { fe = els[i]; break; } }
    fe.focus({ preventScroll: true });
  }

  /* the path: what holds the selection, top first, and the selection; each step selects its thing */
  function steps() {
    if (isDoor(S.selId)) return [{ label: 'Graph', href: '#graph' }, { label: DOORS[S.selId], href: '#graph/' + S.selId }];
    return [{ label: 'Graph', href: '#graph' }].concat(PANE.chainOf(S.selId).map(function (id) { return { label: plain(DB.name(id)), href: '#graph/' + id }; }));
  }

  /* ---------- selection ---------- */
  function reveal(id) {   // select a thing's box in the current level, opening the way to it; false when it has none there
    var lv = S.level, hit = id && DB.row(id) ? find(lv, id, S.off[lv]) : null;
    if (!hit) { S.sel[lv] = ''; return false; }
    openPathTo(S.open[lv], hit.path);
    S.sel[lv] = hit.path; S.scrollTo = hit.path;
    return true;
  }
  /* select a thing: in the current level when it has a box there, else at the first level that has one */
  function select(id) {
    S.missing = false; S.said = ''; S.box = null; FOUND.cut = false; S.back = '';
    S.selId = id === DB.researcher() ? '' : id;
    if (!S.selId) { S.sel[S.level] = ''; return; }
    if (reveal(S.selId)) return;
    var here = S.level, cut = FOUND.cut, lv = DB.levels().map(function (l) { return l[0]; }).filter(function (l) { return l !== here; });
    for (var i = 0; i < lv.length; i++) { S.level = lv[i]; st(); if (reveal(S.selId)) { S.gv = null; return; } cut = cut || FOUND.cut; }
    S.level = here;
    /* no level drew it, and a search stopped at the box limit: the drawing was cut before it (or it has no box) */
    if (cut) S.said = 'The drawing stops at ' + SPEC.BOX_LIMIT.toLocaleString('en') + ' boxes and this is not among them, so it reads here without a box.';
  }

  /* ---------- actions ---------- */
  function lastBox(path) { return LAST && LAST.level === S.level ? LAST.byPath[path] || null : null; }
  function size() { return OWN ? { w: OWN.w, h: OWN.h } : LAST ? { w: LAST.w, h: LAST.h } : null; }
  function view() { return LIVE || (OWN ? S.nv : S.gv); }
  function setView(v) { if (OWN) S.nv = { key: OWN.key, w: OWN.w, h: OWN.h, k: v.k, x: v.x, y: v.y }; else { S.gv = { k: v.k, x: v.x, y: v.y }; S.whole = null; } }   // moved by the user: kept as it is when the area changes
  var ACT = {
    glevel: function (l) { if (!LEVELWORD[l]) return false; S.level = l; st(); S.gv = null; if (S.selId) reveal(S.selId); return true; },
    gclick: function (path) {   // a box: it opens or closes, keeps its place, and is selected; what it stands for reads in the pane
      var b = lastBox(path); if (!b) return false;
      var lv = S.level;
      if (b.n) { if (S.open[lv][path]) delete S.open[lv][path]; else S.open[lv][path] = 1; }
      S.keep = { path: path, at: { x: b.x, y: b.y } }; S.sel[lv] = path; S.missing = false; S.said = ''; S.box = null;
      if (b.node.ref) S.selId = b.node.ref === DB.researcher() ? '' : b.node.ref;
      return true;
    },
    galso: function (path) { var b = lastBox(path); if (!b || !b.node.ref) return false; S.selId = b.node.ref; S.missing = false; S.said = ''; S.box = null; reveal(b.node.ref); return true; },
    gdepth: function (n) { S.open[S.level] = openDepth(S.level, +n, S.off[S.level]); S.gv = null; return true; },
    gcollapse: function () { S.open[S.level] = {}; S.gv = null; return true; },
    gdir: function (x) { S.dir = x === 'lr' ? 'lr' : 'td'; S.gv = null; return true; },
    gzoom: function (x) { var v = view(); if (v) setView(zoomBy(v, x === 'out' ? 1 / ZSTEP : ZSTEP, AREA.w / 2, AREA.h / 2, size(), AREA)); return true; },   // about the area's centre
    gview: function () { if (OWN) setView(resetView(size(), AREA, OWN_DIR)); else if (LAST) S.gv = resetView(size(), AREA, LAST.dir); return true; },
    gpan: function (x) { var v = view(), p = String(x).split(','); if (v) setView(panBy(v, +p[0] || 0, +p[1] || 0)); return true; },
    gback: function () { if (!OWN) return false; S.back = S.selId; S.nv = null; return true; },   // the tree again; the thing stays selected
    gkind: function (k) { var o = S.off[S.level]; if (o[k]) delete o[k]; else o[k] = true; return true; },   // the view is kept
    gkey: function () { S.key = !S.key; return true; },
    esc: function () { if (S.box) { S.box = null; return true; } if (!S.key) return false; S.key = false; return true; },   // the box first, else the Key
    chat: function (id) { var w = DB.worker(id); if (!w || w.mode !== 'subagent') return false; S.said = ''; S.box = { id: id, opened: true, top: 0, focus: 'scroller' }; return true; },   // a helper only
    closebox: function () { if (!S.box) return false; S.box = null; return true; },
    tog: function (k) { S.folds[k] = !S.folds[k]; return true; },
    sel: function (id) { if (!DB.row(id)) return false; select(id); return true; },   // a name in the pane, a hit of Find, an entry of the tree
    save: function (rid) { PANE.save(rid); return false; },   // the page is handed to the download when its figures are read
    open: function (id) { return SHELL.openSession(id); }   // a session's Open session, in the pane (shell.js)
  };

  /* ---------- the hook: after the regions are in the page ---------- */
  /* the second drawing starts at its reset view, laid out left to right (at the left, centred down), whenever it is
     entered, changes size or is another one */
  var OWN_DIR = 'lr';
  function settleView() {
    if (OWN) {
      var n = S.nv;
      if (!n || n.key !== OWN.key || n.w !== OWN.w || n.h !== OWN.h) setView(resetView(size(), AREA, OWN_DIR));
      return;
    }
    if (!LAST || LAST.level !== S.level) return;
    var d = size(), resized = !!S.whole && (S.whole.w !== AREA.w || S.whole.h !== AREA.h);
    /* the whole drawing was in view and the area changed size (the page or a column resized, a column hidden or
       shown): the whole drawing again, for the area it has now */
    if (!S.gv || resized) S.gv = resetView(d, AREA, LAST.dir);
    else if (S.keep && LAST.byPath[S.keep.path]) S.gv = keepBox(S.gv, S.keep.at, LAST.byPath[S.keep.path]);
    if (S.scrollTo && LAST.byPath[S.scrollTo]) S.gv = showBox(S.gv, LAST.byPath[S.scrollTo], AREA);
    S.keep = null; S.scrollTo = '';
    var r = resetView(d, AREA, LAST.dir), near = function (a, b) { return Math.abs(a - b) < 0.5; };
    /* the view shows the whole drawing (nothing moved it since), kept with the width the drawing was laid out for: a
       drawing laid out for another width than its area's is drawn again, and made whole again then */
    S.whole = near(S.gv.k * 1000, r.k * 1000) && near(S.gv.x, r.x) && near(S.gv.y, r.y) ? { w: MEMO.w, h: AREA.h } : null;
  }
  function tf(v) { return 'translate(' + v.x.toFixed(2) + 'px,' + v.y.toFixed(2) + 'px) scale(' + v.k.toFixed(5) + ')'; }
  function applyView() { var c = $('gcv'), v = view(); if (c && v) c.style.transform = tf(v); }
  function after() {
    if (!hasDom()) return;
    PARTS.after();   // the Find box had the focus: it keeps it
    if (SECOND && SECOND.after) SECOND.after();   // the second drawing's module: what of the pane had the focus keeps it
    afterBox();
    var g = $('gbox'); if (!g) return;
    if (g.clientWidth > 0) AREA = { w: g.clientWidth, h: g.clientHeight };
    /* the first drawing was laid out for an area that is not the one it got (the pane appeared with it): no view is
       made from it; it is drawn again for this area, and the view made then */
    if (OWN ? AREA.w !== OWN.area.w || AREA.h !== OWN.area.h : !S.gv && AREA.w !== MEMO.w) { window.setTimeout(function () { SHELL.draw(); }, 0); return; }
    settleView(); applyView();
    if (G && G.on) g.classList.add('drag');   // a drag under way, on a drawing drawn again: it goes on
    if (FOCUS && !inBox(document.activeElement)) {   // the drawing had the focus: it keeps it
      var fe = g;
      if (FOCUS !== 'gbox') { var bs = g.querySelectorAll('g.gb'); for (var i = 0; i < bs.length; i++) if (bs[i].getAttribute('data-x') === FOCUS) { fe = bs[i]; break; } }
      if (fe.focus) fe.focus({ preventScroll: true });
    }
    FOCUS = '';
    var pn = $('pane'); if (pn && READ !== S.selId) { pn.scrollTop = 0; READ = S.selId; }   // another selection reads from its top
  }

  /* ---------- gestures: on the document, once ---------- */
  function live(v) { LIVE = v; applyView(); }
  function commit() { if (LIVE) setView(LIVE); LIVE = null; }
  function area(g, ev) { var r = g.getBoundingClientRect(); return { x: ev.clientX - r.left - g.clientLeft, y: ev.clientY - r.top - g.clientTop }; }
  function listen() {
    var wt = 0;
    document.addEventListener('pointerdown', function (ev) {
      if (ev.button !== 0) return;
      var g = inBox(ev.target); commit(); if (!g || !S || !view()) return;
      G = { id: ev.pointerId, x: ev.clientX, y: ev.clientY, v: view(), g: g, on: false };
    });
    document.addEventListener('pointermove', function (ev) {
      if (!G || ev.pointerId !== G.id) return;
      if (!(ev.buttons & 1)) { G = null; return; }
      var dx = ev.clientX - G.x, dy = ev.clientY - G.y;
      if (!G.on) {
        if (Math.sqrt(dx * dx + dy * dy) < DRAG) return;
        G.on = true; G.g.classList.add('drag');
        try { G.g.setPointerCapture(ev.pointerId); } catch (e) { /* the drag goes on without capture */ }
      }
      live(panBy(G.v, dx, dy));
    });
    function end(ev) {
      if (!G || ev.pointerId !== G.id) return;
      if (G.on) {
        var g = $('gbox'); if (g) g.classList.remove('drag');
        commit(); NOCLICK = true; window.setTimeout(function () { NOCLICK = false; }, 0);
      }
      G = null;
    }
    document.addEventListener('pointerup', end);
    document.addEventListener('pointercancel', end);
    /* the click that ends a drag opens and selects nothing: stopped before the shell's listener sees it */
    document.addEventListener('click', function (ev) { if (NOCLICK) { NOCLICK = false; ev.preventDefault(); ev.stopImmediatePropagation(); } }, true);
    document.addEventListener('wheel', function (ev) {
      var g = inBox(ev.target); if (!g || !S) return;
      ev.preventDefault();   // the page never scrolls because of the wheel over the drawing
      var v = view(); if (!v) return;
      var p = area(g, ev), notches = ev.deltaMode === 0 ? ev.deltaY / 100 : ev.deltaY / 3;   // in px a notch is 100; in lines, three
      live(zoomBy(v, Math.pow(ZSTEP, -notches), p.x, p.y, size(), AREA));
      window.clearTimeout(wt); wt = window.setTimeout(commit, WHEEL_END);
    }, { passive: false });
    /* a box reached by Tab outside the visible part: the view moves just enough to show it (the area never scrolls) */
    document.addEventListener('focusin', function (ev) {
      var g = inBox(ev.target), v = S && view(); if (!g || !v) return;
      if (g.scrollTop || g.scrollLeft) { g.scrollTop = 0; g.scrollLeft = 0; }
      var t = ev.target; if (t === g || !t.getBoundingClientRect || !(t.matches && t.matches(':focus-visible'))) return;
      var r = g.getBoundingClientRect(), b = t.getBoundingClientRect(), x0 = b.left - r.left - g.clientLeft, y0 = b.top - r.top - g.clientTop;
      commit(); setView(showBox(v, { x: (x0 - v.x) / v.k, y: (y0 - v.y) / v.k, w: b.width / v.k, h: b.height / v.k }, AREA)); applyView();
    });
    /* the drawing focused: + and - zoom, 0 resets, the arrows move */
    document.addEventListener('keydown', function (ev) {
      if (ev.ctrlKey || ev.metaKey || ev.altKey || !S || !inBox(ev.target)) return;
      var k = ev.key, mv = { ArrowLeft: [PAN, 0], ArrowRight: [-PAN, 0], ArrowUp: [0, PAN], ArrowDown: [0, -PAN] }[k];
      if (k === '+' || k === '=') SPEC.act('gzoom', 'in'); else if (k === '-' || k === '_') SPEC.act('gzoom', 'out'); else if (k === '0') SPEC.act('gview', '');
      else if (mv) SPEC.act('gpan', mv[0] + ',' + mv[1]); else return;
      ev.preventDefault(); SHELL.draw();
    });
  }

  var SPEC = {
    name: 'graph',
    label: 'Graph',
    style: 'graph.css',
    BOX_LIMIT: BOX_LIMIT,
    draw: function (route) {
      st();
      if (route.parts.length) {   // #graph/<id>: that thing (or a door's list) selected, then the address is #graph again
        var id = route.parts.length === 1 ? route.parts[0] : '';
        if (isDoor(id)) { select(''); S.selId = id; SHELL.showPane(); }   // a door's list is read in the pane: a hidden pane shows again (nothing else shows it)
        else if (id && DB.row(id)) select(id); else { S.missing = true; S.said = ''; S.selId = ''; S.sel[S.level] = ''; }
        if (typeof location !== 'undefined' && location.replace) location.replace('#graph');
      }
      st();
      measureArea();
      var a = hasDom() ? document.activeElement : null;
      FOCUS = a && inBox(a) ? (a.getAttribute && a.getAttribute('data-a') === 'gclick' ? a.getAttribute('data-x') : 'gbox') : '';
      var own = SECOND && S.selId && DB.row(S.selId) && S.back !== S.selId ? SECOND.view(S.selId, { w: AREA.w, h: AREA.h }) : null, main;
      if (own) {   // the second drawing, in place of the tree's controls, badges and drawing
        OWN = { key: own.key, w: own.w, h: own.h, area: { w: AREA.w, h: AREA.h } };
        main = '<div class="gpane">' + FILTER.chipsHTML() + '<div class="glvl gownr"><button type="button" data-a="gback">‹ Back to the tree</button><span class="gown">' + esc(own.label) + '</span>' + zoomHTML() + '</div>' +
          '<div class="gbox gbown" id="gbox" tabindex="0" aria-label="The drawing: drag to move it, turn the wheel to zoom"><div class="gcv" id="gcv">' + own.html + '</div></div></div>';
      } else {
        OWN = null;
        main = '<div class="gpane">' + FILTER.chipsHTML() + controlsHTML() + badgesHTML(S.level, S.off[S.level]) + drawing() + '</div>';
      }
      var box = boxHTML();   // before the pane: a box whose helper is gone is said there
      return { main: main, side: PARTS.side('graph', S.selId), pane: paneHTML(), box: box, steps: steps(), door: isDoor(S.selId) ? S.selId : '' };
    },
    act: function (a, x) {
      st(); commit();   // a gesture still under way ends here
      if (a.slice(0, 2) === 'f-') { S.key = false; return FILTER.act(a, x); }
      if (a.slice(0, 2) === 'p-') return PARTS.act(a, x);
      if (a.slice(0, 2) === 'n-') return !!(SECOND && SECOND.act && SECOND.act(a, x));
      if (S.box && (a === 'tog' || a === 's-show' || a === 's-retry') && RECORD.act('box', a, x)) return true;   // the chat's own (its keys start with its place's)
      var f = ACT[a]; if (!f) return false;
      var r = f(x);
      if (r && a !== 'gkey' && a !== 'esc') S.key = false;
      return !!r;
    },
    after: after,
    piece: function () { return selectedPiece(); },
    tab: tabFrom,
    canShow: canShow,
    /* the seam for drawing decisions on the graph: the hook, and what such a drawing is drawn with */
    second: second, boxFor: boxFor, boxSVG: boxSVG, outline: outline, estWidth: estWidth, fitText: fitText, wrap2: wrap2, GL: GL
  };
  if (hasDom() && typeof window !== 'undefined' && window.addEventListener) listen();
  SHELL.view(SPEC);
  return SPEC;
})();
