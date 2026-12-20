/* pane.js: a session's report saved as one page, and a piece's figures as the Wiki draws them (PANE). Until the Wiki
   became the only place a piece is read, this file also drew the Graph's pane; the Wiki's pages are wikipages.js's.

   A session's report, as the saved page draws it: the quiet line (package, kind, state, day); "Waiting in the
   terminal" with its last message while it waits; the headline; the context; the report's body (its markdown and the
   page's syntax, its headings the page's, a figure placed where an image line names one: CONTENT.reportBody); the
   report's own figures the body does not place; a planning session's packages, each with its current report's
   headline; the bullets under their questions (statement, badge, figures); "Not settled"; the questions it raised; the report's update lines
   (CONTENT.updateHTML, from their events); "Left with the session" (its minor findings) and its helpers.

   The reads: a session's reports are the reports whose `recorded` event is of that session; of them, "its report" is
   the one whose latest `reported` event is the newest. A package's (or the project's) current report is the report
   there whose latest `reported` event is the newest (the service's rule). A planning session's packages are the
   packages it recorded. The questions it raised are the questions recorded in that session (not by the user); what was
   left with it, the minor findings recorded in it that are not withdrawn.

   Saved as a page: PANE.page(rid, figs) is the whole file's text, made without the network (a test reads it):
   the report as drawn with every fold open and no action or link of the page in it (with an editor's page, that page
   first, then the report under "Source report": savedBody), its own small stylesheet, no script; each figure an image
   element whose address is a data address of its bytes (figs: {<hash>: {media, b64}}, read beforehand through the
   figure read), a figure whose media type is not an image named in words. Every text is escaped, its markdown and the page's syntax drawn as on the Wiki (CONTENT.para: a link to a piece is its words, a
   mark its badge, a link to a section a plain link to that heading of the file), figures and tables numbered
   (CONTENT.finishPage). PANE.fileName(rid) names the file. PANE.save(rid) finds the figures the page draws (figuresOf:
   the page drawn once with nothing read; not those the record says are no image), reads them, makes the page and
   hands it to the browser's download; a figure that cannot be read saves nothing, and
   PANE.saveNote(rid) says so under the button; a report no longer in the record is said in the status line.
   For the Wiki: figure(f, ui), a piece's figures at reading width, in the order they were added (CONTENT.figure);
   images(f, ui), only those drawn as images (CONTENT.isImage: a finding's page lists its other files apart);
   figureRows(f), their rows. */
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
  /* the number of a report's latest `reported` event (0 when none): which of two reports is the newer, whatever their dates */
  function lastReported(rid) { return idx().last[rid] || 0; }
  function sessionOfReport(rid) { var e = DB.rec(rid); return e ? e.session_id || e.actor_id : ''; }
  function bullets(rid) { return DB.targets(rid, 'includes').filter(function (f) { return DB.work(f); }); }
  function raisedQuestions(sid) { return byTime(madeUnder(sid, 'question').filter(function (q) { return DB.actor(q) !== DB.researcher(); })); }
  function leftWith(sid) { return byTime(madeUnder(sid, 'finding').filter(function (f) { return DB.level(f) !== 'major' && DB.state(f) !== 'withdrawn'; })); }
  function planned(sid) { return DB.madeBy(sid, 'scope').filter(function (p) { return DB.work(p).kind === 'package'; }); }

  /* ---------- the output: on the Wiki (links, texts whole) or on a saved page (plain, all open) ---------- */
  /* o = {ui, page}: ui is the place; page: a saved page (ui.page is set: CONTENT draws folds open, names plain; ui.figs
     the figures' bytes, or ui.want while the saving finds which it must read) */
  function nm(id, o, cls, text) { return CONTENT.go(id, o.ui, esc(text === undefined ? plain(DB.name(id)) : text), cls); }
  function ln(id, o, extra) { return '<div class="ln">' + mark(markOf(id)) + nm(id, o) + (extra || '') + '</div>'; }
  function txt(t, o, k, cls) { return CONTENT.text(t, o.ui, k, cls); }
  function fold(o, k, label, n, body) {   // a list with its title, open (a saved page has no script to open one)
    return '<section class="fd on"><h3 class="fdt">' + esc(label) + (n === null ? '' : ' · ' + n) + '</h3><div class="fdb">' + body() + '</div></section>';
  }
  /* a piece's figures that hold bytes, in the order they were added */
  function figureRows(f) { return DB.figures(f).map(function (fg) { return DB.work(fg); }).filter(function (fr) { return fr && fr.blob_hash; }); }
  function figureHTML(f, o) { return figureRows(f).map(function (fr) { return oneFigure(fr, o); }).join(''); }   // every figure of a piece, in order
  /* a figure at reading width, numbered on its page (CONTENT.figure: on a saved page its bytes from o.ui.figs); cap, a
     caption a text wrote for it where it places it, said instead of its own name and caption */
  function oneFigure(fr, o, cap) { return CONTENT.figure(fr, o.ui, cap); }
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
  var SAVE = {};   // a report whose saving failed: what to say under its button
  function bulletHTML(f, o) {
    return '<li><div class="stm">' + txt(DB.data(f).statement || DB.name(f), o, 'stm:' + f) + '</div> <span class="bm">' + CONTENT.badge(f, o.ui) + level(f, o, 'lower') + '</span>' + figureHTML(f, o) + '</li>';
  }
  /* a finding's Raise or Lower (which: the one this place offers), with the Wiki's ui.needs only (needs.js) */
  function level(f, o, which) { return o.ui && o.ui.needs && !o.page ? o.ui.needs.level(f, which, true) : ''; }

  /* ---------- a session's report, as the saved page draws it ---------- */
  /* o.sub: under the editor's page, as its "Source report": no article of its own, no quiet line nor session's name
     (the page has them), the headline as a line, the body's headings one level down */
  function reportHTML(sid, rid, o) {
    var w = DB.worker(sid), waiting = w.state === 'waiting' && w.last_message;
    var h = o.sub ? '' : '<article class="rep">' + quietLine(sid, rid ? DB.work(rid).scope_id : w.scope_id, o);
    if (o.page && !o.sub) h += '<p class="who">' + esc(plain(DB.name(sid))) + '</p>';
    if (waiting) h += '<div class="wait"><div class="wl">' + mark('waiting') + 'Waiting in the terminal</div>' + txt(w.last_message, o, 'wait') + '</div>';
    if (rid) {
      var own = ownParts(rid, o);
      h += own.headline + own.context + own.text + own.figures;
      var packs = planned(sid);
      if (packs.length) h += '<div class="pls">' + packs.map(function (p) {
        var cr = currentReport(p);
        return '<div class="pl">' + (cr ? nm(cr, o, 'pn', plain(DB.name(p))) + ' <span class="ph">' + esc(plain(DB.data(cr).headline || DB.name(cr))) + '</span>' : nm(p, o, 'pn') + ' <span class="ph quiet">no report yet</span>') + '</div>';
      }).join('') + '</div>';
      h += own.body;
    }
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
    return h + '</div>' + (o.sub ? '' : '</article>');
  }
  /* The saved page's body: the session's report as above; with an editor's page (CONTENT.editorPage), the quiet line,
     the session's name, the editor's title and text, and then the session's report under "Source report", whole: a
     file has no script to open a fold, and the saved file is the reader's own copy of the session's account, which
     holds what the editor's text leaves out (its full text, the findings it lists with their figures, its updates,
     what was left with the session). */
  var SOURCE = 'Source report', SOURCE_SAYS = 'The session’s own report, as it wrote it for the record. The editor wrote the page above from it.';
  function savedBody(sid, rid, o) {
    var ep = CONTENT.editorPage(rid);
    if (!ep) return reportHTML(sid, rid, o);
    return '<article class="rep">' + quietLine(sid, DB.work(rid).scope_id, o) + '<p class="who">' + esc(plain(DB.name(sid))) + '</p>' +
      '<h1>' + esc(ep.title || plain(DB.data(rid).headline || DB.name(rid))) + '</h1>' + CONTENT.names(CONTENT.para(ep.body, '', { ui: o.ui, heads: 'page' }), false, o.ui) +
      '<section class="srcr"><h2>' + esc(SOURCE) + '</h2><p class="quiet">' + esc(SOURCE_SAYS) + '</p>' + reportHTML(sid, rid, { ui: o.ui, page: true, sub: true }) + '</section></article>';
  }
  /* A report's own parts, as the Wiki and the saved page draw them: headline, context, body (its bullets under their
     questions, what is not settled), updates (its dated update lines). The rest of a session's report (where the
     session waits, a planning session's packages, its questions, what was left with it) is the session's. */
  function ownParts(rid, o) {
    var d = DB.data(rid), body = '', g = byQuestion(bullets(rid)), put = Object.create(null);
    var text = CONTENT.reportBody(rid, o.ui, 'body', '', function (fr, cap) { put[fr.id] = 1; return oneFigure(fr, o, cap); }, o.sub ? 'sub' : '');
    var figs = figureRows(rid).filter(function (fr) { return !put[fr.id]; }).map(function (fr) { return oneFigure(fr, o); }).join('');
    g.order.forEach(function (q) { body += '<section class="rq"><h3>' + (q ? nm(q, o) : 'With no question') + '</h3><ul class="bl">' + g.by[q].map(function (f) { return bulletHTML(f, o); }).join('') + '</ul></section>'; });
    if (d.unsure) body += '<section class="rs"><h3>Not settled</h3>' + txt(d.unsure, o, 'unsure') + '</section>';
    var ups = DB.eventsOf(rid).filter(function (e) { return e.verb === 'updated'; });
    return { headline: o.sub ? '<p class="headline">' + esc(plain(d.headline || DB.name(rid))) + '</p>' : '<h1>' + esc(plain(d.headline || DB.name(rid))) + '</h1>', context: txt(d.context, o, 'ctx', 'lead'), text: text, figures: figs, body: body,
      updates: ups.length ? '<section class="rs"><h3>Updates</h3><ul class="upd">' + ups.map(function (e) { return '<li>' + CONTENT.updateHTML(e, o.ui) + '</li>'; }).join('') + '</ul></section>' : '' };
  }
  /* ---------- the report saved as a page ---------- */
  /* its own stylesheet: light, plain, readable printed; it loads nothing. A text's markdown (CONTENT.para: headings,
     lists, code, tables, a figure its body places, each of class md; formulas as finished MathML, in the system's math
     fonts) is drawn here as on the Wiki, its headings below the report's own. */
  var PAGE_CSS = 'body{margin:0;background:#fff;color:#1d1f22;font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}' +
    'main{max-width:46em;margin:0 auto;padding:28px 22px 48px}' +
    '.quiet{color:#5e6166;font-size:13px}.who{color:#5e6166;margin:2px 0 0}' +
    'h1{font-size:23px;line-height:1.3;margin:10px 0 12px}h2{font-size:19px;margin:6px 0}' +
    'h3{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:#5e6166;margin:20px 0 6px}' +
    '.rq h3{font-size:15px;text-transform:none;letter-spacing:0;color:#1d1f22}' +
    'p{margin:0 0 10px;white-space:pre-wrap}.lead{font-size:16px}.bm .bdg{margin-left:4px}' +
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
    'math{font-family:"Cambria Math","STIX Two Math","STIXTwoMath-Regular","Noto Sans Math","NotoSansMath-Regular",math;font-style:normal;font-weight:normal;line-height:normal;letter-spacing:normal;text-indent:0;text-transform:none;direction:ltr}' +
    'math.tml-display{display:block;width:100%}.md.mth{margin:0 0 10px;overflow-x:auto;overflow-y:hidden}.tml-right{text-align:right}.tml-left{text-align:left}' +
    '.srcr{margin-top:30px;border-top:2px solid #c9c9c3;padding-top:2px}.headline{font-weight:650;font-size:16px}' +
    'h2.md{font-size:19px;margin:18px 0 6px}h3.md{font-size:16px;text-transform:none;letter-spacing:0;color:#1d1f22;margin:14px 0 4px}' +
    '.fig img{width:100%;max-height:none;height:auto}.fnum,.tnum{color:#1d1f22}.md.tcap{font-size:13px;color:#5e6166;margin:-4px 0 12px}' +
    '.bdg{display:inline-block;font-size:11.5px;line-height:17px;white-space:nowrap;border-radius:9px;padding:0 7px;margin:0 1px;vertical-align:1px;color:#5e6166;background:#eeeeeb}' +
    '.bdg .mk{margin-right:3px}.b-ok{color:#14866d;background:#e3f4ee}.b-obj{color:#b32424;background:#fbe7e7;font-weight:600}.b-unk{background:none;border:1px dashed #c9c9c3;line-height:15px}' +
    '.b-open{color:#a35200;background:#fdf0e1}.bdgp{white-space:nowrap}.bdgp .bdg{margin-right:0}' +
    '@media print{main{max-width:none;padding:0}a{color:inherit}}';
  function page(rid, figs) {
    var sid = sessionOfReport(rid);
    if (!DB.work(rid) || !DB.worker(sid)) throw new Error('no report of a session to save');
    var o = { ui: { page: true, key: 'page:' + rid, figs: figs || {} }, page: true }, ep = CONTENT.editorPage(rid), title = ep && ep.title ? ep.title : plain(DB.data(rid).headline || DB.name(rid));
    return '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n' +
      '<title>' + esc(title) + '</title>\n<style>' + PAGE_CSS + '</style>\n</head>\n<body>\n<main>\n' + CONTENT.finishPage(savedBody(sid, rid, o), null) +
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
  /* the figures the saved page draws: the page drawn once with nothing read, each figure noting its hash (a file the
     record says is no image is named in words, not read): {hash: name} */
  function figuresOf(rid) {
    var sid = sessionOfReport(rid), want = {};
    if (DB.work(rid) && DB.worker(sid)) savedBody(sid, rid, { ui: { page: true, key: 'page:' + rid, want: want }, page: true });
    return want;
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
    if (!DB.work(rid)) { SHELL.confirm('Not saved: that report is no longer in the record.'); SHELL.draw(); return; }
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

  /* what a failed save says under its button ('' when nothing failed) */
  function saveNote(rid) { return SAVE[rid] ? '<p class="say">' + esc(SAVE[rid]) + '</p>' : ''; }

  return { page: page, fileName: fileName, save: save, saveNote: saveNote,
    figure: function (f, ui) { return figureHTML(f, { ui: ui }); }, figureRows: figureRows,
    images: function (f, ui) { return figureRows(f).filter(CONTENT.isImage).map(function (fr) { return oneFigure(fr, { ui: ui }); }).join(''); },
    reportsOf: reportsOf, reportOf: reportOf, currentReport: currentReport, lastReported: lastReported, sessionOfReport: sessionOfReport, bullets: bullets,
    raisedQuestions: raisedQuestions, leftWith: leftWith };
})();
