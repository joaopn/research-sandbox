/* content.js: the small helpers every view of the Research page writes its HTML with. No state and no DOM.
     esc(text)                       text made safe inside HTML, attributes included
     cut(text, n)                    text cut to n characters, the cut marked with "…"
     day(time), hm(time)             a time of the record (UTC, as the service writes it) as the day ("8 Dec") and the
                                     hour ("14:03") where the browser is
     para(text, cls, opt)            text as paragraphs (a blank line parts two), its markdown drawn: headings, bold,
                                     italic, code, code blocks, lists, tables; not links, images or HTML (below, "a
                                     text's markdown"); cls is the paragraphs' class. opt.image(handle, caption), when
                                     given (a report's body only: reportBody), places a figure where a line of its own
                                     is the image ![caption](w12): the HTML it gives, or '' to leave the line as text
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
                                     recommended and the chosen marked (as its card draws them)
     card(id, ui)                    everything about one piece or worker, read-only: what an opened line or row shows.
                                     ui = {open: {key: true}, key, sel, page, more}: key is the place (tl:<event>,
                                     tb:<piece>, pane:<id>); every fold of the card has a key that starts with it, so
                                     that opening a text in one place does not open it in another. more(id, ui), when
                                     given, is asked for what the card shows of the piece beyond its own (the Graph's
                                     pane: a question's findings, a package's sessions), put before its relations.
                                     acts(id, ui), when given, is asked for what goes under the piece's text (the
                                     Graph's pane: a finding's Raise or Lower, a question's Close and Drop).
     go(id, ui, inner, cls)          a name that carries what it names: the one place a name gets its link. With
                                     ui.sel (the Graph's pane, its lists and the decision's drawing) it selects the
                                     thing on the Graph in place: the action "sel <id>", with the address #graph/<id>.
                                     Otherwise a piece of the record goes to its article in the Wiki (#wiki/<id>), and
                                     a session, a helper or a run (a worker: no page of its own) to the Graph, which
                                     selects it (#graph/<id>). With ui.page (a page saved to a file) or no ui, a name is
                                     plain text: no link and no action.
     text(t, ui, k, cls, opt), key(ui, k)  a long text of a card, folded in its place, its handles as names (opt as
                                     para's); a fold's key
     updateHTML(event)               a report's update line, drawn from its event
     figureHTML(fileRow, ui, cap), figuresHTML(id, ui)
                                     a figure as a card draws it (its address from SHELL.figureSrc), its name and caption
                                     under it, or cap (a caption a text wrote for it); every figure a piece shows, in the
                                     order they were added
     reportBody(rid, ui, k, cls, draw)  a report's body (data.body, markdown), folded in its place, an image line
                                     ![caption](w12) drawn as draw(fileRow, caption) when w12 is a figure the report shows
                                     or one of its bullets shows (bodyFigures); any other image stays text; '' with no body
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
  function para(text, cls, opt) { return withImages(opt, function () { return blocksOf(String(text || '')).map(function (b) { return drawBlock(b, cls); }).join(''); }); }
  /* fn() with opt.image as the resolver of an image line (IMG), put back after: no other text places a figure */
  var IMG = null;
  function withImages(opt, fn) { var was = IMG; IMG = opt && typeof opt.image === 'function' ? opt.image : null; try { return fn(); } finally { IMG = was; } }
  /* a long text: longer than about a screen it shows its first blocks (a single long paragraph: up to the end of a
     sentence) and "Show all"; the text itself is unchanged. A block is cut whole: a list with its nested items and its
     inner paragraphs, a code block, a table, a placed figure, a heading, a paragraph. */
  var FOLD_AT = 1500;   // characters: about a screen of a reading column at 1366 x 768 (some 30 lines of 50 characters)
  var KEEP = 600;       // characters shown while folded: the first blocks, about a third of a screen
  function foldText(text, ui, key, cls, opt) { return withImages(opt, function () { return folded(String(text || ''), ui, key, cls, opt); }); }
  function folded(text, ui, key, cls, opt) {
    if (text.length <= FOLD_AT || (ui && (ui.page || ui.whole))) return para(text, cls, opt);
    var open = isOpen(ui, key), btn = '<div class="tfold"><button type="button" class="act quiet" data-a="tog" data-x="' + esc(key) + '" aria-expanded="' + open + '">' + (open ? 'Show less' : 'Show all') + '</button></div>';
    if (open) return para(text, cls, opt) + btn;
    var bs = blocksOf(text), head = [], n = 0;
    for (var i = 0; i < bs.length && (!head.length || n + bs[i].n <= KEEP); i++) { head.push(bs[i]); n += bs[i].n; }
    var last = head[head.length - 1];
    if (last.t === 'p' && last.text.length > KEEP * 2) {   // one long paragraph: up to the first end of a sentence after KEEP characters
      var s = last.text, re = /[.?!;:](?=\s)/g, m; re.lastIndex = KEEP; m = re.exec(s);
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
     up to a blank line; a cell's \| is a | in it; a row short of cells is filled, a longer one cut to the header's).
     In a report's body only (an image resolver given, IMG), a line that is nothing but ![caption](w12) is the figure
     the resolver draws, when it draws one. Not drawn: links, images (anywhere else, or that the resolver does not
     draw), rules, quotes, raw HTML: they stay as written (HTML escaped like all text). Every character is
     escaped; the only tags are the drawing's own, each with the class md. Markup that does not close (a lone **, a
     lone backtick, a fence without its closing fence) stays as written; inside code nothing else is drawn. A text with
     no block of markdown keeps its paragraphs exactly as before markdown was drawn (split at blank lines, as written). */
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
     rows}, or null. Both rows hold a |; a separator cell is three dashes or more, with a colon at either end. */
  var SEP_CELL = /^(:?)-{3,}(:?)$/;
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
    for (; j < ls.length && !BLANK.test(ls[j]) && !headOf(ls[j]) && !fenceAt(ls, j) && !ITEM.test(ls[j]) && !imageAt(ls[j]); j++) {
      var cs = cellsOf(ls[j]);
      rows.push(head.map(function (x, n) { return n < cs.length ? cs[n] : ''; }));
    }
    return { end: j, head: head, align: align, rows: rows };
  }
  /* a line that is a figure placed in a report's body: {html} when the resolver draws it, else null */
  var IMAGE_LINE = /^ {0,3}!\[([^\]\n]*)\]\((w[0-9]+)\)[ \t]*$/;
  function imageAt(l) {
    if (!IMG) return null;
    var m = IMAGE_LINE.exec(l), h = m ? IMG(m[2], m[1]) : '';
    return h ? { html: h } : null;
  }
  /* a line that ends a paragraph without a blank line: a heading, a fence that closes, a bullet, a list numbered from
     1, a table's header row, a placed figure */
  function interrupts(ls, i) { var m = ITEM.exec(ls[i]); return !!(headOf(ls[i]) || fenceAt(ls, i) || (m && (!m[3] || +m[3] === 1)) || tableAt(ls, i) || imageAt(ls[i])); }
  function span(ls, s, e) { var n = Math.max(0, e - s - 1); for (var k = s; k < e; k++) n += ls[k].length; return n; }
  function indentOf(l) { return /^ */.exec(l)[0].length; }
  /* the blocks of lines: {t: 'p', text} | {t: 'h', level, text} | {t: 'code', text} | {t: 'list', num, start, items:
     [blocks]} | {t: 'table', head, align, rows} | {t: 'img', html}; n, each block's length in the text (the fold
     counts it) */
  function blocks(ls) {
    var out = [], i = 0;
    while (i < ls.length) {
      var l = ls[i], f, h, tb, im, s = i;
      if (BLANK.test(l)) { i++; continue; }
      if ((f = fenceAt(ls, i))) { out.push({ t: 'code', text: f.text, n: span(ls, i, f.end) }); i = f.end; continue; }
      if ((h = headOf(l))) { out.push({ t: 'h', level: h[1].length, text: h[2], n: l.length }); i++; continue; }
      if ((tb = tableAt(ls, i))) { out.push({ t: 'table', head: tb.head, align: tb.align, rows: tb.rows, n: span(ls, i, tb.end) }); i = tb.end; continue; }
      if ((im = imageAt(l))) { out.push({ t: 'img', html: im.html, n: l.length }); i++; continue; }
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
  function drawBlock(b, cls) {
    if (b.t === 'p') return '<p' + (cls ? ' class="' + cls + '"' : '') + '>' + inline(b.text) + '</p>';
    if (b.t === 'h') { var hl = 'h' + Math.min(6, b.level + 3); return '<' + hl + ' class="md">' + inline(b.text, true) + '</' + hl + '>'; }
    if (b.t === 'code') return '<pre class="md"><code>' + esc(b.text) + '</code></pre>';
    if (b.t === 'img') return '<div class="md mdfig">' + b.html + '</div>';
    if (b.t === 'table') {
      var cell = function (tag, row) { return '<tr>' + row.map(function (c, k) { return '<' + tag + (b.align[k] ? ' class="a' + b.align[k] + '"' : '') + '>' + inline(c) + '</' + tag + '>'; }).join('') + '</tr>'; };
      return '<div class="md tbl"><table class="md"><thead>' + cell('th', b.head) + '</thead>' +
        (b.rows.length ? '<tbody>' + b.rows.map(function (r) { return cell('td', r); }).join('') + '</tbody>' : '') + '</table></div>';
    }
    var tag = b.num ? 'ol' : 'ul';
    return '<' + tag + ' class="md"' + (b.num && b.start !== 1 ? ' start="' + b.start + '"' : '') + '>' + b.items.map(function (bs) {
      return '<li>' + bs.map(function (x, k) { return k === 0 && x.t === 'p' ? inline(x.text, true) : drawBlock(x, cls); }).join('') + '</li>';
    }).join('') + '</' + tag + '>';
  }
  /* a line's or a paragraph's own markup: code spans first (a run of backticks closed by a run as long), then **bold**
     and *italic* over the rest, the code spans standing in them as plain characters; br: a newline as <br> (in a list
     item or a heading, which are not pre-wrap) */
  var BOLD = /\*\*([^\s*](?:[\s\S]*?[^\s*])?)\*\*/g;
  var ITAL = /\*([^\s*\u0001](?:[^*\u0001]*[^\s*\u0001])?)\*/g;   // never across a bold's stars (\u0001 in the mask)
  function inline(s, br) {
    function txt(x) { x = esc(x); return br ? x.replace(/\n/g, '<br>') : x; }
    if (!/[*`]/.test(s)) return txt(s);
    var at = [], codes = [], mask = '', i = 0, k = 0;   // at[p]: the tags before character p
    while (i < s.length) {
      var t = /`+/g; t.lastIndex = i; var m = t.exec(s);
      if (!m) break;
      var close = new RegExp('(?<!`)' + m[0] + '(?!`)', 'g'); close.lastIndex = m.index + m[0].length; var e = close.exec(s);
      if (!e) { i = m.index + m[0].length; continue; }   // a run never closed: as written
      codes.push([m.index, e.index + e[0].length, s.slice(m.index + m[0].length, e.index)]);
      i = e.index + e[0].length;
    }
    codes.forEach(function (c) { mask += s.slice(k, c[0]) + 'x'.repeat(c[1] - c[0]); k = c[1]; });   // a code span: plain characters to the emphasis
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
      if (ci < codes.length && codes[ci][0] === p) { out += txt(run) + '<code class="md">' + esc(codes[ci][2]) + '</code>'; run = ''; p = codes[ci][1] - 1; ci++; continue; }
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
     tag) become their pieces' names, or, keep on, stay and have the name after them. Escaping turns only & < > " '
     into entities, and a handle may stand beside each of them alike, so reading the escaped text finds the same
     handles as reading the text. In a card's place (ui given, not a saved page) a name is a link to its piece (go),
     the handles in the name itself read as names too. */
  function names(html, keep, ui) {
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
  /* inner: the name's HTML (escaped); tip: a title (a kind, a full name), never an id */
  function go(id, ui, inner, cls, tip) {
    var t = tip ? ' title="' + esc(tip) + '"' : '';
    if (!linking(ui) || !id) return '<span' + (cls ? ' class="' + cls + '"' : '') + t + '>' + inner + '</span>';
    var to = ui.sel || !DB.work(id) ? 'graph' : 'wiki';   // on the Graph it selects; elsewhere a piece has its article, a worker its place on the Graph
    return '<a' + (cls ? ' class="' + cls + '"' : '') + ' href="#' + to + '/' + esc(id) + '"' + (ui.sel ? ' data-a="sel" data-x="' + esc(id) + '"' : '') + t + '>' + inner + '</a>';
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
  /* a worker named in a card: its name, cut, going to it on the Graph (go); the user is not a link */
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
    if (t === 'check') { var o = DB.data(id).outcome; return DB.state(id) === 'running' ? 'checking' : OBJECTS[o] ? 'objected' : o ? 'checked' : ''; }
    return '';
  }
  var OBJECTS = { overreaches: 1, unsupported: 1, failed: 1 };   // the outcomes of a check that object (checks.py)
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
     `shows`) says the figures were added or taken off, one of a source's file (`keeps`) that it kept or took off
     the file, one of a report's bullets (`includes`) that they were added to or taken off the report, a line of
     tags taken off which tags, and a line of `amended` events that all moved the piece to another question names
     both questions (linesOfOwn, below). */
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
    took: { w: 'took' },
    reported: { w: 'reported' },
    checked: { w: 'checked' },
    chartered: { w: 'chartered', own: { charter: '*' } },
    'marked done': { w: 'marked', tail: 'done', own: { state: 'done' } }
  };
  /* how a line names a field; the fields in VALUED are named with their value ("outcome supported") */
  var FIELDWORD = { statement: 'statement', covers: 'what it covers', hedge: 'hedge', rerun: 're-run command', mark: 'mark',
    mark_reason: 'reason', text: 'text', expect: 'what was expected', headline: 'headline', context: 'context', unsure: 'what is unsure',
    updates: 'update lines', ask: 'ask', options: 'options', recommended: 'recommendation', chosen: 'choice', outcome: 'outcome',
    body: 'text', locator: 'where to find it', caption: 'caption', charter: 'charter', switches: 'switches', name: 'name', state: 'state', level: 'level' };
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
  /* the lines a verb's own words do not say well: figures added or taken off, a source's file kept or taken off, a
     report's bullets added or taken off, tags taken off, a move to another question; '' for any other line. own: the
     line is on the piece's own page (it is "it"; a report is "the report") */
  function linesOfOwn(evs, it, own) {
    var e = evs[0], n = evs.length > 1, put = e.verb === 'linked';
    function all(f) { return (put || e.verb === 'unlinked') && evs.every(function (x) { return x.field === f; }); }
    if (all('shows')) {
      return put ? vbs('added the ' + (n ? 'figures' : 'figure')) + ' ' + others(evs) + ' ' + vbs('to') + ' ' + it
        : vbs('took the ' + (n ? 'figures' : 'figure')) + ' ' + others(evs) + ' ' + vbs('off') + ' ' + it;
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

  /* ---------- the card of a piece or a worker ---------- */
  function key(ui, k) { return (ui && ui.key ? ui.key + '|' : '') + k; }
  function text(t, ui, k, cls, opt) { return names(foldText(t, ui, key(ui, k), cls, opt), false, ui); }   // a long text, folded in this place, with its handles as names
  function line(t, ui) { return names(esc(t), false, ui); }
  function rn(id, ui) { return go(id, ui, mark(markOf(id)) + esc(plain(DB.name(id))), 'rn'); }   // a piece named on a line of its own
  function when(ts) { return ts ? day(ts) + ', ' + hm(ts) : ''; }
  /* fields a card shows in a place of their own: the level (in the card's quiet line), the mark and its reason, a
     check's outcome, the re-run command and a file's path (as code), a figure's caption (under the figure) */
  var NOT_TEXTS = { level: 1, mark: 1, mark_reason: 1, outcome: 1, rerun: 1, path: 1 };
  function otherTexts(id, info, d, ui) {
    var h = '', rep = DB.type(id) === 'report';
    Object.keys(info.fields).forEach(function (f) {
      if (f === info.main || NOT_TEXTS[f] || (rep && f === 'body') || info.fields[f].json !== 'text' || typeof d[f] !== 'string' || !d[f]) return;   // a report's body: under its headline (reportHTML)
      h += '<h3>' + esc(cap(FIELDWORD[f] || f.replace(/_/g, ' '))) + '</h3>' + text(d[f], ui, f);
    });
    if (typeof d.rerun === 'string' && d.rerun) h += '<h3>To run it again</h3><p><code>' + line(d.rerun, ui) + '</code></p>';
    if (typeof d.path === 'string' && d.path) h += '<h3>File</h3><p><code>' + line(d.path, ui) + '</code></p>';
    return h;
  }
  var SKIP = { shows: 1, tagged: 1, checks: 1, includes: 1, keeps: 1 };   // relations a card shows in a place of their own
  function relationsHTML(id, ui) {
    var groups = [], at = {};
    function add(k, word, other) { if (!DB.row(other)) return; var g = at[k]; if (!g) { g = at[k] = { word: word, ids: [] }; groups.push(g); } if (g.ids.indexOf(other) < 0) g.ids.push(other); }
    DB.links(id).forEach(function (l) { if (!SKIP[l.relation]) add('o:' + l.relation, l.relation, l.to_id); });
    DB.linksTo(id).forEach(function (l) { if (!SKIP[l.relation]) add('i:' + l.relation, DB.readsBack(l.relation), l.from_id); });
    return groups.map(function (g) {
      return '<div class="rel"><span class="lb">' + esc(cap(g.word)) + '</span><span>' + g.ids.map(function (x) { return rn(x, ui); }).join('') + '</span></div>';
    }).join('');
  }
  function tagsHTML(id) {
    var ts = DB.tags(id); if (!ts.length) return '';
    return '<div class="tgs">' + ts.map(function (t) { return '<button type="button" class="tg" data-a="f-tag" data-x="' + esc(t) + '" title="Show only what carries this tag">' + esc(plain(DB.name(t))) + '</button>'; }).join('') + '</div>';
  }
  function ctxHTML(id) {
    var s = DB.scopeOf(id), q = DB.questionOf(id), bits = [];
    if (s && s !== id) bits.push(esc(plain(DB.name(s))));
    if (q && q !== id) bits.push(esc(plain(DB.name(q))));
    return bits.length ? '<div class="ctx">' + bits.join(' <span class="sep">›</span> ') + '</div>' : '';
  }
  function decisionHTML(id, d, ui) {
    var os = Array.isArray(d.options) ? d.options : [], h = '';
    if (!os.length) return '';
    var ans = DB.eventsOf(id).filter(function (e) { return e.verb === 'answered'; }).pop();
    if (DB.state(id) !== 'open' && ans) h += '<p class="rec">' + mark('checked') + esc(whoName(ans.actor_id)) + ' answered, ' + esc(when(ans.at)) + '.' + (ans.note ? ' ' + line(ans.note, ui) : '') + '</p>';
    return h + '<h3>Options</h3>' + optionsHTML(id, ui);
  }
  function optionsHTML(id, ui) {
    var d = DB.data(id), os = Array.isArray(d.options) ? d.options : [], chosen = Array.isArray(d.chosen) ? d.chosen : [];
    return os.map(function (o, i) {
      var n = i + 1, isRec = d.recommended === n, isChosen = chosen.indexOf(n) >= 0;
      var ch = (o.changes || []).filter(function (x) { return DB.row(x); });
      return '<section class="od' + (isChosen ? ' chosen' : '') + '"><div class="odh"><span class="onum">' + n + '.</span> <b>' + line(o.text, ui) + '</b>' +
        (isChosen ? '<span class="rtag chosen">' + mark('checked') + 'chosen</span>' : '') + (isRec ? '<span class="rtag">recommended</span>' : '') + '</div>' +
        (o.cost ? '<div class="ol"><span class="lb">Costs</span><span>' + line(o.cost, ui) + '</span></div>' : '') +
        (ch.length ? '<div class="ol"><span class="lb">Changes</span><span>' + ch.map(function (x) { return go(x, ui, esc(plain(DB.name(x))), 'rn'); }).join('') + '</span></div>' : '') + '</section>';
    }).join('');
  }
  /* a figure: its image, its name and caption under it; cap, a caption a text wrote for it in its place (escaped
     here; the handles in it are named by the text's names) */
  function figureHTML(fr, ui, cap) {
    return '<figure class="fig"><img src="' + SHELL.figureSrc(fr.blob_hash) + '" alt="' + esc(plain(fr.name)) + '" loading="lazy">' +
      '<figcaption>' + (cap ? esc(cap) : esc(plain(fr.name)) + (fr.data && fr.data.caption && plain(fr.data.caption) !== plain(fr.name) ? ' · ' + line(fr.data.caption, ui) : '')) + '</figcaption></figure>';
  }
  function figureRows(id) { return DB.figures(id).map(function (fg) { return DB.work(fg); }).filter(function (fr) { return fr && fr.blob_hash; }); }
  function figuresHTML(id, ui) { return figureRows(id).map(function (fr) { return figureHTML(fr, ui); }).join(''); }   // every figure, in the order they were added
  /* the figures a report's body may place: the report's own and its bullets', {file id: its row} */
  function bodyFigures(rid) {
    var ok = Object.create(null);
    [rid].concat(DB.targets(rid, 'includes')).forEach(function (x) { figureRows(x).forEach(function (fr) { ok[fr.id] = fr; }); });
    return ok;
  }
  function reportBody(rid, ui, k, cls, draw) {
    var t = DB.data(rid).body;
    if (typeof t !== 'string' || !t.trim()) return '';
    var ok = bodyFigures(rid);
    return text(t, ui, k, cls, { image: function (h, cap) { var p = DB.byHandle(h); return p && ok[p.id] ? draw(ok[p.id], cap) : ''; } });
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
  function fileRow(fr) { return '<div class="rel"><span class="lb">File</span><span>' + fileLink(fr) + '</span></div>'; }
  function findingHTML(id, d, ui) {
    var h = figuresHTML(id, ui), cs = DB.checks(id);
    if (d.mark_reason && DB.standing(id) !== 'withdrawn' && DB.level(id) === 'major') h += '<p class="rec">' + esc(cap(d.mark || 'mark')) + ': ' + line(d.mark_reason, ui) + '</p>';
    if (cs.length) {
      h += '<h3>Checks</h3>' + cs.map(function (c) {
        var cd = DB.data(c), by = DB.actor(c), runs = DB.rows('worker').filter(function (w) { return w.mode === 'job' && w.data && w.data.check === c; });
        return '<div class="ckr"><div class="ckh">' + mark(markOf(c)) + '<b>' + esc(DB.kind(c)) + '</b> <span>' + esc(cd.outcome || DB.state(c)) +   // one item of the line: the spaces beside a name stay
          (cd.outcome && DB.state(c) !== 'done' ? ' · ' + esc(DB.state(c)) : '') + (runs.length ? ' · ' + whoHTML(runs[0].id, ui) : by ? ' · ' + whoHTML(by, ui) : '') + ' · ' + esc(when(DB.when(c))) + '</span></div>' +
          (cd.body ? text(cd.body, ui, 'ck:' + c) : '') + '</div>';
      }).join('');
    }
    return h;
  }
  function reportHTML(id, ui) {
    var fs = DB.targets(id, 'includes').filter(function (f) { return DB.work(f); }), order = [], by = {}, put = Object.create(null);
    var h = reportBody(id, ui, 'body', '', function (fr, cap) { put[fr.id] = 1; return figureHTML(fr, ui, cap); });   // its body, then its own figures it does not place
    h += figureRows(id).filter(function (fr) { return !put[fr.id]; }).map(function (fr) { return figureHTML(fr, ui); }).join('');
    fs.forEach(function (f) { var q = DB.questionOf(f); if (!by[q]) { by[q] = []; order.push(q); } by[q].push(f); });
    if (fs.length) h += '<h3>Findings</h3>' + order.map(function (q) {
      return (q ? '<div class="lq">' + go(q, ui, esc(plain(DB.name(q)))) + '</div>' : '') + '<ul class="bl">' + by[q].map(function (f) { return '<li>' + go(f, ui, esc(plain(DB.name(f)))) + ' ' + standingHTML(f) + '</li>'; }).join('') + '</ul>';
    }).join('');
    var ups = DB.eventsOf(id).filter(function (e) { return e.verb === 'updated'; });
    if (ups.length) h += '<h3>Updates</h3><ul class="upd">' + ups.map(function (e) { return '<li>' + updateHTML(e, ui) + '</li>'; }).join('') + '</ul>';
    return h;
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
    var name = e.other_id && DB.row(e.other_id) ? go(e.other_id, ui, '"' + esc(plain(DB.name(e.other_id))) + '"') : '"' + line(m[1], ui) + '"';   // the finding by its name now, as the rest of the card
    return h + name + ' ' + line(m[2], ui) + (who ? ' by ' + esc(who) + (/…$/.test(who) ? '' : '.') : '.') + (now < 0 ? '' : ' ' + line(m[3].slice(now + 2), ui));
  }
  function checkHTML(id, d, ui) {
    var t = DB.targets(id, 'checks')[0];
    return '<div class="stl">' + mark(markOf(id)) + esc(d.outcome || DB.state(id)) + '</div>' + (t && DB.row(t) ? '<div class="rel"><span class="lb">Checks</span><span>' + rn(t, ui) + '</span></div>' : '');
  }
  function workerCard(id, ui) {
    var w = DB.worker(id), a = sessionAddress(id), bits = [esc(w.kind)], h = '<article class="card c-worker">';
    if (DB.runtimeName(id)) bits.push(esc(DB.runtimeName(id)));
    bits.push(mark(markOf(id)) + esc(w.state));
    bits.push(esc(when(w.started_at)) + (w.ended_at ? ' – ' + esc(day(w.ended_at) === day(w.started_at) ? hm(w.ended_at) : when(w.ended_at)) : ''));
    if (w.scope_id && DB.row(w.scope_id)) h += '<div class="ctx">' + esc(plain(DB.name(w.scope_id))) + '</div>';
    h += '<h2>' + esc(plain(DB.name(id))) + '</h2><div class="quiet">' + bits.join(' · ') + '</div>';
    if (w.parent_id && DB.worker(w.parent_id) && w.mode !== 'session') h += '<div class="rel"><span class="lb">Launched by</span><span>' + whoHTML(w.parent_id, ui) + '</span></div>';
    var chk = w.data && w.data.check && DB.work(w.data.check) ? w.data.check : '';
    if (chk) h += '<div class="rel"><span class="lb">Ran</span><span>' + rn(chk, ui) + '</span></div>';
    if (w.last_message) h += '<h3>Its last message</h3>' + text(w.last_message, ui, 'last');
    if (a) h += '<div class="doors"><a class="door" href="#' + esc(a) + '">Open its record</a></div>';
    return h + '</article>';
  }
  function card(id, ui) {
    if (DB.worker(id)) return workerCard(id, ui);
    var p = DB.work(id); if (!p) return '';
    var d = p.data || {}, info = DB.typeInfo(p.type), bits = [esc(p.type) + (p.kind && p.kind !== p.type ? ' · ' + esc(p.kind) : ''), esc(p.state)];
    if (DB.level(id)) bits.push(esc(DB.level(id)));
    if (p.type === 'finding') bits.push(standingHTML(id));
    var h = '<article class="card c-' + esc(p.type) + '">' + ctxHTML(id) + '<h2>' + esc(plain(p.name)) + '</h2><div class="quiet">' + bits.join(' · ') + '</div>';
    if (info.main && typeof d[info.main] === 'string' && d[info.main] && plain(d[info.main]) !== plain(p.name)) h += text(d[info.main], ui, 'main', 'stmt');
    if (ui && ui.acts) h += ui.acts(id, ui);
    if (p.type !== 'finding' && p.type !== 'report' && p.type !== 'file') h += figuresHTML(id, ui);   // a finding's and a report's: in their own parts
    var kf = keptFile(id); if (kf) h += fileRow(kf);
    if (p.type === 'decision') h += decisionHTML(id, d, ui);
    if (p.type === 'finding') h += findingHTML(id, d, ui);
    if (p.type === 'check') h += checkHTML(id, d, ui);
    if (p.type === 'report') h += reportHTML(id, ui);
    if (p.type === 'file' && p.blob_hash) h += p.kind === 'document' ? fileRow(p) : '<figure class="fig"><img src="' + SHELL.figureSrc(p.blob_hash) + '" alt="' + esc(plain(p.name)) + '" loading="lazy"></figure>';   // a source's document: named, to download
    h += otherTexts(id, info, d, ui);
    if (ui && ui.more) h += ui.more(id, ui);
    h += relationsHTML(id, ui);
    var by = DB.actor(id);
    h += '<div class="quiet by">' + (by ? 'Recorded by ' + whoHTML(by, ui) + ', ' : 'Recorded ') + esc(when(p.made_at)) + '</div>';
    return h + tagsHTML(id) + '</article>';
  }

  return { esc: esc, cut: cut, day: day, hm: hm, isOpen: isOpen, para: para, foldText: foldText, FOLD_AT: FOLD_AT,
    names: names, plain: plain, unhandle: unhandle, cap: cap, plural: plural, bytes: bytes, dayKey: dayKey, dayLong: dayLong, whoName: whoName,
    sessionAddress: sessionAddress, mark: mark, markOf: markOf, standingHTML: standingHTML, actionHTML: actionHTML, VERBS: VERBS, card: card,
    go: go, whoHTML: whoHTML, text: text, key: key, when: when, updateHTML: updateHTML, tagsHTML: tagsHTML,
    figureHTML: figureHTML, figuresHTML: figuresHTML, bodyFigures: bodyFigures, reportBody: reportBody, keptFile: keptFile, fileLink: fileLink,
    HANDLE: HANDLE, actions: actions, fieldWord: function (f) { return FIELDWORD[f] || String(f || '').replace(/_/g, ' '); }, VALUED: VALUED,
    optionsHTML: optionsHTML };
})();
