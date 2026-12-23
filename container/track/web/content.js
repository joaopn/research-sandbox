/* content.js: the small helpers every view of the Research page writes its HTML with. No state and no DOM.
     esc(text)                       text made safe inside HTML, attributes included
     cut(text, n)                    text cut to n characters, the cut marked with "…"
     day(time), hm(time)             a time of the record (UTC, as the service writes it) as the day ("8 Dec") and the
                                     hour ("14:03") where the browser is
     para(text, cls, opt)            text as paragraphs (a blank line parts two), its markdown drawn: headings, bold,
                                     italic, code, code blocks, lists, tables with their captions, formulas (LaTeX
                                     between $ or $$, typeset by Temml as the browser's MathML), and the page's own
                                     syntax: a link to a piece, a link to a section, a mark, a placed figure; not other
                                     links or images, nor HTML (below, "a text's markdown"); cls is the paragraphs'
                                     class. opt, all optional: ui, the place the text is drawn in (go's: a link leads
                                     somewhere only with one, not on a saved page); heads 'page', a text whose own
                                     headings are the page's (# and ## as h2, ### as h3, deeper as h4: a report's body,
                                     the editor's page), or 'sub', one level below them (# and ## as h3, ### as h4,
                                     deeper as h5: a report's body under a page's own section, "Source report");
                                     image(handle, caption), asked first for a figure line (a report's body: reportBody),
                                     the HTML it gives or '' for the drawing every text gets
     figure(fileRow, ui, caption)    a figure at reading width with its caption (the one a text placing it wrote, else its
                                     name and its own caption) and the mark the page numbers it by (finishPage). On
                                     the Wiki (ui.needs) a click expands it (expandable); elsewhere a click opens the
                                     piece it belongs to. A file the record says is no image is named in one
                                     quiet line (on the live page with its download). On a saved page (ui.page) its
                                     image is a data address of the bytes in ui.figs ({<hash>: {media, b64}}); with
                                     ui.want instead (the saving's first pass) it notes the hash it needs and draws nothing
     isImage(fileRow)                whether figure draws it as an image: its media type is left out or names an image
     expandable(fileRow, img)        a figure's image on the Wiki: img (its HTML) in a button that expands it over the page
                                     (wk-fig <file id>, wiki.js), with its card on pointing
     badge(id, ui)                   the small badge a mark draws: a finding's standing (checked, objected, kept over
                                     objection, being checked, not checked; minor for one not raised; withdrawn), a
                                     question's, a decision's or a package's state, a check's outcome, any other
                                     piece's kind; a link to its piece (go), with its card on pointing, wherever names
                                     are links
     finishPage(html, at)            a whole page's last pass: its figures and its tables numbered in order ("Figure 1.",
                                     "Table 1."), each heading given an id, and each link to a section made a link to the
                                     heading of that title on the page (case and punctuation aside), or left as its
                                     words when the page has none. at: the page's address (the Wiki: the link scrolls,
                                     wk-sec <heading id>), or null (a saved page: a plain link to the heading's id)
     foldText(text, ui, key, cls, opt)  a long text: its first whole blocks and "Show all"; ui = {open: {key: true}} says which
                                     folds of a place are open. The button is data-a="tog" data-x="<key>": the view's
                                     act() turns ui.open[key] on or off and draws again. With ui.whole (the Wiki) or
                                     ui.page a text is always whole, with no button.
     isOpen(ui, key)                 whether a fold is open
     names(html, keep), plain(text)  the handles (w12) in a text shown as their pieces' names (below); HANDLE, the
                                     pattern of a handle in a text (global: read it with replace or match)
     unhandle(text, handle)          a sentence of the service for the status line: the handle the page sent, and
                                     every other handle, as its piece's name (below)
     cap, plural, bytes              a word with a capital, a word's plural, a size in bytes in words
     dayKey(time), dayLong(time)     the day of a time where the browser is, as yyyy-mm-dd and as "Monday 8 December"
     whoName(id)                     what a line calls a worker: its name (what it was asked, cut; "You" for the user)
     sessionAddress(id)              the address of a session's or a helper's record in the Sessions view, or ''
     mark(m), standingHTML(id)       the drawing of a state (checked, objected, ...); a finding's standing in words
     actions(events)                 the events (in time order) as actions: one list per action, oldest first (below)
     actionHTML(events, who, pn)     one line in words for the events of one action (the same worker, the same piece,
                                     the same verb, one after the other): who, what, which piece and the fields; who,
                                     when given, is the HTML of who did it (else the worker's name, plain); pn, when
                                     given, the HTML of the piece's name ('' leaves it out: a line on its own page)
     fieldWord(field), VALUED        how a line names a field; the fields named with their value (state, level, ...)
     optionsHTML(id, ui)             a decision's options: each its text, cost and what it would change, the
                                     recommended and the chosen marked; with ui.needs (the Wiki), each option's Choose
                                     button under it, as ui.needs.choose(id, i) draws it (needs.js)
     go(id, ui, inner, cls)          a name that carries what it names: the one place a name gets its link, to the
                                     place the thing lives (placeOf), with data-peek (its card on pointing, peek.js).
                                     With ui.page (a page saved to a file) or no ui, a name is plain text: no link.
     placeOf(id)                     where a thing lives, as an address without its #, or '' (the user; a thing gone):
                                     a question, finding, decision, note, reference, report, tag, the project or a
                                     package its article in the Wiki (wiki/<id>); a check the article of the finding it
                                     checks; a file the article of the piece that shows it as a figure (or keeps it, a
                                     source's document), its own article when none does; a session its record in
                                     Sessions (sessions/<id>), a helper its record under its session
                                     (sessions/<session>/<helper>, or its session's when it was started by another
                                     helper); a check's run, which has no chat, the article of the finding it checked;
                                     a registered job, which has none either, its session's record
     text(t, ui, k, cls, opt), key(ui, k)  a long text, folded in its place, its handles as names (opt as para's); a
                                     fold's key
     updateHTML(event)               a report's update line, drawn from its event
     reportBody(rid, ui, k, cls, draw, heads)  a report's body (data.body, markdown), folded in its place, its own
                                     headings the page's (heads 'sub': one level below them), without a first heading
                                     that only repeats its headline; an image line ![caption](w12) naming a file that
                                     holds bytes drawn as draw(fileRow, caption) (the caller notes which figures the
                                     body placed); '' with no body
     editorPage(id)                  the page the editor wrote for a report or a scope (data.page, Markdown whose first
                                     line is "# <title>"), as {title: its title, plain (its links as their words, its
                                     marks and emphasis left out, its handles as names), body: the text after that
                                     line}; null for any other piece, and for one with no page (a report recorded
                                     before the editor, at an import, a record of an older lab image)
     lineWords(t)                    a line of the page's syntax (a page's or a section's title) as plain words, the way
                                     editorPage gives a title
     keptFile(id), fileLink(fileRow) the file a source keeps (its `keeps` link: a paper's PDF, a table), and the line that
                                     names a file: its name as a download of its bytes (api/figure/<hash>), its type and
                                     size; in an offline copy, which holds only image figures, its name and that it is
                                     not in the copy
   With ui.page every fold is open and shows no button: a page with no script cannot open one.
   Every text an agent or a tool wrote goes in through esc; no id and no handle is put in any text, title or label. */
var CONTENT = (function () {
  'use strict';
  var MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  function esc(s) { return String(s === null || s === undefined ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;'); }
  function cut(s, n) { s = String(s || ''); return s.length > n ? s.slice(0, Math.max(1, n - 1)).replace(/\s+$/, '') + '…' : s; }
  function two(n) { return (n < 10 ? '0' : '') + n; }
  function day(ts) { if (!ts) return ''; var d = new Date(ts); return d.getDate() + ' ' + MON[d.getMonth()]; }
  function hm(ts) { if (!ts) return ''; var d = new Date(ts); return two(d.getHours()) + ':' + two(d.getMinutes()); }
  function isOpen(ui, k) { return !!(ui && (ui.page || (ui.open && ui.open[k]))); }
  function para(text, cls, opt) { return withCtx(opt, function () { return blocksOf(String(text || '')).map(function (b) { return drawBlock(b, cls); }).join(''); }); }
  /* fn() with the text's place (CTX: opt.ui, opt.heads, opt.image) set for the drawing of its blocks, put back after */
  var CTX = {};
  function withCtx(opt, fn) {
    var was = CTX; opt = opt || {};
    CTX = { ui: opt.ui || null, heads: opt.heads || '', image: typeof opt.image === 'function' ? opt.image : null };
    try { return fn(); } finally { CTX = was; }
  }
  /* a long text: longer than about a screen it shows its first blocks (a single long paragraph: up to the end of a
     sentence) and "Show all"; the text itself is unchanged. A block is cut whole: a list with its nested items and its
     inner paragraphs, a code block, a table, a placed figure, a heading, a paragraph. */
  var FOLD_AT = 1500;   // characters: about a screen of a reading column at 1366 x 768 (some 30 lines of 50 characters)
  var KEEP = 600;       // characters shown while folded: the first blocks, about a third of a screen
  function foldText(text, ui, key, cls, opt) { return withCtx(opt, function () { return folded(String(text || ''), ui, key, cls, opt); }); }
  function folded(text, ui, key, cls, opt) {
    if (text.length <= FOLD_AT || (ui && (ui.page || ui.whole))) return para(text, cls, opt);
    var open = isOpen(ui, key), btn = '<div class="tfold"><button type="button" class="act quiet" data-a="tog" data-x="' + esc(key) + '" aria-expanded="' + open + '">' + (open ? 'Show less' : 'Show all') + '</button></div>';
    if (open) return para(text, cls, opt) + btn;
    var bs = blocksOf(text), head = [], n = 0;
    for (var i = 0; i < bs.length && (!head.length || n + bs[i].n <= KEEP); i++) { head.push(bs[i]); n += bs[i].n; }
    var last = head[head.length - 1];
    if (last.t === 'p' && last.text.length > KEEP * 2) {   // one long paragraph: up to the first end of a sentence after KEEP characters, outside a formula
      var s = last.text, re = /[.?!;:](?=\s)/g, m, fs = [], f; re.lastIndex = KEEP;
      MATH.lastIndex = 0; while ((f = MATH.exec(s))) fs.push([f.index, f.index + f[0].length]);
      do m = re.exec(s); while (m && fs.some(function (r) { return m.index > r[0] && m.index < r[1]; }));
      if (m && m.index < s.length - 40) head[head.length - 1] = { t: 'p', text: s.slice(0, m.index + 1) + ' …', n: last.n };
    }
    return head.map(function (b) { return drawBlock(b, cls); }).join('') + btn;
  }

  /* ---------- a text's markdown ---------- */
  /* What is drawn: headings (# to ######, as h4, h5 and h6: smaller than the titles around a text), paragraphs (a single
     newline in one stays a line break: the paragraphs are white-space: pre-wrap where texts are shown), **bold**,
     *italic*, `code`, fenced code blocks (``` or ~~~), bullet (- or *) and numbered (1., 0., ...) lists nested by
     indentation, a list item holding further paragraphs, lists or code blocks indented under it, tables as GitHub
     writes them (a header row, a separator row of --- cells, :--: centred and --: at the right, then the body's rows
     up to a blank line; a cell's \| is a | in it; a row short of cells is filled, a longer one cut to the header's),
     and its caption: the first line after it that is not blank, when it reads "Table: <caption>" (drawn under it,
     numbered by finishPage), and formulas written in LaTeX (formula): $...$ inside a line (the opening $ not followed
     by a space, the closing $ not after a space nor before a digit, so that "$5 and $10" stays text; a \$ or a $$
     opens none), and a display formula, $$ on a line of its own, its lines, $$ on a line of its own (or $$...$$ alone
     on a line), with no blank line inside; a formula is read after the code spans and before everything else, so
     nothing reaches into it, and one that cannot be read is drawn as its source in code type.
     The page's own syntax, for agents' texts, which name pieces by their handles (w12); no handle is ever shown:
       [words](w12)   the words as a link to where the piece lives (go), with its card on pointing; plain words on a
                      saved page, and where w12 names no piece
       [words](#Title) the words as a link to the section of that title on the same page (finishPage: case and
                      punctuation aside); plain words where the page has none, or nothing resolves it
       [w12]          (not followed by a "(") the piece's badge (badge); dropped, with the spaces before it, where w12
                      names no piece. Several in a row sit side by side. Punctuation right after it (. , ; : ) ? !)
                      is drawn with it as one piece (class bdgp), with no gap and no line break between them.
       ![caption](w12) on a line of its own: the figure (figure) when w12 is a file that holds bytes; the file's name as
                      a link (go) and the caption when it is a file without bytes; else one quiet line with the
                      caption; inside a line it reads as [caption](w12)
     Not drawn: other links and images, rules, quotes, raw HTML: they stay as written (HTML escaped like all text).
     Every character is escaped; the only tags are the drawing's own, each with the class md. Markup that does not
     close (a lone **, a lone backtick, a fence without its closing fence) stays as written; inside code nothing else
     is drawn. A text with no block of markdown keeps its paragraphs exactly as before markdown was drawn (split at
     blank lines, as written). */
  var BLANK = /^[ \t]*$/;
  var HEAD = /^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$/;
  var FENCE = /^( {0,3})(`{3,}(?=[^`]*$)|~{3,})/;
  var FENCE_END = /^ {0,3}(`{3,}|~{3,})[ \t]*$/;
  var ITEM = /^( *)([-*]|(\d{1,9})\.)([ \t]+)(\S.*)$/;
  var ITEM_PAD = 4;   // CommonMark's rule: more spaces than this after a marker belong to the item's text, not to its indent
  function headOf(l) { var m = HEAD.exec(l); return m && m[2].trim() ? m : null; }
  /* a fenced code block starting at line i: {end, text}, or null when it is none or never closes */
  function fenceAt(ls, i) {
    var m = FENCE.exec(ls[i]); if (!m) return null;
    for (var j = i + 1; j < ls.length; j++) {
      var e = FENCE_END.exec(ls[j]);
      if (e && e[1].charAt(0) === m[2].charAt(0) && e[1].length >= m[2].length) {
        var pad = new RegExp('^ {0,' + m[1].length + '}');
        return { end: j + 1, text: ls.slice(i + 1, j).map(function (l) { return l.replace(pad, ''); }).join('\n') };
      }
    }
    return null;
  }
  /* a table starting at line i (its header row; the separator row after it, with as many cells): {end, head, align,
     rows}, or null. Both rows hold a |; a separator cell is one dash or more, with a colon at either end or none. */
  var SEP_CELL = /^(:?)-+(:?)$/;
  function cellsOf(l) {
    var s = l.trim(), out = [], cur = '';
    if (s.charAt(0) === '|') s = s.slice(1);
    if (s.charAt(s.length - 1) === '|' && s.charAt(s.length - 2) !== '\\') s = s.slice(0, -1);
    for (var i = 0; i < s.length; i++) {
      var c = s.charAt(i);
      if (c === '\\' && s.charAt(i + 1) === '|') { cur += '|'; i++; continue; }
      if (c === '|') { out.push(cur.trim()); cur = ''; continue; }
      cur += c;
    }
    out.push(cur.trim());
    return out;
  }
  function tableAt(ls, i) {
    if (i + 1 >= ls.length || ls[i].indexOf('|') < 0 || ls[i + 1].indexOf('|') < 0 || indentOf(ls[i]) > 3) return null;
    var head = cellsOf(ls[i]), seps = cellsOf(ls[i + 1]), align = [];
    if (head.length !== seps.length) return null;
    for (var k = 0; k < seps.length; k++) { var m = SEP_CELL.exec(seps[k]); if (!m) return null; align.push(m[1] && m[2] ? 'c' : m[2] ? 'r' : ''); }
    var rows = [], j = i + 2;
    for (; j < ls.length && !BLANK.test(ls[j]) && !headOf(ls[j]) && !fenceAt(ls, j) && !ITEM.test(ls[j]) && !IMAGE_LINE.test(ls[j]) && !TABLE_CAP.test(ls[j]); j++) {
      var cs = cellsOf(ls[j]);
      rows.push(head.map(function (x, n) { return n < cs.length ? cs[n] : ''; }));
    }
    var k = j; while (k < ls.length && BLANK.test(ls[k])) k++;   // its caption: the next line that is not blank
    var cap = k < ls.length ? TABLE_CAP.exec(ls[k]) : null;
    return { end: cap ? k + 1 : j, head: head, align: align, rows: rows, cap: cap ? cap[1] : '' };
  }
  var TABLE_CAP = /^ {0,3}Table:[ \t]+(\S.*?)[ \t]*$/;
  /* a line that is a placed figure: ![caption](w12) and nothing else */
  var IMAGE_LINE = /^ {0,3}!\[([^\]\n]*)\]\((w[0-9]+)\)[ \t]*$/;
  /* what a figure line draws: what the text's own resolver gives (a report's body), else the figure the handle names,
     else, for a file kept by its path without its bytes, its name (go) and its caption as a plain paragraph, else one
     quiet line with its caption */
  function figureLine(h, cap) {
    var own = CTX.image ? CTX.image(h, cap) : '';
    if (own) return own;
    var p = DB.byHandle(h);
    if (p && p.type === 'file' && p.blob_hash) return figure(p, CTX.ui, cap);
    if (p && p.type === 'file') return '<p>' + go(p.id, CTX.ui, esc(plain(p.name))) + (cap.trim() ? ': ' + inline(cap) : '') + '</p>';
    return '<p class="nofig">A figure that cannot be shown here' + (cap.trim() ? ': ' + inline(cap) : '.') + '</p>';
  }
  /* a display formula starting at line i: {end, text}, or null when it is none, never closes, or holds a blank line */
  var MATH_FENCE = /^ {0,3}\$\$[ \t]*$/, MATH_LINE = /^ {0,3}\$\$(?!\$)(.*?\S.*?)\$\$[ \t]*$/;
  function mathAt(ls, i) {
    var m = MATH_LINE.exec(ls[i]);
    if (m) return m[1].indexOf('$$') < 0 ? { end: i + 1, text: m[1] } : null;
    if (!MATH_FENCE.test(ls[i])) return null;
    for (var j = i + 1; j < ls.length && !BLANK.test(ls[j]); j++) if (MATH_FENCE.test(ls[j])) return j > i + 1 ? { end: j + 1, text: ls.slice(i + 1, j).join('\n') } : null;
    return null;
  }
  /* a line that ends a paragraph without a blank line: a heading, a fence that closes, a display formula, a bullet, a
     list numbered from 1, a table's header row, a placed figure */
  function interrupts(ls, i) { var m = ITEM.exec(ls[i]); return !!(headOf(ls[i]) || fenceAt(ls, i) || mathAt(ls, i) || (m && (!m[3] || +m[3] === 1)) || tableAt(ls, i) || IMAGE_LINE.test(ls[i])); }
  function span(ls, s, e) { var n = Math.max(0, e - s - 1); for (var k = s; k < e; k++) n += ls[k].length; return n; }
  function indentOf(l) { return /^ */.exec(l)[0].length; }
  /* the blocks of lines: {t: 'p', text} | {t: 'h', level, text} | {t: 'code', text} | {t: 'list', num, start, items:
     [blocks]} | {t: 'table', head, align, rows, cap} | {t: 'img', html} | {t: 'math', text}; n, each block's length
     in the text (the fold counts it) */
  function blocks(ls) {
    var out = [], i = 0;
    while (i < ls.length) {
      var l = ls[i], f, h, tb, im, s = i;
      if (BLANK.test(l)) { i++; continue; }
      if ((f = fenceAt(ls, i))) { out.push({ t: 'code', text: f.text, n: span(ls, i, f.end) }); i = f.end; continue; }
      if ((f = mathAt(ls, i))) { out.push({ t: 'math', text: f.text, n: span(ls, i, f.end) }); i = f.end; continue; }
      if ((h = headOf(l))) { out.push({ t: 'h', level: h[1].length, text: h[2], n: l.length }); i++; continue; }
      if ((tb = tableAt(ls, i))) { out.push({ t: 'table', head: tb.head, align: tb.align, rows: tb.rows, cap: tb.cap, n: span(ls, i, tb.end) }); i = tb.end; continue; }
      if ((im = IMAGE_LINE.exec(l))) { out.push({ t: 'img', html: figureLine(im[2], im[1]), n: l.length }); i++; continue; }
      if (ITEM.test(l)) { var r = list(ls, i); out.push(r.b); i = r.end; continue; }
      for (i++; i < ls.length && !BLANK.test(ls[i]) && !interrupts(ls, i); i++) {}
      out.push({ t: 'p', text: ls.slice(s, i).map(function (x) { return x.replace(/^[ \t]+/, ''); }).join('\n'), n: span(ls, s, i) });
    }
    return out;
  }
  /* a list starting at line i: its items while they have its kind of marker; an item holds the lines indented to its
     text's column, the blank lines between them, and a line that carries on its paragraph without indent */
  function list(ls, i) {
    var m0 = ITEM.exec(ls[i]), num = !!m0[3], items = [], s = i;
    while (i < ls.length) {
      var m = ITEM.exec(ls[i]);
      if (!m || !!m[3] !== num || (!num && m[2] !== m0[2])) break;
      var c = m[1].length + m[2].length + (m[4].length > ITEM_PAD ? 1 : m[4].length), body = [m[5]], j = i + 1, gap = false;
      while (j < ls.length) {
        var l = ls[j];
        if (BLANK.test(l)) body.push('');
        else if (indentOf(l) >= c) body.push(l.slice(c));
        else if (!gap && !ITEM.test(l) && !headOf(l) && !FENCE.test(l) && !FENCE.test(body[body.length - 1])) body.push(l.replace(/^ +/, ''));
        else break;
        gap = BLANK.test(l); j++;
      }
      while (body.length > 1 && body[body.length - 1] === '') body.pop();
      items.push(blocks(body));
      i = j;
    }
    return { b: { t: 'list', num: num, start: num ? +m0[3] : 1, items: items, n: span(ls, s, i) }, end: i };
  }
  /* a text's top blocks; with no block of markdown in it, its paragraphs split at blank lines as they are written */
  function blocksOf(text) {
    var bs = blocks(text.split(/\r?\n/).map(function (l) { return l.replace(/^[ \t]+/, function (w) { return w.replace(/\t/g, '    '); }); }));
    if (bs.every(function (b) { return b.t === 'p'; })) return text.split(/\n{2,}/).filter(function (p) { return p.trim(); }).map(function (p) { return { t: 'p', text: p, n: p.length }; });
    return bs;
  }
  /* a heading's element: smaller than the titles around a text (# as h4), or, in a text whose headings are the page's
     (CTX.heads 'page': a report's body, the editor's page), the page's own sections (# and ## as h2, ### as h3, deeper
     as h4), or one level below them (CTX.heads 'sub': a report's body inside a section of the page) */
  function headLevel(n) {
    if (CTX.heads === 'page') return n <= 2 ? 2 : n === 3 ? 3 : 4;
    if (CTX.heads === 'sub') return n <= 2 ? 3 : n === 3 ? 4 : 5;
    return Math.min(6, n + 3);
  }
  function drawBlock(b, cls) {
    if (b.t === 'p') return '<p' + (cls ? ' class="' + cls + '"' : '') + '>' + inline(b.text) + '</p>';
    if (b.t === 'h') { var hl = 'h' + headLevel(b.level); return '<' + hl + ' class="md">' + inline(b.text, true) + '</' + hl + '>'; }
    if (b.t === 'code') return '<pre class="md"><code>' + esc(b.text) + '</code></pre>';
    if (b.t === 'math') { var fm = formula(b.text, true); return fm ? '<div class="md mth">' + fm + '</div>' : '<pre class="md"><code>' + esc('$$\n' + b.text + '\n$$') + '</code></pre>'; }
    if (b.t === 'img') return '<div class="md mdfig">' + b.html + '</div>';
    if (b.t === 'table') {
      var cell = function (tag, row) { return '<tr>' + row.map(function (c, k) { return '<' + tag + (b.align[k] ? ' class="a' + b.align[k] + '"' : '') + '>' + inline(c) + '</' + tag + '>'; }).join('') + '</tr>'; };
      return '<div class="md tbl"><table class="md"><thead>' + cell('th', b.head) + '</thead>' +
        (b.rows.length ? '<tbody>' + b.rows.map(function (r) { return cell('td', r); }).join('') + '</tbody>' : '') + '</table></div>' +
        (b.cap ? '<div class="md tcap">' + TNUM + inline(b.cap) + '</div>' : '');
    }
    var tag = b.num ? 'ol' : 'ul';
    return '<' + tag + ' class="md"' + (b.num && b.start !== 1 ? ' start="' + b.start + '"' : '') + '>' + b.items.map(function (bs) {
      return '<li>' + bs.map(function (x, k) { return k === 0 && x.t === 'p' ? inline(x.text, true) : drawBlock(x, cls); }).join('') + '</li>';
    }).join('') + '</' + tag + '>';
  }
  /* a line's or a paragraph's own markup: code spans first (a run of backticks closed by a run as long), then the
     formulas outside them (MATH), then the page's links and marks outside both (TOKEN), then **bold** and *italic* over
     the rest, the code spans, formulas, links and marks standing in them as plain characters; br: a newline as <br>
     (in a list item or a heading, which are not pre-wrap) */
  /* a formula inside a line: $, a character that is no space (nor a $), up to a $ that no space comes before and no
     digit (nor a $) after; a $ after a \ or a $ opens none, a \$ inside is the formula's own; never across a code span
     (\u0002 in what it reads) */
  var MATH = /(?<![\\$])\$(?![\s$])((?:\\[^\u0002]|[^\\$\u0002])+?)(?<!\s)\$(?![0-9$])/g;
  /* a formula's MathML, typeset by Temml (temml.js, loaded before this file) as the browser draws it; '' when it cannot
     be read or the page has no Temml (a copy of the page without the file) */
  function formula(src, display) {
    if (typeof temml === 'undefined') return '';
    try { return temml.renderToString(src, { displayMode: display, throwOnError: true }); } catch (e) { return ''; }
  }
  var BOLD = /\*\*([^\s*](?:[\s\S]*?[^\s*])?)\*\*/g;
  var ITAL = /\*([^\s*\u0001](?:[^*\u0001]*[^\s*\u0001])?)\*/g;   // never across a bold's stars (\u0001 in the mask)
  /* a link to a piece or to a section ([words](w12), [words](#Title), an inline ![caption](w12)), or a mark [w12]; the
     code spans are \u0002 in what it reads, so it never starts, ends or reaches inside one */
  var TOKEN = /(!?)\[([^\[\]\n\u0002]+)\]\((w[0-9]+|#[^()\n\u0002]+)\)|\[(w[0-9]+)\](?!\()/g;
  var MARK_PUNCT = /^[.,;:)?!]+/;   // what ends a sentence or a clause right after a mark: it stays with the badge
  function token(m) {
    if (m[4]) { var p = DB.byHandle(m[4]); return p ? badge(p.id, CTX.ui) : ''; }
    var words = esc(plain(m[2]));   // its handles as names, as plain text: a link holds no other link
    if (m[3].charAt(0) === '#') return '<span class="md-sec" data-sec="' + esc(secKey(m[3].slice(1))) + '">' + words + '</span>';
    var q = DB.byHandle(m[3]);
    return q && linking(CTX.ui) ? go(q.id, CTX.ui, words, 'md-pl') : words;
  }
  function inline(s, br) {
    function txt(x) { x = esc(x); return br ? x.replace(/\n/g, '<br>') : x; }
    if (!/[*`\[$]/.test(s)) return txt(s);
    var at = [], codes = [], mask = '', i = 0, k = 0;   // at[p]: the tags before character p
    while (i < s.length) {
      var t = /`+/g; t.lastIndex = i; var m = t.exec(s);
      if (!m) break;
      var close = new RegExp('(?<!`)' + m[0] + '(?!`)', 'g'); close.lastIndex = m.index + m[0].length; var e = close.exec(s);
      if (!e) { i = m.index + m[0].length; continue; }   // a run never closed: as written
      codes.push([m.index, e.index + e[0].length, '<code class="md">' + esc(s.slice(m.index + m[0].length, e.index)) + '</code>']);
      i = e.index + e[0].length;
    }
    function blank(c) { bare = bare.slice(0, c[0]) + '\u0002'.repeat(c[1] - c[0]) + bare.slice(c[1]); }
    var bare = s; codes.forEach(blank);
    var held = codes.length; MATH.lastIndex = 0;
    while ((m = MATH.exec(bare))) codes.push([m.index, m.index + m[0].length, formula(m[1], false) || '<code class="md">' + esc(m[0]) + '</code>']);   // a formula: read raw, held like a code span
    codes.slice(held).forEach(blank);
    TOKEN.lastIndex = 0;
    while ((m = TOKEN.exec(bare))) {
      var a = m.index, z = m.index + m[0].length, h = token(m), pu;
      if (!h) while (a > 0 && (bare.charAt(a - 1) === ' ' || bare.charAt(a - 1) === '\t')) a--;   // a mark that names nothing: gone, with the spaces before it
      else if (m[4] && (pu = MARK_PUNCT.exec(bare.slice(z)))) { h = '<span class="bdgp">' + h + esc(pu[0]) + '</span>'; z += pu[0].length; TOKEN.lastIndex = z; }   // a badge and the punctuation right after it: one piece, never parted at a line's end
      codes.push([a, z, h]);
    }
    codes.sort(function (x, y) { return x[0] - y[0]; });
    codes.forEach(function (c) { mask += s.slice(k, c[0]) + 'x'.repeat(c[1] - c[0]); k = c[1]; });   // a code span, a link, a mark: plain characters to the emphasis
    mask += s.slice(k);
    function put(p, tag) { (at[p] = at[p] || []).push(tag); }
    function emph(from, to, re, open, shut, inner) {
      var part = mask.slice(from, to), m; re.lastIndex = 0;
      while ((m = re.exec(part))) {
        var a = from + m.index, w = m[0].length, d = (w - m[1].length) / 2;
        put(a, open); if (inner) inner(a + d, a + w - d); put(a + w, shut);
        mask = mask.slice(0, a) + '\u0001'.repeat(d) + mask.slice(a + d, a + w - d) + '\u0001'.repeat(d) + mask.slice(a + w);
      }
    }
    emph(0, s.length, BOLD, '<strong>', '</strong>', function (a, b) { emph(a, b, ITAL, '<em>', '</em>'); });
    emph(0, s.length, ITAL, '<em>', '</em>');
    var out = '', run = '', ci = 0;
    for (var p = 0; p <= s.length; p++) {
      if (at[p]) { out += txt(run) + at[p].join(''); run = ''; }
      if (p === s.length) break;
      if (mask.charAt(p) === '\u0001') continue;   // a star of bold or italic
      if (ci < codes.length && codes[ci][0] === p) { out += txt(run) + codes[ci][2]; run = ''; p = codes[ci][1] - 1; ci++; continue; }
      run += s.charAt(p);
    }
    return out + txt(run);
  }


  /* ---------- handles in a text ---------- */
  /* A handle is "w" and digits standing as a word of its own, so that a file name or a path holding such a word is
     left as it is: not after a letter, a digit, "_", "-", ".", "/" or "\" (how2, my-w2, ./w2, /tmp/w2), and not
     before a letter, a digit, "_", "/" or "\", nor before a "." or "-" that a letter, a digit or "_" follows (w2x,
     w2/, w2.txt, w2-old.csv); a "w2." that ends a sentence is a handle. */
  var HANDLE = /(?<![\p{L}\p{N}_.\/\\-])w[0-9]+(?![\p{L}\p{N}_\/\\]|[.-][\p{L}\p{N}_])/gu;
  /* names(html, keep, ui): html is escaped text, with tags of the page's own; the handles in its text (never inside a
     tag, nor in a formula's MathML) become their pieces' names, or, keep on, stay and have the name after them.
     Escaping turns only & < > " ' into entities, and a handle may stand beside each of them alike, so reading the
     escaped text finds the same handles as reading the text. With ui given (not a saved page) a name is a link to
     where its piece lives (go), the handles in the name itself read as names too. */
  var MATH_EL = /(<math[\s>][\s\S]*?<\/math>)/;   // a formula's MathML (formula): a handle in it is the formula's own
  function names(html, keep, ui) {
    return html.split(MATH_EL).map(function (bit, j) { return j % 2 ? bit : namesIn(bit, keep, ui); }).join('');
  }
  function namesIn(html, keep, ui) {
    return html.split(/(<[^>]*>)/).map(function (part, i) {
      if (i % 2) return part;
      return part.replace(HANDLE, function (h) {
        var p = DB.byHandle(h); if (!p) return h;
        var chip = linking(ui) ? go(p.id, ui, esc(nameOf(p, {})), 'ref' + (keep ? ' after' : ''), p.kind || p.type) :
          '<span class="ref' + (keep ? ' after' : '') + '" title="' + esc(p.kind || p.type) + '">' + esc(p.name) + '</span>';
        return keep ? h + chip : chip;
      });
    }).join('');
  }
  /* ---------- a name that carries what it names ---------- */
  function linking(ui) { return !!ui && !ui.page; }
  /* inner: the name's HTML (escaped); tip: a title (a kind, a full name), never an id, kept where the name is no link
     (a link's card on pointing says more) */
  function go(id, ui, inner, cls, tip) {
    var to = linking(ui) && id ? placeOf(id) : '';
    if (!to) return '<span' + (cls ? ' class="' + cls + '"' : '') + (tip ? ' title="' + esc(tip) + '"' : '') + '>' + inner + '</span>';
    return '<a' + (cls ? ' class="' + cls + '"' : '') + ' href="#' + esc(to) + '" data-peek="' + esc(id) + '">' + inner + '</a>';
  }
  /* where a thing lives (the rule at the top of this file): an address without its #, or '' */
  function placeOf(id) {
    var w = DB.worker(id);
    if (w) {
      if (w.mode === 'session') return 'sessions/' + id;
      if (w.mode === 'subagent') return sessionAddress(id) || (DB.worker(DB.sessionOf(id)) && DB.worker(DB.sessionOf(id)).mode === 'session' ? 'sessions/' + DB.sessionOf(id) : '');
      if (w.mode === 'job') {
        var d = w.data || {}, f = d.finding && DB.work(d.finding) ? d.finding : d.check && DB.work(d.check) ? DB.targets(d.check, 'checks').filter(function (x) { return DB.work(x); })[0] || '' : '';
        if (d.check) return f ? 'wiki/' + f : '';   // a check's run has no chat: the finding it checked
        var s = DB.sessionOf(id);   // a registered job has none either: the session that registered it
        return s !== id && DB.worker(s) && DB.worker(s).mode === 'session' ? 'sessions/' + s : '';
      }
      return '';   // the user, and a worker of a mode this page does not know
    }
    var p = DB.work(id); if (!p) return '';
    if (p.type === 'check') { var t = DB.targets(id, 'checks').filter(function (x) { return DB.work(x); })[0]; return 'wiki/' + (t || id); }
    if (p.type === 'file') { var o = DB.sources(id, 'shows').concat(DB.sources(id, 'keeps')).filter(function (x) { return DB.work(x); })[0]; return 'wiki/' + (o || id); }
    return 'wiki/' + id;
  }
  /* plain(text): the same replacement as text, no markup: each handle that names a piece becomes the piece's name. For
     what cannot hold a chip: a title, the record's heading, a step of the path, the link to a helper's session. */
  function plain(t) {
    return String(t || '').replace(HANDLE, function (h) { var p = DB.byHandle(h); return p ? nameOf(p, {}) : h; });
  }
  /* a piece's name, the handles in it as their pieces' names too (a name that names a piece by its handle); a piece
     met again on the way (names that name each other) is named by its own name as it is */
  function nameOf(p, seen) {
    seen[p.id] = 1;
    return String(p.name).replace(HANDLE, function (h) { var q = DB.byHandle(h); return !q ? h : seen[q.id] ? q.name : nameOf(q, seen); });
  }

  /* unhandle(text, handle): a sentence the service answered to a button's words, as the status line shows it. The
     handle the page sent is its piece's name in quotes; any other handle that names a piece is that piece's name; a
     handle that names none (nothing the page sent can) is said in words, so that the line never holds a handle. */
  function unhandle(t, sent) {
    return String(t || '').replace(HANDLE, function (h) {
      var p = DB.byHandle(h); if (!p) return 'a piece not in the record';
      return h === sent ? '“' + plain(p.name) + '”' : plain(p.name);
    });
  }

  /* ---------- words ---------- */
  function cap(s) { s = String(s || ''); return s.charAt(0).toUpperCase() + s.slice(1); }
  function plural(w) { w = String(w || ''); return /(s|x|ch|sh)$/.test(w) ? w + 'es' : /[^aeiou]y$/.test(w) ? w.slice(0, -1) + 'ies' : w + 's'; }
  function bytes(n) { n = +n || 0; return n < 1000 ? n + ' B' : n < 1e6 ? Math.round(n / 1000) + ' KB' : (n / 1e6).toFixed(1) + ' MB'; }
  var WDL = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  var MONL = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  function dayKey(ts) { if (!ts) return ''; var d = ts instanceof Date ? ts : new Date(ts); return d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate()); }
  function dayLong(ts) { if (!ts) return ''; var d = ts instanceof Date ? ts : new Date(ts); return WDL[d.getDay()] + ' ' + d.getDate() + ' ' + MONL[d.getMonth()]; }

  /* ---------- workers ---------- */
  /* A worker's name in a line, a cell or a card's "recorded by": what it was asked, cut. 48 characters: with the verb
     and the piece's name the line still reads in one row of the Timeline at 1280 px. */
  var WHO_CUT = 48;
  function whoName(id) { return cut(plain(DB.name(id)), WHO_CUT); }
  function sessionAddress(id) {
    var w = DB.worker(id); if (!w) return '';
    if (w.mode === 'session') return 'sessions/' + id;
    var p = w.mode === 'subagent' ? DB.worker(w.parent_id) : null;
    return p && p.mode === 'session' ? 'sessions/' + p.id + '/' + id : '';
  }
  /* a worker named on a page: its name, cut, going to where it lives (go: its record in Sessions); the user is not a link */
  function whoHTML(id, ui) {
    var nm = esc(whoName(id)), full = plain(DB.name(id)), w = DB.worker(id);
    if (!w || w.mode === 'researcher') return nm;
    return go(id, ui, nm, '', full !== whoName(id) ? full : '');
  }

  /* ---------- marks: one drawing per state ---------- */
  var MARKWORD = { running: 'running', waiting: 'waiting', checked: 'checked', checking: 'being checked', objected: 'objected', withdrawn: 'withdrawn' };
  function markShape(m, cx, cy) {   // SVG elements around (cx, cy), about 8 px across
    if (m === 'running') return '<circle class="m-fill" cx="' + cx + '" cy="' + cy + '" r="3.5"></circle>';
    if (m === 'waiting') return '<circle class="m-ring" cx="' + cx + '" cy="' + cy + '" r="3.3"></circle>';
    if (m === 'checked') return '<path class="m-line" d="M' + (cx - 3.6) + ',' + (cy + 0.2) + ' L' + (cx - 1) + ',' + (cy + 3) + ' L' + (cx + 3.8) + ',' + (cy - 3.2) + '"></path>';
    if (m === 'checking') return '<circle class="m-ring" cx="' + cx + '" cy="' + cy + '" r="3.3"></circle><path class="m-fill" d="M' + cx + ',' + (cy - 3.3) + ' A3.3,3.3 0 0 1 ' + cx + ',' + (cy + 3.3) + ' Z"></path>';
    if (m === 'objected') return '<path class="m-line m-bold" d="M' + cx + ',' + (cy - 4) + ' L' + cx + ',' + (cy + 0.8) + '"></path><circle class="m-fill" cx="' + cx + '" cy="' + (cy + 3.6) + '" r="1.2"></circle>';
    if (m === 'withdrawn') return '<path class="m-line" d="M' + (cx - 3.5) + ',' + cy + ' L' + (cx + 3.5) + ',' + cy + '"></path>';
    return '';
  }
  function mark(m) { return m && MARKWORD[m] ? '<svg class="mk mk-' + m + '" viewBox="0 0 12 12" width="11" height="11" role="img" aria-label="' + MARKWORD[m] + '">' + markShape(m, 6, 6) + '</svg>' : ''; }
  /* the mark a line or a row carries for a piece's or a worker's state */
  function markOf(id) {
    var w = DB.worker(id); if (w) return w.state === 'running' || w.state === 'waiting' ? w.state : '';
    var t = DB.type(id), st = DB.standing(id);
    if (t === 'finding') return st === 'being checked' ? 'checking' : st === 'checked' || st === 'objected' || st === 'withdrawn' ? st : '';
    if (t === 'check') {
      var o = DB.data(id).outcome;
      if (DB.state(id) === 'running') return 'checking';
      if (DB.kind(id) === SECOND) return CONFIRMS[o] ? 'objected' : '';   // it disagrees: neither a pass nor an objection
      return OBJECTS[o] ? 'objected' : o ? 'checked' : '';
    }
    return '';
  }
  var OBJECTS = { overreaches: 1, unsupported: 1, failed: 1 };   // the outcomes of a check that object (checks.py)
  /* The second reading of a referee's objection is a check of its own kind (checks.py SECOND_KIND); its outcomes are
     not a verdict on the finding: agrees and reworded confirm the objection it read, disagrees reads the finding
     otherwise, which settles nothing by itself. */
  var SECOND = 'second reading';
  var CONFIRMS = { agrees: 1, reworded: 1 };
  function standingHTML(id) {
    var st = DB.standing(id); if (!st) return '';
    return '<span class="st st-' + esc(st.replace(/ /g, '-')) + '">' + mark(markOf(id)) + esc(st) + '</span>';
  }

  /* ---------- the events as actions (the Timeline's lines, a piece's History in the Wiki) ---------- */
  /* How far apart, at most, two events of one action are, in milliseconds. The service writes an action's events in
     one transaction, one after the other. Measured on two records made by real sessions (Claude Code, pi) and on a
     scripted one: the events of one call followed each other within 0.08 ms in the real sessions' records, within
     0.26 ms in the scripted one; two calls of an agent are a process start (of rs-track) apart, and the closest two
     calls of the real sessions came 1.2 s apart; a script posting calls straight to the service, with no process
     start between them, came 1.4 ms apart. Ten milliseconds leaves room for a loaded machine, where the scheduler or
     a pause of the service's interpreter can put a few milliseconds between two statements of one transaction, and
     is far below a process start, so two calls of an agent are never one line. At half the value an action on a
     loaded machine can read as two lines, each of them true; at ten times (100 ms) two calls of a fast script could
     read as one. Calls a script posts straight to the service a few milliseconds apart read as one line when they
     are the same verb on the same piece, its time still right to the minute. An action whose events fall on both
     sides of local midnight is one line under the earlier day. */
  var ACTION_MS = 10;
  /* a time of the record (yyyy-mm-ddThh:mm:ss.ffffffZ) in milliseconds, its microseconds kept */
  function ms(at) { var m = /^(.*?)(\.\d+)?Z$/.exec(at); return m ? Date.parse(m[1] + 'Z') + (m[2] ? +m[2] * 1000 : 0) : NaN; }   // a time of another shape: its event is a line of its own
  /* One line per action: events are one line when they are by the same worker, on the same piece, with the same
     verb, their numbers follow each other in the record, and each is within ACTION_MS of the one before it; every
     event is in exactly one line. evs: the events, in time order. Returns the lines oldest first, each a list of its
     events oldest first. The events of one action are all on one piece, so the actions of a piece's own events are
     the lines of the whole record that are about it.
     Reading one line per event instead is: return evs.map(function (e) { return [e]; }). */
  function actions(evs) {
    var out = [], cur = null, last = null;
    evs.forEach(function (e) {
      if (last && last.actor_id === e.actor_id && last.work_id === e.work_id && last.verb === e.verb && e.id === last.id + 1 && ms(e.at) - ms(last.at) <= ACTION_MS) cur.push(e);
      else { cur = [e]; out.push(cur); }
      last = e;
    });
    return out;
  }

  /* ---------- an action in words ---------- */
  /* The verbs the service writes: w, the verb's past form, before the piece's name; tail, words after it; own, the
     fields the verb itself changes, with the value it sets ('*': any), which the line does not name again; of, a verb
     that names the one field it changed before the piece ("amended the statement of ..."); link, a verb that joins
     the piece to another (the relation and the other piece follow); about, a verb whose other piece the line names
     ("about <finding>"); off, a verb that takes a link off (its line says what the piece no longer is). A verb not in
     this table is shown as the event has it, with its field. A line of links that are all figures (the relation
     `shows`) says the figures (the files, when one is no image) were added or taken off, one of a source's file
     (`keeps`) that it kept or took off the file, one of a report's bullets (`includes`) that they were added to or
     taken off the report, a line of tags taken off which tags, and a line of `amended` events that all moved the piece
     to another question names both questions (linesOfOwn, below). */
  var VERBS = {
    recorded: { w: 'recorded' },
    linked: { w: 'linked', link: true },
    tagged: { w: 'tagged', link: true },
    unlinked: { w: 'unlinked', link: true, off: true },
    untagged: { w: 'took off', link: true, off: true },
    reopened: { w: 'reopened', own: { state: '*' } },
    raised: { w: 'raised', own: { level: 'major' } },
    lowered: { w: 'lowered', own: { level: 'minor' } },
    withdrawn: { w: 'withdrew', own: { state: 'withdrawn' } },
    closed: { w: 'closed', own: { state: 'closed' } },
    answered: { w: 'answered', own: { state: 'answered' } },
    amended: { w: 'amended', of: true },
    restored: { w: 'restored', of: true },
    updated: { w: 'added a line to', own: { updates: '*' }, about: true },
    'rerun given': { w: 'gave the re-run command of', own: { rerun: '*' } },
    edited: { w: 'wrote a new version of the page of', own: { page: '*', page_problems: '*' } },   // the editor's run: a page and what it lacks
    took: { w: 'took' },
    reported: { w: 'reported' },
    checked: { w: 'checked' },
    'kept over objection': { w: 'kept', tail: 'as it reads, over the referee\'s objection', own: { kept_over: '*' } },   // the user's choice on a disputed objection
    chartered: { w: 'chartered', own: { charter: '*' } },
    'marked done': { w: 'marked', tail: 'done', own: { state: 'done' } },
    'import decided': { w: 'placed', tail: 'at the import' }   // a decision on an entry the import held, a past session's report
  };
  /* how a line names a field; the fields in VALUED are named with their value ("outcome supported") */
  var FIELDWORD = { statement: 'statement', covers: 'what it covers', hedge: 'hedge', rerun: 're-run command', mark: 'mark',
    mark_reason: 'reason', text: 'text', expect: 'what was expected', headline: 'headline', context: 'context', unsure: 'what is unsure',
    updates: 'update lines', ask: 'ask', options: 'options', recommended: 'recommendation', chosen: 'choice', outcome: 'outcome',
    body: 'text', locator: 'where to find it', caption: 'caption', charter: 'charter', switches: 'switches', name: 'name', state: 'state', level: 'level',
    page: 'page', page_problems: 'what the page lacks' };
  var VALUED = { state: 1, level: 1, outcome: 1, mark: 1 };
  /* a field a type names in its own words ("amended the body of <report>", where a note's body is its text) */
  var TYPE_FIELDWORD = { report: { body: 'body' } };
  function fieldWordOf(id, f) { var t = TYPE_FIELDWORD[DB.type(id)]; return t && t[f] || FIELDWORD[f] || f.replace(/_/g, ' '); }
  /* a field's value in an event: a text field as it is, any other as JSON (the store's rule); null when absent */
  function value(e, which) {
    var v = e[which]; if (v === null || v === undefined) return null;
    var t = DB.type(e.work_id), f = DB.typeInfo(t).fields[e.field];
    if (e.field === 'name' || e.field === 'state' || (f && f.json === 'text')) return v;
    try { return JSON.parse(v); } catch (x) { SHELL.notice('This page cannot read a value the record keeps for the field "' + e.field + '"; it is shown as it is stored.'); return v; }
  }
  function optionTexts(e) {   // an answer's choice: its option numbers, counted from one, as the options' texts
    var v = value(e, 'after'), os = DB.data(e.work_id).options || [];
    return (Array.isArray(v) ? v : []).map(function (n) { var o = os[n - 1]; return o ? '“' + esc(plain(o.text)) + '”' : esc(String(n)); }).join(', ');
  }
  /* a question a move names: the event keeps its id (as it is, or as a JSON text) */
  var MOVED = 'question';   // the field of an `amended` event that moved a finding to another question
  function movedTo(v) {
    if (v === null || v === undefined) return '';
    if (DB.row(v)) return v;
    try { var x = JSON.parse(v); return typeof x === 'string' ? x : ''; } catch (err) { return ''; }
  }
  function fieldPhrase(e, vb) {
    var f = e.field; if (!f) return '';
    if (f === MOVED && e.verb === 'amended') return 'question ' + pieceName(movedTo(e.after));
    var after = value(e, 'after');
    if (vb.own && vb.own[f] !== undefined && (vb.own[f] === '*' || vb.own[f] === after)) return '';
    if (f === 'chosen') return 'chose ' + optionTexts(e);
    var word = esc(fieldWordOf(e.work_id, f));
    if (VALUED[f]) return word + ' ' + (after === null ? 'none' : esc(plain(typeof after === 'string' ? after : JSON.stringify(after))));
    return word;
  }
  function pieceName(id) { return id && DB.row(id) ? '<span class="pn">' + esc(plain(DB.name(id))) + '</span>' : '<span class="pn">a piece no longer in the record</span>'; }
  function vbs(t) { return '<span class="vb">' + esc(t) + '</span>'; }
  function others(evs) { var os = []; evs.forEach(function (x) { if (os.indexOf(x.other_id) < 0) os.push(x.other_id); }); return os.map(pieceName).join(', '); }
  /* the lines a verb's own words do not say well: figures (or files that are no images) added or taken off, a source's
     file kept or taken off, a report's bullets added or taken off, tags taken off, a move to another question; '' for
     any other line. own: the line is on the piece's own page (it is "it"; a report is "the report") */
  function linesOfOwn(evs, it, own) {
    var e = evs[0], n = evs.length > 1, put = e.verb === 'linked';
    function all(f) { return (put || e.verb === 'unlinked') && evs.every(function (x) { return x.field === f; }); }
    if (all('shows')) {
      var what = (evs.every(function (x) { var fr = DB.work(x.other_id); return fr && isImage(fr); }) ? 'figure' : 'file') + (n ? 's' : '');
      return put ? vbs('added the ' + what) + ' ' + others(evs) + ' ' + vbs('to') + ' ' + it
        : vbs('took the ' + what) + ' ' + others(evs) + ' ' + vbs('off') + ' ' + it;
    }
    if (all('keeps')) {
      return put ? vbs('kept the ' + (n ? 'files' : 'file')) + ' ' + others(evs) + ' ' + vbs('with') + ' ' + it
        : vbs('took the ' + (n ? 'files' : 'file')) + ' ' + others(evs) + ' ' + vbs('off') + ' ' + it;
    }
    if (all('includes')) return vbs(put ? 'added' : 'took') + ' ' + others(evs) + ' ' + vbs(put ? 'to the report' : 'off the report') + (own ? '' : ' ' + it);
    if (e.verb === 'untagged') return vbs('took the ' + (n ? 'tags' : 'tag')) + ' ' + others(evs) + ' ' + vbs('off') + ' ' + it;
    if (e.verb === 'amended' && evs.every(function (x) { return x.field === MOVED; })) {
      var last = evs[evs.length - 1], from = movedTo(e.before);
      return vbs('moved') + ' ' + it + (from ? ' ' + vbs('from the question') + ' ' + pieceName(from) + ' ' + vbs('to') : ' ' + vbs('to the question')) + ' ' + pieceName(movedTo(last.after));
    }
    return '';
  }
  /* pn, when given, is the HTML that names the line's piece (the Wiki: a link to its article); '' leaves the name out,
     for a line on the piece's own page: "raised it", "amended the hedge", "gave the re-run command" */
  function actionHTML(evs, who, pn) {
    var e = evs[0], vb = VERBS[e.verb], own = pn === '';
    if (pn === undefined) pn = pieceName(e.work_id);
    var it = own ? 'it' : pn;
    var h = '<span class="who">' + (who === undefined ? esc(whoName(e.actor_id)) : who) + '</span> ';
    if (!vb) {   // a verb this page does not know: as the event has it, with its field
      return h + '<span class="vb">' + esc(e.verb) + '</span> ' + it +
        evs.filter(function (x) { return x.field; }).map(function (x) { return ' <span class="vb">(' + esc(x.field) + ')</span>'; }).join('');
    }
    var mine = linesOfOwn(evs, it, own); if (mine) return h + mine;
    var fs = [], seen = {};
    evs.forEach(function (x) { var p = vb.link ? '' : fieldPhrase(x, vb); if (p && !seen[p]) { seen[p] = 1; fs.push(p); } });
    if (vb.of && fs.length === 1 && !VALUED[e.field]) return h + '<span class="vb">' + esc(vb.w) + ' the ' + fs[0] + (own ? '</span>' : ' of</span> ' + pn);
    if (own && / of$/.test(vb.w)) h += '<span class="vb">' + esc(vb.w.replace(/ of$/, '')) + '</span>';   // "gave the re-run command of": on its own page, no "of it"
    else h += '<span class="vb">' + esc(vb.w) + '</span> ' + it + (vb.tail ? ' <span class="vb">' + esc(vb.tail) + '</span>' : '');
    if (vb.link && vb.off) h += ': ' + evs.map(function (x) { return '<span class="vb">no longer ' + esc(x.field || 'linked with') + '</span> ' + pieceName(x.other_id); }).join(', ');
    else if (vb.link) h += evs.map(function (x) { return ', <span class="vb">' + esc(x.verb === 'tagged' ? 'with the tag' : x.field || 'with') + '</span> ' + pieceName(x.other_id); }).join('');
    if (vb.about) { var os = []; evs.forEach(function (x) { if (x.other_id && os.indexOf(x.other_id) < 0) os.push(x.other_id); }); if (os.length) h += ' <span class="vb">about</span> ' + os.map(pieceName).join(', '); }
    if (fs.length) h += ': <span class="fl">' + fs.join(', ') + '</span>';
    return h;
  }

  /* ---------- the parts the Wiki and a saved report draw ---------- */
  function key(ui, k) { return (ui && ui.key ? ui.key + '|' : '') + k; }
  function text(t, ui, k, cls, opt) {   // a long text, folded in this place, with its handles as names; its links and marks lead from this place
    var o = { ui: ui }; if (opt) { o.heads = opt.heads; o.image = opt.image; }
    return names(foldText(t, ui, key(ui, k), cls, o), false, ui);
  }
  function line(t, ui) { return names(esc(t), false, ui); }
  function when(ts) { return ts ? day(ts) + ', ' + hm(ts) : ''; }
  function optionsHTML(id, ui) {
    var d = DB.data(id), os = Array.isArray(d.options) ? d.options : [], chosen = Array.isArray(d.chosen) ? d.chosen : [];
    return os.map(function (o, i) {
      var n = i + 1, isRec = d.recommended === n, isChosen = chosen.indexOf(n) >= 0;
      var ch = (o.changes || []).filter(function (x) { return DB.row(x); });
      return '<section class="od' + (isChosen ? ' chosen' : '') + '"><div class="odh"><span class="onum">' + n + '.</span> <b>' + line(o.text, ui) + '</b>' +
        (isChosen ? '<span class="rtag chosen">' + mark('checked') + 'chosen</span>' : '') + (isRec ? '<span class="rtag">recommended</span>' : '') + '</div>' +
        (o.cost ? '<div class="ol"><span class="lb">Costs</span><span>' + line(o.cost, ui) + '</span></div>' : '') +
        (ch.length ? '<div class="ol"><span class="lb">Changes</span><span>' + ch.map(function (x) { return go(x, ui, esc(plain(DB.name(x))), 'rn'); }).join('') + '</span></div>' : '') +
        (ui && ui.needs && ui.needs.choose ? ui.needs.choose(id, i) : '') + '</section>';
    }).join('');
  }
  /* a report's body: its first line left out when it is a level-one heading that says the headline again (the page's
     title says it), its headings the page's, a figure line naming a file with bytes drawn by draw */
  function reportBody(rid, ui, k, cls, draw, heads) {
    var d = DB.data(rid), t = d.body;
    if (typeof t !== 'string' || !t.trim()) return '';
    var ls = t.replace(/^\s*\n/, '').split('\n'), h = /^ {0,3}#[ \t]+(.*?)[ \t#]*$/.exec(ls[0]);
    if (h && plain(h[1]).trim() === plain(String(d.headline || DB.name(rid))).trim()) t = ls.slice(1).join('\n');
    return text(t, ui, k, cls, { heads: heads || 'page', image: function (hd, cap) { var p = DB.byHandle(hd); return p && p.type === 'file' && p.blob_hash ? draw(p, cap) : ''; } });
  }
  /* ---------- the editor's page (service.py PAGE: a report's and a scope's field, written by the editor's run) ---------- */
  var PAGE_OF = { report: 1, scope: 1 };   // the types whose pieces carry one
  var TITLE_LINE = /^ {0,3}#[ \t]+(.*?)[ \t#]*$/;
  function editorPage(id) {
    var p = DB.work(id), t = p && PAGE_OF[p.type] && p.data ? p.data.page : null;
    if (typeof t !== 'string' || !t.trim()) return null;
    var ls = t.replace(/^\s*\n/, '').split('\n'), m = TITLE_LINE.exec(ls[0]);
    return m && m[1].trim() ? { title: lineWords(m[1]), body: ls.slice(1).join('\n') } : { title: '', body: t };
  }
  /* a line of the page's syntax as plain words: a link as its words, a mark and emphasis left out, handles as names */
  function lineWords(t) {
    return plain(String(t || '').replace(/!?\[([^\[\]\n]+)\]\((?:w[0-9]+|#[^()\n]+)\)/g, '$1').replace(/[ \t]*\[w[0-9]+\](?!\()/g, '').replace(/\*\*|[*`]/g, '')).trim();
  }

  /* ---------- the page's syntax: a figure, a badge, a page's last pass ---------- */
  var IMAGE_TYPE = /^image\/[!#$%&'*+.^_`|~0-9A-Za-z-]+$/;   // a media type of an image (type/subtype, as the service sends one)
  var FNUM = '<b class="fnum"></b>', TNUM = '<b class="tnum"></b>';   // where finishPage writes "Figure n." and "Table n."
  /* a figure drawn as an image: one whose media type the record leaves out or names an image; figure names any other in words */
  function isImage(fr) { var mt = (fr.data || {}).media_type; return typeof mt !== 'string' || !mt || IMAGE_TYPE.test(mt); }
  function notImage(name, said, media) { return '<p class="nofig">Figure: ' + esc(name) + (said ? ' · ' + said : '') + ' (a file of type ' + esc(media) + ', not an image: it is not shown here)</p>'; }
  function figure(fr, ui, cap) {
    var d = fr.data || {}, name = plain(fr.name), own = typeof d.caption === 'string' && d.caption.trim() && plain(d.caption) !== name ? plain(d.caption) : '';
    var said = cap && cap.trim() ? inline(cap) : esc(name) + (own ? ' · ' + esc(own) : '');   // what its caption says
    var mt = typeof d.media_type === 'string' ? d.media_type : '', page = !!(ui && ui.page), src;
    if (!isImage(fr)) {   // a file the record says is no image: named, with its download on the live page (it is never read for a saved one)
      var lead = cap && cap.trim() ? said : own ? esc(own) : '';
      return page || SHELL.offline() ? notImage(name, cap && cap.trim() ? said : '', mt) : '<p class="nofig">' + (lead ? lead + ': ' : '') + fileLink(fr) + '</p>';
    }
    if (page) {
      if (ui.want) { ui.want[fr.blob_hash] = name; return ''; }   // the saving's first pass: the figures it must read
      var b = ui.figs && ui.figs[fr.blob_hash];
      if (!b) throw new Error('the figure "' + name + '" was not read');
      if (!IMAGE_TYPE.test(b.media)) return notImage(name, cap && cap.trim() ? said : '', b.media);
      src = esc('data:' + b.media + ';base64,' + b.b64);
    } else src = SHELL.figureSrc(fr.blob_hash);
    var img = '<img src="' + src + '" alt="' + esc(name) + '"' + (page ? '' : ' loading="lazy"') + '>';
    return '<figure class="fig">' + (page ? img : ui && ui.needs ? expandable(fr, img) : go(fr.id, ui, img, 'figl')) + '<figcaption>' + FNUM + said + '</figcaption></figure>';
  }
  function expandable(fr, img) {
    return '<button type="button" class="figl" data-a="wk-fig" data-x="' + esc(fr.id) + '" data-peek="' + esc(fr.id) + '" aria-label="' + esc('Expand the figure: ' + plain(fr.name)) + '">' + img + '</button>';
  }
  /* a badge: [word, class, mark] by a finding's standing, a check's outcome, a state; any other piece's kind */
  var STANDING_BADGE = { checked: ['checked', 'ok', 'checked'], objected: ['objected', 'obj', 'objected'], 'being checked': ['being checked', 'run', 'checking'],
    'not checked': ['not checked', 'unk', ''], 'kept over objection': ['kept over objection', 'unk', ''], 'not raised': ['minor', 'minor', ''], withdrawn: ['withdrawn', 'gone', 'withdrawn'] };
  function badgeOf(id) {
    var p = DB.work(id); if (!p) return null;
    if (p.type === 'finding') return STANDING_BADGE[DB.standing(id)] || null;
    if (p.type === 'check') {
      var o = (p.data || {}).outcome;
      if (p.state === 'running') return ['running', 'run', 'checking'];
      if (!o) return ['no result', 'gone', ''];
      if (p.kind === SECOND) return CONFIRMS[o] ? [o, 'obj', 'objected'] : [o, 'unk', ''];
      return OBJECTS[o] ? [o, 'obj', 'objected'] : [o, 'ok', 'checked'];
    }
    if (p.type === 'question' || p.type === 'decision' || p.type === 'scope') return [p.state, p.state === 'open' ? 'open' : 'done', ''];
    return [p.kind || p.type, 'done', ''];
  }
  function badge(id, ui) {
    var b = badgeOf(id); if (!b || !b[0]) return '';
    return go(id, ui, mark(b[2]) + esc(b[0]), 'bdg b-' + b[1], plain(DB.name(id)));
  }
  /* a section's title as a link names it: lower case, every run of what is not a letter or a digit one space */
  function secKey(t) { return String(t || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim(); }
  var HEADING = /<h([1-6])([^>]*)>([\s\S]*?)<\/h\1>/g, BADGE_EL = /<(a|span) class="bdg [^"]*"[^>]*>[\s\S]*?<\/\1>/g, SECLINK = /<span class="md-sec" data-sec="([^"]*)">([^<]*)<\/span>/g;
  function finishPage(html, at) {
    var f = 0, t = 0, k = 0, ids = Object.create(null);
    html = html.split(FNUM).map(function (x, i) { return i ? '<b class="fnum">Figure ' + (++f) + '.</b> ' + x : x; }).join('');
    html = html.split(TNUM).map(function (x, i) { return i ? '<b class="tnum">Table ' + (++t) + '.</b> ' + x : x; }).join('');
    html = html.replace(HEADING, function (all, n, attrs, inner) {
      var m = /\sid="([^"]*)"/.exec(attrs), id = m ? m[1] : 'wkh' + (++k);
      var key = esc(secKey(inner.replace(BADGE_EL, '').replace(/<[^>]*>/g, '').replace(/&[#a-z0-9]+;/gi, ' ')));
      if (key && !(key in ids)) ids[key] = id;
      return m ? all : '<h' + n + attrs + ' id="' + id + '">' + inner + '</h' + n + '>';
    });
    return html.replace(SECLINK, function (all, key, words) {
      var id = ids[key]; if (!id) return words;
      return at === null ? '<a class="md-sec" href="#' + id + '">' + words + '</a>' : '<a class="md-sec" href="#' + esc(at) + '" data-a="wk-sec" data-x="' + id + '">' + words + '</a>';
    });
  }
  /* the file a source keeps: the first `keeps` link's file that holds bytes, or null */
  function keptFile(id) { return DB.targets(id, 'keeps').map(function (x) { return DB.work(x); }).filter(function (fr) { return fr && fr.blob_hash; })[0] || null; }
  /* a file named for reading: its name as a link that downloads its bytes under its own file name (never drawn in the
     page: the service serves them in a sandbox), its type and size; an offline copy holds only image figures, so
     there its name and that it is not in the copy */
  function fileLink(fr) {
    var d = fr.data || {}, name = plain(fr.name), bits = [];
    var base = typeof d.path === 'string' ? d.path.replace(/^.*[\/\\]/, '') : '';
    if (typeof d.media_type === 'string' && d.media_type) bits.push(esc(d.media_type));
    if (typeof d.size === 'number') bits.push(esc(bytes(d.size)));
    var what = bits.length ? ' <span class="quiet">' + bits.join(' · ') + '</span>' : '';
    if (SHELL.offline()) return esc(name) + what + ' <span class="quiet">' + esc(SHELL.OFFLINE_NO_READ) + '</span>';
    return '<a class="kf" href="' + SHELL.figureSrc(fr.blob_hash) + '" download="' + esc(base || name) + '">' + esc(name) + '</a>' + what;
  }
  /* A report's update line, drawn from its event: the day and time from the event's time (where the browser is), who
     from the event's actor (as the page names a worker), and what from the service's sentence, the text between the
     finding's name and " by " (with the finding's status after the actor, "Now major, kept, mark checked."). The
     actor words the line keeps are never shown (they may carry a runtime's id); a line not of that shape is shown up
     to its first " by ", without its actor part. */
  var UPDATE = /^"([\s\S]*?)" ([^"]+?) by ([\s\S]*)$/;
  function updateHTML(e, ui) {
    var t = String(e.note || '').replace(/^\d{4}-\d\d-\d\d \d\d:\d\d UTC: /, ''), m = UPDATE.exec(t), h = '<span class="ut">' + esc(when(e.at)) + '</span> ';
    if (!m) { var by = t.indexOf(' by '); return h + line(by < 0 ? t : t.slice(0, by), ui); }
    var now = m[3].lastIndexOf('. Now '), who = whoName(e.actor_id);
    var name = e.other_id && DB.row(e.other_id) ? go(e.other_id, ui, '"' + esc(plain(DB.name(e.other_id))) + '"') : '"' + line(m[1], ui) + '"';   // the finding by its name now, as the rest of the report
    return h + name + ' ' + line(m[2], ui) + (who ? ' by ' + esc(who) + (/…$/.test(who) ? '' : '.') : '.') + (now < 0 ? '' : ' ' + line(m[3].slice(now + 2), ui));
  }
  return { esc: esc, cut: cut, day: day, hm: hm, isOpen: isOpen, para: para, foldText: foldText, FOLD_AT: FOLD_AT,
    names: names, plain: plain, unhandle: unhandle, cap: cap, plural: plural, bytes: bytes, dayKey: dayKey, dayLong: dayLong, whoName: whoName,
    sessionAddress: sessionAddress, mark: mark, markOf: markOf, standingHTML: standingHTML, actionHTML: actionHTML, VERBS: VERBS,
    go: go, placeOf: placeOf, whoHTML: whoHTML, text: text, key: key, when: when, updateHTML: updateHTML,
    reportBody: reportBody, editorPage: editorPage, lineWords: lineWords, keptFile: keptFile, fileLink: fileLink, figure: figure, isImage: isImage, expandable: expandable, badge: badge, finishPage: finishPage, IMAGE_TYPE: IMAGE_TYPE,
    HANDLE: HANDLE, actions: actions, fieldWord: function (f) { return FIELDWORD[f] || String(f || '').replace(/_/g, ' '); }, VALUED: VALUED,
    optionsHTML: optionsHTML };
})();
