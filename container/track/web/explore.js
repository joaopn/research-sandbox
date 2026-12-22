/* explore.js: the Explore tab of the Research page (EXPLORE). The filters come first, in the left column, and the
   view shows only what they select (FILTER, filter.js), each match with the chain it hangs from.

   The left column: the search box (words in a piece's name or texts: FILTER's text, set FIND_PAUSE_MS after the last
   key, Escape clears it), "Clear all", the views (one-click selections with their counts; the one the selection is
   drawn pressed, pressed again it clears), then the badges in their groups, each with its count (FILTER.counts: how
   many pieces the selection would hold with that badge added or kept); a badge with no piece is drawn quiet. What
   another module adds there (needs.js: Take a backup, behind SHELL.live()) it registers with EXPLORE.under({html(),
   act(a, x)}).

   On a phone (SHELL.isPhone: the columns' area at most PHONE_PAGE wide, shell.js) the filter column is not drawn: a
   Filters button at the start of the toolbar opens the same column as a sheet over the drawing, inside the view area
   (never the shell's box, which covers the whole window and the terminal), with the same actions. A dimmed ground
   under it covers the rest of Explore's area: the sheet closes on its ×, on a tap on that ground (Filters itself is
   under it), and on Escape (in the search box, once the box is empty). Whether it is open (SHEET) is kept across
   draws, so the 2-second look neither opens nor closes it, and is handed to the page's history; it changes no
   address. "Show as" offers there only the entries that fit a phone (phone: true); a choice of another one, kept,
   is drawn as the first that fits (the Outline) and comes back on a wider page.

   The selection is drawn by one of the entries of "Show as" (EXPLORE.drawing, below): Outline (here), Columns
   (columns.js), Branches (branches.js), Cards (cards.js), Table (table.js), Timeline (timeline.js). Above it, a
   toolbar: "Arrange by" and "Open to" (for an entry drawn from the arrangement), "Show as", the chips of what is set
   (each with its ×) and how many pieces match.

   The arrangements (what the matches hang from), built once per version of the record:
     Questions    a package (and the project, when it holds pieces of its own or has no package) → its questions, each
                  → its findings (major first) → each finding's figures and other files, checks and what it rests on (a
                  piece placed elsewhere, shown here as a reference: no children, never a match); then the package's
                  findings with no question, decisions, notes, sources and definitions, reports, and figures and files
                  nothing shows. A piece that shows figures or other files has them under it.
     Who did it   a session (newest first) → its helpers (a helper → the helpers it started, then what it recorded) and
                  what the session itself recorded: findings (major first), questions, decisions, notes, sources,
                  reports, then the checks it raised; "You" for what the user recorded. A finding → its figures
                  and other files.
   A piece not in the arrangement (a session in Questions; a piece recorded by no session or by the user) is counted
   in a line above the drawing. Every row's place is a key, the arrangement's letter and the ids from the top
   ('q/<package>/<question>/<finding>'), the ids only inside attributes.

   Open and closed: with nothing selected, the rows are laid out down to the level "Open to" names (Packages,
   Questions, Findings, Evidence; Sessions, Helpers, What they recorded, Evidence): a row above it is open. With a
   selection, only the matches and their chains are drawn: a row that is there as context only (an ancestor of a
   match) is quieter, holds only what leads to a match, and says "+N not matching" when it holds more; that opens the
   rest in place. A match's own children are laid out down to the "Open to" level; below it, a match still shows the
   matches inside it (and "+N not matching" for the rest). Each row's ▸/▾ opens or closes it
   (kept per row until the selection or "Open to" changes); it never navigates. A row's name opens the piece where it
   lives (CONTENT.go), with its card on pointing.

   Addresses: #explore; #explore/needs and #explore/waiting (the bar's doors: their lists in the pane, NEEDS.list, the
   only pane Explore has; entering one shows a hidden pane); #explore/<id> ("Show in Explore" on a Wiki page: that
   piece alone selected, with its chain, in the arrangement that holds it, drawn as the Outline, its row opened and
   scrolled to; a package's selects its badge); #explore/as/<entry> ("Show as" that entry). Both are then replaced by
   #explore (SHELL.replace: no entry of the page's history). The addresses of the views Explore replaced lead here
   (SHELL.alias): #graph (#graph/<id>, #graph/needs, #graph/waiting as above), #timeline and #table (Show as that
   entry).

   History: a filter change, "Arrange by", "Show as", "Open to" and a row opened or closed change no address, so they
   add no entry to the page's history and Back leads to the place before Explore; keep() and restore() hand the
   selection, the arrangement, "Show as", "Open to", the rows opened and each entry's own state to the history, and
   the shell puts the scroll back. The path names the selection ("Explore: Objected findings"), and so does "Back to".
   The arrangement, "Show as" and "Open to" are remembered in this browser per record (PREFS_KEY:<root>).

   An entry of "Show as" registers itself with EXPLORE.drawing({
     name: 'table',              // its key (#explore/as/<name>)
     label: 'Table',             // its word in the switch
     style: 'table.css',         // (may be left out) its style sheet (SHELL.styleSheet; the offline copy finds it)
     arranged: false,            // (may be left out) true: drawn from the arrangement ("Arrange by" and "Open to" shown)
     phone: true,                // (may be left out) true: it fits a phone's width, so it is offered there
     draw: function (sel) { return '<html>'; },   // the selection drawn (sel, below)
     act: function (a, x) { ... },                // (may be left out) its own actions; true: draw again
     after: function () { ... },                  // (may be left out) called after each of its draws (Explore's after)
     keep: function () { ... }, restore: function (k) { ... }   // (may be left out) its state, for the page's history
   });
   sel = {active: anything set, ids: the ids selected (everything Explore lists when nothing is set), set: {id: 1},
   stamp: FILTER.stamp(), view: the arrangement's view (arranged entries): {top: [node], kids(node, o): the children
   drawn, notShown(node, o): how many are left out, open(node, o), match(node), context(node), seen(node): a match or
   on the way to one (every node with nothing selected), summary(node): its counts and marks as HTML, inside([node]):
   what the nodes are, by kind, in words, kind(node): its kind's word, cls(node): its kind's class (k-<cls>, its
   colour), name(node), text(node): its own text ('' for a reference), who(node): who and when, fresh(node): new since
   the last visit, badge(id), sel(node): the piece shown from its page, tree: {by: {key: node}}, arrange: 'q' or 'w',
   level: the "Open to" level}}. o (may be left out: the Outline's) is an entry's own rows opened and "+N not matching"
   pressed, {open: {key: true|false}, all: {key: true}, base: the depth "Open to" counts from}. A node is {id, key,
   depth (1 at the top), kids, ref (a reference: "rests on")}. The entries are offered in the order they register.
   EXPLORE.fit(el) gives an entry's box that scrolls on its own the view area's height below its top. */
var EXPLORE = (function () {
  'use strict';
  var C = CONTENT, esc = C.esc, plain = C.plain;
  var UI = {};                           // a name is a link to where it lives, with its card (CONTENT.go)
  var TXT = { whole: true, key: 'ex' };  // a row's text whole, never folded: the Outline shows full texts
  var ARR = [['q', 'Questions'], ['w', 'Who did it']];
  var LEVELS = { q: ['Packages', 'Questions', 'Findings', 'Evidence'], w: ['Sessions', 'Helpers', 'What they recorded', 'Evidence'] };
  /* "Open to" with nothing chosen: the packages and their questions; the sessions */
  var DEPTH0 = { q: 2, w: 1 };
  /* Where this browser keeps the arrangement, "Show as" and "Open to" ({arrange, show, depth: {q, w}}), per record. */
  var PREFS_KEY = 'research-explore';
  /* How long after the last key the search box's words select: a word typed at an even pace (about 5 keys a second)
     selects once, not at each letter; at half, a large record is drawn again between two letters; at ten times the
     answer feels late. */
  var FIND_PAUSE_MS = 300;
  var FIND = 'xfind';
  var DOORS = { needs: 'Needs you', waiting: 'Waiting' };
  var KIND_ORDER = ['major finding', 'minor finding', 'question', 'decision', 'note', 'source', 'definition', 'report', 'check', 'figure', 'file'];

  /* ---------- the entries of "Show as" ---------- */
  var DRAWINGS = [], DRAW_BY = {};
  function drawing(spec) {
    if (!DRAW_BY[spec.name]) DRAWINGS.push(spec.name);
    DRAW_BY[spec.name] = spec;
    if (spec.style) SHELL.styleSheet(spec.style);
  }

  /* ---------- state ---------- */
  var S = { arrange: 'q', show: 'outline', depth: { q: DEPTH0.q, w: DEPTH0.w }, open: {}, all: {} };
  var READ = null, STAMP = -1, PREFS_FOR = '', PICK = '', SCROLLTO = '', SAID = '', DOOR = '', ENTERED = '', FOLDS = {}, SHEET = false, SHEET_TOP = 0;
  /* the phone-ness the latest draw used (SHELL.isPhone): what is offered and what is drawn follow it until the next */
  var PHONE = false;
  var Q = '', QTIMER = 0, REFOCUS = null, UNDER = null;
  function prefs() {   // what this browser keeps for this record, read once the record is read
    var key = PREFS_KEY + ':' + DB.root(); if (PREFS_FOR === key) return;
    PREFS_FOR = key;
    var p = null; try { p = JSON.parse(SHELL.stored(key) || 'null'); } catch (e) { p = null; }
    if (!p || typeof p !== 'object') return;
    if (p.arrange === 'q' || p.arrange === 'w') S.arrange = p.arrange;
    if (typeof p.show === 'string') S.show = p.show;
    if (p.depth && typeof p.depth === 'object') ['q', 'w'].forEach(function (a) { var d = +p.depth[a]; if (d >= 1 && d <= LEVELS[a].length) S.depth[a] = d; });
  }
  function savePrefs() { if (PREFS_FOR) SHELL.store(PREFS_FOR, JSON.stringify({ arrange: S.arrange, show: S.show, depth: S.depth })); }
  /* an entry offered now: every one on a wider page, on a phone those that fit it */
  function fits(n) { return !PHONE || !!DRAW_BY[n].phone; }
  /* the entry drawn: the one chosen (kept unchanged when it does not fit a phone: the first that fits is drawn) */
  function current() { var n = DRAW_BY[S.show] ? S.show : DRAWINGS[0]; return fits(n) ? n : DRAWINGS.filter(fits)[0] || n; }
  /* the selection changed: the rows opened by hand and "+N not matching" start again */
  function followFilter() { if (STAMP !== FILTER.stamp()) { STAMP = FILTER.stamp(); S.open = {}; S.all = {}; if (!picked()) PICK = ''; } }
  function picked() { var f = FILTER.get(); return PICK && f.id.length === 1 && f.id[0] === PICK && FILTER.chips().length === 1 ? PICK : ''; }

  /* ---------- the arrangements: built once per version of the record ---------- */
  var T = { ver: -1, q: null, w: null };
  function words(t) { return String(t || '').toLowerCase().split(/\s+/).filter(Boolean).join(' '); }   // as FILTER keeps them
  function cmp(a, b) { return a < b ? -1 : a > b ? 1 : 0; }
  function byTime(ids) { return ids.sort(function (a, b) { return cmp(DB.when(a), DB.when(b)) || cmp(a, b); }); }
  function ix() {
    if (T.ver === DB.version()) return T;
    var uni = FILTER.universe(), inU = Object.create(null), scope = Object.create(null), byQ = Object.create(null), home = Object.create(null);
    uni.forEach(function (id) { inU[id] = 1; });
    uni.forEach(function (id) {
      var p = DB.work(id); if (!p) return;
      var k = FILTER.kindOf(id);
      if (k === 'figure' || k === 'file') { var sh = DB.sources(id, 'shows').filter(function (x) { return inU[x]; })[0]; if (sh) { home[id] = sh; return; } }
      if (k === 'check') { var t = DB.targets(id, 'checks').filter(function (x) { return inU[x]; })[0]; if (t) { home[id] = t; return; } }
      if ((k === 'major finding' || k === 'minor finding') && p.question_id && inU[p.question_id]) { (byQ[p.question_id] = byQ[p.question_id] || []).push(id); return; }
      var s = p.scope_id || DB.root(); if (!s) return;
      var o = scope[s] = scope[s] || {}; (o[k] = o[k] || []).push(id);
    });
    Object.keys(byQ).forEach(function (q) { byQ[q] = majorFirst(byTime(byQ[q])); });
    T = { ver: DB.version(), inU: inU, scope: scope, byQ: byQ, home: home, q: null, w: null };
    return T;
  }
  function majorFirst(fs) { return fs.filter(function (f) { return DB.level(f) === 'major'; }).concat(fs.filter(function (f) { return DB.level(f) !== 'major'; })); }
  function node(id, parent, kidsFn, ref) {
    var n = { id: id, key: parent.key + '/' + id, depth: parent.depth + 1, kids: [], ref: ref || '' };
    if (!ref) parent.tree.placed[id] = 1;
    parent.tree.by[n.key] = n;
    n.tree = parent.tree;
    if (kidsFn) n.kids = kidsFn(n);
    return n;
  }
  function figuresOf(id, n) {   // the figures and other files a piece shows, in the order they were added (each under its first such piece)
    var x = ix();
    return DB.figures(id).filter(function (f) { return x.home[f] === id; }).map(function (f) { return node(f, n); });
  }
  function evidence(f, n, who) {   // under a finding: its figures and other files; in Questions also its checks and what it rests on
    var x = ix(), out = figuresOf(f, n);
    if (who) return out;
    DB.checks(f).forEach(function (c) { if (x.home[c] === f) out.push(node(c, n)); });
    DB.targets(f, 'rests on').forEach(function (t) { if (x.inU[t]) out.push(node(t, n, null, 'rests on')); });
    return out;
  }
  function pieceNode(id, n, who) {
    var k = FILTER.kindOf(id);
    return node(id, n, function (m) { return k === 'major finding' || k === 'minor finding' ? evidence(id, m, who) : figuresOf(id, m); });
  }
  function root(letter) { var t = { placed: Object.create(null), by: Object.create(null) }; return { key: letter, depth: 0, tree: t, placed: t.placed, by: t.by }; }
  function questionsTree() {
    var x = ix(), r = root('q'), ps = DB.packages().filter(function (p) { return DB.work(p); }), rt = DB.root(), top;
    function scopeNode(s) {
      return node(s, r, function (n) {
        var o = x.scope[s] || {}, out = [];
        DB.questionsOf(s).forEach(function (q) { if (x.inU[q]) out.push(node(q, n, function (m) { return (x.byQ[q] || []).map(function (f) { return pieceNode(f, m, false); }); })); });
        var own = majorFirst(byTime((o['major finding'] || []).concat(o['minor finding'] || [])));
        own.forEach(function (f) { out.push(pieceNode(f, n, false)); });
        ['decision', 'note', 'source', 'definition', 'report', 'check', 'figure', 'file'].forEach(function (k) { byTime(o[k] || []).forEach(function (id) { out.push(pieceNode(id, n, false)); }); });
        return out;
      });
    }
    top = ps.map(scopeNode);
    if (rt && DB.work(rt) && (!ps.length || x.scope[rt] || DB.questionsOf(rt).length)) top.push(scopeNode(rt));
    r.top = top;
    return r;
  }
  function whoTree() {
    var x = ix(), r = root('w');
    function made(w, n) {
      var by = {};
      DB.madeBy(w).forEach(function (id) { var k = FILTER.kindOf(id); if (!x.inU[id] || x.home[id] && (k === 'figure' || k === 'file') || k === 'session' || k === 'helper') return; (by[k] = by[k] || []).push(id); });
      var out = [];
      KIND_ORDER.forEach(function (k) { byTime(by[k] || []).forEach(function (id) { out.push(pieceNode(id, n, true)); }); });
      return out;
    }
    function helperNode(h, n) {
      return node(h, n, function (m) {
        return DB.kids(h).filter(function (k) { var w = DB.worker(k); return w && w.mode === 'subagent' && x.inU[k]; }).map(function (k) { return helperNode(k, m); }).concat(made(h, m));
      });
    }
    var top = DB.sessions().filter(function (s) { return x.inU[s]; }).map(function (s) {
      return node(s, r, function (n) { return DB.helpers(s).filter(function (h) { return x.inU[h]; }).map(function (h) { return helperNode(h, n); }).concat(made(s, n)); });
    });
    var me = DB.researcher();
    if (me && DB.madeBy(me).some(function (id) { return x.inU[id]; })) top.push(node(me, r, function (n) { return made(me, n); }));
    r.top = top;
    return r;
  }
  function tree(a) { var x = ix(); if (!x[a]) x[a] = a === 'q' ? questionsTree() : whoTree(); return x[a]; }

  /* ---------- the view of an arrangement for the selection: what matches, what is drawn ---------- */
  var V = { at: '', v: null };
  function view() {
    var t = tree(S.arrange), act = FILTER.active(), at = DB.version() + '|' + S.arrange + '|' + FILTER.stamp() + '|' + JSON.stringify(FILTER.get());
    if (V.at !== at) {
      var set = Object.create(null), vis = Object.create(null);
      if (act) FILTER.pieces().forEach(function (id) { set[id] = 1; });
      (function walk(ns) { ns.forEach(function (n) { walk(n.kids); var v = act && !n.ref && !!set[n.id]; n.kids.forEach(function (k) { if (vis[k.key] & 2) v = true; }); vis[n.key] = (act && !n.ref && set[n.id] ? 1 : 0) | (v ? 2 : 0); }); })(t.top);
      var outside = 0; if (act) Object.keys(set).forEach(function (id) { if (!t.placed[id]) outside++; });
      V = { at: at, v: { vis: vis, outside: outside } };
    }
    var vis = V.v.vis, L = S.depth[S.arrange], pick = picked();
    function match(n) { return !!(vis[n.key] & 1); }
    function seen(n) { return !act || !!(vis[n.key] & 2); }
    function context(n) { return act && !match(n) && seen(n); }
    /* o: a drawing's own rows opened and "+N not matching" pressed ({open, all}) and, for a drawing whose root is a row
       deeper down (Branches' focus), base: the depth "Open to" counts from; without it, the Outline's (S) */
    function kids(n, o) {
      var op = o ? o.open : S.open, al = o ? o.all : S.all, d = n.depth - (o && o.base || 0), x = op[n.key];
      if (!n.kids.length || x === false) return [];
      if (!act) return x === true || d < L ? n.kids : [];
      if (match(n)) return x === true || al[n.key] || d < L ? n.kids : n.kids.filter(seen);   // closed, a match still shows the matches inside it
      if (seen(n)) return al[n.key] ? n.kids : n.kids.filter(seen);
      return x === true ? n.kids : [];
    }
    return { top: act ? t.top.filter(seen) : t.top, kids: kids, open: function (n, o) { return kids(n, o).length > 0; }, match: match, context: context, seen: seen,
      notShown: function (n, o) { var k = kids(n, o).length; return act && seen(n) && k ? n.kids.length - k : 0; }, summary: summary, kind: kindWord, badge: badgeHTML,
      sel: function (n) { return !!pick && n.id === pick && !n.ref; }, outside: V.v.outside, tree: t, arrange: S.arrange, level: L,
      name: rowName, text: function (n) { return n.ref ? '' : textOf(n.id); }, who: function (n) { return whoWhen(n.id); }, cls: function (n) { return kindClass(n.id); },
      fresh: function (n) { return !n.ref && FILTER.isNew(n.id); }, inside: inside };
  }
  /* what a list of rows holds, by kind, in words ("10 questions · 1 decision"; "rests on 2" for references): a row's
     children where its counts say nothing (a finding's figures and checks), a column's heading */
  function inside(ns) {
    var by = {}, order = [], refs = 0;
    ns.forEach(function (k) { if (k.ref) { refs++; return; } var w = kindWord(k); if (!by[w]) { by[w] = 0; order.push(w); } by[w]++; });
    var out = order.map(function (w) { return w === 'you' ? 'You' : count(by[w], w); });
    if (refs) out.push('rests on ' + refs);
    return out.join(' · ');
  }
  function rowName(n) { return n.id === DB.researcher() ? 'You' : plain(DB.name(n.id)); }

  /* ---------- a row's words: its kind, its badge, its counts and marks ---------- */
  function kindWord(n) {
    var id = n.id, w = DB.worker(id), p = DB.work(id), k;
    if (w) k = w.mode === 'researcher' ? 'you' : DB.kind(id);
    else if (p && p.type === 'scope') k = p.kind || 'package';
    else if (p && (p.type === 'note' || p.type === 'check')) k = String(p.kind || p.type).replace(/-/g, ' ');
    else k = FILTER.kindOf(id) || (p ? p.type : '');
    return n.ref ? n.ref + ': ' + k : k;
  }
  function kindClass(id) {
    var w = DB.worker(id), p = DB.work(id);
    if (w) return w.mode === 'session' ? 'session' : w.mode === 'subagent' ? 'helper' : 'you';
    if (p && p.type === 'scope') return 'pkg';
    return String(FILTER.kindOf(id) || 'other').replace(/ /g, '-');
  }
  var BADGED = { finding: 1, question: 1, decision: 1, scope: 1, check: 1 };
  function badgeHTML(id) {
    var w = DB.worker(id);
    if (w) { if (w.mode === 'researcher' || !w.state) return ''; var m = C.markOf(id); return '<span class="bdg' + (w.state === 'waiting' ? ' b-open' : '') + '">' + C.mark(m) + esc(w.state === 'waiting' ? 'waits for you' : w.state) + '</span>'; }
    return DB.work(id) && BADGED[DB.type(id)] ? C.badge(id, UI) : '';
  }
  /* what a row holds, below it: questions, findings with the major ones' standings, open decisions (once per version) */
  var SUM = { ver: -1, by: {} };
  function tally(n) {
    if (SUM.ver !== DB.version()) SUM = { ver: DB.version(), by: {} };
    if (SUM.by[n.key]) return SUM.by[n.key];
    var s = { q: 0, f: 0, checked: 0, objected: 0, 'kept over objection': 0, 'being checked': 0, dec: 0 };
    n.kids.forEach(function (k) {
      if (k.ref) return;
      var t = tally(k), ty = DB.type(k.id);
      Object.keys(s).forEach(function (x) { s[x] += t[x]; });
      if (ty === 'question') s.q++;
      if (ty === 'finding') { s.f++; var st = DB.standing(k.id); if (s[st] !== undefined) s[st]++; }
      if (ty === 'decision' && DB.state(k.id) === 'open') s.dec++;
    });
    SUM.by[n.key] = s;
    return s;
  }
  function count(n, one, many) { return n + ' ' + (n === 1 ? one : many || C.plural(one)); }
  function summary(n) {
    if (!n.kids.length) return '';
    var s = tally(n), bits = [];
    if (s.q) bits.push(count(s.q, 'question'));
    if (s.f) bits.push(count(s.f, 'finding'));
    var h = bits.length ? '<span class="xs">' + esc(bits.join(' · ')) + '</span>' : '';
    [['checked', 'checked', 'ok'], ['objected', 'objected', 'obj'], ['kept over objection', '', 'unk'], ['being checked', 'checking', '']].forEach(function (m) {
      if (s[m[0]]) h += '<span class="bdg b-' + (m[2] || 'run') + '" title="' + esc(count(s[m[0]], 'finding') + ' ' + m[0]) + '">' + C.mark(m[1]) + s[m[0]] + '</span>';
    });
    if (s.dec) h += '<span class="bdg b-open">' + esc(count(s.dec, 'decision') + ' open') + '</span>';
    return h;
  }
  /* a row's own text, whole: what the record holds besides its name (a package: what it asks, in one line) */
  function textOf(id) {
    var p = DB.work(id); if (!p) return '';
    var d = p.data || {}, nm = plain(DB.name(id)).trim(), t = '';
    if (p.type === 'scope') return WPAGES.asks(id);
    if (p.type === 'decision') { var ls = String(d.ask || '').split('\n'); t = (plain(ls[0]).trim() === nm ? ls.slice(1) : ls).join('\n'); }
    else if (p.type === 'report') t = String(d.context || '');
    else { var m = DB.typeInfo(p.type).main; t = m && typeof d[m] === 'string' ? d[m] : ''; }
    return plain(t).trim() === nm ? '' : t.trim();
  }
  function whoWhen(id) {
    var w = DB.worker(id), at = w ? w.started_at : DB.when(id), a = w ? '' : DB.actor(id), aw = a && DB.worker(a);
    return C.day(at) + (aw ? ' · ' + (aw.mode === 'researcher' ? 'you' : aw.kind) : '');
  }

  /* ---------- the Outline ---------- */
  function outline(sel) {
    var v = sel.view, h = '';
    (function rows(list) {
      list.forEach(function (n) {
        var kids = v.kids(n), ctx = v.context(n), more = v.notShown(n), nm = rowName(n), tx = ctx || n.ref ? '' : textOf(n.id);
        var tog = n.kids.length ? '<button type="button" class="xt" data-a="x-tog" data-x="' + esc(n.key) + '" aria-expanded="' + !!kids.length + '" aria-label="' + esc((kids.length ? 'Close ' : 'Open ') + nm) + '">' + (kids.length ? '▾' : '▸') + '</button>' : '<span class="xt"></span>';
        h += '<div class="xr d' + Math.min(n.depth, 4) + (ctx ? ' ctx' : '') + (v.match(n) ? ' hit' : '') + (v.sel(n) ? ' sel' : '') + '" style="--d:' + (n.depth - 1) + '">' + tog +
          '<span class="xk k-' + kindClass(n.id) + '">' + esc(kindWord(n)) + '</span>' +
          '<div class="xb"><div class="xn">' + C.go(n.id, UI, esc(nm), 'xna') + '</div>' + (tx ? C.text(tx, TXT, 'x:' + n.id, 'xtx') : '') + '</div>' +
          '<div class="xm">' + (FILTER.isNew(n.id) && !n.ref ? '<span class="xnew">new</span>' : '') + badgeHTML(n.id) + (kids.length && !more ? '' : ctx && more ? '' : summary(n)) +
          (more ? '<button type="button" class="xmore" data-a="x-all" data-x="' + esc(n.key) + '">+' + more + ' not matching</button>' : '') +
          '<span class="xw">' + esc(whoWhen(n.id)) + '</span></div></div>';
        rows(kids);
      });
    })(v.top);
    if (h) return '<div class="xo">' + h + '</div>';
    return '<p class="empty">' + (sel.active ? 'Nothing in this arrangement matches.' : 'Nothing has been recorded in this project yet.') + '</p>';
  }
  drawing({ name: 'outline', label: 'Outline', arranged: true, phone: true, draw: outline });

  /* ---------- the left column ---------- */
  function sideHTML() {
    var a = typeof document !== 'undefined' ? document.activeElement : null;
    REFOCUS = a && a.id === FIND ? { s: a.selectionStart, e: a.selectionEnd } : null;   // the box is drawn again: it keeps the focus (after)
    var set = FILTER.active(), h = '<div class="xf"><div class="xf-top"><input id="' + FIND + '" type="search" placeholder="Find words" autocomplete="off" spellcheck="false" aria-label="Select the pieces whose name or text holds these words" value="' + esc(Q) + '">' +
      '<button type="button" class="xclr" data-a="f-clear"' + (set ? '' : ' disabled') + '>Clear all</button></div>';
    h += '<h4 class="xh">Views</h4><div class="xvs">' + FILTER.views().map(function (v) {
      return '<button type="button" class="xv' + (v.on ? ' on' : '') + (v.key === 'needs' ? ' need' : '') + (v.n ? '' : ' zero') + '" data-a="f-view" data-x="' + esc(v.key) + '" aria-pressed="' + v.on + '"><span>' + esc(v.name) + '</span><span class="n">' + v.n + '</span></button>';
    }).join('') + '</div>';
    var c = FILTER.counts(), f = FILTER.get();
    FILTER.groups().forEach(function (g) {
      if (!g.values.length) return;
      h += '<h4 class="xh">' + esc(g.label) + '</h4><div class="xbs" role="group" aria-label="' + esc(g.label) + '">' + g.values.map(function (v) {
        var n = (c[g.key] || {})[v[0]] || 0, on = f[g.key].indexOf(v[0]) >= 0;
        return '<button type="button" class="xbd' + (on ? ' on' : '') + (n ? '' : ' zero') + '" data-a="f-val" data-x="' + esc(g.key + '|' + v[0]) + '" aria-pressed="' + on + '"' + (v[2] && v[2] !== v[1] ? ' title="' + esc(v[2]) + '"' : '') + '>' +
          (g.key === 'kind' ? '<i class="xsw k-' + esc(v[0].replace(/ /g, '-')) + '"></i>' : '') + '<span class="bl">' + esc(v[1]) + '</span><span class="n">' + n + '</span></button>';
      }).join('') + '</div>';
    });
    return h + (UNDER ? UNDER.html() : '') + '</div>';
  }
  /* ---------- the filter column as a sheet over the drawing, on a phone ---------- */
  var SHEET_ID = 'xsheet';
  function sheetHTML() {
    var el = typeof document !== 'undefined' ? document.getElementById(SHEET_ID) : null;
    SHEET_TOP = el ? el.scrollTop : 0;   // drawn again, it is read from where it was (after)
    return '<div class="xsbg" data-a="x-filters" data-x="close" data-self="1"></div>' +
      '<div class="xsheet" id="' + SHEET_ID + '" role="dialog" aria-label="Filters"><div class="xsh-h"><b>Filters</b>' +
      '<button type="button" class="xsh-x" data-a="x-filters" data-x="close" title="Close" aria-label="Close the filters">×</button></div>' + sideHTML() + '</div>';
  }

  /* ---------- the toolbar ---------- */
  function seg(a, x, on, label) { return '<button type="button" data-a="' + a + '" data-x="' + esc(x) + '" class="' + (on ? 'on' : '') + '" aria-pressed="' + on + '">' + esc(label) + '</button>'; }
  function toolsHTML(sp, sel) {
    var h = '<div class="xtools">';
    if (PHONE) h += '<button type="button" class="xfb" data-a="x-filters" aria-expanded="' + SHEET + '">Filters</button>';
    if (sp.arranged) h += '<span class="xgr"><span class="lbl">Arrange by</span><span class="dens">' + ARR.map(function (x) { return seg('x-arr', x[0], S.arrange === x[0], x[1]); }).join('') + '</span></span>';
    h += '<span class="xgr"><span class="lbl">Show as</span><span class="dens">' + DRAWINGS.filter(fits).map(function (d) { return seg('x-show', d, sp.name === d, DRAW_BY[d].label); }).join('') + '</span></span>';
    if (sp.arranged) h += '<span class="xgr"><span class="lbl">Open to</span><span class="dens">' + LEVELS[S.arrange].map(function (w, i) { return seg('x-depth', String(i + 1), S.depth[S.arrange] === i + 1, w); }).join('') + '</span></span>';
    var cs = FILTER.chips();
    if (cs.length) h += '<span class="chips">' + cs.map(function (c) { return '<span class="chip" title="' + esc(c.label) + '">' + esc(c.label) + '<button type="button" data-a="f-unchip" data-x="' + esc(c.x) + '" aria-label="' + esc('Remove ' + c.label) + '">×</button></span>'; }).join('') + '</span>';
    h += '<span class="xcount">' + esc(sel.active ? count(sel.ids.length, 'piece') + (sel.ids.length === 1 ? ' matches' : ' match') : sp.arranged ? 'Nothing selected: the top of the record' : 'Nothing selected: everything') + '</span></div>';
    if (sp.arranged && sel.view.outside) h += '<p class="xsaid">' + esc(count(sel.view.outside, 'match', 'matches') + (sel.view.outside === 1 ? ' is' : ' are') + ' not in this arrangement' + (S.arrange === 'q' ? ' (sessions and helpers: Who did it shows them)' : ' (recorded by no session: Questions shows them)') + '.') + '</p>';
    if (SAID) h += '<p class="xsaid">' + esc(SAID) + '</p>';
    return h;
  }

  /* ---------- the doors' pane ---------- */
  function paneHTML() { return DOOR ? '<div class="read">' + NEEDS.list(DOOR, { open: FOLDS, key: 'pane:' + DOOR }) + '</div>' : ''; }

  /* ---------- "Show in Explore": #explore/<id> ---------- */
  function canShow(id) { var p = DB.work(id); if (!p) return false; if (p.type === 'scope') return true; return !!ix().inU[id]; }
  function show(id) {
    var p = DB.work(id);
    SAID = ''; PICK = '';
    if (!p && !DB.worker(id)) { SAID = 'There is nothing at this address in the record.'; return; }
    if (p && p.type === 'scope') { FILTER.set({ pkg: [id] }); S.arrange = 'q'; if (!DRAW_BY[S.show] || !DRAW_BY[S.show].arranged) S.show = 'outline'; followFilter(); return; }
    if (!ix().inU[id]) { SAID = 'Explore does not list this.'; return; }
    FILTER.set({ id: [id] }); followFilter(); PICK = id;
    S.show = 'outline';   // the Outline opens the piece's row and scrolls to it (the other drawings of the arrangement do neither)
    if (DB.worker(id) || !tree('q').placed[id]) S.arrange = tree('w').placed[id] || DB.worker(id) ? 'w' : S.arrange;
    else S.arrange = 'q';
    var t = tree(S.arrange), n = null;
    Object.keys(t.by).some(function (k) { var x = t.by[k]; if (x.id === id && !x.ref) { n = x; return true; } return false; });
    if (n) { if (n.kids.length) S.open[n.key] = true; SCROLLTO = n.key; }
  }

  /* ---------- the view ---------- */
  function selection(sp) {
    var act = FILTER.active(), ids = FILTER.pieces(), set = Object.create(null);
    ids.forEach(function (id) { set[id] = 1; });
    return { active: act, ids: ids, set: set, stamp: FILTER.stamp(), view: sp.arranged ? view() : null };
  }
  function steps() {
    var s = [{ label: 'Explore' + (FILTER.active() ? ': ' + FILTER.name() : ''), href: '#explore' }];
    if (DOOR) s.push({ label: DOORS[DOOR], href: '#explore/' + DOOR });
    return s;
  }
  function draw(route) {
    prefs(); FILTER.visit();
    PHONE = SHELL.isPhone(); if (!PHONE) SHEET = false;   // a wider page has the column: the sheet is closed
    var p = route.parts, entered = route.address !== ENTERED;
    ENTERED = route.address;
    DOOR = p.length === 1 && Object.prototype.hasOwnProperty.call(DOORS, p[0]) ? p[0] : '';
    if (DOOR) { if (entered) SHELL.showPane(); }
    else if (p.length === 2 && p[0] === 'as') { if (DRAW_BY[p[1]]) S.show = p[1]; SHELL.replace('explore'); }
    else if (p.length) { if (p.length === 1) show(p[0]); else SAID = 'There is nothing at this address in the record.'; SHELL.replace('explore'); }
    followFilter();
    var sp = DRAW_BY[current()], sel = selection(sp);
    var sh = PHONE && SHEET;
    var main = '<div class="xpl' + (sh ? ' xsh' : '') + '">' + toolsHTML(sp, sel) + (sh ? sheetHTML() : '') + '<div class="xbody x-' + esc(sp.name) + '">' + sp.draw(sel) + '</div></div>';
    return { main: main, side: PHONE ? '' : sideHTML(), pane: paneHTML(), steps: steps(), door: DOOR };
  }
  var REDRAW = 0;
  function after() {
    if (typeof document === 'undefined') return;
    if (PHONE !== SHELL.isPhone()) {   // the columns' area crossed the phone's width after this draw (the terminal opened in it): drawn again for it
      if (!REDRAW) REDRAW = window.setTimeout(function () { REDRAW = 0; SHELL.draw(); }, 0);
      return;
    }
    var r = REFOCUS; REFOCUS = null;
    var q = r && document.getElementById(FIND);
    if (q && document.activeElement !== q) { q.focus({ preventScroll: true }); try { q.setSelectionRange(r.s, r.e); } catch (e) { /* a box with no selection keeps its caret at the end */ } }
    if (SCROLLTO) {   // the piece shown from its page: its row in view
      SCROLLTO = '';
      var el = document.querySelector('.xr.sel');
      if (el && el.scrollIntoView) el.scrollIntoView({ block: 'center' });
    }
    var sh = document.getElementById(SHEET_ID); if (sh) { fit(sh, 'maxHeight'); sh.scrollTop = SHEET_TOP; }   // the sheet: at most the view area's height below its top, read from where it was
    var pn = document.getElementById('pane'); if (pn && READ !== DOOR) { pn.scrollTop = 0; READ = DOOR; }   // another list reads from its top
    var sp = DRAW_BY[current()]; if (sp && sp.after) sp.after();   // the entry's own: its regions' size, their scroll put back
  }
  var ACT = {
    'x-arr': function (x) { if (x !== 'q' && x !== 'w') return false; S.arrange = x; savePrefs(); return true; },
    'x-show': function (x) { if (!DRAW_BY[x] || !fits(x)) return false; S.show = x; savePrefs(); return true; },
    'x-depth': function (x) { var d = +x; if (!(d >= 1 && d <= LEVELS[S.arrange].length)) return false; S.depth[S.arrange] = d; S.open = {}; S.all = {}; savePrefs(); return true; },
    'x-tog': function (k) { var n = tree(S.arrange).by[k]; if (!n) return false; S.open[k] = !view().open(n); return true; },
    'x-all': function (k) { if (!tree(S.arrange).by[k]) return false; S.all[k] = true; S.open[k] = true; return true; },
    'x-filters': function (x) { if (!PHONE) return false; SHEET = x === 'close' ? false : !SHEET; return true; },   // the Filters button; the sheet's × and its ground: close
    tog: function (k) { FOLDS[k] = !FOLDS[k]; return true; }
  };
  function act(a, x) {
    if (a === 'esc' && SHEET) { SHEET = false; return true; }   // Escape closes the sheet first
    if (a.slice(0, 2) === 'f-') { var r = FILTER.act(a, x); if (r) { SAID = ''; if (FILTER.text() !== words(Q)) Q = FILTER.text(); } return r; }   // the box says the words that select
    if (a.slice(0, 2) === 'n-') return NEEDS.act(a, x);   // the doors' lists: Open session
    if (ACT[a]) return !!ACT[a](x);
    var sp = DRAW_BY[current()];
    if (sp && sp.act) return !!sp.act(a, x);
    return !!(UNDER && UNDER.act(a, x));
  }

  /* ---------- the search box: its own listeners, on the document, once ---------- */
  function listen() {
    document.addEventListener('input', function (ev) {
      if (!ev.target || ev.target.id !== FIND) return;
      Q = String(ev.target.value || '');
      window.clearTimeout(QTIMER);
      QTIMER = window.setTimeout(function () { QTIMER = 0; if (FILTER.text() !== words(Q)) { FILTER.setText(Q); SAID = ''; SHELL.draw(); } }, FIND_PAUSE_MS);
    });
    document.addEventListener('keydown', function (ev) {
      var t = ev.target; if (!t || t.id !== FIND || ev.key !== 'Escape') return;
      window.clearTimeout(QTIMER); var had = !!(Q || t.value); Q = ''; t.value = '';
      if (FILTER.text()) { FILTER.setText(''); SHELL.draw(); }
      else if (!had && SHEET) { SHEET = false; SHELL.draw(); }   // the box was empty: Escape closes the sheet it is in
    });
  }
  if (typeof document !== 'undefined' && document.addEventListener) listen();

  /* ---------- the page's history: Explore as it was left ---------- */
  function copy(o) { return JSON.parse(JSON.stringify(o)); }
  function keep() {
    var d = {}; DRAWINGS.forEach(function (n) { if (DRAW_BY[n].keep) d[n] = DRAW_BY[n].keep(); });
    return { f: FILTER.get(), s: copy({ arrange: S.arrange, show: S.show, depth: S.depth, open: S.open, all: S.all }), pick: PICK, q: Q, sheet: SHEET, said: SAID, draws: d };
  }
  function restore(k) {
    if (!k || !k.s) return;
    if (!FILTER.same(FILTER.get(), k.f)) FILTER.set(k.f);
    STAMP = FILTER.stamp();   // the rows opened as they were, not started again for the filter put back
    var s = copy(k.s); S.arrange = s.arrange; S.show = s.show; S.depth = s.depth; S.open = s.open; S.all = s.all;
    PICK = k.pick || ''; Q = k.q || ''; SHEET = !!k.sheet; SAID = k.said || ''; SCROLLTO = '';
    Object.keys(k.draws || {}).forEach(function (n) { if (DRAW_BY[n] && DRAW_BY[n].restore) DRAW_BY[n].restore(k.draws[n]); });
  }

  SHELL.view({
    name: 'explore',
    label: 'Explore',
    style: 'explore.css',
    draw: draw,
    act: act,
    after: after,
    keep: keep,
    restore: restore,
    piece: function () { return picked(); }
  });
  /* the views Explore replaced: their addresses lead here */
  SHELL.alias('graph', function (parts) { return parts.length === 1 && parts[0] ? 'explore/' + parts[0] : 'explore'; });
  SHELL.alias('timeline', function () { return 'explore/as/timeline'; });
  SHELL.alias('table', function () { return 'explore/as/table'; });

  /* ---------- a drawing that scrolls in a box of its own (Columns, Branches) ---------- */
  /* The least height of such a box: about a dozen of the Outline's rows, so that a short view area (a phone, the pane
     under the view area) still shows several entries; the view area scrolls past it. At half, a phone's box shows two
     or three entries; at ten times, the box would always be taller than a laptop's view area. */
  var STAGE_MIN = 320;
  /* the box takes the view area's height below its top (the toolbar stays above it), less the drawing's padding below
     (a box outside the drawing: less its own margin below);
     prop (may be left out: 'height'): the style it is given as (the phone's sheet: 'maxHeight') */
  function fit(el, prop) {
    prop = prop || 'height';
    var vw = typeof document !== 'undefined' ? document.getElementById('view') : null; if (!el || !vw) return;
    var top = el.getBoundingClientRect().top - vw.getBoundingClientRect().top + vw.scrollTop;
    var body = el.closest ? el.closest('.xbody') : null, cs = window.getComputedStyle ? window.getComputedStyle(body || el) : null;
    var pad = !cs ? 0 : parseFloat(body ? cs.paddingBottom : cs.marginBottom) || 0;   // outside a drawing: its own margin below
    var h = Math.max(STAGE_MIN, Math.floor(vw.clientHeight - top - pad)) + 'px';
    if (el.style[prop] !== h) el.style[prop] = h;
  }

  return { drawing: drawing, canShow: canShow, under: function (spec) { UNDER = spec; }, selection: function () { return selection(DRAW_BY[current()]); }, fit: fit };
})();
