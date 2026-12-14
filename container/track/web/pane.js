/* pane.js: what the pane beside the Graph reads for what is selected (PANE), and a session's report saved as one page.
   The Graph asks PANE.html(id, ui) for the pane's content; ui is the place's ({open, key: 'pane:<id>', sel: true}: its
   folds, and names that select in place, CONTENT.go).

   What each selection reads:
     nothing, or "You"     the project's current report, read as its session's report; with a planning session, the
                           planning session's report (its page without one, while it has none)
     a session             its report: the one it wrote with the newest `reported` event, its others named as links
                           (selecting one reads it the same way); with none, its page without a report
     a helper              its name, kind, state and start, what it was asked, its last message, what it found and
                           checked, its helpers, the door "Open the full chat" (the action chat <helper>)
     a check's run         its check (kind, outcome, text, state) and the finding it checks, read from the run's row
     a registered job      its name, state, start, who registered it
     a report              its session's report, with that report
     any other piece       its card (CONTENT.card), with what the pane adds (more(): a question's findings, a
                           package's current report, packages, sessions and questions, a tag's pieces)
   A session's report: the quiet line (package, kind, state, day); "Waiting in the terminal" with its last message
   while it waits; the headline; the context; the report's body (its markdown, a figure placed where an image line
   names one the report or a bullet shows: CONTENT.reportBody); the report's own figures the body does not place; a
   planning session's packages, each with its current report's headline;
   the bullets under their questions (statement, standing, figures); "Not settled"; the questions it raised; the
   report's update lines (CONTENT.updateHTML, from their events); "Left with the session" (its minor findings) and its
   helpers, folded; the door to its record in the Sessions tab, its Open session button (SHELL.openButton, the
   Graph's action open, which hands it to SHELL.openSession), and "Save as a page".
   In the Graph's pane (ui.needs) the buttons of needs.js: Lower on a report's major bullets; Raise on a minor finding
   left with the session, of a helper, or of a question; a piece's card its own (a finding's Raise or Lower, a
   question's Close and Drop: the card's acts hook).

   The reads: a session's reports are the reports whose `recorded` event is of that session; of them, "its report" is
   the one whose latest `reported` event is the newest. A package's (or the project's) current report is the report
   there whose latest `reported` event is the newest (the service's rule). A planning session's packages are the
   packages it recorded. The questions it raised are the questions recorded in that session (not by the user); what was
   left with it, the minor findings recorded in it that are not withdrawn.

   Saved as a page: PANE.page(rid, figs) is the whole file's text, made without the network (a test reads it):
   the report as drawn with every fold open and no action or link of the page in it, its own small stylesheet, no
   script; each figure an image element whose address is a data address of its bytes (figs: {<hash>: {media, b64}},
   read beforehand through the figure read), a figure whose media type is not an image named in words. Every text is
   escaped, its markdown drawn as in the pane (headings, bold, italic, code, lists, tables; not links, images but
   those the report's body places, or HTML: CONTENT.para). PANE.fileName(rid) names the file. PANE.save(rid) reads the
   figures (the report's own and its bullets', which hold every figure its body can place; not those the record says are no
   image), makes the page and hands it to the browser's download; a figure that cannot be read saves nothing and says
   so under the button, and so does a report that is no longer in the record.
   chainOf(id) is the path line's chain: what holds a thing, top first, and the thing.
   For the Wiki's article of a report and of a finding: reportParts(rid, ui), a report's own parts as the pane draws
   them ({headline, context, text, figures, body, updates}: text is its markdown body, figures its own figures that
   text does not place, body its bullets and what is not settled; no part of the session's, no button); figure(f,
   ui), a piece's figures as the pane draws them, in the order they were added; figureCount(f), how many it draws.

   What needs the user: with ui.needs (the Graph's second drawing, needs.js), the pane asks it first for what it reads
   (the lists of the bar's doors, a decision), and a session's report and a package's card add what it gives (their
   open decisions, the "Needs you" section). Elsewhere (the Timeline's and the Table's cards, a saved page) none of it. */
var PANE = (function () {
  'use strict';
  var esc = CONTENT.esc, plain = CONTENT.plain, cap = CONTENT.cap, mark = CONTENT.mark, markOf = CONTENT.markOf;

  /* ---------- the reads ---------- */
  var R = { at: '', v: null };
  function idx() {   // worked out once per version of the record and number of events
    var at = DB.version() + '|' + DB.rows('event').length;
    if (R.at === at) return R.v;
    var last = Object.create(null), under = Object.create(null), current = Object.create(null), top = Object.create(null);
    DB.rows('event').forEach(function (e) {
      if (e.verb === 'recorded' && e.work_id) {
        var sid = e.session_id || e.actor_id;
        (under[sid] = under[sid] || []).push(e.work_id);
      }
      if (e.verb === 'reported' && e.work_id && DB.work(e.work_id)) {
        if (!last[e.work_id] || e.id > last[e.work_id]) last[e.work_id] = e.id;
        var sc = DB.work(e.work_id).scope_id || '';
        if (!top[sc] || e.id > top[sc]) { top[sc] = e.id; current[sc] = e.work_id; }
      }
    });
    R = { at: at, v: { last: last, under: under, current: current } };
    return R.v;
  }
  function byTime(ids) { return ids.slice().sort(function (a, b) { var x = DB.when(a), y = DB.when(b); return x < y ? -1 : x > y ? 1 : 0; }); }
  /* the pieces recorded in a session (of a type), in the order they were recorded */
  function madeUnder(sid, type) { return (idx().under[sid] || []).filter(function (id) { var p = DB.work(id); return p && (!type || p.type === type); }); }
  /* a session's reports, oldest `reported` first: the last is its report */
  function reportsOf(sid) {
    var last = idx().last;
    return madeUnder(sid, 'report').sort(function (a, b) { return (last[a] || 0) - (last[b] || 0); });
  }
  function reportOf(sid) { var rs = reportsOf(sid); return rs.length ? rs[rs.length - 1] : ''; }
  function currentReport(scope) { return idx().current[scope] || ''; }
  function sessionOfReport(rid) { var e = DB.rec(rid); return e ? e.session_id || e.actor_id : ''; }
  function bullets(rid) { return DB.targets(rid, 'includes').filter(function (f) { return DB.work(f); }); }
  function raisedQuestions(sid) { return byTime(madeUnder(sid, 'question').filter(function (q) { return DB.actor(q) !== DB.researcher(); })); }
  function leftWith(sid) { return byTime(madeUnder(sid, 'finding').filter(function (f) { return DB.level(f) !== 'major' && DB.state(f) !== 'withdrawn'; })); }
  function planned(sid) { return DB.madeBy(sid, 'scope').filter(function (p) { return DB.work(p).kind === 'package'; }); }
  function isPlanner(sid) { return planned(sid).length > 0; }
  /* what the pane reads with nothing selected: the project's current report; with a planning session, the planning
     session's (the latest planning session's page while none of them wrote one there) */
  function home() {
    var pr = currentReport(DB.root()), ps = DB.planners();
    if (pr && (!ps.length || isPlanner(sessionOfReport(pr)))) return { sid: sessionOfReport(pr), rid: pr };
    if (ps.length) return { sid: ps[ps.length - 1], rid: '' };
    return { sid: '', rid: '' };
  }

  /* ---------- the output: in the pane (links that select, folds that open) or on a saved page (plain, all open) ---------- */
  /* o = {ui, page, figs}: ui is the place; page: a saved page (ui.page is set: CONTENT draws folds open, names plain) */
  function nm(id, o, cls, text) { return CONTENT.go(id, o.ui, esc(text === undefined ? plain(DB.name(id)) : text), cls); }
  function ln(id, o, extra) { return '<div class="ln">' + mark(markOf(id)) + nm(id, o) + (extra || '') + '</div>'; }
  function txt(t, o, k, cls) { return CONTENT.text(t, o.ui, k, cls); }
  function fold(o, k, label, n, body) {   // a closed list that opens in place; on a saved page, open with its title
    if (o.page) return '<section class="fd on"><h3 class="fdt">' + esc(label) + (n === null ? '' : ' · ' + n) + '</h3><div class="fdb">' + body() + '</div></section>';
    var key = CONTENT.key(o.ui, k), on = CONTENT.isOpen(o.ui, key);
    return '<div class="fd' + (on ? ' on' : '') + '"><button type="button" class="fdh" data-a="tog" data-x="' + esc(key) + '" aria-expanded="' + on + '">' + esc(label) + (n === null ? '' : ' · ' + n) + '</button>' + (on ? '<div class="fdb">' + body() + '</div>' : '') + '</div>';
  }
  var IMAGE = /^image\/[!#$%&'*+.^_`|~0-9A-Za-z-]+$/;   // a media type of an image (type/subtype, as the service sends one)
  function notImage(name, cp, media) { return '<p class="nofig">Figure: ' + esc(name) + cp + ' (a file of type ' + esc(media) + ', not an image: it is not shown here)</p>'; }
  /* a piece's figures that hold bytes, in the order they were added */
  function figureRows(f) { return DB.figures(f).map(function (fg) { return DB.work(fg); }).filter(function (fr) { return fr && fr.blob_hash; }); }
  function figureHTML(f, o) { return figureRows(f).map(function (fr) { return oneFigure(fr, o); }).join(''); }   // every figure of a piece, in order
  /* a figure: an image element, its address the figure read (a data address on a saved page); cap, a caption a
     report's body wrote for it where it places it, said instead of its own name and caption */
  function oneFigure(fr, o, cap) {
    var name = plain(fr.name), cp = fr.data && fr.data.caption && plain(fr.data.caption) !== name ? ' · ' + esc(plain(fr.data.caption)) : '';
    var said = cap ? esc(cap) : esc(name) + cp;   // what its caption says
    var mt = fr.data && typeof fr.data.media_type === 'string' ? fr.data.media_type : '';
    if (mt && !IMAGE.test(mt)) return notImage(name, cp, mt);   // a file the record says is no image: named, in the pane and on a saved page (it is not read)
    if (!o.page) return '<figure class="fig fig-s"><img src="' + SHELL.figureSrc(fr.blob_hash) + '" alt="' + esc(name) + '" loading="lazy"><figcaption>' + said + '</figcaption></figure>';
    var b = o.figs[fr.blob_hash];
    if (!b) throw new Error('the figure "' + name + '" was not read');
    if (!IMAGE.test(b.media)) return notImage(name, cp, b.media);
    return '<figure class="fig"><img src="' + esc('data:' + b.media + ';base64,' + b.b64) + '" alt="' + esc(name) + '"><figcaption>' + said + '</figcaption></figure>';
  }
  function byQuestion(fs) { var order = [], by = {}; fs.forEach(function (f) { var q = DB.questionOf(f) || ''; if (!by[q]) { by[q] = []; order.push(q); } by[q].push(f); }); return { order: order, by: by }; }
  function quietLine(sid, scope, o) {
    var w = DB.worker(sid), bits = [];
    if (scope && DB.row(scope)) bits.push(nm(scope, o));
    bits.push(esc(w.kind)); bits.push(mark(markOf(sid)) + esc(w.state)); bits.push(esc(CONTENT.day(w.ended_at || w.started_at)));
    return '<div class="quiet">' + bits.join(' · ') + '</div>';
  }
  function helpersFold(sid, o) {
    var hs = DB.kids(sid).filter(function (k) { return DB.worker(k).mode === 'subagent'; }), js = DB.kids(sid).filter(function (k) { return DB.worker(k).mode === 'job'; }), h = '';
    if (hs.length) h += fold(o, 'subs', 'Helpers', hs.length, function () { return hs.map(function (k) { return ln(k, o, ' <span class="quiet">' + esc(DB.kind(k)) + '</span>'); }).join(''); });
    if (js.length) h += fold(o, 'runs', 'Runs and jobs', js.length, function () { return js.map(function (k) { return ln(k, o, ' <span class="quiet">' + esc(DB.kind(k)) + ' · ' + esc(DB.state(k)) + '</span>'); }).join(''); });
    return h;
  }
  function recordDoor(sid) { var a = CONTENT.sessionAddress(sid); return a ? '<a class="door" href="#' + esc(a) + '">Open the record</a>' : ''; }
  var SAVE = {};   // a report whose saving failed: what to say under its button
  /* a report that was no longer in the record when it was to be saved: said under the buttons while the pane reads
     what it read next ({at: that selection; null until the pane is read again}) */
  var GONE = null;
  function doors(sid, rid, o) {
    if (o.page) return '';
    var h = '<div class="doors">' + recordDoor(sid) + SHELL.openButton(sid, 'open', 'door') + (rid ? '<button type="button" class="door" data-a="save" data-x="' + esc(rid) + '">Save as a page</button>' : '') + '</div>';
    return h + (rid && SAVE[rid] ? '<p class="say">' + esc(SAVE[rid]) + '</p>' : '') + (GONE ? '<p class="say">Not saved: that report is no longer in the record.</p>' : '');
  }
  function bulletHTML(f, o) {
    return '<li><div class="stm">' + txt(DB.data(f).statement || DB.name(f), o, 'stm:' + f) + '</div> <span class="bm">' + CONTENT.go(f, o.ui, CONTENT.standingHTML(f), 'sd') + level(f, o, 'lower') + '</span>' + figureHTML(f, o) + '</li>';
  }
  /* a finding's Raise or Lower (which: the one this place offers), in the Graph's pane only (needs.js) */
  function level(f, o, which) { return o.ui && o.ui.needs && !o.page ? o.ui.needs.level(f, which, true) : ''; }

  /* ---------- a session's report ---------- */
  function reportHTML(sid, rid, o) {
    var w = DB.worker(sid), d = rid ? DB.data(rid) : {}, waiting = w.state === 'waiting' && w.last_message;
    if (!rid && !waiting) return noReportHTML(sid, o);
    var h = '<article class="rep">' + quietLine(sid, rid ? DB.work(rid).scope_id : w.scope_id, o);
    if (o.page) h += '<p class="who">' + esc(plain(DB.name(sid))) + '</p>';
    if (waiting) h += '<div class="wait"><div class="wl">' + mark('waiting') + 'Waiting in the terminal</div>' + txt(w.last_message, o, 'wait') + '</div>';
    if (rid) {
      var others = reportsOf(sid).filter(function (r) { return r !== rid; }).reverse();
      if (others.length && !o.page) h += '<div class="others"><span class="lb">Its other reports</span><span>' + others.map(function (r) { return nm(r, o, 'rn', plain(DB.name(DB.work(r).scope_id)) + ': ' + plain(DB.name(r))); }).join('') + '</span></div>';
      var own = ownParts(rid, o);
      h += own.headline + own.context + own.text + own.figures;
      var packs = planned(sid);
      if (packs.length) h += '<div class="pls">' + packs.map(function (p) {
        var cr = currentReport(p);
        return '<div class="pl">' + (cr ? nm(cr, o, 'pn', plain(DB.name(p))) + ' <span class="ph">' + esc(plain(DB.data(cr).headline || DB.name(cr))) + '</span>' : nm(p, o, 'pn') + ' <span class="ph quiet">no report yet</span>') + '</div>';
      }).join('') + '</div>';
      h += own.body;
    }
    h += needsIn(sid, o);
    var qs = raisedQuestions(sid);
    if (qs.length) h += '<section class="rs"><h3>Questions this raised</h3>' + qs.map(function (q) { return ln(q, o, ' <span class="quiet">' + esc(DB.state(q)) + '</span>'); }).join('') + '</section>';
    if (rid) h += own.updates;
    var left = leftWith(sid);
    h += '<div class="tail">';
    if (left.length) h += fold(o, 'left', 'Left with the session', left.length, function () {
      var b = byQuestion(left);
      return b.order.map(function (q) {
        return '<div class="lq">' + (q ? nm(q, o) : 'With no question') + '</div>' + b.by[q].map(function (f) {
          var st = DB.data(f).statement;   // its statement under its name, unless it says the same
          return '<div class="lf"><div class="lft">' + nm(f, o) + level(f, o, 'raise') + '</div>' + (st && plain(st) !== plain(DB.name(f)) ? '<div class="lfs">' + txt(st, o, 'lfs:' + f) + '</div>' : '') + '</div>';
        }).join('');
      }).join('');
    });
    h += helpersFold(sid, o);
    return h + doors(sid, rid, o) + '</div></article>';
  }
  /* A report's own parts, as the pane draws them: headline, context, body (its bullets under their questions, what is
     not settled), updates (its dated update lines). The rest of a session's report (where the
     session waits, a planning session's packages, its questions, what was left with it, the doors) is the session's. */
  function ownParts(rid, o) {
    var d = DB.data(rid), body = '', g = byQuestion(bullets(rid)), put = Object.create(null);
    var text = CONTENT.reportBody(rid, o.ui, 'body', '', function (fr, cap) { put[fr.id] = 1; return oneFigure(fr, o, cap); });
    var figs = figureRows(rid).filter(function (fr) { return !put[fr.id]; }).map(function (fr) { return oneFigure(fr, o); }).join('');
    g.order.forEach(function (q) { body += '<section class="rq"><h3>' + (q ? nm(q, o) : 'With no question') + '</h3><ul class="bl">' + g.by[q].map(function (f) { return bulletHTML(f, o); }).join('') + '</ul></section>'; });
    if (d.unsure) body += '<section class="rs"><h3>Not settled</h3>' + txt(d.unsure, o, 'unsure') + '</section>';
    var ups = DB.eventsOf(rid).filter(function (e) { return e.verb === 'updated'; });
    return { headline: '<h1>' + esc(plain(d.headline || DB.name(rid))) + '</h1>', context: txt(d.context, o, 'ctx', 'lead'), text: text, figures: figs, body: body,
      updates: ups.length ? '<section class="rs"><h3>Updates</h3><ul class="upd">' + ups.map(function (e) { return '<li>' + CONTENT.updateHTML(e, o.ui) + '</li>'; }).join('') + '</ul></section>' : '' };
  }
  /* a session that wrote no report: its state, what it was asked, its last message, where it worked, what it recorded */
  function noReportHTML(sid, o) {
    var w = DB.worker(sid), h = '<article class="rep norep">' + quietLine(sid, '', o) + '<h2>' + esc(plain(DB.name(sid))) + '</h2><p class="nrl">This session wrote no report.</p>';
    var took = DB.took(sid).filter(function (s) { return DB.row(s); });
    if (took.length) h += '<div class="srow"><span class="lb">Worked on</span><span>' + took.map(function (s) { return nm(s, o, 'rn'); }).join('') + '</span></div>';
    if (w.brief) h += '<h3>It was asked</h3>' + txt(w.brief, o, 'brief');
    if (w.last_message) h += '<h3>Its last message</h3>' + txt(w.last_message, o, 'last');
    var packs = planned(sid);
    if (packs.length) h += '<section class="rs"><h3>Packages</h3>' + packs.map(function (p) { return ln(p, o); }).join('') + '</section>';
    var fs = madeUnder(sid, 'finding'), g = byQuestion(fs);
    if (fs.length) h += '<section class="rs"><h3>Findings recorded · ' + fs.length + '</h3>' + g.order.map(function (q) {
      return (q ? '<div class="lq">' + nm(q, o) + '</div>' : '') + g.by[q].map(function (f) { return '<div class="lf"><div class="lft">' + nm(f, o) + ' ' + CONTENT.standingHTML(f) + '</div></div>'; }).join('');
    }).join('') + '</section>';
    h += needsIn(sid, o);
    var ns = madeUnder(sid, 'note');
    h += '<div class="tail">';
    if (ns.length) h += fold(o, 'notes', 'Notes recorded', ns.length, function () { return ns.map(function (x) { return ln(x, o, ' <span class="quiet">' + esc(DB.kind(x)) + ' · ' + esc(CONTENT.day(DB.when(x))) + '</span>'); }).join(''); });
    h += helpersFold(sid, o);
    return h + doors(sid, '', o) + '</div></article>';
  }

  /* what a session's report adds of what needs the user (its open decisions), in the Graph's pane */
  function needsIn(sid, o) { return o.ui && o.ui.needs && !o.page ? o.ui.needs.inReport(sid, o.ui) : ''; }

  /* ---------- a helper, a check's run, a registered job ---------- */
  function startLine(id) { var w = DB.worker(id); return esc(w.kind) + ' · ' + mark(markOf(id)) + esc(w.state) + ' · ' + esc(CONTENT.day(w.started_at) + ', ' + CONTENT.hm(w.started_at)); }
  function helperHTML(id, o) {
    var w = DB.worker(id), fs = DB.madeBy(id, 'finding'), cs = DB.madeBy(id, 'check'), ks = DB.kids(id);
    var h = '<article class="card wk"><h2>' + esc(plain(DB.name(id))) + '</h2><div class="quiet">' + startLine(id) + '</div>';
    if (w.parent_id && DB.worker(w.parent_id)) h += '<div class="rel"><span class="lb">Launched by</span><span>' + CONTENT.whoHTML(w.parent_id, o.ui) + '</span></div>';
    if (w.brief) h += '<h3>It was asked</h3>' + txt(w.brief, o, 'brief');
    if (w.last_message) h += '<h3>Its last message</h3>' + txt(w.last_message, o, 'last');
    if (fs.length) h += '<h3>Findings</h3>' + fs.map(function (f) { return '<div class="lf"><div class="lft">' + mark(markOf(f)) + nm(f, o) + ' <span class="quiet">' + esc(DB.state(f) === 'withdrawn' ? 'withdrawn' : DB.level(f)) + '</span>' + level(f, o, 'raise') + '</div></div>'; }).join('');
    if (cs.length) h += '<h3>Checked</h3>' + cs.map(function (c) { var t = DB.targets(c, 'checks')[0]; return t && DB.row(t) ? ln(t, o, ' <span class="quiet">' + mark(markOf(c)) + esc(DB.data(c).outcome || DB.state(c)) + '</span>') : ''; }).join('');
    if (ks.length) h += '<h3>Its helpers</h3>' + ks.map(function (k) { return ln(k, o, ' <span class="quiet">' + esc(DB.kind(k)) + '</span>'); }).join('');
    return h + '<div class="doors"><button type="button" class="door" data-a="chat" data-x="' + esc(id) + '">Open the full chat</button></div></article>';
  }
  function runHTML(id, o) {
    var w = DB.worker(id), d = w.data || {}, c = d.check && DB.work(d.check) ? d.check : '', f = d.finding && DB.work(d.finding) ? d.finding : '';
    var h = '<article class="card wk"><h2>' + esc(plain(DB.name(id))) + '</h2><div class="quiet">' + startLine(id) + (w.ended_at ? ' – ' + esc(CONTENT.hm(w.ended_at)) : '') + '</div>';
    if (w.parent_id && DB.worker(w.parent_id)) h += '<div class="rel"><span class="lb">Raised by</span><span>' + CONTENT.whoHTML(w.parent_id, o.ui) + '</span></div>';
    if (c) {
      var cd = DB.data(c);
      h += '<h3>Its check</h3><div class="ckr"><div class="ckh">' + mark(markOf(c)) + '<b>' + nm(c, o, '', DB.kind(c)) + '</b> ' + esc(cd.outcome || 'no outcome yet') + ' · ' + esc(DB.state(c)) + '</div>' + (cd.body ? txt(cd.body, o, 'body') : '') + '</div>';
    }
    if (f) h += '<h3>The finding it checks</h3><div class="lf"><div class="lft">' + nm(f, o) + ' ' + CONTENT.standingHTML(f) + '</div></div>';
    return h + '<p class="nrl">A check’s run is a command the service ran: it was asked nothing in words, sent no message and has no chat.</p></article>';
  }
  function jobHTML(id, o) {
    var w = DB.worker(id);
    var h = '<article class="card wk"><h2>' + esc(plain(DB.name(id))) + '</h2><div class="quiet">' + startLine(id) + (w.ended_at ? ' – ' + esc(CONTENT.hm(w.ended_at)) : '') + '</div>';
    if (w.parent_id && DB.worker(w.parent_id)) h += '<div class="rel"><span class="lb">Registered by</span><span>' + CONTENT.whoHTML(w.parent_id, o.ui) + '</span></div>';
    return h + '<p class="nrl">A registered job is a command: it has no chat.</p></article>';
  }

  /* ---------- what the pane adds to a piece's card ---------- */
  function more(id, ui) {
    var o = { ui: ui }, t = DB.type(id), h = '';
    if (t === 'question') {
      var ma = DB.findingsOf(id, 'major'), mi = DB.findingsOf(id, 'minor');
      if (ma.length) h += '<h3>Findings</h3><ul class="bl">' + ma.map(function (f) { return '<li><div class="stm">' + txt(DB.data(f).statement || DB.name(f), o, 'stm:' + f) + '</div> <span class="bm">' + CONTENT.go(f, ui, CONTENT.standingHTML(f), 'sd') + '</span></li>'; }).join('') + '</ul>';
      if (mi.length) h += fold(o, 'minor', 'Minor', mi.length, function () { return mi.map(function (f) { return ln(f, o, DB.state(f) === 'withdrawn' ? ' <span class="quiet">withdrawn</span>' : level(f, o, 'raise')); }).join(''); });
    } else if (t === 'scope') {
      var cr = currentReport(id), ks = DB.childScopes(id), ss = DB.workersIn(id).filter(function (x) { return DB.worker(x).mode === 'session'; }), qs = DB.questionsOf(id);
      if (ui && ui.needs) h += ui.needs.inScope(id, ui);
      if (cr) h += '<h3>Its current report</h3>' + nm(cr, o, 'crh', plain(DB.data(cr).headline || DB.name(cr)));
      if (ks.length) h += '<h3>Packages</h3>' + ks.map(function (x) { return ln(x, o); }).join('');
      if (ss.length) h += '<h3>Sessions</h3>' + ss.map(function (x) { return ln(x, o, ' <span class="quiet">' + esc(CONTENT.day(DB.when(x))) + '</span>'); }).join('');
      if (qs.length) h += '<h3>Questions</h3>' + qs.map(function (q) { return ln(q, o, ' <span class="quiet">' + esc(DB.state(q)) + '</span>'); }).join('');
    } else if (t === 'tag') {
      var on = DB.sources(id, 'tagged').filter(function (x) { return DB.row(x); });
      if (on.length) h += '<h3>Carried by</h3>' + on.map(function (x) { return ln(x, o); }).join('');
    }
    return h;
  }

  /* ---------- the dispatch ---------- */
  function html(id, ui) {
    var o = { ui: ui }, at = id || '';
    if (GONE) { if (GONE.at === null) GONE.at = at; else if (GONE.at !== at) GONE = null; }
    var nh = ui && ui.needs ? ui.needs.pane(id, ui) : '';
    if (nh) return nh;
    if (!id || id === DB.researcher()) {
      var hm = home();
      if (hm.sid) return reportHTML(hm.sid, hm.rid || reportOf(hm.sid), o);
      return DB.root() ? CONTENT.card(DB.root(), withMore(ui)) : '';
    }
    var w = DB.worker(id);
    if (w) {
      if (w.mode === 'session') return reportHTML(id, reportOf(id), o);
      if (w.mode === 'subagent') return helperHTML(id, o);
      if (w.mode === 'job') return w.data && w.data.check ? runHTML(id, o) : jobHTML(id, o);
      return '<article class="card wk"><h2>' + esc(plain(DB.name(id))) + '</h2><p class="nrl">This page does not know workers of the mode “' + esc(w.mode) + '”, so it cannot read this one.</p></article>';
    }
    if (DB.type(id) === 'report') { var s = sessionOfReport(id); if (DB.worker(s)) return reportHTML(s, id, o); }
    return CONTENT.card(id, withMore(ui));
  }
  function withMore(ui) { var u = {}; for (var k in ui) u[k] = ui[k]; u.more = more; if (ui && ui.needs) u.acts = ui.needs.acts; return u; }

  /* ---------- the path line: what holds a thing, top first, and the thing ---------- */
  function scopeChain(sc) { var out = [], n = {}; while (sc && sc !== DB.root() && DB.work(sc) && !n[sc]) { n[sc] = 1; out.unshift(sc); sc = DB.work(sc).scope_id; } return out; }
  function chainOf(id) {
    if (!id || !DB.row(id)) return [];
    if (DB.isWorker(id)) {
      var ws = [id], p = DB.worker(id).parent_id, n = {};
      while (p && p !== DB.researcher() && DB.worker(p) && !n[p]) { n[p] = 1; ws.unshift(p); p = DB.worker(p).parent_id; }
      return scopeChain(DB.worker(ws[0]).scope_id).concat(ws);
    }
    var w = DB.work(id);
    if (w.type === 'scope') return id === DB.root() ? [id] : scopeChain(id);
    var f = w.type === 'check' ? DB.targets(id, 'checks').filter(function (t) { return DB.work(t); })[0] || '' : '';
    var holder = f ? DB.work(f) : w, q = holder.question_id && holder.question_id !== id ? holder.question_id : '';
    return scopeChain(q ? DB.work(q).scope_id : holder.scope_id).concat(q ? [q] : [], f ? [f] : [], [id]);
  }

  /* ---------- the report saved as a page ---------- */
  /* its own stylesheet: light, plain, readable printed; it loads nothing. A text's markdown (CONTENT.para: headings,
     lists, code, tables, a figure its body places, each of class md) is drawn here as in the pane, its headings below
     the report's own. */
  var PAGE_CSS = 'body{margin:0;background:#fff;color:#1d1f22;font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}' +
    'main{max-width:46em;margin:0 auto;padding:28px 22px 48px}' +
    '.quiet{color:#5e6166;font-size:13px}.who{color:#5e6166;margin:2px 0 0}' +
    'h1{font-size:23px;line-height:1.3;margin:10px 0 12px}h2{font-size:19px;margin:6px 0}' +
    'h3{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:#5e6166;margin:20px 0 6px}' +
    '.rq h3{font-size:15px;text-transform:none;letter-spacing:0;color:#1d1f22}' +
    'p{margin:0 0 10px;white-space:pre-wrap}.lead{font-size:16px}' +
    'ul{margin:2px 0 6px;padding-left:20px}li{margin:0 0 12px}.bm{font-size:13px;color:#5e6166;white-space:nowrap}' +
    '.stm,.stm p{display:inline;margin:0}.stm p+p{display:block;margin-top:6px}' +
    '.st-objected{color:#7d3cb5}.mk{vertical-align:-1px;margin-right:4px}' +
    '.m-fill{fill:currentColor}.m-ring{fill:none;stroke:currentColor;stroke-width:1.4}.m-line{fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}.m-bold{stroke-width:2}' +
    '.wait{border-left:3px solid #8a8d92;background:#f3f3f1;padding:8px 12px;margin:6px 0 14px}.wl{font-size:13px;font-weight:600;color:#5e6166}' +
    '.pls{border-top:1px solid #deded9;margin:12px 0}.pl{padding:7px 0;border-bottom:1px solid #deded9}.pn{font-weight:650}.ph{display:block}' +
    '.fig{margin:8px 0 4px;break-inside:avoid}.fig img{display:block;max-width:100%;max-height:520px;border:1px solid #deded9}.fig figcaption{font-size:13px;color:#5e6166;margin-top:4px}' +
    '.nofig{font-size:13px;color:#5e6166;font-style:italic}.ref{background:#f3f3f1;border:1px solid #deded9;border-radius:3px;padding:0 3px}' +
    '.tail{margin-top:22px;border-top:1px solid #deded9;padding-top:4px}.lq{font-size:13px;color:#5e6166;margin:10px 0 2px}.lf{padding:3px 0}.lfs{color:#3d4044;font-size:14px}' +
    '.ln{padding:1px 0}.upd .ut{color:#5e6166;font-size:13px}.saved{margin-top:28px;font-size:12px;color:#8a8d92}' +
    'h4.md,h5.md,h6.md{font-weight:650;line-height:1.35;margin:14px 0 4px;text-transform:none;letter-spacing:0;color:#1d1f22}h4.md{font-size:16px}h5.md{font-size:15px}h6.md{font-size:15px;color:#5e6166}' +
    'ul.md,ol.md{margin:0 0 10px;padding-left:22px}.md li{margin:2px 0}.md li>ul.md,.md li>ol.md{margin:2px 0}.md li>p{margin:4px 0}' +
    'code.md{background:#f3f3f1;border:1px solid #deded9;border-radius:3px;padding:0 3px;font:13px ui-monospace,Menlo,Consolas,monospace}' +
    'pre.md{margin:0 0 10px;padding:8px 11px;background:#f3f3f1;border:1px solid #deded9;border-radius:5px;font:13px/1.45 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere}pre.md code{font:inherit}' +
    '.md.tbl{overflow-x:auto;margin:0 0 10px}table.md{border-collapse:collapse;font-size:14px}table.md th,table.md td{border:1px solid #c9c9c3;padding:3px 9px;text-align:left;vertical-align:top}table.md th{background:#f3f3f1;font-weight:650}table.md .ac{text-align:center}table.md .ar{text-align:right}' +
    '.mdfig{margin:8px 0 12px}' +
    '@media print{main{max-width:none;padding:0}a{color:inherit}}';
  function page(rid, figs) {
    var sid = sessionOfReport(rid);
    if (!DB.work(rid) || !DB.worker(sid)) throw new Error('no report of a session to save');
    var o = { ui: { page: true, key: 'page:' + rid }, page: true, figs: figs || {} }, title = plain(DB.data(rid).headline || DB.name(rid));
    return '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n' +
      '<title>' + esc(title) + '</title>\n<style>' + PAGE_CSS + '</style>\n</head>\n<body>\n<main>\n' + reportHTML(sid, rid, o) +
      '\n<p class="saved">Saved from the Research tab, ' + esc(CONTENT.dayLong(new Date())) + '.</p>\n</main>\n</body>\n</html>\n';
  }
  /* the file's name: the package's (or the project's) name and the day of the report's latest `reported` event,
     reduced to letters, digits and dashes */
  function fileName(rid) {
    var e = idx().last[rid], ev = e ? DB.rows('event').filter(function (x) { return x.id === e; })[0] : null, sc = DB.work(rid).scope_id;
    var nmx = String(plain(DB.name(sc && DB.row(sc) ? sc : DB.root())) || '').normalize('NFKD').replace(/[̀-ͯ]/g, '');
    var stem = (nmx + ' ' + CONTENT.dayKey(ev ? ev.at : DB.when(rid))).replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-+|-+$/g, '');
    return stem + '.html';
  }
  /* the figures of a report and of its bullets (every figure its body can place, CONTENT.bodyFigures): {hash: name} */
  function figuresOf(rid) {
    var out = {};
    [rid].concat(bullets(rid)).forEach(function (f) {
      figureRows(f).forEach(function (fr) {
        var mt = fr.data && typeof fr.data.media_type === 'string' ? fr.data.media_type : '';
        if (!(mt && !IMAGE.test(mt))) out[fr.blob_hash] = plain(fr.name);   // a file the record says is no image is named in words, not read
      });
    });
    return out;
  }
  /* bytes as base64, in slices: String.fromCharCode.apply passes every byte of a slice as one argument of one call,
     and the engine limits the number of arguments of a call (about 65,000 in some, a stack overflow past it), so a
     whole figure in one call fails. SLICE (32,768 bytes) stays well under that limit in every engine; half of it makes
     twice the calls and strings joined, for nothing measurable on a figure; ten times it passes the limit in some
     engines, and the save fails there. */
  function b64(buf) {
    var u = new Uint8Array(buf), s = '', SLICE = 32768;
    for (var i = 0; i < u.length; i += SLICE) s += String.fromCharCode.apply(null, u.subarray(i, i + SLICE));
    return btoa(s);
  }
  /* A figure's bytes for the saved page: the figure read; in an offline copy, the copy's own data address, taken
     apart into its media type and base64 (the copy holds every figure it draws, as data:<type>;base64,<bytes>). */
  var DATA_ADDRESS = /^data:([^;,]+);base64,(.*)$/;
  function readFigure(hash, name) {
    if (SHELL.offline()) {
      var m = DATA_ADDRESS.exec(SHELL.figureData(hash));
      return m ? Promise.resolve({ media: m[1], b64: m[2] }) : Promise.reject(new Error('the figure "' + name + '" is not in this offline copy'));
    }
    return fetch('api/figure/' + encodeURIComponent(hash), { cache: 'no-store' }).then(function (r) {
      if (r.status !== 200) throw new Error('the figure "' + name + '" could not be read (the service answered ' + r.status + ')');
      var media = (r.headers.get('Content-Type') || '').split(';')[0].trim();
      return r.arrayBuffer().then(function (buf) { return { media: media, b64: b64(buf) }; });
    }, function () { throw new Error('the figure "' + name + '" could not be read: the tracking service does not answer'); });
  }
  function save(rid) {
    if (!DB.work(rid)) { GONE = { at: null }; SHELL.draw(); return; }
    GONE = null;
    var want = figuresOf(rid), hashes = Object.keys(want), figs = {};
    delete SAVE[rid];
    Promise.all(hashes.map(function (hsh) { return readFigure(hsh, want[hsh]).then(function (b) { figs[hsh] = b; }); })).then(function () {
      var blob = new Blob([page(rid, figs)], { type: 'text/html;charset=utf-8' }), url = URL.createObjectURL(blob), a = document.createElement('a');
      a.href = url; a.download = fileName(rid); a.style.display = 'none';
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      window.setTimeout(function () { URL.revokeObjectURL(url); }, 0);
      SHELL.draw();
    }).catch(function (e) { SAVE[rid] = 'Not saved: ' + String(e && e.message || e) + '.'; SHELL.draw(); });
  }

  return { html: html, more: more, chainOf: chainOf, page: page, fileName: fileName, save: save,
    reportParts: function (rid, ui) { return ownParts(rid, { ui: ui }); }, figure: function (f, ui) { return figureHTML(f, { ui: ui }); },
    figureCount: function (f) { return figureRows(f).length; },
    reportsOf: reportsOf, reportOf: reportOf, currentReport: currentReport, sessionOfReport: sessionOfReport, bullets: bullets,
    raisedQuestions: raisedQuestions, leftWith: leftWith, home: home };
})();
