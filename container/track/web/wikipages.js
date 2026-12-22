/* wikipages.js: the Wiki's pages of a piece of the record (WPAGES), as HTML strings: its article, its Discussion, its
   History and What links here. The frame around them, the addresses and the other pages are wiki.js's.

   The Wiki is the one place a piece is read, and the buttons that act on a piece are on its page. The shared parts it
   draws (a mark, a name, a decision's options, a report's own parts) get the Wiki's ui, UI = {whole: true, needs:
   NEEDS}: never a saved page's plain names (page). So with CONTENT.go a name is a link to where its thing lives (a
   piece's article, a session's record in Sessions, a check's or a figure's finding), with its card on pointing; every
   text is whole (no fold, no "Show all"); a text's handles are its pieces' names, as links (CONTENT.names). No text,
   title or label holds an id or a handle: ids are only in addresses. The buttons (needs.js, each hidden while
   SHELL.live() is false: the project stopped, an offline copy): a finding's Raise or Lower and a question's Close and
   Drop under its opening text (NEEDS.acts); Raise on a question's minor findings (on its page and in its section on
   its package's) and Lower on a report's major findings (NEEDS.level); Choose under each option of an open decision,
   on its page and under "Where it stands" on its package's (or the project's) page (CONTENT.optionsHTML with
   ui.needs). A report's page has "Save as a page" (wk-save <report>, PANE.save; an offline copy saves one too). Its
   actions: wk-more <window> (a long list shows more), wk-sec <section> (the contents list, a package's list of
   questions and a text's link to a section scroll to it; the address stays and nothing is drawn again), wk-save, and
   the buttons' n-... (NEEDS.act). A click on a figure expands it over the page (CONTENT.expandable; wk-fig, wiki.js).

   A page is put together from the record's fields, in the mock's form: the title (title(id): a report's headline,
   any other piece's name), a line under it saying what the piece is and where it sits, the box of facts, the opening
   text, the sections. Every state a page shows is a badge (CONTENT.badge), drawn from the record at each draw, so a
   finding objected to since shows "objected" wherever it is named that way; every figure is at reading width and
   numbered on its page, every table with a caption too (CONTENT.finishPage, run by the frame on the whole page).

     article(id)          per type:
                          a finding: its name as the title; under it, when the service replaced its text and the title
                            was given before that, a line that says so (replacedLine); its statement as the opening
                            (unless the name says the same); Raise or Lower; what it covers and what may limit it;
                            its figures, images only; the box (standing, question, package, recorded by, when, level);
                            Attached files (the other files it shows: name, path, a download when the record keeps the
                            bytes: attachedOf, attached); How it was
                            checked (each check: its kind, how it ended in words, its badge, its text; a re-run's the end of
                            what it printed); What it rests on (findings with their badges, sources with their file to
                            download); the command that runs it again; Where it is used (the reports that list it, newest first; what rests on it); what
                            contradicts it and what it led to
                          a question: its text; Close and Drop; its figures; the box (state, package, what was expected
                            before looking, findings); What answers it (answersHTML: each major finding not withdrawn as
                            a paragraph ending in its badge, an objected one's objection under it, the reason under
                            one kept over objection, its figures; the minor ones listed, each with Raise; the
                            withdrawn ones named)
                          a package or the project: About (its charter, its markdown drawn; its questions, each with its
                            badge, its findings' badges and a link to its section); its packages (the project's); Where it
                            stands (each major finding not withdrawn, its name and first sentence with its badge; the open
                            decisions with their options and Choose); a section per question (as on the question's page);
                            its sources (with their files) and definitions; its reports, newest first; the decisions
                            made; its notes; its files. No contents list: About is one.
                          a report: under its title who wrote it (its session, a link to its chat), on which package and
                            when; its body (the page's syntax, its headings the page's: CONTENT.reportBody) or, with
                            none, its context; what is not settled; the findings it lists under their questions, each with
                            its badge and Lower; its own figures its body did not place; its update lines; Save as a page.
                            No contents list.
                          a report, a package or the project with an editor's page (CONTENT.editorPage): its title, the
                            line under it and the box as above, the editor's lines (edNotes), the editor's text with its
                            sections as the page's and a contents list; then a report's own parts under "Source report",
                            closed until opened (win.open('src')); a package's or the project's open decisions with Choose,
                            its packages when the text does not link them all, and its lists from sources to files
                          a decision, a check, a note, a reference, a file, a tag (any other type: as a note): their
                            content as before, with the line under the title and badges for states
     discussion(id)       a finding's checks, then the notes linked with the piece by "led to" (either way) and the
                          notes it rests on; "Nothing here." when there is none
     version(id, n)       a version of a piece's editor's page (event n), read from History: what it is, what changed since,
                          what the check found then, its text with its sections
     history(id)          a page's versions first when it has an editor's page (each with when, who, its report and a link
                          to read it); then its actions, newest first (CONTENT.actions, the Timeline's lines), CHANGES_WIN at a time:
                          when, who, what was done (CONTENT.actionHTML, the piece's name left out); a changed text before and after with the changed words marked, a changed
                          state, level, mark or outcome old → new
     links(id)            the pieces that link to it, by relation in the words read from its side (DB.readsBack), then
                          the pieces whose texts name it by its handle
     counts(id)           {discussion, history, links}: the numbers on its page tabs
     categories(id)       its categories, [{key, label}]: by type; a finding's level and standing; a note's kind; a
                          file's kind; its package. A key is its group and the record's own words or id
                          ("notekind:a reading"): the category pages' addresses encode it.
     whatIs(id)           what a piece is, in words ("major finding", "check, re-run")
     last(id)             the time of its newest event ('' when none)
     canShow(id)          whether Explore can show it (EXPLORE.canShow)
     wdiff(before, after) the word diff of two texts: [before, after] as HTML, the words only one side has marked
                          (del, ins); each word escaped, its handles as names, after the diff
     txt(t)               a text of the record whole, its markdown and the page's syntax drawn (CONTENT.para with the
                          Wiki's ui), its handles as names
     line(t)              a line drawn plain: a one-line text shows its markdown as written
     title(id), badge(id) a page's title; a piece's badge, a link to it
     firstSentence(t), asks(id), named(f), alive(ids)
                          a text's first sentence (of its first paragraph, its lines joined); what a package asks, as
                          one line (the first sentence of its charter's first paragraph that is not a heading or a
                          list, else its first line that is not a heading, else its first question); a finding in a list (its name, and its first
                          sentence when that says more); the findings of a list that are not withdrawn
     reportsNewest(scope), reportedAt(r)
                          the reports of a scope (every report with ''), newest first by their latest report; the time
                          of a report's latest report
     kept(k, fn)          what fn() gives, kept while the number of events is the same (the other pages' indexes)
     more(key, words, note) a window's button (wk-more <key>) with a quiet note beside it
   win: a window's state is given by the frame, {n(key, step) -> how many items it shows; step, when given, is how many
   it shows first and each press adds (LIST_WIN otherwise); open(key) -> whether the reader opened that part of the
   page (wk-open <key>: 'src', "Source report"; 'probs', what the check found)}. */
var WPAGES = (function () {
  'use strict';
  var C = CONTENT, esc = C.esc, plain = C.plain, cap = C.cap;
  var UI = { whole: true, needs: NEEDS };
  /* A contents list when an article has three sections or more: the mock's value. With two, the sections are on the
     first screen; with three, the last starts below it. */
  var TOC_AT = 3;
  /* The most items a list of an article, a Discussion or What links here shows before "Show more", and how many more
     it adds. A tag carried by thousands of pieces, a package of thousands of files, a piece named in hundreds of texts:
     drawing them all would format thousands of lines at every draw of the page. A hundred lines is about four
     screens, long enough that most lists of a real record show whole (the pi and Claude Code records hold lists of
     under fifty); at ten (one screen) a question's findings would already need a press; at a thousand a package of
     files takes some 100 ms to draw. */
  var LIST_WIN = 100;
  /* The word diff fills a table of (words before) x (words after) numbers: its time and memory grow with that
     product. 250,000 cells (two texts of 500 words each) are about 1 MB and a few milliseconds; a History with
     twenty such changes still draws in about a tenth of a second. At ten times (2.5 million cells, 10 MB per change)
     a long text's History would stall the page; at half, texts of some 350 words would lose their marks. A change
     above it shows the text before and after whole, without marks. */
  var DIFF_MAX_CELLS = 250000;
  /* The most lines of changes Recent changes and a piece's History show before "Show earlier changes", and how many
     more it adds: the mock's value for Recent changes. A History line may hold a text before and after with its words
     marked, so a piece amended hundreds of times would draw hundreds of diffs at once; a hundred lines is about four
     screens of plain lines, and some 100 ms of a long text's diffs at the word diff's limit. At ten the latest day's
     changes of a busy session would already need presses; at a thousand Recent changes formats a thousand lines at
     every draw of the page. */
  var CHANGES_WIN = 100;

  /* ---------- indexes: built when a page that needs them is drawn, kept while the number of events is the same ---------- */
  var IX = { n: -1 };
  function ix() { var n = DB.rows('event').length; if (IX.n !== n) IX = { n: n }; return IX; }
  /* what fn() gives, kept under k while the number of events is the same */
  function kept(k, fn) { var x = ix(); if (x['k:' + k] === undefined) x['k:' + k] = fn(); return x['k:' + k]; }
  function byTime(ids) { return ids.slice().sort(function (a, b) { var x = DB.when(a), y = DB.when(b); return x < y ? -1 : x > y ? 1 : a < b ? -1 : a > b ? 1 : 0; }); }
  /* the pieces of a scope, by type, in the order they were recorded */
  function inScope(scope, type) {
    var x = ix();
    if (!x.scope) {
      var by = Object.create(null);
      DB.rows('work').forEach(function (p) { if (p.scope_id && p.id !== p.scope_id) { var s = by[p.scope_id] = by[p.scope_id] || Object.create(null); (s[p.type] = s[p.type] || []).push(p.id); } });
      Object.keys(by).forEach(function (s) { Object.keys(by[s]).forEach(function (t) { by[s][t] = byTime(by[s][t]); }); });
      x.scope = by;
    }
    return (x.scope[scope] && x.scope[scope][type]) || [];
  }
  /* the pieces whose texts (name and every text of its data) name a piece by its handle: {piece: [pieces naming it]} */
  function texts(v, out) {
    if (typeof v === 'string') out.push(v);
    else if (Array.isArray(v)) v.forEach(function (u) { texts(u, out); });
    else if (v && typeof v === 'object') Object.keys(v).forEach(function (k) { texts(v[k], out); });
    return out;
  }
  function namedIn(id) {
    var x = ix();
    if (!x.named) {
      var inn = Object.create(null);
      DB.rows('work').forEach(function (p) {
        var seen = Object.create(null);
        texts([p.name, p.data], []).forEach(function (t) {
          (String(t).match(C.HANDLE) || []).forEach(function (h) {
            var q = DB.byHandle(h); if (!q || q.id === p.id || seen[q.id]) return;
            seen[q.id] = 1; (inn[q.id] = inn[q.id] || []).push(p.id);
          });
        });
      });
      x.named = inn;
    }
    return x.named[id] || [];
  }
  /* a piece's actions, oldest first */
  function acts(id) { var x = ix(); x.acts = x.acts || Object.create(null); return x.acts[id] || (x.acts[id] = C.actions(DB.eventsOf(id))); }
  function last(id) { var es = DB.eventsOf(id); return es.length ? es[es.length - 1].at : ''; }

  /* ---------- words ---------- */
  var TYPEWORDS = { scope: 'Project and packages', question: 'Questions', finding: 'Findings', check: 'Checks', decision: 'Decisions', report: 'Reports',
    note: 'Notes', reference: 'References', file: 'Files', tag: 'Tags' };
  function typeWords(t) { return TYPEWORDS[t] || cap(C.plural(t)); }
  function whatIs(id) {
    var p = DB.work(id); if (!p) return DB.isWorker(id) ? DB.kind(id) : '';
    if (p.type === 'scope') return p.kind;
    if (p.type === 'finding') return (DB.level(id) || 'unranked') + ' finding';
    return p.type + (p.kind && p.kind !== p.type ? ', ' + p.kind : '');
  }
  function categories(id) {
    var p = DB.work(id); if (!p) return [];
    var out = [{ key: 'type:' + p.type, label: typeWords(p.type) }];
    if (p.type === 'finding') {
      var lv = DB.level(id) || 'none', st = DB.standing(id);
      out.push({ key: 'level:' + lv, label: lv === 'none' ? 'Findings with no level' : cap(lv) + ' findings' });
      if (st) out.push({ key: 'standing:' + st, label: 'Findings: ' + st });
    }
    if (p.type === 'note') out.push({ key: 'notekind:' + p.kind, label: 'Notes: ' + p.kind });
    if (p.type === 'file') out.push({ key: 'filekind:' + p.kind, label: 'Files: ' + p.kind });
    if (p.scope_id && p.scope_id !== id && DB.work(p.scope_id)) out.push({ key: 'pkg:' + p.scope_id, label: plain(DB.name(p.scope_id)) });
    return out;
  }

  /* ---------- small pieces ---------- */
  function link(id, inner) { return C.go(id, UI, inner === undefined ? esc(plain(DB.name(id))) : inner); }
  function who(wid) { return wid && DB.row(wid) ? C.whoHTML(wid, UI) : 'not recorded'; }
  function whoWhen(wid, at) { return who(wid) + (at ? ', ' + esc(C.when(at)) : ''); }
  function md(t, cls) { return C.names(C.para(t, cls, { ui: UI }), false, UI); }   // a text's markdown and the page's syntax, its handles as names
  function txt(t) { return '<div class="wtext">' + md(t) + '</div>'; }
  function line(t) { return '<div class="wtext">' + (str(t).trim() ? C.names('<p>' + esc(t) + '</p>', false, UI) : '') + '</div>'; }
  function lack(words) { return '<p class="lack">' + esc(words) + '</p>'; }
  function q(h) { return '<span class="q">' + h + '</span>'; }
  function str(v) { return typeof v === 'string' ? v : ''; }
  function badge(id) { return C.badge(id, UI); }
  /* a subtitle under the page's title: what the piece is and where it sits */
  function subline(h) { return '<div class="wsub">' + h + '</div>'; }
  function where(id) {   // "in the package <name>" / "under “<question>”"
    var qid = DB.questionOf(id), s = DB.scopeOf(id);
    if (qid && qid !== id && DB.work(qid)) return ' under “' + link(qid) + '”';
    return s && s !== id && DB.work(s) ? ' in ' + (s === DB.root() ? 'the project' : 'the package ' + link(s)) : '';
  }
  /* A text's first sentence: its first paragraph, its lines joined, up to a ".", "?" or "!" before a space and a capital at
     least MINCUT characters in (the mock's value: an initial, "e.g." or a numbered line's "1." nearer the start is no end) */
  var MINCUT = 25;
  function firstSentence(t) { return sentenceOf(joined((str(t).split(/\n[ \t]*\n/).filter(function (x) { return x.trim(); })[0] || '').split('\n'))); }
  /* a paragraph's lines as one line: each trimmed, joined by single spaces (an agent's text is often wrapped at 80
     columns, and a line of it ends in the middle of a sentence) */
  function joined(ls) { return ls.map(function (l) { return l.trim(); }).filter(Boolean).join(' '); }
  function sentenceOf(p) {
    var re = /[.?!](?=\s+["'“(\[A-Z])/g, m;
    while ((m = re.exec(p))) if (m.index + 1 >= MINCUT) return p.slice(0, m.index + 1);
    return p;
  }
  /* What a package (or the project) asks, as one line: the first sentence of its charter's first paragraph that is not
     a heading (its lines joined; a heading line ends a paragraph as a blank line does). When that paragraph is a list,
     or the charter has none: its first line that is not a heading, without a list item's mark; else its first
     question's text. */
  var LIST_LINE = /^([-*]|\d+\.)[ \t]+/;
  function asks(id) {
    var ls = str(DB.data(id).charter).split('\n').map(function (x) { return x.trim(); }), para = [], i = 0;
    while (i < ls.length && (!ls[i] || /^#/.test(ls[i]))) i++;
    for (; i < ls.length && ls[i] && !/^#/.test(ls[i]); i++) para.push(ls[i]);
    if (para.length && !LIST_LINE.test(para[0])) return sentenceOf(joined(para));
    var l = ls.filter(function (x) { return x && !/^#/.test(x); })[0] || '';
    if (!l) { var qs = DB.questionsOf(id).filter(function (x) { return DB.work(x); }); l = qs.length ? plain(DB.name(qs[0])) : ''; }
    return l.replace(LIST_LINE, '');
  }
  /* a finding that counts: not withdrawn */
  function alive(ids) { return ids.filter(function (f) { return DB.state(f) !== 'withdrawn'; }); }
  /* "1 major, 2 minor" */
  function levels(fs) { var ma = fs.filter(function (f) { return DB.level(f) === 'major'; }).length; return ma + ' major, ' + (fs.length - ma) + ' minor'; }
  /* a piece's figures, each at reading width, numbered on the page (CONTENT.figure) */
  function figs(id) { return PANE.figure(id, UI); }
  /* a page's title: the title of the editor's page, when it wrote one; else a report's headline, any other piece's name */
  function title(id) {
    var ep = C.editorPage(id); if (ep && ep.title) return ep.title;
    var t = DB.type(id) === 'report' ? str(DB.data(id).headline).split('\n')[0] : ''; return plain(t.trim() ? t : DB.name(id));
  }
  /* the time of a report's latest `reported` event ('' when none) */
  function reportedAt(rid) { var e = DB.eventsOf(rid).filter(function (x) { return x.verb === 'reported'; }).pop(); return e ? e.at : ''; }
  /* every report of the record (or of a scope), newest first by its latest report (a report never reported by when it was recorded) */
  function reportsNewest(scope) {
    return (scope ? inScope(scope, 'report') : DB.rows('work').filter(function (p) { return p.type === 'report'; }).map(function (p) { return p.id; }))
      .map(function (r) { return { id: r, at: reportedAt(r) || DB.when(r) }; })
      .sort(function (a, b) { return a.at < b.at ? 1 : a.at > b.at ? -1 : a.id < b.id ? 1 : -1; }).map(function (x) { return x.id; });
  }
  function item(id, extra) { return '<li>' + link(id) + ' ' + q(esc(whatIs(id))) + (extra || '') + '</li>'; }
  function only(ids) { var seen = Object.create(null); return ids.filter(function (x) { if (seen[x] || !DB.work(x)) return false; seen[x] = 1; return true; }); }
  /* a window's button: its words, and a quiet note beside it */
  function more(key, words, note) { return '<p class="more"><button type="button" class="morebtn" data-a="wk-more" data-x="' + esc(key) + '">' + esc(words) + '</button> <span class="q">' + esc(note) + '</span></p>'; }
  /* a list in a window: its first win.n(key) items, and "Show more" while it holds more */
  function windowed(win, key, ids, one, open, close) {
    var n = win.n(key), h = (open === undefined ? '<ul class="items">' : open) + ids.slice(0, n).map(one).join('') + (close === undefined ? '</ul>' : close);
    if (ids.length > n) h += more(key, 'Show more', (ids.length - n) + ' more');
    return h;
  }
  function list(win, key, ids, extra) { return windowed(win, key, ids, function (x) { return item(x, extra ? extra(x) : ''); }); }

  /* ---------- the box of facts, the sections, the contents ---------- */
  function infobox(caption, rows) {
    return '<table class="infobox"><caption>' + esc(caption) + '</caption><tbody>' + rows.filter(function (r) { return r && r[1] !== '' && r[1] !== null && r[1] !== undefined; }).map(function (r) {
      return '<tr><th scope="row">' + esc(r[0]) + '</th><td>' + r[1] + '</td></tr>';
    }).join('') + '</tbody></table>';
  }
  function pkgRow(id) { var s = DB.scopeOf(id); return s && s !== id && DB.work(s) ? ['Package', link(s)] : null; }
  function tagsRow(id) { var ts = DB.tags(id).filter(function (t) { return DB.work(t); }); return ts.length ? ['Tags', ts.map(function (t) { return link(t); }).join(', ')] : null; }
  function standings(ids) {
    var n = {}, order = [];
    ids.forEach(function (f) { var s = DB.standing(f); if (!n[s]) { n[s] = 0; order.push(s); } n[s]++; });
    return order.map(function (s) { return n[s] + ' ' + esc(s); }).join(', ');
  }
  function sec(title, html, subs) { return { title: title, html: html || '', subs: subs || [] }; }
  function assemble(id, open, box, secs, noToc) {
    secs = secs.filter(function (s) { return s.html || s.subs.length; });
    var sub = /^<div class="wsub">[\s\S]*?<\/div>/.exec(open), h = sub ? sub[0] + box + open.slice(sub[0].length) : box + open;   // the line under the title before the box of facts: on a narrow page the box comes first in the column
    if (secs.length >= TOC_AT && !noToc) {
      var a = '#wiki/' + esc(id);
      h += '<nav class="toc" aria-label="Contents"><div class="toct">Contents</div><ol>' + secs.map(function (s, i) {
        return '<li><a href="' + a + '" data-a="wk-sec" data-x="wks' + (i + 1) + '"><span class="tn">' + (i + 1) + '</span> ' + esc(s.title) + '</a>' +
          (s.subs.length ? '<ol>' + s.subs.map(function (u, j) { return '<li><a href="' + a + '" data-a="wk-sec" data-x="wks' + (i + 1) + '-' + (j + 1) + '"><span class="tn">' + (i + 1) + '.' + (j + 1) + '</span> ' + esc(u.title) + '</a></li>'; }).join('') + '</ol>' : '') + '</li>';
      }).join('') + '</ol></nav>';
    }
    secs.forEach(function (s, i) {
      h += '<h2 id="wks' + (i + 1) + '">' + (s.head || esc(s.title)) + '</h2>' + s.html + s.subs.map(function (u, j) { return '<h3 id="wks' + (i + 1) + '-' + (j + 1) + '">' + esc(u.title) + '</h3>' + u.html; }).join('');
    });
    return { html: h, sections: secs.length };
  }
  /* the pieces at either end of a relation, as two sections in the relation's own words */
  function both(win, id, rel) {
    var out = only(DB.targets(id, rel)), inn = only(DB.sources(id, rel));
    return [sec(cap(rel), out.length ? list(win, 'out:' + rel, out) : ''), sec(cap(DB.readsBack(rel)), inn.length ? list(win, 'in:' + rel, byTime(inn)) : '')];
  }
  function opening(t) { return str(t).trim() ? '<div class="opening">' + txt(t) + '</div>' : ''; }
  function main(id) { var info = DB.typeInfo(DB.type(id)), d = DB.data(id); return info.main ? str(d[info.main]) : ''; }

  /* ---------- what answers a question (its page, and its section on its package's page) ---------- */
  /* each major finding not withdrawn as a paragraph that ends in its badge, the objection said under an objected one
     and the reason under one kept over an objection, its figures; then the minor ones as a list, each with Raise;
     then the withdrawn ones, named */
  function answersHTML(qid, win, key) {
    var all = DB.findingsOf(qid), ma = alive(all.filter(function (f) { return DB.level(f) === 'major'; })), mi = alive(all.filter(function (f) { return DB.level(f) !== 'major'; }));
    var gone = all.filter(function (f) { return DB.state(f) === 'withdrawn'; }), h = '';
    if (!ma.length && !mi.length) h += lack('No finding answers it yet.');
    if (ma.length) h += windowed(win, key + 'major', ma, answer, '', '');
    if (mi.length) h += '<p class="also"><b>Also recorded</b> <span class="q">(minor findings, not checked)</span></p>' + windowed(win, key + 'minor', mi, minorItem);
    if (gone.length) h += '<p class="q">Withdrawn: ' + gone.map(function (f) { return link(f); }).join(', ') + '</p>';
    return h;
  }
  function answer(f) {
    var d = DB.data(f), h = md(str(d.statement) || plain(DB.name(f))), b = badge(f);
    h = /<\/p>$/.test(h) ? h.slice(0, -4) + ' ' + b + '</p>' : h + '<p>' + b + '</p>';
    var st = DB.standing(f), why = !str(d.mark_reason).trim() ? '' : st === 'objected' ? '<div class="objection"><b>Objected.</b> ' + esc(sentence(plain(d.mark_reason))) + '</div>'
      : st === 'kept over objection' ? '<div class="keptover"><b>Kept over objection.</b> ' + esc(sentence(plain(d.mark_reason))) + '</div>' : '';
    return '<div class="ans"><div class="wtext">' + h + '</div>' + why + figs(f) + '</div>';
  }
  function sentence(t) { t = cap(t.trim()); return /[.?!]$/.test(t) ? t : t + '.'; }
  /* A first sentence in a list, at most this many characters: about three lines of the reading column; a statement
     written as one long sentence is cut there ("…"), its whole text being on its page. At a line it would cut most
     real first sentences; at ten lines one statement fills a screen of a package's list. */
  var LINE_CUT = 240;
  /* a finding in a list: its name, and its statement's first sentence when that says more */
  function named(f) {
    var nm = plain(DB.name(f)).trim(), s1 = C.cut(plain(firstSentence(DB.data(f).statement)).trim(), LINE_CUT);
    return link(f) + (s1 && s1 !== nm ? (/[.?!:]$/.test(nm) ? ' ' : '. ') + esc(s1) : '');
  }
  function minorItem(f) { return '<li>' + named(f) + NEEDS.level(f, 'raise', true) + '</li>'; }

  /* ---------- a finding ---------- */
  /* how a check ended, in words, by its outcome (checks.py's: the referee's verdicts, the re-run's, the second reading's
     of a referee's objection) */
  var ENDED = {
    supported: 'The referee read it against the files it rests on and found it supported.',
    overreaches: 'The referee read it against the files it rests on and found that it says more than they show.',
    unsupported: 'The referee read it against the files it rests on and found it unsupported.',
    ran: 'Its command ran again and ended without an error.',
    failed: 'Its command ran again and ended with an error.',
    agrees: "A second reader read the referee's objection against the files and agreed with it.",
    reworded: "A second reader read the referee's objection against the files, agreed with it and gave the narrower claim in other wording.",
    disagrees: "A second reader read the referee's objection against the files and disagreed with it."
  };
  var RERUN = 're-run';   // the kind of the check whose text is the end of what a command printed (checks.py)
  function checkHTML(c) {
    var p = DB.work(c), d = p.data || {}, o = str(d.outcome), body = str(d.body);
    var said = p.state === 'running' ? 'It is running now.' : !o ? 'It ended without a result' + (body.trim() ? ':' : '.') : ENDED[o] || 'It ended: ' + o + '.';
    var text = !body.trim() ? '' : p.kind === RERUN && o ? '<p class="q">The end of what it printed:</p><pre class="code ckout">' + esc(plain(body)) + '</pre>' : txt(body);
    return '<li><div class="ckh"><b>' + esc(cap(p.kind || 'check')) + '</b> ' + badge(c) + ' <span class="q">' + esc(C.when(p.made_at)) + '</span></div><p>' + esc(said) + '</p>' + text + '</li>';
  }
  /* a field with its label in bold before it ("What it covers. ...") */
  function field(label, t) { return str(t).trim() ? '<div class="wfield"><span class="wfl">' + esc(label) + '.</span> ' + txt(t) + '</div>' : ''; }
  /* a piece something rests on: its name, a finding's badge or what it is, a source's file to download */
  function rests(x) { var kf = C.keptFile(x); return '<li>' + link(x) + ' ' + (DB.type(x) === 'finding' ? badge(x) : q(esc(whatIs(x)))) + (kf ? ' <span class="kfile">' + C.fileLink(kf) + '</span>' : '') + '</li>'; }
  /* the files a finding shows that are not drawn as figures: a file of a type that is no image (CONTENT.isImage), and
     one the record keeps only by its path (an import's evidence) */
  function attachedOf(id) { return only(DB.figures(id)).filter(function (x) { var fr = DB.work(x); return fr.type === 'file' && !(fr.blob_hash && C.isImage(fr)); }); }
  /* an attached file: a download of its bytes when the record keeps them (as a source's file), else its name (no link:
     a file's place is the page of the finding that shows it, this one); its path */
  function attached(x) {
    var fr = DB.work(x), path = str((fr.data || {}).path);
    return '<li><span class="kfile">' + (fr.blob_hash ? C.fileLink(fr) : esc(plain(fr.name))) + '</span>' + (path.trim() ? ' <code class="wpath">' + esc(plain(path)) + '</code>' : '') + '</li>';
  }
  function reportItem(r) { return '<li>' + link(r, esc(title(r))) + ' ' + q(esc(C.day(reportedAt(r) || DB.when(r)))) + '</li>'; }
  function finding(id, win) {
    var p = DB.work(id), d = p.data || {}, qid = p.question_id && DB.work(p.question_id) ? p.question_id : '', st = str(d.statement);
    var box = infobox(cap(whatIs(id)), [['Standing', badge(id)], qid ? ['Question', link(qid)] : null, pkgRow(id), ['Recorded by', who(DB.actor(id))],
      ['When', esc(C.when(p.made_at))], ['Level', esc(DB.level(id) || 'not recorded')], tagsRow(id)]);
    var head = subline(esc(cap(whatIs(id))) + where(id)) + replacedLine(id) + (st.trim() && plain(st).trim() !== plain(p.name).trim() ? opening(st) : '') + NEEDS.acts(id, UI) +
      field('What it covers', d.covers) + field('What may limit it', d.hedge) + PANE.images(id, UI);
    var cs = only(DB.checks(id)), at = attachedOf(id), secs = [sec('Attached files', at.length ? windowed(win, 'attached', at, attached, '<ul class="items attached">') : ''), sec('How it was checked', cs.length ? '<ul class="checks">' + cs.map(checkHTML).join('') + '</ul>' :
      lack(DB.level(id) === 'major' ? 'No check of it is recorded.' : 'A minor finding is not checked; its checks start when it is raised.'))];
    var ro = only(DB.targets(id, 'rests on'));
    secs.push(sec('What it rests on', ro.length ? windowed(win, 'rests', ro, rests) : ''));
    secs.push(sec('To run it again', str(d.rerun) ? '<pre class="code">' + esc(plain(d.rerun)) + '</pre>' : lack('It has no command to run it again.')));
    var inr = reportsOf(only(DB.sources(id, 'includes'))), on = byTime(only(DB.sources(id, 'rests on')));
    secs.push(sec('Where it is used', (inr.length ? '<p>' + (inr.length === 1 ? 'The report that lists it:' : 'The reports that list it, newest first:') + '</p>' + windowed(win, 'reports', inr, reportItem) : lack('No report lists it.')) +
      (on.length ? '<p>What rests on it:</p>' + windowed(win, 'restsin', on, rests) : '')));
    secs = secs.concat(both(win, id, 'contradicts'), both(win, id, 'led to'));
    return assemble(id, head, box, secs);
  }
  /* The line under a finding's title while its text is one the service put in its place and its title was given before
     that: the latest version of its statement is a second reader's, or is the claim the user chose on a decision about
     the finding, and no version of its name follows it (the service writes one when the title was the text itself).
     '' otherwise. */
  var SECOND_READER = 'second reader', DOES_TAKE = 'take';   // the kind of a second reading's run (checks.py SECOND_RUNNER); what the option that takes a claim does (service.py TAKE)
  function replacedLine(id) {
    var es = DB.eventsOf(id), e = es.filter(function (x) { return x.field === 'statement'; }).pop();
    if (!e || es.some(function (x) { return x.field === 'name' && x.id > e.id; })) return '';
    if (DB.kind(e.actor_id) !== SECOND_READER && !claimTaken(id, e.after)) return '';
    return '<div class="wnote">' + esc('The text of this finding was replaced on ' + C.day(e.at) + ', after its title was given, so the title may say something else.') + '</div>';
  }
  /* whether a text is the claim the user chose on an answered decision about the finding */
  function claimTaken(id, text) {
    return DB.rows('work').some(function (p) {
      var d = p.data || {};
      return p.type === 'decision' && p.state === 'answered' && d.finding === id && (d.chosen || []).some(function (n) {
        var o = (d.options || [])[n - 1]; return !!o && o.does === DOES_TAKE && o.claim === text;
      });
    });
  }
  /* reports, newest first by their latest report */
  function reportsOf(ids) { var all = reportsNewest(''); return all.filter(function (r) { return ids.indexOf(r) >= 0; }); }

  /* ---------- a question ---------- */
  function question(id, win) {
    var p = DB.work(id), d = p.data || {}, fs = DB.findingsOf(id), t = str(d.text);
    var box = infobox('Question', [['State', badge(id)], pkgRow(id), str(d.expect).trim() ? ['Expected before looking', C.names(esc(d.expect), false, UI)] : null,
      ['Findings', fs.length ? esc(levels(alive(fs))) : 'none yet'], ['Recorded by', whoWhen(DB.actor(id), p.made_at)], tagsRow(id)]);
    var head = subline('Question' + where(id)) + (t.trim() && plain(t).trim() !== plain(p.name).trim() ? opening(t) : '') + NEEDS.acts(id, UI) + figs(id);
    return assemble(id, head, box, [sec('What answers it', answersHTML(id, win, ''))].concat(both(win, id, 'led to')));
  }

  /* ---------- a decision: its options with their Choose (CONTENT.optionsHTML with UI.needs) ---------- */
  function answerOf(id) { return DB.eventsOf(id).filter(function (e) { return e.verb === 'answered'; }).pop() || null; }
  function decision(id, win) {
    var p = DB.work(id), d = p.data || {}, ans = p.state !== 'open' ? answerOf(id) : null, lines = str(d.ask).split('\n');
    var first = lines[0] || '', rest = lines.slice(1).join('\n').trim();
    var box = infobox('Decision', [['State', badge(id)], pkgRow(id), ['Asked by', whoWhen(DB.askedBy(id), p.made_at)],
      ans ? ['Answered by', whoWhen(ans.actor_id, ans.at)] : null, tagsRow(id)]);
    var os = Array.isArray(d.options) ? d.options : [], ch = Array.isArray(d.chosen) ? d.chosen : [];
    var secs = [sec('Where things stand', rest ? txt(rest) : ''), sec('Options', os.length ? '<div class="card wopts">' + C.optionsHTML(id, UI) + '</div>' : lack('No options were recorded.'))];
    if (p.state !== 'open') {
      var picked = ch.map(function (n) { var o = os[n - 1]; return o ? '<li>' + C.names(esc(str(o.text)), false, UI) + '</li>' : ''; }).join('');
      secs.push(sec('Answer', (picked ? '<ul class="tl">' + picked + '</ul>' : lack('No option was recorded as chosen.')) + (ans && ans.note ? txt(ans.note) : '')));
    }
    secs = secs.concat(both(win, id, 'led to').reverse());   // what led to it first
    return assemble(id, subline('Decision' + where(id)) + (plain(first).trim() && plain(first).trim() !== plain(p.name).trim() ? opening(first) : ''), box, secs);
  }

  /* ---------- a report ---------- */
  /* With no editor's page: its headline as the title; who wrote it (its session, a link to its chat), on which package
     and when; its own parts (reportOwn); Save as a page. With one (edPage): the editor's title as the title, the same
     line under it and box of facts, the editor's text with its sections as the page's (a contents list), then the
     session's own report under "Source report", closed until opened (win.open('src')): its headline and its own parts,
     one heading level down; Save as a page. Either way the editor's lines (edNotes) under the line under the title. */
  function report(id, win) {
    var sid = PANE.sessionOfReport(id), at = reportedAt(id), sc = DB.scopeOf(id), bs = PANE.bullets(id), ep = C.editorPage(id);
    var box = infobox('Report', [sid && DB.row(sid) ? ['Session', who(sid)] : null, pkgRow(id), ['Findings', bs.length ? esc(levels(bs)) : 'none'],
      ['Last reported', at ? esc(C.when(at)) : 'not yet'], tagsRow(id)]);
    var head = subline((sid && DB.row(sid) ? 'Report of the session “' + who(sid) + '”' : 'Report') + (sc && DB.work(sc) ? ' · ' + (sc === DB.root() ? 'the project' : 'package ' + link(sc)) : '') + (at ? ' · ' + esc(C.when(at)) : ''));
    var save = sid && DB.worker(sid) ? '<div class="acts wsave"><button type="button" class="act" data-a="wk-save" data-x="' + esc(id) + '">Save as a page</button></div>' + PANE.saveNote(id) : '';   // a session's report, as one file (the editor's page with the session's own under it, when there is one)
    var a;
    if (!ep) { var own = reportOwn(id, win, false); a = assemble(id, head + edNotes(id, null, win) + own.text, box, own.secs, true); }
    else {
      var pg = edSections(ep.body), open = win.open('src'), src = sec(SOURCE, '<p class="q wsrcn">' + esc(SOURCE_SAYS) + '</p>' + (open ? sourceHTML(id, win) : ''));
      src.head = '<button type="button" class="wtog" data-a="wk-open" data-x="src" aria-expanded="' + open + '"><span class="tw" aria-hidden="true">' + (open ? '▾' : '▸') + '</span>' + esc(SOURCE) + '</button>';
      a = assemble(id, head + edNotes(id, current(id), win) + pg.lead, box, pg.secs.concat([src]));
    }
    return { html: a.html + save, sections: a.sections };
  }
  var SOURCE = 'Source report';
  var SOURCE_SAYS = 'The session’s own report, as it wrote it for the record: its headline, what was asked, its full text, what is not settled and the findings it lists. The editor wrote this page from it.';
  /* a report's own parts, as its page put together from the record draws them (sub false), or one heading level down
     under "Source report" (sub true): its body (the page's syntax) or, with none, its context; what is not settled;
     the findings it lists under their questions, each with its badge (Lower on a major one); its own figures the
     body did not place; its update lines. {text, secs} */
  function reportOwn(id, win, sub) {
    var d = DB.data(id), put = Object.create(null), bs = PANE.bullets(id), qh = sub ? 'h4' : 'h3';
    var body = C.reportBody(id, UI, 'body', '', function (fr, cp) { put[fr.id] = 1; return C.figure(fr, UI, cp); }, sub ? 'sub' : '');
    var text = body ? '<div class="wtext wbody">' + body + '</div>' : str(d.context).trim() ? '<div class="wtext">' + md(d.context, 'lead') + '</div>' : '';
    var g = [], by = {};
    bs.forEach(function (f) { var x = DB.questionOf(f) || ''; if (!by[x]) { by[x] = []; g.push(x); } by[x].push(f); });
    var own = PANE.figureRows(id).filter(function (fr) { return !put[fr.id]; });
    var ups = DB.eventsOf(id).filter(function (e) { return e.verb === 'updated'; });
    return { text: text, secs: [sec('Not settled', str(d.unsure).trim() ? txt(d.unsure) : ''),
      sec('Findings it lists', g.map(function (x) {
        return '<' + qh + '>' + (x ? link(x) + ' ' + badge(x) : 'With no question') + '</' + qh + '><ul class="bl">' + by[x].map(function (f) {
          return '<li><div class="stm">' + md(str(DB.data(f).statement) || plain(DB.name(f))) + '</div> ' + badge(f) + NEEDS.level(f, 'lower', true) + '</li>';
        }).join('') + '</ul>';
      }).join('')),
      sec(own.length > 1 ? 'Figures' : 'Figure', own.map(function (fr) { return C.figure(fr, UI); }).join('')),
      sec('Updates', ups.length ? '<ul class="upd">' + ups.map(function (e) { return '<li>' + C.updateHTML(e, UI) + '</li>'; }).join('') + '</ul>' : '')] };
  }
  /* "Source report" opened: the report's headline, then its own parts, their sections as h3 */
  function sourceHTML(id, win) {
    var own = reportOwn(id, win, true), hl = str(DB.data(id).headline).split('\n')[0].trim();
    return '<div class="wsrc">' + (hl ? '<p class="headline">' + esc(plain(hl)) + '</p>' : '') + own.text +
      own.secs.filter(function (s) { return s.html; }).map(function (s) { return '<h3>' + esc(s.title) + '</h3>' + s.html; }).join('') + '</div>';
  }

  /* ---------- the editor's page: its sections, its versions, the lines about it ---------- */
  /* The editor's text (CONTENT.editorPage's body) as the page's sections: each "## " line outside a code block starts
     one (its title as plain words, CONTENT.lineWords), drawn with the page's syntax, its "###" the page's h3; what
     stands before the first is the lead (the editor's form leaves none). {lead: html, secs: [sec]} */
  var SEC_LINE = /^ {0,3}##[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$/, FENCE_LINE = /^ {0,3}(`{3,}|~{3,})/;
  function edSections(body) {
    var x = edSplit(body);
    return { lead: x.lead.trim() ? edText(x.lead) : '', secs: x.parts.map(function (y) { return sec(y.title, edText(y.text)); }) };
  }
  /* the split, as Markdown: {lead, parts: [{title, text}]} */
  function edSplit(body) {
    var lead = [], parts = [], cur = null, fence = '';
    String(body || '').split(/\r?\n/).forEach(function (l) {
      var f = FENCE_LINE.exec(l), m;
      if (fence) { if (f && f[1].charAt(0) === fence.charAt(0) && f[1].length >= fence.length && !l.replace(FENCE_LINE, '').trim()) fence = ''; }
      else if (f) fence = f[1];
      else if ((m = SEC_LINE.exec(l)) && C.lineWords(m[1])) { cur = { title: C.lineWords(m[1]), lines: [] }; parts.push(cur); return; }
      (cur ? cur.lines : lead).push(l);
    });
    return { lead: lead.join('\n'), parts: parts.map(function (y) { return { title: y.title, text: y.lines.join('\n') }; }) };
  }
  function edText(t) { return '<div class="wtext wpage">' + C.names(C.para(t, '', { ui: UI, heads: 'page' }), false, UI) + '</div>'; }
  /* a section of the editor's text by its title (case and punctuation aside), as Markdown; '' when it has none */
  function edSection(body, title) {
    var k = secWords(title), out = '';
    edSplit(body).parts.some(function (y) { if (secWords(y.title) === k) { out = y.text; return true; } return false; });
    return out;
  }
  function secWords(t) { return String(t || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim(); }
  /* the pieces a text of the page's syntax links or marks: {id: 1} */
  function edNamed(t) {
    var o = Object.create(null), re = /\]\((w[0-9]+)\)|\[(w[0-9]+)\](?!\()/g, m;
    while ((m = re.exec(String(t || '')))) { var p = DB.byHandle(m[1] || m[2]); if (p) o[p.id] = 1; }
    return o;
  }

  /* A page's versions: its events that set the field page (the editor's `edited`, a `restored`), oldest first; the
     current one is the last. A scope's version names the report it was written from as its other piece. */
  var PAGE_FIELD = 'page', PROBLEMS_FIELD = 'page_problems';   // service.py PAGE, PAGE_PROBLEMS
  function versions(id) { return DB.eventsOf(id).filter(function (e) { return e.field === PAGE_FIELD && typeof e.after === 'string'; }); }
  function current(id) { var vs = versions(id); return vs.length ? vs[vs.length - 1] : null; }
  function versionOf(id, n) { return versions(id).filter(function (e) { return e.id === n; })[0] || null; }
  /* what a version lacked (the check's sentences, written just before it when they changed): the piece's own field for
     the current version, else the last such event up to it */
  function problemsOf(id, v) {
    var c = current(id), x;
    if (!v || (c && c.id === v.id)) x = DB.data(id)[PROBLEMS_FIELD];
    else {
      var e = DB.eventsOf(id).filter(function (y) { return y.field === PROBLEMS_FIELD && y.id <= v.id; }).pop();
      try { x = e && e.after ? JSON.parse(e.after) : null; } catch (err) { x = null; }
    }
    return Array.isArray(x) ? x.filter(function (t) { return typeof t === 'string' && t.trim(); }) : [];
  }

  /* The editor's runs for a piece (worker rows of mode job and kind editor): a report's are those whose data names
     it, a scope's those in it; in the order they started. Read at each draw: a run's row changes without an event. */
  var EDITOR_KIND = 'editor', NO_RESULT = 'no result';   // checks.py EDITOR_KIND, NO_RESULT
  function runsOf(id) {
    var rep = DB.type(id) === 'report';
    return DB.rows('worker').filter(function (w) { return w.mode === 'job' && w.kind === EDITOR_KIND && (rep ? (w.data || {}).report === id : w.scope_id === id); })
      .sort(function (a, b) { return a.started_at < b.started_at ? -1 : a.started_at > b.started_at ? 1 : a.id < b.id ? -1 : a.id > b.id ? 1 : 0; });
  }
  function scopeWords(id) { var s = DB.scopeOf(id); return s && s === DB.root() ? 'the project' : 'this package'; }
  /* The lines under the title about the editor's page (v: the version shown, or null), each only when it has something
     to say: the findings the version marks whose standing changed since (sinceLine); while a run for the piece goes,
     that the editor is writing (or waits for an earlier page of its package), the page under it being what stands;
     else, when the latest run ended with no result, that the editor wrote no page and why; when the version was kept
     although the check found something, that, with the check's sentences behind "Show what" (win.open('probs')). */
  function edNotes(id, v, win) {
    var rs = runsOf(id), going = rs.filter(function (w) { return w.state === 'running'; }).pop() || rs.filter(function (w) { return w.state === 'waiting'; }).pop();
    var last = rs[rs.length - 1], rep = DB.type(id) === 'report', h = v ? sinceLine(id, v) : '';
    if (going) {
      var from = (going.data || {}).report, of = from && DB.work(from) && !rep ? ' after the report “' + link(from, esc(title(from))) + '”' : '';
      h += going.state === 'running' ? edLine('busy', C.mark('running') + esc('The editor is ' + (v ? 'writing a new version of this page' : 'writing this page')) + of + '…') :
        edLine('busy', C.mark('waiting') + esc('The editor is waiting for an earlier page of ' + scopeWords(id) + ', then writes ' + (v ? 'a new version of this one' : 'this one')) + of + '.');
    } else if (last && last.state === 'done' && (last.data || {}).outcome === NO_RESULT) {
      var why = str((last.data || {}).reason).trim(), r = (last.data || {}).report, after = !rep && r && DB.work(r) ? ' after the report “' + link(r, esc(title(r))) + '”' : '';
      h += edLine('fail', esc(v ? 'The editor wrote no new version of this page' : 'The editor wrote no page for ' + (rep ? 'this report' : 'this ' + (id === DB.root() ? 'project' : 'package'))) + after +
        (why ? ': ' + C.names(esc(why), false, UI) + (/[.?!]$/.test(why) ? '' : '.') : '.') + ' ' + esc(v ? 'Its earlier version stands below.' : 'The page below is put together from the record.'));
    }
    var ps = v ? problemsOf(id, v) : [];
    if (ps.length) {
      var open = win.open('probs');
      h += edLine('fail', esc('This page was kept although a check found ' + (ps.length === 1 ? 'something' : ps.length + ' things') + ' missing or wrong in it.') +
        ' <button type="button" class="wtog wtl" data-a="wk-open" data-x="probs" aria-expanded="' + open + '">' + (open ? 'Hide' : 'Show what') + '</button>' +
        (open ? '<ul class="wprob">' + ps.map(function (t) { return '<li>' + C.names(esc(t), false, UI) + '</li>'; }).join('') + '</ul>' : ''));
    }
    return h;
  }
  function edLine(kind, h) { return '<div class="wnote w' + kind + '">' + h + '</div>'; }
  /* "Since this page was written": the findings version v marks ([w12]) whose standing now differs from their
     standing at v's event (DB.standingFrom of their state, level and mark then: each the value before the first event
     after v that changed it, else the value now), each a link with what happened; '' when none changed. A finding
     recorded after v cannot be marked by it. */
  var STANDING_FIELDS = { state: 1, level: 1, mark: 1 };
  function sinceLine(id, v) {
    var marked = [], seen = Object.create(null), re = /\[(w[0-9]+)\](?!\()/g, m;
    while ((m = re.exec(v.after))) { var p = DB.byHandle(m[1]); if (p && p.type === 'finding' && !seen[p.id]) { seen[p.id] = 1; marked.push(p.id); } }
    var items = marked.map(function (f) {
      var r = DB.rec(f); if (!r || r.id > v.id) return '';
      var p = DB.work(f), then = { state: p.state, level: (p.data || {}).level, mark: (p.data || {}).mark }, got = {};
      DB.eventsOf(f).forEach(function (e) { if (e.id > v.id && STANDING_FIELDS[e.field] && !got[e.field]) { got[e.field] = 1; then[e.field] = unquote(e.before); } });
      var was = DB.standingFrom(then), now = DB.standing(f);
      return was === now ? '' : '“' + link(f) + '” ' + esc(changed(was, now));
    }).filter(Boolean);
    return items.length ? '<p class="wsince">' + esc('Since this page was written: ') + items.join('; ') + '.</p>' : '';
  }
  function unquote(x) { if (typeof x === 'string' && x.charAt(0) === '"') { try { return JSON.parse(x); } catch (e) { return x; } } return x; }
  function changed(was, now) {
    if (was === 'withdrawn') return 'was reopened';
    if (now === 'withdrawn') return 'was withdrawn';
    if (now === 'not raised') return 'was lowered to minor';
    if (was === 'not raised') return 'was raised';
    if (now === 'objected') return 'was objected';
    if (now === 'kept over objection') return 'was kept over the referee\'s objection';
    if (now === 'checked') return 'was checked';
    if (now === 'being checked') return 'is being checked';
    return 'is no longer checked';
  }
  /* An earlier version of a page, read from its History (#wiki/<id>/history/<event>): what it is (when, by whom, from
     which report; the current version on the Article tab), the findings it marks whose standing changed since, what
     the check found then, its title then when it differs, and its text with its sections; no buttons. */
  function version(id, n, win) {
    var v = versionOf(id, n); if (!v) return { html: lack('This version is not in the record.'), sections: 0 };
    var vs = versions(id), k = vs.indexOf(v) + 1, cur = k === vs.length, t = String(v.after).replace(/^\s*\n/, ''), ls = t.split('\n'), m = /^ {0,3}#[ \t]+(.*?)[ \t#]*$/.exec(ls[0]);
    var tt = m ? C.lineWords(m[1]) : '', body = m ? ls.slice(1).join('\n') : t, pg = edSections(body);
    var head = edLine('ver', esc((cur ? 'The current version of this page, version ' : 'Version ') + k + ' of ' + vs.length + ': ') + versionWords(id, v) + '. ' +
      (cur ? '' : '<a href="#wiki/' + esc(id) + '">' + esc('The current version') + '</a>' + esc(' is on the Article tab.')));
    head += sinceLine(id, v);
    var ps = problemsOf(id, v);
    if (ps.length) head += edLine('fail', esc('This version was kept although a check found:') + '<ul class="wprob">' + ps.map(function (x) { return '<li>' + C.names(esc(x), false, UI) + '</li>'; }).join('') + '</ul>');
    if (tt && tt !== title(id)) head += '<p class="wvt">' + esc('Its title then: ' + tt) + '</p>';
    return assemble(id, head + pg.lead, '', pg.secs);
  }
  /* when, by whom and how a version came: written by the editor from a report, or put back */
  function versionWords(id, v) {
    var h = esc(C.when(v.at)) + ', ';
    if (v.verb === 'restored') {
      var b = /back to version ([0-9]+)/.exec(String(v.note || '')), to = b ? versions(id).filter(function (e) { return e.id === +b[1]; })[0] : null;
      return h + esc('put back') + (to ? esc(' to version ' + (versions(id).indexOf(to) + 1)) : '') + ' by ' + who(v.actor_id);
    }
    return h + 'written by ' + who(v.actor_id) + (v.other_id && DB.work(v.other_id) ? ' from the report “' + link(v.other_id, esc(title(v.other_id))) + '”' : '');
  }
  /* the versions at the top of a page's History, newest first, each with a link to read it */
  function versionsHTML(id) {
    var vs = versions(id); if (!vs.length) return '';
    return '<h2 class="hvh">' + esc('Versions of this page') + '</h2><ul class="pvers">' + vs.slice().reverse().map(function (v, i) {
      var k = vs.length - i, kept = problemsOf(id, v).length;
      return '<li><b>' + esc('Version ' + k) + '</b>' + (k === vs.length ? ' <span class="q">(current)</span>' : '') + ' · ' + versionWords(id, v) +
        (kept ? ' · <span class="q">' + esc('kept although a check found something missing') + '</span>' : '') +
        ' · <a href="#wiki/' + esc(id) + '/history/' + v.id + '">' + esc('Read this version') + '</a></li>';
    }).join('') + '</ul><h2 class="hvh">' + esc('Every change, newest first') + '</h2>';
  }

  /* ---------- the project, a package ---------- */
  /* About (its charter, its markdown drawn; then its questions, each with its state's badge, its findings' badges and a
     link to its section below); Where it stands (each major finding not withdrawn: its name and first sentence, with
     its badge; then the open decisions, each with its options and their Choose); a section per question (what
     answers it, as on the question's page); its sources and definitions; its reports, newest first; the decisions
     made, its notes and files (and the project's packages) */
  function scope(id, win) {
    var p = DB.work(id), d = p.data || {}, qs = DB.questionsOf(id).filter(function (x) { return DB.work(x); }), fs = inScope(id, 'finding'), ks = DB.childScopes(id).filter(function (x) { return DB.work(x); });
    var ep = C.editorPage(id), head = subline(esc(cap(p.kind)) + (id !== DB.root() ? ' of ' + link(DB.root()) : ''));
    var ma = alive(fs.filter(function (f) { return DB.level(f) === 'major'; }));
    var ds = inScope(id, 'decision'), open = ds.filter(function (x) { return DB.state(x) === 'open'; }), done = ds.filter(function (x) { return DB.state(x) !== 'open'; });
    var ss = DB.workersIn(id).filter(function (w) { return DB.worker(w).mode === 'session'; }), files = inScope(id, 'file'), ns = inScope(id, 'note'), refs = inScope(id, 'reference');
    var box = infobox(cap(p.kind), [['State', badge(id)], ['Questions', String(qs.length) + (qs.length ? ' (' + counted(qs.map(function (x) { return DB.state(x); })) + ')' : '')],
      ['Findings', esc(levels(alive(fs)))], ma.length ? ['Standing', counted(ma.map(function (f) { return DB.standing(f); }))] : null,
      ['Waits for you', open.length ? open.map(function (x) { return link(x); }).join('<br>') : 'nothing'], ['Sessions', String(ss.length)],
      ['Files', String(files.length)], ks.length ? ['Packages', String(ks.length)] : null, tagsRow(id)]);
    var pks = ks.length ? sec('Packages', '<ul class="items">' + ks.map(function (k) { return '<li>' + link(k) + ' ' + badge(k) + (asks(k) ? ' <span class="q">' + C.names(esc(asks(k)), false, UI) + '</span>' : '') + '</li>'; }).join('') + '</ul>') : null;
    var waits = open.length ? windowed(win, 'open', open, function (x) {
      return '<div class="inplace wdec"><div class="iph">' + link(x) + ' ' + badge(x) + '</div><div class="card wopts">' + C.optionsHTML(x, UI) + '</div></div>';
    }, '', '') : '';
    var secs = [], qsec = {};
    if (!ep) {
      secs.push(sec(id === DB.root() ? 'About the project' : 'About this package', 'ABOUT'));
      if (pks) secs.push(pks);
      secs.push(sec('Where it stands', ma.length ? windowed(win, 'stands', ma, function (f) { return '<li>' + named(f) + ' ' + badge(f) + '</li>'; }) : lack('No finding has been raised here yet.'),
        open.length ? [{ title: 'Waiting for your decision', html: waits }] : []));
      qs.forEach(function (x) { var s = sec(plain(DB.name(x)), figs(x) + answersHTML(x, win, 'q:' + x + ':')); s.head = link(x) + ' ' + badge(x); qsec[x] = s; secs.push(s); });
    } else {
      /* the editor's page: its text, then what the page put together from the record adds that the text does not
         carry (its About, Where it stands and question sections are the text's own: the questions' pages keep what
         answers each, with Raise): the open decisions with Choose, the packages when the text does not link every
         one, then the lists below */
      var pg = edSections(ep.body), linked = edNamed(ep.body);
      head += edNotes(id, current(id), win) + pg.lead;
      secs = pg.secs;
      if (waits) secs.push(sec('Waiting for your decision', waits));
      if (pks && ks.some(function (k) { return !linked[k]; })) secs.push(pks);
    }
    var srcs = refs.filter(function (x) { return DB.kind(x) === 'source'; }), defs = refs.filter(function (x) { return DB.kind(x) !== 'source'; });
    var srcHTML = srcs.length ? windowed(win, 'srcs', srcs, function (x) {
      var kf = C.keptFile(x), loc = str(DB.data(x).locator);
      return '<li>' + link(x) + (kf ? ' <span class="kfile">' + C.fileLink(kf) + '</span>' : '') + (loc.trim() ? ' <span class="q">' + C.names(esc(loc), false, UI) + '</span>' : '') + '</li>';
    }) : '';
    var defHTML = defs.length ? windowed(win, 'defs', defs, function (x) {
      var nm = plain(DB.name(x)).trim(), s1 = plain(firstSentence(main(x))).trim();
      return '<li>' + link(x) + (s1 && s1 !== nm ? ': ' + esc(s1) : '') + (DB.kind(x) !== 'definition' ? ' ' + q(esc(whatIs(x))) : '') + '</li>';
    }) : '';
    secs.push(srcHTML && defHTML ? sec('Sources and definitions', '', [{ title: 'Sources', html: srcHTML }, { title: 'Definitions', html: defHTML }]) : sec(srcHTML ? 'Sources' : 'Definitions', srcHTML || defHTML));
    var rs = reportsNewest(id);
    secs.push(sec('Reports', rs.length ? windowed(win, 'reports', rs, function (r) {
      var sid = PANE.sessionOfReport(r);
      return '<li>' + q(esc(C.day(reportedAt(r) || DB.when(r)))) + ' ' + link(r, esc(title(r))) + (sid && DB.row(sid) ? ' <span class="q">by ' + who(sid) + '</span>' : '') + '</li>';
    }) : ''));
    secs.push(sec('Decisions made', done.length ? windowed(win, 'done', done, function (x) {
      var dd = DB.data(x), os = Array.isArray(dd.options) ? dd.options : [], c = (Array.isArray(dd.chosen) ? dd.chosen : []).map(function (n) { return os[n - 1]; }).filter(Boolean);
      return '<li>' + link(x) + ' ' + badge(x) + '<div class="dmade"><span class="lbl">Chosen:</span> ' + (c.length ? c.map(function (o) { return C.names(esc(str(o.text)), false, UI); }).join('; ') : '<span class="lack">not recorded</span>') + '</div></li>';
    }, '<ul class="entries">') : ''));
    var kinds = [], byk = {};
    ns.forEach(function (n) { var k = DB.kind(n); if (!byk[k]) { byk[k] = []; kinds.push(k); } byk[k].push(n); });
    secs.push(sec('Notes', '', kinds.map(function (k) { return { title: cap(k) + ' (' + byk[k].length + ')', html: list(win, 'notes:' + k, byk[k]) }; })));
    secs.push(sec('Files', files.length ? list(win, 'files', files) : ''));
    if (ep) return assemble(id, head, box, secs);
    /* About, now that the sections' numbers are known: each question links to its own section */
    var shown = secs.filter(function (s) { return s.html || s.subs.length; });
    var about = (str(d.charter).trim() ? txt(d.charter) : '') + (qs.length ? '<ul class="qlist">' + qs.map(function (x) {
      var n = shown.indexOf(qsec[x]) + 1, fb = alive(DB.findingsOf(x, 'major'));
      return '<li>' + link(x) + ' ' + badge(x) + (fb.length ? ' <span class="fbs">' + fb.map(badge).join(' ') + '</span>' : '') +
        (n ? ' <a class="secl" href="#wiki/' + esc(id) + '" data-a="wk-sec" data-x="wks' + n + '">↓ its section</a>' : '') + '</li>';
    }).join('') + '</ul>' : '');
    secs[0].html = about;
    return assemble(id, head + edNotes(id, null, win), box, secs, true);   // no contents: About lists the questions, each with a link to its section
  }
  /* states counted, in the order met: "3 open, 2 closed" */
  function counted(ws) { var n = {}, order = []; ws.forEach(function (w) { if (!n[w]) { n[w] = 0; order.push(w); } n[w]++; }); return order.map(function (w) { return n[w] + ' ' + esc(w); }).join(', '); }

  /* ---------- a check ---------- */
  function check(id, win) {
    var p = DB.work(id), d = p.data || {}, t = only(DB.targets(id, 'checks'))[0];
    var run = DB.rows('worker').filter(function (w) { return w.mode === 'job' && w.data && w.data.check === id; })[0];
    var box = infobox('Check', [['Kind', esc(p.kind)], ['Outcome', d.outcome || p.state === 'running' ? badge(id) : 'none yet'], ['State', esc(p.state)], t ? ['Finding', link(t)] : null,
      ['Run by', run ? who(run.id) : who(DB.actor(id))], ['When', esc(C.when(p.made_at))], tagsRow(id)]);
    var head = subline(esc(cap(p.kind || 'check')) + (t ? ' of “' + link(t) + '”' : ''));
    return assemble(id, head + (str(d.body).trim() ? opening(d.body) : lack('No text was recorded for this check.')), box, both(win, id, 'led to'));
  }

  /* ---------- a note, a reference, and a piece of any other type ---------- */
  function note(id, win) {
    var p = DB.work(id), d = p.data || {};
    var box = infobox(cap(p.type), [['Kind', esc(p.kind)], pkgRow(id), ['Recorded by', who(DB.actor(id))], ['When', esc(C.when(p.made_at))],
      str(d.locator) ? [cap(C.fieldWord('locator')), C.names(esc(d.locator), false, UI)] : null, tagsRow(id)]);
    var kf = C.keptFile(id), secs = [sec('File', kf ? '<p class="kfile">' + C.fileLink(kf) + '</p>' : '')].concat(both(win, id, 'led to')), ro = only(DB.sources(id, 'rests on'));
    secs.push(sec(cap(DB.readsBack('rests on')), ro.length ? list(win, 'restsin', byTime(ro), function (x) { return DB.type(x) === 'finding' ? ' ' + badge(x) : ''; }) : ''));
    var nm = plain(DB.name(id)).trim(), m = main(id);
    return assemble(id, subline(esc(cap(p.kind && p.kind !== p.type ? p.kind : p.type)) + where(id)) + (plain(m).trim() !== nm ? opening(m) : '') + figs(id), box, secs);
  }

  /* ---------- a file ---------- */
  var IMAGE = /^image\/[!#$%&'*+.^_`|~0-9A-Za-z-]+$/;   // a media type of an image (pane.js's)
  function file(id, win) {
    var p = DB.work(id), d = p.data || {}, mt = str(d.media_type);
    var box = infobox('File', [['Kind', esc(p.kind)], pkgRow(id), mt ? ['Media type', esc(mt)] : null, typeof d.size === 'number' ? ['Size', esc(C.bytes(d.size))] : null,
      str(d.path) ? ['Path', '<code class="wpath">' + esc(plain(d.path)) + '</code>'] : null, ['Recorded by', who(DB.actor(id))], tagsRow(id)]);
    var img = '';
    if (p.blob_hash) img = mt && !IMAGE.test(mt) ? (p.kind === 'document' ? '<p class="kfile">' + C.fileLink(p) + '</p>' : lack('A file of type ' + mt + ', not an image: it is not shown here.')) :
      '<figure class="fig">' + C.expandable(p, '<img src="' + SHELL.figureSrc(p.blob_hash) + '" alt="' + esc(plain(p.name)) + '" loading="lazy">') + '</figure>';
    var sh = only(DB.sources(id, 'shows'));
    return assemble(id, subline('File' + where(id)) + opening(d.caption) + img, box, [sec(cap(DB.readsBack('shows')), sh.length ? list(win, 'shows', byTime(sh), function (x) { return DB.type(x) === 'finding' ? ' ' + badge(x) : ''; }) : '')]);
  }

  /* ---------- a tag: what carries it, by type ---------- */
  function tag(id, win) {
    var on = only(DB.sources(id, 'tagged')), types = [], by = {};
    byTime(on).forEach(function (x) { var t = DB.type(x); if (!by[t]) { by[t] = []; types.push(t); } by[t].push(x); });
    var box = infobox('Tag', [['Carried by', String(on.length)]]);
    return assemble(id, on.length ? '' : lack('Nothing carries this tag.'), box, types.map(function (t) { return sec(typeWords(t), list(win, 'tag:' + t, by[t])); }));
  }

  function article(id, win) {
    var t = DB.type(id);
    if (t === 'finding') return finding(id, win);
    if (t === 'question') return question(id, win);
    if (t === 'decision') return decision(id, win);
    if (t === 'report') return report(id, win);
    if (t === 'scope') return scope(id, win);
    if (t === 'check') return check(id, win);
    if (t === 'file') return file(id, win);
    if (t === 'tag') return tag(id, win);
    return note(id, win);   // a note, a reference, and any other type: its text, its facts, what it led to and came from
  }

  /* ---------- Discussion ---------- */
  function notes(ids) { return ids.filter(function (x) { return DB.type(x) === 'note'; }); }
  function discussionOf(id) {
    var cs = DB.type(id) === 'finding' ? only(DB.checks(id)) : [];
    return only(cs.concat(byTime(notes(DB.sources(id, 'led to'))), byTime(notes(DB.targets(id, 'led to'))), byTime(notes(DB.targets(id, 'rests on')))));
  }
  function discussion(id) {
    var es = discussionOf(id), n = {};
    if (!es.length) return { html: lack('Nothing here.'), sections: 0 };
    return assemble(id, '', '', es.map(function (x) {
      var p = DB.work(x), title = cap(p.kind || p.type), d = p.data || {};
      if (p.type === 'check') { n[p.kind] = (n[p.kind] || 0) + 1; title += ' ' + n[p.kind]; }
      var meta = (p.type === 'check' ? C.mark(C.markOf(x)) + '<b>' + esc(d.outcome || p.state) + '</b> · ' : '') + whoWhen(DB.actor(x), p.made_at);
      var body = main(x);
      var s = sec(title, '<div class="entry"><div class="emeta">' + meta + '</div>' + (body.trim() ? txt(body) : lack(p.type === 'check' ? 'No text was recorded for this check.' : 'It holds only its name: ' + plain(p.name))) + '</div>');
      s.head = link(x, esc(title)); return s;
    }));
  }

  /* ---------- History ---------- */
  /* the mock's word diff: the words of each text (the spaces between them kept), a longest common subsequence of the
     words, and the words only one side has marked; a run of marked words is one mark. Each word is made plain (its
     handles as names) and escaped after the diff, never before. */
  function wdiff(a, b) {
    var A = String(a || '').split(/(\s+)/), B = String(b || '').split(/(\s+)/), wa = [], wb = [], i, j;
    for (i = 0; i < A.length; i += 2) wa.push(A[i]);
    for (j = 0; j < B.length; j += 2) wb.push(B[j]);
    var n = wa.length, m = wb.length;
    if (n * m > DIFF_MAX_CELLS) return [whole(a), whole(b)];
    var L = [];
    for (i = 0; i <= n; i++) L.push(new Int32Array(m + 1));
    for (i = n - 1; i >= 0; i--) for (j = m - 1; j >= 0; j--) L[i][j] = wa[i] === wb[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    var ka = [], kb = []; i = 0; j = 0;
    while (i < n && j < m) { if (wa[i] === wb[j]) { ka[i] = kb[j] = true; i++; j++; } else if (L[i + 1][j] >= L[i][j + 1]) i++; else j++; }
    function out(T, keep, tag) {
      var h = '', open = false;
      for (var k = 0; k < T.length; k += 2) {
        var ch = !!T[k] && !keep[k / 2], next = k + 2 < T.length && !!T[k + 2] && !keep[(k + 2) / 2], ws = T[k + 1] || '';
        if (ch && !open) { h += '<' + tag + '>'; open = true; }
        h += esc(plain(T[k]));
        if (open && !next) { h += '</' + tag + '>'; open = false; }
        if (ws) h += /\n/.test(ws) ? ws.replace(/[^\n]/g, '').replace(/\n/g, '<br>') : ' ';
      }
      return h + (open ? '</' + tag + '>' : '');
    }
    return [out(A, ka, 'del'), out(B, kb, 'ins')];
  }
  function whole(t) { return esc(plain(t)).replace(/\n/g, '<br>'); }
  var LINKS = { linked: 1, tagged: 1, unlinked: 1, untagged: 1 };   // verbs whose field is a relation, not a field of the piece
  function isText(e) {
    if (!e.field || LINKS[e.verb] || C.VALUED[e.field]) return false;
    var f = DB.typeInfo(DB.type(e.work_id)).fields[e.field];
    return e.field === 'name' || !!(f && f.json === 'text');
  }
  function changeHTML(e) {
    if (!e.field || LINKS[e.verb] || e.verb === 'recorded') return '';
    if (e.field === PAGE_FIELD && typeof e.after === 'string') return '<div class="hch"><a href="#wiki/' + esc(e.work_id) + '/history/' + e.id + '">' + esc('Read this version') + '</a></div>';   // a page's version: read whole, never diffed
    if (C.VALUED[e.field]) return '<div class="hch">' + esc(cap(C.fieldWord(e.field))) + ': ' + esc(plain(e.before === null || e.before === undefined ? 'none' : e.before)) + ' → ' + esc(plain(e.after === null || e.after === undefined ? 'none' : e.after)) + '</div>';
    if (!isText(e)) return '';
    var dd = wdiff(e.before || '', e.after || '');
    return '<div class="diff"><div class="was"><div class="dlb">Before</div>' + (e.before ? '<p>' + dd[0] + '</p>' : lack('empty')) + '</div><div class="now"><div class="dlb">After</div>' + (e.after ? '<p>' + dd[1] + '</p>' : lack('empty')) + '</div></div>';
  }
  function history(id, win) {   // the piece's own page: its name is not said again on its lines
    var ls = acts(id).slice().reverse(), n = win.n('hist', CHANGES_WIN);
    if (!ls.length) return { html: lack('The record holds no event of this piece.'), sections: 0 };
    return { html: versionsHTML(id) + '<ul class="hist">' + ls.slice(0, n).map(function (l) {
      var e = l[0], notes = [];
      l.forEach(function (x) { if (x.note && notes.indexOf(x.note) < 0) notes.push(x.note); });
      return '<li class="hv" data-verb="' + esc(e.verb) + '"><span class="ht">' + esc(C.when(e.at)) + '</span> ' + C.actionHTML(l, who(e.actor_id), '') +
        (notes.length && e.verb !== 'updated' ? '<span class="hn"> · ' + notes.map(function (t) { return C.names(esc(t), false, UI); }).join(' · ') + '</span>' : '') +
        l.map(changeHTML).join('') + '</li>';
    }).join('') + '</ul>' + (ls.length > n ? more('hist', 'Show earlier changes', n + ' of ' + ls.length + ' shown') : ''), sections: 0 };
  }

  /* ---------- What links here ---------- */
  function linksHere(id) {
    var groups = [], by = {};
    DB.linksTo(id).forEach(function (l) {
      if (!DB.work(l.from_id)) return;
      var g = by[l.relation]; if (!g) { g = by[l.relation] = { rel: l.relation, word: DB.readsBack(l.relation), items: [] }; groups.push(g); }
      if (g.items.indexOf(l.from_id) < 0) g.items.push(l.from_id);
    });
    groups.forEach(function (g) { g.items = byTime(g.items); });
    var inn = only(namedIn(id));
    if (inn.length) groups.push({ rel: '', word: 'named in the text of', items: byTime(inn) });
    return groups;
  }
  function links(id, win) {
    var gs = linksHere(id);
    if (!gs.length) return { html: lack('Nothing links here.'), sections: 0 };
    return { html: gs.map(function (g, i) {
      return '<h2 class="lg">' + esc(cap(g.word)) + ' <span class="n">(' + g.items.length + ')</span></h2>' + list(win, 'lg' + i, g.items);
    }).join(''), sections: gs.length };
  }
  function counts(id) {
    var n = 0; linksHere(id).forEach(function (g) { n += g.items.length; });
    return { discussion: discussionOf(id).length, history: acts(id).length, links: n };
  }

  return { article: article, discussion: discussion, history: history, version: version, isVersion: function (id, n) { return !!versionOf(id, n); },
    versionWhen: function (id, n) { var v = versionOf(id, n); return v ? C.when(v.at) : ''; }, editorSection: edSection, edText: edText, links: links, counts: counts, categories: categories, whatIs: whatIs,
    last: last, canShow: function (id) { return EXPLORE.canShow(id); }, wdiff: wdiff, typeWords: typeWords, inScope: inScope, namedIn: namedIn,
    kept: kept, more: more, who: who, link: link, txt: txt, line: line, lack: lack, standings: standings, badge: badge, title: title,
    firstSentence: firstSentence, asks: asks, alive: alive, named: named, reportsNewest: reportsNewest, reportedAt: reportedAt,
    UI: UI, LIST_WIN: LIST_WIN, CHANGES_WIN: CHANGES_WIN, TOC_AT: TOC_AT, DIFF_MAX_CELLS: DIFF_MAX_CELLS };
})();
