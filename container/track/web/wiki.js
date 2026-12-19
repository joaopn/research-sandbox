/* wiki.js: the Wiki tab of the Research page (WIKI): every piece of the record as a page with an address of its own,
   in a frame of the Wiki's own (wiki.css). Its pages of a piece are WPAGES's (wikipages.js); this file draws the frame
   around them, reads the addresses and registers the view, second among the tabs.

   Addresses: #wiki, the main page; #wiki/<piece id>, the piece's article; #wiki/<piece id>/discussion, .../history,
   .../links, its other views; #wiki/<piece id>/history/<event number>, a version of the editor's page of a report or a
   scope, read from its History (WPAGES.version), an address only for an event that is one of its versions. The pages
   that are not a piece are rows of one table of special pages (SPECIAL, by the address's first part after wiki; '' is
   the main page): WIKI.special(name, draw) adds one, where draw(rest, win) gets
   the address's parts after the name (as in the address, not decoded) and the page's windows (win.n(key, step): how
   many items its list of that key shows; "Show more", the action wk-more <key>, adds step, WPAGES.LIST_WIN when none
   was given) and gives {title, body, steps, tab, q} (steps: the path's steps after "Wiki"; tab: the word of its page
   tab, "Page" when left out; q: the words the search box shows) or null when the address names nothing there. An
   address that names nothing (an id of no piece, a worker's id: a worker is not a page; a view word the Wiki does not
   know; a name of no special page; a category no piece is in; a part that cannot be decoded) says "No such page", with
   a link to the main page.

   The special pages: the main page (the project's name and, when the record holds one, its own text: the editor's page
   of the project, its title as the project's name and its text whole with its sections, the page's syntax drawn
   (WPAGES.edText), under its description when that text has no section "About this project"; else its description or
   charter whole, its markdown drawn (WPAGES.txt); with no description, a note that says so, with the editor's page too;
   a note that names the packages with newer reports than the project's, when there are any; its packages, or with none
   the project itself (left out when the project's page opens the main page: it says the same), each with its name and
   its state's badge, what it asks as one plain line (WPAGES.asks), a package's current report as a link, where it
   stands: the section "Where it stands" of its editor's page when it has one, else its major findings not withdrawn as
   bullets, each with its badge (MAIN_STANDS of them, then a link to the rest), and a line of counts; "Needs you" with
   every open decision; the latest MAIN_CHANGES changes); #wiki/reports, Session reports (every report, newest first by its latest report: its day, its
   package, its headline as a link to its page, its session; LIST_WIN at a time); #wiki/recent, Recent changes (every action
   of the record, newest first, under a heading per day, WPAGES.CHANGES_WIN at a time); #wiki/all, All pages (the
   categories by group, with their counts, then the tags); #wiki/category/<key>, a category (its pieces A to Z by name
   under letter headings, LIST_WIN at a time); #wiki/search/<words>, the search (below). A category's key and the
   search's words are encoded in the address (encodeURIComponent) and decoded in one place, decoded().
   The search: the words are the decoded address split at white space, as written (never a pattern), case aside; a
   piece is a hit when every word is in its name or in one of its texts (the text fields its type names but those that
   hold a state, NOT_PROSE; a decision's options), each as shown (its handles as names); hits with every word in the name first, then by type and name. A
   hit shows the sentence of its texts that holds the most words, with the words marked: found in the plain text,
   each part escaped after. What it searches in is built when a search is drawn, kept while the number of events is
   the same (WPAGES.kept).

   Every page goes through CONTENT.finishPage before it is drawn: its figures and tables numbered in order, its
   headings given ids, a text's links to a section resolved on it (wk-sec, which scrolls the view to the heading: the
   address stays the page's, no entry is added to the page's history, and Back leads to the page before; the page
   left keeps its scroll, as every page does).

   The frame: the left column is the Wiki's own (Main page, Session reports, Recent changes, All pages, the packages, each a link to its
   article, and on a piece's page "What links here"), not Explore's filter column. The main column: the search box at its top right; on a piece's page the page tabs (at the left Article
   and Discussion with its count, at the right Read, History and What links here with their counts); the title (the
   piece's name, its handles as names), at its right a link to the piece in Explore where Explore lists it ("Show in
   Explore": a plain address, #explore/<id>, which selects it there with its chain; Back returns to the page); the
   page; on an
   article its categories at the bottom (each a link to its page); on a piece's page a foot line with when
   the piece last changed (its newest event). The path reads Wiki, the page, the view.

   Through the shell's hooks: piece(route) says the piece whose page is shown; tab(left) sends the Wiki's tab, from
   Explore showing a piece from its page, to that piece's article (unless the Wiki's last page is already one of that
   piece's, which it keeps); otherwise the tab goes where it went before. What the reader opened on a page (OPEN: an
   editor's page's "Source report", the check's sentences behind "Show what"; win.open(key)) is kept for the address
   while it is drawn again, starts closed at each new visit, and comes back with Back and Forward (keep, restore).

   A line of changes (Recent changes, the main page) is the mock's: the time, the piece (its name, a link to its
   article, and what it is), then who and what was done (CONTENT.actionHTML, the name not said again).

   A click on a figure (wk-fig <file>) expands it over the darkened page, in the shell's box (draw's box): the picture as
   large as the window allows (wiki.css), its caption as the page shows it and a link to the page of the piece it belongs
   to (CONTENT.placeOf), left out on that page. The box's HTML is made once, at the click (BIG), so that a draw leaves it
   as it is. A click outside the figure or on it, its × and Escape close it, and the figure clicked has the focus again;
   a change of the address closes it too, and a link of the caption to a section of the page. While it is open Tab stays in it.
   With more than one figure on the page, the buttons at the box's sides (wk-step -1, 1) and the arrow keys show the figure
   before or after it, in the order of the page as it is at that moment, up to its first and its last, which have no button at
   that side (sides). A figure is read before it is shown (READ), by itself: an image of the page that was never on screen has
   not loaded, and loading it there would move the page. The figures beside the one shown are read ahead; one that cannot be
   read is stepped over. A step waits for its figure (WAIT) unless the box closes or another step is asked first. Closed, the
   page is where it was and the figure clicked first has the focus.

   It is where a piece is read and where the buttons that act on it are (WPAGES: Raise, Lower, Choose, Close, Drop,
   Save as a page); besides those, the search box's and the windows' ("Show more", "Show earlier changes", "Show more
   results") and what opens a part of a page ("Source report", "Show what"). Its actions: wk-more <window>, wk-sec
   <section>, wk-open <part> (OPEN; the button keeps the focus after the draw), wk-save <report> (PANE.save) and the
   buttons' n-... (NEEDS.act); after a draw the line of why of Close or Drop keeps the focus (NEEDS.after). The search box is a form
   whose submission writes the search's address. The box's words are kept here (Q), not in the page: what is typed is kept as it is
   typed, and arriving at a search page makes them that page's words; a draw (the record changed, the tab left and
   opened again) puts them back, and the focus and the selection the box had (after), as Find does. */
var WIKI = (function () {
  'use strict';
  var C = CONTENT, esc = C.esc, plain = C.plain;
  var VIEWS = { discussion: 'Discussion', history: 'History', links: 'What links here' };
  var SUB = { discussion: 'Discussion', history: 'History: every version, newest first', links: 'What links here' };
  var VERSION_SUB = 'History: a version of this page as the editor wrote it';
  var SPECIAL = Object.create(null);
  var WINS = {}, STEPS = {}, ADDR = '', PIECE = '';   // the windows' sizes and steps, by page and list; the address and the piece last drawn
  var OPEN = {}, BACK = null, OPENED = '';   // what is open on the page drawn ({part: true}); what Back hands back for the next draw; the part whose button was pressed
  var BOX = 'wksin', Q = '', REFOCUS = null;   // the search box's id; its words; its focus and selection when a draw replaces it
  var BIG = null, SHUT = null;   // the figure expanded ({html, x, n, i, first}: the box, the figure's file, which of that file's figures on the page it is, its place among all of them, the one clicked: {x, n, top}, its place on the screen); the one clicked, just closed, which gets the focus (after)
  var READ = {}, WAIT = 0, KEEP = '';   // while a figure is expanded: the figures read, by file ({img, r, ok}: its proportions; ok null until it is read, false when it cannot be); the step that waits for one (-1, 1); the side whose button had the focus at a step
  /* The latest changes on the main page: the mock's value, a column beside the packages about one screen high. */
  var MAIN_CHANGES = 8;
  /* The most search results drawn before "Show more results", and how many more it adds: the mock's value. A result
     is its name and a sentence, about three lines: fifty fill some six screens. A common word matches thousands of
     pieces of a large record, and each result's sentence is found and marked as it is drawn; at five hundred a press
     of a key that draws the page again would format five hundred of them; at ten a search for a word in many names
     would need presses before reaching the hits in texts. */
  var SWIN = 50;
  /* The most major findings a package's block on the main page lists under it: about a screen's third at 1366 x 768
     beside "Needs you", so three packages still show on the first screens; the rest are on the package's page ("and n
     more"). At three a package's standing would read as its first findings only; at twenty one busy package would push
     the others off the page. */
  var MAIN_STANDS = 8;
  var lack = WPAGES.lack, link = WPAGES.link;
  function q(h) { return '<span class="q">' + h + '</span>'; }
  function count(n, one, many) { return n + ' ' + (n === 1 ? one : many || C.plural(one)); }
  function str(v) { return typeof v === 'string' ? v : ''; }
  function cmp(a, b) { return a < b ? -1 : a > b ? 1 : 0; }
  function has(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }

  function special(name, draw) { SPECIAL[name] = draw; }
  special('', function (rest) { return rest.length ? null : mainPage(); });
  special('recent', function (rest, w) { return rest.length ? null : recentPage(w); });
  special('all', function (rest) { return rest.length ? null : allPage(); });
  special('reports', function (rest, w) { return rest.length ? null : reportsPage(w); });
  special('category', function (rest, w) { var k = decoded(rest); return k === null ? null : categoryPage(k, w); });
  special('search', function (rest, w) { var s = decoded(rest); return s === null ? null : searchPage(s, w); });
  /* the one place an address's own words are decoded: null when they cannot be (a malformed %-sequence) */
  function decoded(rest) { try { return decodeURIComponent(rest.join('/')); } catch (e) { return null; } }
  function catHref(key) { return '#wiki/category/' + encodeURIComponent(key).replace(/%3A/g, ':'); }

  /* ---------- the changes: one line per action (CONTENT.actions), newest first ---------- */
  function lines() { return WPAGES.kept('lines', function () { return C.actions(DB.events()).reverse(); }); }
  function change(l, at) {   // the time, the piece (its name, a link to its article, and what it is), who, what was done (the mock's line)
    var e = l[0], id = e.work_id && DB.work(e.work_id) ? e.work_id : '';
    return '<li class="ch" data-verb="' + esc(e.verb) + '"><span class="ht">' + esc(at) + '</span> ' +
      (id ? link(id) + ' ' + q(esc('(' + WPAGES.whatIs(id) + ')')) : q('a piece no longer in the record')) + '<span class="sep"> — </span>' + C.actionHTML(l, WPAGES.who(e.actor_id), '') + '</li>';
  }

  /* ---------- the main page ---------- */
  var firstSentence = WPAGES.firstSentence;
  function countsLine(p) {
    var fs = WPAGES.inScope(p, 'finding'), ma = fs.filter(function (f) { return DB.level(f) === 'major'; }), mi = fs.length - ma.length;
    var od = WPAGES.inScope(p, 'decision').filter(function (d) { return DB.state(d) === 'open'; }).length;
    return [esc(count(DB.questionsOf(p).length, 'question')), esc(count(ma.length, 'major finding')) + (ma.length ? ' (' + WPAGES.standings(ma) + ')' : ''),
      esc(count(mi, 'minor finding')), esc(count(od, 'open decision'))].join(' · ');
  }
  /* a package (or the project, with none): its name and its state's badge, what it asks (its line, plain), a package's
     current report (PANE.currentReport; its title a link to it, as on Session reports; no line without one), where it
     stands: the section of that title of its editor's page when it has one, else its major findings as bullets, each
     with its badge (MAIN_STANDS of them), and its counts */
  var STANDS = 'Where it stands';   // the section of a package's editor's page the main page shows (the editor's form)
  function scopeBlock(p) {
    var ma = WPAGES.alive(WPAGES.inScope(p, 'finding').filter(function (f) { return DB.level(f) === 'major'; })), a = WPAGES.asks(p), ep = C.editorPage(p);
    var cr = p === DB.root() ? '' : PANE.currentReport(p);
    var ws = ep ? WPAGES.editorSection(ep.body, STANDS) : '';
    return '<div class="pkg"><h3>' + link(p) + ' ' + WPAGES.badge(p) + '</h3>' + (a ? '<div class="pkq">' + C.names(esc(a), false, WPAGES.UI) + '</div>' : '') +
      (cr ? '<div class="pkr">Latest report: ' + link(cr, esc(WPAGES.title(cr))) + '</div>' : '') +
      (ws.trim() ? '<div class="pkws">' + WPAGES.edText(ws) + '</div>' : ma.length ? '<ul class="pkws">' + ma.slice(0, MAIN_STANDS).map(function (f) { return '<li>' + WPAGES.named(f) + ' ' + WPAGES.badge(f) + '</li>'; }).join('') + '</ul>' +
        (ma.length > MAIN_STANDS ? '<p class="more">' + link(p, esc('and ' + count(ma.length - MAIN_STANDS, 'more major finding') + ' on its page')) + '</p>' : '') : '') +
      '<div class="pkc">' + countsLine(p) + '</div></div>';
  }
  /* the project's own text, when the record holds one: its charter, or a description */
  function about(r) { var d = r ? DB.data(r) : {}; return str(d.charter).trim() ? d.charter : str(d.description).trim() ? d.description : ''; }
  /* under the project's name: its description, left out when the editor's page (ep) says it in its own section; with
     none recorded, a note that says so and who records one */
  var ABOUT = 'About this project';   // the section of the project's editor's page written from the description (the editor's form)
  function aboutHTML(r, ep, ps) {
    if (!about(r)) return lack('No description of the project is recorded yet. ' + (ps.length ? 'The planning session' : 'The session that holds the project') + ' records one with you.');
    return ep && WPAGES.editorSection(ep.body, ABOUT).trim() ? '' : '<div class="mp-charter">' + WPAGES.txt(about(r)) + '</div>';
  }
  /* the note that packages have newer reports than the project, each a link; '' when none has. Newer is by the number of
     the report's `reported` event (PANE.lastReported), never by its date: an imported report carries a past one */
  function behindHTML(r, ps) {
    var own = PANE.currentReport(r), at = own ? PANE.lastReported(own) : 0;
    var xs = ps.filter(function (p) { var c = PANE.currentReport(p); return c && PANE.lastReported(c) > at; }), n = count(xs.length, 'package');
    if (!xs.length) return '';
    return '<div class="wnote">' + esc(own ? 'The project’s report of ' + C.day(WPAGES.reportedAt(own)) + ' is older than the latest ' + (xs.length === 1 ? 'report' : 'reports') + ' of ' + n + ': ' :
      'The project has no report yet, while ' + n + (xs.length === 1 ? ' has' : ' have') + ' one: ') + xs.map(function (p) { return link(p); }).join(', ') + '.</div>';
  }
  function mainPage() {
    var r = DB.root(), ps = DB.packages().filter(function (p) { return DB.work(p); }), ds = DB.openDecisions().filter(function (d) { return DB.work(d); });
    var ep = r ? C.editorPage(r) : null, h;
    if (ep) h = '<div class="mp-top"><div class="mp-name">' + link(r, esc(ep.title || plain(DB.name(r)))) + '</div>' + aboutHTML(r, ep, ps) + behindHTML(r, ps) + '<div class="mp-page">' + WPAGES.edText(ep.body) + '</div></div>';   // the project's page opens it
    else h = '<div class="mp-top"><div class="mp-name">' + (r ? link(r) : '') + '</div>' + (r ? aboutHTML(r, null, ps) + behindHTML(r, ps) : '') + '</div>';
    h += '<div class="mp-cols"><div class="mp-main">' + (ps.length || !ep ? '<h2 class="mph">' + (ps.length ? 'Packages' : 'The project') + '</h2>' : '') +
      (ps.length ? ps.map(scopeBlock).join('') : ep ? '' : r ? scopeBlock(r) : lack('The record holds no project.')) + '</div><div class="mp-side">';
    h += '<div class="mp-box mp-needs"><h2 class="mph">Needs you <span class="n">(' + ds.length + ')</span></h2>' + (ds.length ? '<ul class="needs">' + ds.map(function (d) {
      var s = DB.scopeOf(d), t = plain(firstSentence(str(DB.data(d).ask).split('\n')[0])).trim() || plain(DB.name(d));   // its ask's first line is the question
      return '<li>' + link(d, esc(t)) + '<div class="q">' + (s && DB.work(s) ? link(s) + ' · ' : '') + esc(C.day(DB.when(d))) + '</div></li>';
    }).join('') + '</ul>' : lack('Nothing is waiting for a decision.')) + '</div>';
    var cs = lines().slice(0, MAIN_CHANGES);
    h += '<div class="mp-box"><h2 class="mph">Recent changes</h2>' + (cs.length ? '<ul class="mrc">' + cs.map(function (l) { return change(l, C.when(l[0].at)); }).join('') + '</ul>' : lack('Nothing has been recorded yet.')) +
      '<p class="more"><a href="#wiki/recent">All recent changes</a></p></div>';
    return { title: 'Main page', body: h + '</div></div>', steps: [], tab: 'Main page' };
  }

  /* ---------- Session reports: every report, newest first (its latest report), with its day, package and session ---------- */
  function reportsPage(w) {
    var rs = WPAGES.reportsNewest(''), n = w.n('reports');
    var h = '<p class="countline">' + esc(count(rs.length, 'report')) + ' written by the sessions, newest first.</p>';
    if (!rs.length) return { title: 'Session reports', body: h + lack('No session has written a report yet.') };
    h += '<ul class="reps">' + rs.slice(0, n).map(function (r) {
      var sc = DB.scopeOf(r), sid = PANE.sessionOfReport(r);
      return '<li><div class="rq">' + esc(C.day(WPAGES.reportedAt(r) || DB.when(r))) + (sc && DB.work(sc) ? ' · ' + link(sc) : '') + '</div>' +
        '<div class="rh">' + link(r, esc(WPAGES.title(r))) + '</div>' + (sid && DB.row(sid) ? '<div class="rq">Session: ' + WPAGES.who(sid) + '</div>' : '') + '</li>';
    }).join('') + '</ul>' + (rs.length > n ? WPAGES.more('reports', 'Show more', (rs.length - n) + ' more') : '');
    return { title: 'Session reports', body: h };
  }

  /* ---------- Recent changes ---------- */
  function recentPage(w) {
    var ls = lines(), n = w.n('recent', WPAGES.CHANGES_WIN), day = '', h = '<p class="countline">' + esc(count(ls.length, 'change')) + ', newest first.</p><div class="recent">';
    ls.slice(0, n).forEach(function (l) {
      var d = C.dayKey(l[0].at);
      if (d !== day) { h += (day ? '</ul>' : '') + '<h2 class="day">' + esc(C.dayLong(l[0].at)) + '</h2><ul class="changes">'; day = d; }
      h += change(l, C.hm(l[0].at));
    });
    h += (day ? '</ul>' : '') + '</div>' + (ls.length > n ? WPAGES.more('recent', 'Show earlier changes', n + ' of ' + ls.length + ' shown') : '');
    return { title: 'Recent changes', body: h };
  }

  /* ---------- the categories: every piece's (WPAGES.categories), by key, in the order All pages lists them ---------- */
  var GROUPS = [['type', 'By type'], ['level', 'Findings by level'], ['standing', 'Findings by standing'], ['notekind', 'Notes by kind'], ['filekind', 'Files by kind'], ['pkg', 'By package']];
  var TYPES = ['scope', 'question', 'finding', 'check', 'decision', 'report', 'note', 'reference', 'file', 'tag'], LEVELS = ['major', 'minor', 'none'];
  function gi(g) { for (var i = 0; i < GROUPS.length; i++) if (GROUPS[i][0] === g) return i; return GROUPS.length; }
  function rank(c) {   // its place in its group: the types and the levels in their own order, the packages as recorded, the rest by name
    var w = c.key.slice(c.group.length + 1), i;
    if (c.group === 'type') { i = TYPES.indexOf(w); return i < 0 ? TYPES.length : i; }
    if (c.group === 'level') return LEVELS.indexOf(w);
    return 0;
  }
  function cats() {
    return WPAGES.kept('cats', function () {
      var by = Object.create(null), list = [];
      DB.rows('work').forEach(function (p) {
        WPAGES.categories(p.id).forEach(function (c) {
          var k = by[c.key];
          if (!k) { k = by[c.key] = { key: c.key, label: c.label, group: c.key.slice(0, c.key.indexOf(':')), ids: [] }; list.push(k); }
          k.ids.push(p.id);
        });
      });
      list.sort(function (a, b) {
        return gi(a.group) - gi(b.group) || rank(a) - rank(b) || (a.group === 'pkg' ? cmp(DB.when(a.key.slice(4)), DB.when(b.key.slice(4))) : 0) ||
          cmp(a.label.toLowerCase(), b.label.toLowerCase()) || cmp(a.key, b.key);
      });
      return { by: by, list: list };
    });
  }
  function allPage() {
    var cs = cats().list, tags = DB.rows('work').filter(function (p) { return p.type === 'tag'; }).map(function (p) { return { id: p.id, n: plain(p.name) }; });
    var h = '<p class="countline">' + esc(count(DB.rows('work').length, 'page') + ' in ' + count(cs.length, 'category', 'categories')) + '.</p>';
    GROUPS.forEach(function (g) {
      var mine = cs.filter(function (c) { return c.group === g[0]; }); if (!mine.length) return;
      h += '<h2>' + esc(g[1]) + '</h2><ul class="items cols cats">' + mine.map(function (c) { return '<li><a href="' + esc(catHref(c.key)) + '">' + esc(c.label) + '</a> <span class="n">' + c.ids.length + '</span></li>'; }).join('') + '</ul>';
    });
    tags.sort(function (a, b) { return cmp(a.n.toLowerCase(), b.n.toLowerCase()) || cmp(a.id, b.id); });
    h += '<h2>Tags</h2>' + (tags.length ? '<ul class="items cols">' + tags.map(function (t) { return '<li>' + link(t.id) + '</li>'; }).join('') + '</ul>' : lack('No tag yet.'));
    return { title: 'All pages', body: h };
  }

  /* ---------- a category: its pieces A to Z by name, under a heading per letter (digits first, any other first character last) ---------- */
  function letter(n) { var c = n.charAt(0).toUpperCase(); return /[A-Z]/.test(c) ? c : /[0-9]/.test(c) ? '0–9' : 'Other'; }
  function lrank(l) { return l === '0–9' ? 0 : l === 'Other' ? 27 : l.charCodeAt(0) - 64; }
  function categoryPage(key, w) {
    var c = cats().by[key]; if (!c) return null;
    var ms = WPAGES.kept('cat|' + key, function () {
      return c.ids.map(function (id) { var n = plain(DB.name(id)).trim(); return { id: id, lo: n.toLowerCase(), l: letter(n) }; })
        .sort(function (a, b) { return lrank(a.l) - lrank(b.l) || cmp(a.lo, b.lo) || cmp(DB.when(a.id), DB.when(b.id)) || cmp(a.id, b.id); });
    });
    var n = w.n('cat'), gs = [], cur = null;
    ms.slice(0, n).forEach(function (m) { if (!cur || cur.l !== m.l) { cur = { l: m.l, ids: [] }; gs.push(cur); } cur.ids.push(m.id); });
    var h = '<p class="countline">' + esc(count(ms.length, 'page')) + ' in this category, from A to Z.</p><div class="catlist">' + gs.map(function (g) {
      return '<div class="lgrp"><h3>' + esc(g.l) + '</h3><ul>' + g.ids.map(function (x) { return '<li>' + link(x) + ' ' + q(esc(WPAGES.whatIs(x))) + '</li>'; }).join('') + '</ul></div>';
    }).join('') + '</div>' + (ms.length > n ? WPAGES.more('cat', 'Show more', (ms.length - n) + ' more') : '');
    var t = 'Category: ' + c.label;
    return { title: t, body: h, tab: 'Category', steps: [{ label: 'All pages', href: '#wiki/all' }, { label: t, href: catHref(key) }] };
  }

  /* ---------- search ---------- */
  /* lower case, each character alone, so that the places found in it are the places in the text (a character whose
     lower case is longer is kept as it is) */
  function low(s) { var l = s.toLowerCase(); return l.length === s.length ? l : s.replace(/[\s\S]/g, function (ch) { var x = ch.toLowerCase(); return x.length === 1 ? x : ch; }); }
  function words(s) { return low(s).split(/\s+/).filter(Boolean); }
  /* The text fields that hold a state or an id, not prose: the vocabulary types them as text like the prose fields
     (and its "amend" mark leaves out the re-run command, which is prose), so they are named here and not searched. A
     search for one of their words would list every piece in that state, its state's word as the sentence found; one
     for an id would print the id as the sentence found. */
  var NOT_PROSE = {
    level: 1,        // a finding's level: minor or major (the Findings by level categories list them)
    mark: 1,         // a finding's check mark: checked, objected, kept over objection, being checked (its standing)
    outcome: 1,      // a check's outcome: supported, overreaches, unsupported
    path: 1,         // a file's place on the disk: its folders' words are no text of the work
    media_type: 1,   // a file's type, image/png and the like
    finding: 1,      // a decision on a referee's objection: the id of the finding it is about, never shown
    objection: 1     // the same decision's referee's check, by its id
  };
  function textsOf(p) {   // its prose as shown: the text fields its type names but the states (NOT_PROSE), a decision's options' texts and costs; handles as names
    var f = DB.typeInfo(p.type).fields, d = p.data || {}, out = [];
    Object.keys(f).forEach(function (k) { if (f[k].json === 'text' && !NOT_PROSE[k] && str(d[k])) out.push(plain(d[k])); });
    if (Array.isArray(d.options)) d.options.forEach(function (o) { if (o) ['text', 'cost'].forEach(function (k) { if (str(o[k])) out.push(plain(o[k])); }); });
    return out;
  }
  function hay() {
    return WPAGES.kept('hay', function () {
      return DB.rows('work').map(function (p) { var n = plain(p.name), ts = textsOf(p); return { id: p.id, nlo: low(n), texts: ts, lo: low(n + '\n' + ts.join('\n')) }; });
    });
  }
  function sentenceAt(line, at) {   // the sentence of a line around a place in it (the mock's)
    var re = /[.?!](?=\s+["'“(\[A-Z])/g, m, start = 0, end = line.length;
    while ((m = re.exec(line))) { if (m.index < at) start = m.index + 1; else { end = m.index + 1; break; } }
    return line.slice(start, end).trim();
  }
  function matched(hit, ws) {   // the line of its texts that holds the most words; of it, the sentence of the first word found
    var best = '', bestN = 0;
    hit.texts.forEach(function (t) { t.split('\n').forEach(function (ln) { var lo = low(ln), k = ws.filter(function (x) { return lo.indexOf(x) >= 0; }).length; if (k > bestN) { bestN = k; best = ln; } }); });
    if (!best) return '';
    var lo = low(best), at = -1;
    ws.forEach(function (x) { var i = lo.indexOf(x); if (i >= 0 && (at < 0 || i < at)) at = i; });
    return sentenceAt(best, at);
  }
  function marked(line, ws) {   // where the words are, found in the plain line; each part escaped after, the words in <b>
    var lo = low(line), sp = [], out = '', at = 0;
    ws.forEach(function (x) { for (var i = lo.indexOf(x); i >= 0; i = lo.indexOf(x, i + x.length)) sp.push([i, i + x.length]); });
    sp.sort(function (a, b) { return a[0] - b[0] || b[1] - a[1]; });
    var run = null;
    sp.concat([[Infinity, Infinity]]).forEach(function (s) {
      if (run && s[0] <= run[1]) { run[1] = Math.max(run[1], s[1]); return; }
      if (run) { out += esc(line.slice(at, run[0])) + '<b>' + esc(line.slice(run[0], run[1])) + '</b>'; at = run[1]; }
      run = s.slice();
    });
    return out + esc(line.slice(at));
  }
  function searchPage(s, w) {
    var ws = words(s), page = { title: 'Search results', q: s };
    if (!ws.length) { page.body = lack('Type words in the search box to find pages by their names and texts.'); return page; }
    var hits = hay().filter(function (h) { return ws.every(function (x) { return h.lo.indexOf(x) >= 0; }); }).map(function (h) {
      return { h: h, name: ws.every(function (x) { return h.nlo.indexOf(x) >= 0; }) ? 0 : 1, tw: WPAGES.typeWords(DB.type(h.id)) };
    });
    if (!hits.length) { page.body = lack('No page holds the words “' + s.trim() + '”.'); return page; }
    hits.sort(function (a, b) { return a.name - b.name || cmp(a.tw, b.tw) || cmp(a.h.nlo, b.h.nlo) || cmp(a.h.id, b.h.id); });
    var n = w.n('search', SWIN);
    page.body = '<p class="countline">' + esc(count(hits.length, 'page') + (hits.length === 1 ? ' holds' : ' hold')) + ' these words.</p><ul class="results">' + hits.slice(0, n).map(function (x) {
      var ln = matched(x.h, ws);
      return '<li><div class="rh">' + link(x.h.id, undefined) + ' ' + q(esc(WPAGES.whatIs(x.h.id))) + '</div>' + (ln ? '<div class="rline">' + marked(ln, ws) + '</div>' : '') + '</li>';
    }).join('') + '</ul>' + (hits.length > n ? WPAGES.more('search', 'Show more results', n + ' of ' + hits.length + ' shown') : '');
    return page;
  }

  /* ---------- the address ---------- */
  function parse(parts, w) {
    var first = parts.length ? parts[0] : '';
    if (has(SPECIAL, first)) { var sp = SPECIAL[first](parts.slice(1), w); return sp ? { kind: 'special', name: first, page: sp } : null; }
    if (DB.work(first) && parts.length === 3 && parts[1] === 'history' && /^[0-9]+$/.test(parts[2]) && WPAGES.isVersion(first, +parts[2])) return { kind: 'piece', id: first, view: 'history', version: +parts[2] };
    if (!DB.work(first) || parts.length > 2) return null;
    if (parts.length === 1) return { kind: 'piece', id: first, view: 'article' };
    return has(VIEWS, parts[1]) ? { kind: 'piece', id: first, view: parts[1] } : null;
  }

  /* ---------- the page ---------- */
  function win(addr) {
    return { n: function (key, step) { var k = addr + '|' + key; if (step) STEPS[k] = step; return WINS[k] || step || WPAGES.LIST_WIN; },
      open: function (key) { return addr === ADDR && OPEN[key] === true; } };
  }
  function tab(href, label, on, n, cls) {
    return '<li class="tab' + (on ? ' on' : '') + (cls ? ' ' + cls : '') + '"><a href="' + esc(href) + '"' + (on ? ' aria-current="page"' : '') + '>' + esc(label) + (n !== undefined ? ' <span class="n">(' + n + ')</span>' : '') + '</a></li>';
  }
  function pieceTabs(id, view) {
    var c = WPAGES.counts(id), a = '#wiki/' + id;
    return '<ul class="tabs-l">' + tab(a, 'Article', view !== 'discussion') + tab(a + '/discussion', 'Discussion', view === 'discussion', c.discussion, c.discussion ? '' : 'empty') + '</ul>' +
      '<ul class="tabs-r">' + tab(view === 'discussion' ? a + '/discussion' : a, 'Read', view === 'article' || view === 'discussion') + tab(a + '/history', 'History', view === 'history', c.history) +
      tab(a + '/links', 'What links here', view === 'links', c.links) + '</ul>';
  }
  function plainTabs(href, label) { return '<ul class="tabs-l">' + tab(href, label, true) + '</ul><ul class="tabs-r">' + tab(href, 'Read', true) + '</ul>'; }
  function tool(id) {
    if (!WPAGES.canShow(id)) return '';
    return '<div class="tool"><a href="#explore/' + esc(id) + '">Show in Explore</a></div>';
  }
  function page(route) {
    var addr = route.address, r = parse(route.parts, win(addr));
    if (!r) return { ok: false, title: 'No such page', tabs: plainTabs('#' + addr, 'Page'), body: '<p class="lack">There is no page at this address.</p><p><a href="#wiki">Main page</a></p>', steps: [{ label: 'No such page', href: '#' + addr }] };
    if (r.kind === 'special') {
      var sp = r.page;
      return { ok: true, special: r.name, main: r.name === '', title: sp.title, tabs: plainTabs('#' + addr, sp.tab || 'Page'), body: C.finishPage(sp.body, addr), q: sp.q,
        steps: sp.steps || [{ label: sp.title, href: '#' + addr }] };
    }
    var id = r.id, v = r.view, w = win(addr), got = r.version ? WPAGES.version(id, r.version, w) : v === 'article' ? WPAGES.article(id, w) : WPAGES[v](id, w), name = WPAGES.title(id);
    var steps = [{ label: name, href: '#wiki/' + id }];
    if (v !== 'article') steps.push({ label: VIEWS[v], href: '#wiki/' + id + '/' + v });
    if (r.version) steps.push({ label: 'Version of ' + WPAGES.versionWhen(id, r.version), href: '#' + addr });
    return { ok: true, id: id, view: v, title: name, tabs: pieceTabs(id, v), body: C.finishPage(got.html, addr), sub: r.version ? VERSION_SUB : SUB[v] || '', tool: tool(id),
      cats: v === 'article' ? WPAGES.categories(id) : null, last: WPAGES.last(id), steps: steps };
  }
  function frame(p) {
    var h = '<div class="wiki"><div class="mainc">';
    h += '<header class="head"><form class="search" role="search"><input id="' + BOX + '" type="search" name="q" autocomplete="off" spellcheck="false" placeholder="Search this wiki" aria-label="Search this wiki" value="' + esc(Q) + '"><button type="submit">Search</button></form></header>';
    h += '<nav class="tabs" aria-label="This page">' + p.tabs + '</nav>';
    h += '<div class="content">' + (p.tool || '') + '<h1 class="title' + (p.main ? ' mp-title' : '') + '">' + esc(p.title) + '</h1>' + (p.sub ? '<div class="sub">' + esc(p.sub) + '</div>' : '') + '<div class="body">' + p.body + '</div>';
    if (p.cats && p.cats.length) h += '<div class="catlinks"><span class="cl">Categories:</span> <ul>' + p.cats.map(function (c) { return '<li><a href="' + esc(catHref(c.key)) + '">' + esc(c.label) + '</a></li>'; }).join('') + '</ul></div>';
    h += '</div>' + (p.last ? '<footer class="foot">This page last changed ' + esc(C.when(p.last)) + '.</footer>' : '') + '</div></div>';
    return h;
  }
  function side(p) {
    function li(href, label, on) { return '<li' + (on ? ' class="on"' : '') + '><a href="' + esc(href) + '"' + (on ? ' aria-current="page"' : '') + '>' + esc(label) + '</a></li>'; }
    var ps = DB.packages().filter(function (x) { return DB.work(x); });
    return '<div class="wside"><div class="portal first"><ul>' + li('#wiki', 'Main page', !!p.main) + li('#wiki/reports', 'Session reports', p.special === 'reports') + li('#wiki/recent', 'Recent changes', p.special === 'recent') + li('#wiki/all', 'All pages', p.special === 'all') + '</ul></div>' +
      (ps.length ? '<div class="portal"><h3>Packages</h3><ul>' + ps.map(function (x) { return li('#wiki/' + x, plain(DB.name(x)), p.id === x); }).join('') + '</ul></div>' : '') +
      (p.id ? '<div class="portal"><h3>This page</h3><ul>' + li('#wiki/' + p.id + '/links', 'What links here', p.view === 'links') + '</ul></div>' : '') + '</div>';
  }

  /* ---------- the view ---------- */
  function draw(route) {
    var arrived = route.address !== ADDR;
    if (arrived || BACK) { OPEN = BACK || {}; BACK = null; }   // a new visit opens nothing; Back hands back what was open
    ADDR = route.address;   // before the page is put together: what is open on it is this address's
    var p = page(route), a = typeof document !== 'undefined' ? document.activeElement : null;
    if (arrived && p.special === 'search') Q = p.q;   // arrived at a search page: the box holds its words
    REFOCUS = !BIG && a && a.id === BOX ? { s: a.selectionStart, e: a.selectionEnd } : null;   // the box is drawn again: it keeps the focus (after)
    PIECE = p.id || '';
    return { main: frame(p), side: side(p), steps: [{ label: 'Wiki', href: '#wiki' }].concat(p.steps || []), box: BIG ? BIG.html : '' };
  }
  function figures() { return Array.prototype.slice.call(document.querySelectorAll('.wiki .figl')); }
  function figuresOf(x) { return figures().filter(function (el) { return el.getAttribute('data-x') === x; }); }
  /* an image's proportions as drawn (an SVG may have no size of its own), without its border; 0 when it has no size */
  function proportions(img) {
    var b = img.getBoundingClientRect(), w = b.width - (img.offsetWidth - img.clientWidth), h = b.height - (img.offsetHeight - img.clientHeight);
    return w > 0 && h > 0 ? w / h : 0;
  }
  /* a figure expanded: el, its button on the page; ratio, its proportions (0: not loaded yet, it is not expanded) */
  function expand(x, el, ratio) {
    var fr = DB.work(x), cap = el.parentNode.querySelector('figcaption'), n = figuresOf(x).indexOf(el);
    if (!fr || !ratio) return false;
    var to = C.placeOf(x), own = to && to !== ADDR ? to.split('/')[1] : '', name = esc(plain(fr.name));
    BIG = { x: x, n: n, i: figures().indexOf(el), first: BIG ? BIG.first : { x: x, n: n, top: el.getBoundingClientRect().top }, html: '<div class="wkbig" role="dialog" aria-modal="true" aria-label="' + name + '">' +
      '<button type="button" class="fx" data-a="closebox" aria-label="Close">×</button>' +
      '<div class="pic" style="--r:' + ratio + '">' + sideButton(-1, 'Previous figure', 'M15 5l-7 7 7 7') + '<div class="frame"><img src="' + SHELL.figureSrc(fr.blob_hash) + '" alt="' + name + '" data-a="closebox"></div>' +
      sideButton(1, 'Next figure', 'M9 5l7 7-7 7') + '</div><div class="under">' + (cap ? '<div class="cap" tabindex="0">' + cap.innerHTML + '</div>' : '') +
      (own ? '<div class="from">' + link(own, 'From: ' + esc(plain(DB.name(own)))) + '</div>' : '') + '</div></div>' };
    return true;
  }
  /* a side's button in its place (sides shows it); the place takes the clicks also without its button, so that a press too many at the last figure does not close the box */
  function sideButton(dir, label, path) {
    return '<div class="step ' + (dir < 0 ? 'prev' : 'next') + '"><button type="button" data-a="wk-step" data-x="' + dir + '" aria-label="' + label + '" hidden>' +
      '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + path + '"/></svg></button></div>';
  }
  function shut() { BIG = null; WAIT = 0; READ = {}; }
  /* the figure before (-1) or after (1) the one expanded, on the page as it is now, those that cannot be read left out;
     when the one expanded is no longer on the page, from the place it had */
  function beside(dir) {
    var fs = figures(), mine = figuresOf(BIG.x), i = fs.indexOf(mine[BIG.n] || mine[0]);
    if (i >= 0) BIG.i = i; else i = dir > 0 ? BIG.i - 1 : BIG.i;
    for (i += dir; fs[i]; i += dir) { var p = READ[fs[i].getAttribute('data-x')]; if (!p || p.ok !== false) return fs[i]; }
    return null;
  }
  /* a figure's file read, once while the box is open; its proportions are taken at the width of the page's figures, out of sight */
  function read(x) {
    if (READ[x]) return READ[x];
    var p = READ[x] = { img: new Image(), r: 0, ok: null };
    function done(ok) {
      if (READ[x] !== p) return;   // the box was closed meanwhile
      if (ok) {
        p.img.style.cssText = 'position:fixed;visibility:hidden;width:' + (figures()[0] || document.body).clientWidth + 'px';
        document.body.appendChild(p.img); p.r = proportions(p.img); document.body.removeChild(p.img);
      }
      p.ok = p.r > 0;
      if (WAIT && step(WAIT)) SHELL.draw(); else sides();
    }
    p.img.onload = function () { done(true); };
    p.img.onerror = function () { done(false); };
    p.img.src = SHELL.figureSrc(DB.work(x).blob_hash);
    return p;
  }
  /* a step: true when the figure is shown now; one still being read is shown when it is (read) */
  function step(dir) {
    var el = beside(dir), x = el ? el.getAttribute('data-x') : '', p = el ? read(x) : null, f = document.activeElement;
    WAIT = p && p.ok === null ? dir : 0;
    if (!p || WAIT) return false;
    KEEP = f && f.getAttribute('data-a') === 'wk-step' ? f.getAttribute('data-x') : '';
    return expand(x, el, p.r);
  }
  /* the expanded figure's box in the page: a button at each side that has a figure, which is read ahead; the focus stays
     in the box, on the side's button that had it when it is still there, else on the × */
  function sides() {
    var box = BIG ? document.querySelector('.wkbig') : null, k = KEEP; KEEP = ''; if (!box) return;
    box.classList.toggle('steps', figures().length > 1);
    var bs = Array.prototype.slice.call(box.querySelectorAll('[data-a="wk-step"]')), f = document.activeElement;
    bs.forEach(function (b) { var el = beside(+b.getAttribute('data-x')); b.hidden = !el; if (el) read(el.getAttribute('data-x')); });
    if (box.contains(f) && !f.hidden) return;
    (bs.filter(function (b) { return !b.hidden && b.getAttribute('data-x') === k; })[0] || box.querySelector('.fx')).focus();
  }
  function act(a, x, el) {
    if (a.slice(0, 2) === 'n-') return NEEDS.act(a, x);   // a button on a page: Raise, Lower, Choose, Close, Drop
    if (a === 'wk-save') { PANE.save(x); return false; }   // the page is handed to the download when its figures are read
    if (a === 'wk-open') { OPEN[x] = !OPEN[x]; OPENED = x; return true; }   // a part of the page opened or closed: drawn again, in place
    if (a === 'wk-fig') return expand(x, el, proportions(el.querySelector('img')));
    if (a === 'wk-step') { el.focus(); return step(+x); }   // the focus: a browser may not give it to a button pressed with the mouse
    if (a === 'closebox' || a === 'esc') { if (!BIG) return false; SHUT = BIG.first; shut(); return true; }
    if (a === 'wk-more') { var k = ADDR + '|' + x, st = STEPS[k] || WPAGES.LIST_WIN; WINS[k] = (WINS[k] || st) + st; return true; }
    if (a === 'wk-sec') {   // the contents list: the view area scrolls to the section; nothing is drawn again
      var el = /^wk[sh][0-9-]+$/.test(x) && typeof document !== 'undefined' ? document.getElementById(x) : null;
      if (el && el.scrollIntoView) el.scrollIntoView();
      var big = BIG; shut();   // such a link in an expanded figure's caption closes it, so that the section is seen
      return !!big;
    }
    return false;
  }
  /* after the Wiki's draw: the search box that had the focus has it again, with its selection; so has the line of why;
     an expanded figure's box holds the focus (sides), and the figure clicked has it once it is closed */
  function after() {
    NEEDS.after();
    var f = SHUT; SHUT = null;
    sides();
    var fb = f ? figuresOf(f.x)[f.n] || figuresOf(f.x)[0] : null;
    if (fb) {
      document.getElementById('view').scrollTop += fb.getBoundingClientRect().top - f.top;   // an image of the page above it came in meanwhile: the figure is back where it was on the screen
      fb.focus({ preventScroll: true });
    }
    var o = OPENED; OPENED = '';
    var ob = o && document.querySelector ? document.querySelector('.wiki [data-a="wk-open"][data-x="' + o + '"]') : null;
    if (ob && document.activeElement !== ob) ob.focus({ preventScroll: true });   // the button pressed, drawn again, keeps the focus
    var r = REFOCUS; REFOCUS = null;
    var el = r && document.getElementById(BOX);
    if (!el || document.activeElement === el) return;
    el.focus({ preventScroll: true });
    try { el.setSelectionRange(r.s, r.e); } catch (e) { /* a box that holds no selection keeps its caret at the end */ }
  }
  /* while a figure is expanded: Tab goes round inside its box, the arrow keys alone (Alt and an arrow is the browser's
     Back) step to the figure beside it, and a change of the address closes it (heard before the shell draws the new
     address) */
  function tabbed(ev) {
    var box = BIG && ev.key === 'Tab' ? document.querySelector('.wkbig') : null; if (!box) return;
    var els = Array.prototype.slice.call(box.querySelectorAll('button:not([hidden]), a[href], [tabindex]')), i = els.indexOf(document.activeElement);
    ev.preventDefault();
    els[(i + (ev.shiftKey ? -1 : 1) + els.length) % els.length].focus();
  }
  function arrowed(ev) {
    var dir = ev.key === 'ArrowLeft' ? -1 : ev.key === 'ArrowRight' ? 1 : 0;
    if (!BIG || !dir || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
    ev.preventDefault();
    if (step(dir)) SHELL.draw();
  }
  if (typeof document !== 'undefined' && document.addEventListener) { document.addEventListener('keydown', tabbed); document.addEventListener('keydown', arrowed); }
  if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('hashchange', shut, true);
  /* what is typed in the search box is kept (nothing is drawn, nothing navigates); listened to once, on the document */
  function listenBox() { document.addEventListener('input', function (ev) { if (ev.target && ev.target.id === BOX) Q = String(ev.target.value || ''); }); }
  if (typeof document !== 'undefined' && document.addEventListener) listenBox();
  /* the search box: its submission goes to the search's address (the words encoded); listened to once, on the document */
  function listen() {
    document.addEventListener('submit', function (ev) {
      var f = ev.target; if (!f || !f.classList || !f.classList.contains('search') || !f.closest || !f.closest('.wiki')) return;
      ev.preventDefault();
      var q = f.querySelector('input');
      location.hash = 'wiki/search/' + encodeURIComponent(String(q && q.value || '').trim());
    });
  }
  if (typeof document !== 'undefined' && document.addEventListener && document.querySelector) listen();

  SHELL.view({
    name: 'wiki',
    label: 'Wiki',
    style: 'wiki.css',
    side: 'Wiki',
    draw: draw,
    act: act,
    after: after,
    piece: function (route) {   // a special page is no piece's (and is not drawn again to say so)
      if (has(SPECIAL, route.parts.length ? route.parts[0] : '')) return '';
      var r = parse(route.parts, win(route.address)); return r && r.kind === 'piece' ? r.id : '';
    },
    tab: function (left) { return left.view === 'explore' && left.piece && DB.work(left.piece) && left.piece !== PIECE ? 'wiki/' + left.piece : ''; },
    keep: function () { var o = {}; Object.keys(OPEN).forEach(function (k) { if (OPEN[k]) o[k] = true; }); return { open: o }; },
    restore: function (st) { var o = {}; if (st && st.open) Object.keys(st.open).forEach(function (k) { o[k] = true; }); BACK = o; }
  });

  return { special: special, parse: parse, page: page, VIEWS: VIEWS, MAIN_CHANGES: MAIN_CHANGES, SWIN: SWIN };
})();
