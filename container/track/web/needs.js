/* needs.js: "Needs you" on the Graph (NEEDS): what waits on the user's decision, listed and drawn.

   The bar's door "Needs you" (#graph/needs) reads in the pane the open decisions, oldest first: each its name (and a
   quiet "new" when it was asked after this browser last opened the list), its package, who asked and when, and the
   first sentence of its ask after the ask's first line (where things stand; nothing when the ask is one line). Each
   selects its decision. The door "Waiting" (#graph/waiting) lists the sessions that wait, in DB.waiting()'s order (the
   order they started, oldest first): each with its waiting mark, its name (a link that selects it), its package, the
   time of its latest event in the record (the record keeps no time of a turn's end), its last message, cut with
   "more" and "less" (the fold's key in the pane's place), and its Open session button (SHELL.openButton). Empty: "No
   session is waiting." Under "Needs you" a decision a session asked has that session's Open session button below its
   line (the line itself is a link, which holds no button).

   A decision selected on the Graph (from the list, a link, #graph/<id>, "Decide on the graph") takes the Graph's
   drawing area (GRAPH.second): drawn left to right in the tree's own boxes, what led here (the pieces linked to it by
   "led to", a finding under its question, a check under its finding) and the session that asked; the decision,
   outlined while open; its options, one branch each, "recommended" under the recommended one while it is open,
   "chosen" under the chosen ones and the others dimmed once answered; what each option would change (the pieces the
   option names). The pane beside it reads the decision: its ask, who asked and when, what was chosen, and each option
   with its cost, what it would change and, while the decision is open, its Choose button; the option under the pointer
   (after a short dwell) or clicked in the drawing is marked there. A box clicked in the drawing reads in the pane, with
   a line back to the decision. Outside the drawing (after "Back to the tree") the pane reads the same, with the door
   "Decide on the graph" ("Show it on the graph" once answered). A session's report and a package's card list their
   open decisions ("Needs you"), each a link to its drawing.

   Choose sends the words of `rs-track answer <handle> <n>` (the option's number counted from one; nothing of the
   record's texts) with SHELL.send, the button disabled while the request runs; the status line then says what was
   done in the page's own words, or the service's refusal with the handle the page sent as the decision's name
   (SHELL.confirm). press(words, id, done) is that step, for any button; done is the sentence, or a function of the
   service's answer that gives it.

   The other buttons that change the record, each sending the words of the same `rs-track` verb with the piece's handle
   and nothing of the record's texts, all disabled (Choose too) while any one's request runs:
     Raise (`raise <handle>`) on a minor finding and Lower (`lower <handle>`) on a major one, never on a withdrawn one:
       in a finding's pane (level(id, '', quiet) through the card's acts hook) either; on a report's bullets Lower; in
       "Left with the session", a helper's findings and a question's minor findings Raise (level(id, which, true)).
       After a raise the line says the finding is major now and, when the service's answer says its checks started,
       that it is being checked. A finding without a command to re-run it is refused by the service: its sentence shows.
     Close and Drop on an open question (its pane, through the card's acts hook): each opens one line to type why, with
       its confirm (enabled only while the line holds more than spaces) and Cancel; the confirm sends
       `close <handle> --reason <the line as typed>`, and `--dropped` for Drop. The line is one word of the words,
       whatever it holds. A question no longer open reads who closed or dropped it, when, and why (its `closed` event).
     Take a backup, under the left column's filters (PARTS.under, on the Graph, the Timeline and the Table): `backup`;
       the line names the copy as the service's answer names it.
     Open session, in the two lists: SHELL.openSession (shell.js), its own press and status line, disabled while it runs.
   While the project is stopped (SHELL.live() false: the read-only reader answers) none of these is drawn, a question's
   line of why neither, and a press sends nothing; what only reads stays (a closed question's who and why).

   Actions (data-a, data-x: ids and numbers only): sel <decision> (the Graph's: selects it, and so draws it), n-opt <i>
   (an option of the drawing, kept marked), n-read <id> (a thing of the drawing read in the pane; '' for the decision),
   n-dec (the decision's box: its own reading again), n-choose <decision>|<n>, n-raise <finding>, n-lower <finding>,
   n-close <question> and n-drop <question> (the line of why opened), n-send <question> (its confirm), n-cancel,
   n-open <session>; the left column's p-backup. */
var NEEDS = (function () {
  'use strict';
  var C = CONTENT, esc = C.esc, plain = C.plain;
  var EXIT_DONE = 0;          // the service's exit code of a call that was done (service.py EXIT_DONE)
  var DECISION_OPEN = 'open'; // a decision's state while it waits for an answer (the service's DECISION_OPEN)
  /* The words of a button and of the status line are one line each: an option's text or a decision's name is cut at
     60 characters there. At 1280 px the pane's button holds about 60 characters of 13 px text in its 416 px; the status
     line holds two such names with its words. The pane says each in full above its button. */
  var LINE_CUT = 60;
  /* The option under the pointer: the pane follows it after the pointer rests on its branch for DWELL ms, and lets it go
     LEAVE ms after the pointer left (the mock's values: a pointer that only crosses a branch on its way changes
     nothing). */
  var DWELL = 90, LEAVE = 220;
  /* Where this browser keeps when it last opened the list (the page's own storage; nothing comes from the record), per
     record: the key ends with the project scope's id (DB.root()), unique across projects, so a project made later on
     the same address starts without a mark. */
  var STORE_KEY = 'research-needs-opened';
  function storeKey() { return STORE_KEY + ':' + DB.root(); }
  /* The record's words the buttons go by (the service's): a finding's levels and its withdrawn state, a question's open
     state. */
  var MAJOR = 'major', WITHDRAWN = 'withdrawn', QUESTION_OPEN = 'open', QUESTION_DROPPED = 'dropped';
  /* The words of the service's answer to a raise that started the finding's checks (service.py v_raise: "Its checks
     started: ..."): the line then says the finding is being checked. */
  var CHECKS_STARTED = 'Its checks started';
  /* A waiting session's last message in the Waiting list: cut at 150 characters, about two lines of the pane at
     1280 px (the mock's); one at most 20 longer is shown whole, since "more" would unfold a few words only. */
  var LAST_CUT = 150, LAST_SLACK = 20;
  /* the line of why (Close, Drop): its input and its confirm, found by the page's own listeners */
  var REASON_INPUT = 'nrsn', REASON_OK = 'nrsnok';

  /* ST: the decision drawn (id), the option kept marked (opt), the one under the pointer (hover), the thing of the
     drawing read in the pane (read); BUSY: the press whose request runs ({id}: the piece pressed; null: none); SEEN:
     the list is open (open) and when it was opened the time before (prev, the service's time, as the record's); REASON:
     the line of why open on a question ({id, drop, text}; null: none); REFOCUS: the line's input to have the focus after
     the next draw, with its caret ({s, e}; null: none) */
  var ST = { id: '', opt: -1, hover: -1, read: '' }, BUSY = null, SEEN = { open: false, prev: '' }, REASON = null, REFOCUS = null;

  /* ---------- what the record says about a decision ---------- */
  function isDecision(id) { return !!id && DB.type(id) === 'decision'; }
  function options(id) { var o = DB.data(id).options; return Array.isArray(o) ? o : []; }
  function isOpen(id) { return DB.state(id) === DECISION_OPEN; }
  function ledTo(id) { return DB.sources(id, 'led to').filter(function (x) { return DB.row(x) && x !== id; }); }
  function askLines(id) { return String(DB.data(id).ask || '').split('\n'); }
  /* what the ask says after its first line (where things stand), as the agent wrote it */
  function askRest(id) { return askLines(id).slice(1).join('\n').trim(); }
  function sentences(t) {   // a sentence ends at . ? or ! followed by a space or the end (so 0.9 and 6.4 do not end one)
    var out = [], re = /[.?!]+(?=\s|$)/g, m, i = 0;
    t = String(t || '').replace(/\s+/g, ' ').trim();
    while ((m = re.exec(t))) { out.push(t.slice(i, m.index + m[0].length).trim()); i = m.index + m[0].length; }
    if (i < t.length) out.push(t.slice(i).trim());
    return out.filter(function (s) { return s; });
  }
  function situation(id) { return sentences(askRest(id))[0] || ''; }
  /* the answer: its latest `answered` event; what was chosen, as the options' places (from 0) */
  function answeredBy(id) { return DB.eventsOf(id).filter(function (e) { return e.verb === 'answered'; }).pop() || null; }
  function chosenIdx(id) {
    var c = DB.data(id).chosen, n = options(id).length;
    if (isOpen(id) || !Array.isArray(c)) return [];
    return c.filter(function (k) { return k >= 1 && k <= n; }).map(function (k) { return k - 1; });
  }
  function recIdx(id) { var r = DB.data(id).recommended; return typeof r === 'number' && r >= 1 && r <= options(id).length ? r - 1 : -1; }
  function changes(o) { return (Array.isArray(o.changes) ? o.changes : []).filter(function (x) { return DB.row(x); }); }

  /* ---------- the "new" mark: this browser's memory of when it last opened the list ---------- */
  function opened(isList) {   // the list read in the pane: on opening, the last opening is read, and this one kept (the shell's guarded storage: without it, no mark)
    if (isList && !SEEN.open) { SEEN.prev = SHELL.stored(storeKey()); if (DB.now()) SHELL.store(storeKey(), DB.now()); }
    SEEN.open = isList;
  }
  /* The list's route entered (#graph/needs, the bar's door or the path's step): an opening, even while the list was
     the pane's last reading (left for another view, then come back to). Before the shell draws the address: a capturing
     listener of the window's runs first. */
  function entered() { var r = SHELL.route(); if (r.view === 'graph' && r.parts.length === 1 && r.parts[0] === 'needs') SEEN.open = false; }
  if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('hashchange', entered, true);
  function isNew(id) { return !!SEEN.prev && DB.when(id) > SEEN.prev; }
  function newMark(id) { return isNew(id) ? ' <span class="newm" title="' + esc('Asked since you last opened this list, ' + C.when(SEEN.prev)) + '">new</span>' : ''; }

  /* ---------- the drawing: what it shows ---------- */
  /* what led here in groups (a question, the findings under it that led here; a check under a finding it checks), the
     session that asked, and per option the pieces it would change */
  function model(id) {
    var ab = ledTo(id), groups = [], byQ = {}, under = {}, loose = [];
    var finds = ab.filter(function (t) { return DB.type(t) === 'finding'; });
    function group(q) { if (!byQ[q]) { byQ[q] = { q: q, led: false, items: [] }; groups.push(byQ[q]); } return byQ[q]; }
    ab.forEach(function (t) {
      var ty = DB.type(t);
      if (ty === 'finding') group(DB.questionOf(t)).items.push(t);
      else if (ty === 'question') group(t).led = true;
      else {
        var on = DB.targets(t, 'checks').filter(function (f) { return finds.indexOf(f) >= 0; })[0];
        if (on) (under[on] = under[on] || []).push(t); else loose.push(t);
      }
    });
    var left = [];
    groups.forEach(function (g, gi) {
      if (g.q && DB.row(g.q)) left.push({ id: g.q, ind: 0, led: g.led, parent: '', first: gi > 0 });
      g.items.forEach(function (f, fi) {
        var q = g.q && DB.row(g.q) ? g.q : '';
        left.push({ id: f, ind: q ? 1 : 0, led: true, parent: q, first: !q && fi === 0 && gi > 0 });
        (under[f] || []).forEach(function (c) { left.push({ id: c, ind: q ? 2 : 1, led: true, parent: f, first: false }); });
      });
    });
    loose.forEach(function (t) { left.push({ id: t, ind: 0, led: true, parent: '', first: true }); });
    var rec = recIdx(id);
    return { id: id, left: left, asker: DB.askedBy(id), chosen: chosenIdx(id), answered: !isOpen(id),
      options: options(id).map(function (o, i) { return { i: i, name: plain(o.text), rec: i === rec, rows: changes(o) }; }) };
  }

  /* ---------- the drawing: geometry ----------
     The mock's sizes in px, scaled to the drawing area. The columns, left to right: what led here (LW), a gap for the
     bus (G1), the decision (DW), a gap (G2), the options (OW), the lane of the links to what each would change (LANE),
     the things an option would change (AW). MINW is their sum: the narrowest the drawing is laid out before it is
     scaled down; in a wider area the columns share the extra width. Boxes are the tree's top-down boxes (BH high).
     Rows spread from the tight gaps to the loose ones while the area has height to spare. SMAX keeps the text from
     growing past the tree's own size by much; below SMIN the drawing is moved and zoomed instead of shrinking further.
     Two differ from the mock's, for the real record: an option is a sentence there (the mock's were a few words), so
     its box is as wide as a box of the left-to-right tree (GRAPH.GL.lr.BW, 190; the mock's 118); and the record keeps
     no words on how an option changes a piece (the mock's lane of 136 px held them), so the lane is only the links'
     elbow: 8 px to its trunk (the mock's) and 32 to the box, twice the gap before the options. */
  var F = { PAD: 6, CAP: 16, BH: GRAPH.GL.td.BH, LW: 162, G1: 14, DW: 122, G2: 16, OW: GRAPH.GL.lr.BW, LANE: 40, AW: 150, IND: 10,
    TRUNK: 8, ROW: [7, 26], GRP: [16, 40], LEFT: [6, 12], ASK: 14, FS: 11, SMAX: 1.25, SMIN: 0.72 };
  F.MINW = 2 * F.PAD + F.LW + F.G1 + F.DW + F.G2 + F.OW + F.LANE + F.AW;
  var FONT = F.FS + 'px system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
  var EST = 0.86;   // the tree's estimate of a text's width runs wide of system sans at 11 px by about this (the mock's)
  var DEC_LINES = 3, DEC_PAD = 27, DEC_LH = 13;   // the decision's name: up to three lines, beside its glyph (the mock's)
  /* the width of a text: measured where there is a canvas (the browser), estimated otherwise */
  function measurer() {
    if (typeof document !== 'undefined' && document.createElement) {
      try { var cx = document.createElement('canvas').getContext('2d'); if (cx && cx.measureText) { cx.font = FONT; return function (s) { return cx.measureText(s).width; }; } } catch (e) { /* no canvas: estimated */ }
    }
    return function (s) { return GRAPH.estWidth(s, F.FS) * EST; };
  }
  function wrapText(t, px, meas, max) {   // words onto at most max lines, the last one cut with an ellipsis
    var ws = String(t || '').split(/\s+/).filter(Boolean), lines = [], cur = '';
    ws.forEach(function (w) { var c = cur ? cur + ' ' + w : w; if (cur && meas(c) > px) { lines.push(cur); cur = w; } else cur = c; });
    if (cur) lines.push(cur);
    if (lines.length > max) {
      var rest = lines.slice(max - 1).join(' ');
      while (rest.length > 2 && meas(rest + '…') > px) rest = rest.slice(0, -1).replace(/\s+$/, '');
      lines = lines.slice(0, max - 1).concat([rest + '…']);
    }
    return lines;
  }
  function lerp(r, f) { return Math.floor(r[0] + (r[1] - r[0]) * f); }
  /* a rounded elbow: from (x0, y0) along to the trunk at tx, up or down it to y1, along to x1 */
  function elbow(x0, y0, tx, y1, x1) {
    var r = Math.min(4, Math.abs(y1 - y0) / 2, Math.abs(tx - x0), Math.abs(x1 - tx)), s = y1 > y0 ? 1 : -1;
    if (Math.abs(y1 - y0) < 1) return 'M' + x0 + ',' + y0 + ' H' + x1;
    var d = tx > x0 ? 1 : -1, e = x1 > tx ? 1 : -1;
    return 'M' + x0 + ',' + y0 + ' H' + (tx - d * r) + ' Q' + tx + ',' + y0 + ' ' + tx + ',' + (y0 + s * r) + ' V' + (y1 - s * r) + ' Q' + tx + ',' + y1 + ' ' + (tx + e * r) + ',' + y1 + ' H' + x1;
  }
  function rowBox(id, x, y, w) {   // a thing's box as the tree draws it; "needs you" stays on the decision alone here
    var b = GRAPH.boxFor(id, 'ontology', 'td');
    b.x = Math.round(x); b.y = Math.round(y); b.w = Math.round(w); b.h = F.BH; b.need = false; b.hint = false;
    return b;
  }
  /* box: {w, h} of the drawing area. Gives {w, h, scale, left: [{b, led}], asker: {b}, dec: {x, y, w, h, lines, name},
     groups: [{i, name, rec, top, bot, ob, rows: [{b, mid}], links: [d]}], links: [d], caps: [{x, y, t}]} */
  function layout(id, box) {
    var m = model(id), meas = measurer();
    var s0 = Math.max(F.SMIN, Math.min(F.SMAX, (box.w - 2) / F.MINW));
    var W = Math.max(F.MINW, Math.floor((box.w - 2) / s0)), extra = W - F.MINW, Hav = Math.floor((box.h - 2) / s0);
    var lw = F.LW + Math.floor(extra * 0.2), aw = F.AW + Math.floor(extra * 0.2), dw = F.DW + Math.floor(extra * 0.06), ow = F.OW + Math.floor(extra * 0.06);
    var lane = W - 2 * F.PAD - lw - dw - ow - aw - F.G1 - F.G2;
    var xl = F.PAD, xt1 = xl + lw + F.G1 / 2, xd = xl + lw + F.G1, xt2 = xd + dw + F.G2 / 2, xo = xd + dw + F.G2, xt3 = xo + ow + F.TRUNK, xa = xo + ow + lane;
    var top = F.PAD + F.CAP;
    /* the right side: one group of rows per option */
    var nO = m.options.length, R = 0;
    m.options.forEach(function (o) { R += Math.max(1, o.rows.length); });
    /* the left side: the things that led here, then the session that asked */
    var nL = m.left.length, firsts = m.left.filter(function (it, i) { return i > 0 && (it.first || it.ind === 0); }).length;
    function rightH(f) { return R * F.BH + (R - nO) * lerp(F.ROW, f) + Math.max(0, nO - 1) * lerp(F.GRP, f); }
    function leftH(f) { return nL * F.BH + Math.max(0, nL - 1 - firsts) * F.LEFT[0] + firsts * lerp(F.LEFT, f) + (m.asker ? (nL ? F.ASK + F.CAP : 0) + F.BH : 0); }
    var room = Hav - top - F.PAD - F.CAP, f = 0;   // CAP below: the line under an option's box ("recommended", "chosen")
    if (rightH(1) > rightH(0)) f = Math.max(0, Math.min(1, (room - rightH(0)) / (rightH(1) - rightH(0))));
    if (leftH(f) > room && leftH(0) <= room) f = 0;
    var rH = nO ? rightH(f) : 0;
    var gr = lerp(F.ROW, f), gg = lerp(F.GRP, f), body = Math.max(rH, leftH(f), F.BH);
    var groups = m.options.map(function (o) { return { i: o.i, name: o.name, rec: o.rec, rows: o.rows.map(function (r) { return { id: r }; }) }; });
    var y = top + Math.round((body - rH) / 2);
    groups.forEach(function (g) {
      g.top = y;
      g.rows.forEach(function (r, j) { r.b = rowBox(r.id, xa, y + j * (F.BH + gr), aw); r.mid = r.b.y + F.BH / 2; });
      var n = Math.max(1, g.rows.length);
      g.bot = y + n * F.BH + (n - 1) * gr;
      var kept = m.chosen.indexOf(g.i) >= 0;
      g.ob = { x: xo, y: Math.round((g.top + g.bot) / 2 - F.BH / 2), w: ow, h: F.BH, name: g.name, shape: 'plain', look: 'plain', kind: 'option', path: '', mark: kept ? 'checked' : '', n: 0, node: {}, dim: m.answered && !kept };
      g.rows.forEach(function (r) { r.b.dim = g.ob.dim; });
      y = g.bot + gg;
    });
    /* the decision, level with the middle option, so that its link runs straight */
    var mids = groups.map(function (g) { return g.ob.y + F.BH / 2; }), nm = mids.length;
    var dmid = nm ? Math.round((mids[Math.floor((nm - 1) / 2)] + mids[Math.floor(nm / 2)]) / 2) : top + Math.round(body / 2);
    var name = plain(DB.name(id)), dl = wrapText(name, dw - DEC_PAD, meas, DEC_LINES), dh = dl.length > 2 ? F.BH + 12 : F.BH;
    var dec = { id: id, x: xd, y: Math.round(dmid - dh / 2), w: dw, h: dh, lines: dl, name: name };
    groups.forEach(function (g) {
      var om = g.ob.y + F.BH / 2;
      g.links = [elbow(xd + dw, dmid, xt2, om, xo)];
      g.rows.forEach(function (r) { g.links.push(elbow(xo + ow, om, xt3, r.mid, xa)); });
    });
    /* the left column, centred on the decision where it has the room */
    var lh = leftH(f), ly = Math.max(top, Math.min(top + body - lh, Math.round(dmid - lh / 2))), left = [], links = [], stubs = [dmid], at = {};
    m.left.forEach(function (it, i) {
      if (i > 0) ly += it.first || it.ind === 0 ? lerp(F.LEFT, f) : F.LEFT[0];
      var b = rowBox(it.id, xl + it.ind * F.IND, ly, lw - it.ind * F.IND); at[it.id] = b;
      left.push({ b: b, led: it.led });
      var p = it.parent ? at[it.parent] : null;
      if (p) { var px = p.x + 5, pm = b.y + F.BH / 2, pr = Math.min(4, b.x - px); links.push('M' + px + ',' + (p.y + p.h) + ' V' + (pm - pr) + ' Q' + px + ',' + pm + ' ' + (px + pr) + ',' + pm + ' H' + b.x); }   // down from its parent, into its left edge
      if (it.led) { links.push('M' + (b.x + b.w) + ',' + (b.y + F.BH / 2) + ' H' + xt1); stubs.push(b.y + F.BH / 2); }
      ly += F.BH;
    });
    var caps = [], asker = null;
    if (left.length) caps.push({ x: xl, y: left[0].b.y - 6, t: 'What led here' });
    if (m.asker && DB.row(m.asker)) {
      if (nL) ly += F.ASK + F.CAP;
      asker = { b: rowBox(m.asker, xl, ly, lw) };
      caps.push({ x: xl, y: ly - 6, t: 'Asked by' });
      links.push('M' + (xl + lw) + ',' + (ly + F.BH / 2) + ' H' + xt1); stubs.push(ly + F.BH / 2);
      ly += F.BH;
    }
    if (stubs.length > 1) {
      links.push('M' + xt1 + ',' + Math.min.apply(null, stubs) + ' V' + Math.max.apply(null, stubs));
      links.push('M' + xt1 + ',' + dmid + ' H' + xd);
    }
    if (groups.length) { caps.push({ x: xo, y: groups[0].top - 6, t: 'Options' }); if (groups.some(function (g) { return g.rows.length; })) caps.push({ x: xa, y: groups[0].top - 6, t: 'What each would change' }); }
    var H = top + body + F.CAP + F.PAD, s = Math.max(F.SMIN, Math.min(s0, (box.h - 2) / H));
    return { id: id, w: W, h: H, scale: s, left: left, asker: asker, dec: dec, groups: groups, links: links, caps: caps, chosen: m.chosen, answered: m.answered, xo: xo };
  }

  /* ---------- the drawing: SVG ---------- */
  function boxOf(b, a, x, sel) { return GRAPH.boxSVG(b, { a: a, x: x, sel: sel, dir: 'td' }); }
  function viewSVG(L) {
    var h = '', on = ST.read ? -1 : ST.opt;
    L.caps.forEach(function (c) { h += '<text class="fcap" x="' + c.x + '" y="' + c.y + '">' + esc(c.t) + '</text>'; });
    L.links.forEach(function (d) { h += '<path class="ge" d="' + d + '"></path>'; });
    L.left.forEach(function (it) { h += boxOf(it.b, 'n-read', it.b.node.ref, ST.read === it.b.node.ref); });
    if (L.asker) h += boxOf(L.asker.b, 'n-read', L.asker.b.node.ref, ST.read === L.asker.b.node.ref);
    /* one group per option: its links, its box and the things it would change; the whole band answers to the pointer
       and to a click */
    L.groups.forEach(function (g) {
      var dim = g.ob.dim;
      h += '<g class="fbr' + (on === g.i ? ' on' : '') + (dim ? ' dim' : '') + '" data-opt="' + g.i + '" data-a="n-opt" data-x="' + g.i + '">';
      h += '<rect class="hit" x="' + (L.xo - 5) + '" y="' + (g.top - 4) + '" width="' + (L.w - L.xo + 3) + '" height="' + (g.bot - g.top + 8) + '" rx="6"></rect>';
      g.links.forEach(function (d) { h += '<path class="ge' + (dim ? ' dim' : '') + '" d="' + d + '"></path>'; });
      g.rows.forEach(function (r) { h += boxOf(r.b, 'n-read', r.b.node.ref, ST.read === r.b.node.ref); });
      h += boxOf(g.ob, 'n-opt', String(g.i), on === g.i);
      var tag = L.chosen.indexOf(g.i) >= 0 ? 'chosen' : g.rec && !L.answered ? 'recommended' : '';
      if (tag) h += '<text class="frec" x="' + (g.ob.x + 2) + '" y="' + (g.ob.y + g.ob.h + 10) + '">' + tag + '</text>';
      h += '</g>';
    });
    var D = L.dec;
    h += '<g class="gb s-decision k-plain' + (L.answered ? '' : ' need') + '" data-a="n-dec" data-x="" tabindex="0" role="button" aria-label="' + esc(D.name) + '"><title>' + esc(D.name + ' · decision') + '</title>' + GRAPH.outline('decision', D.x, D.y, D.w, D.h);
    D.lines.forEach(function (t, k) { h += '<text class="gn gn2" x="' + (D.x + 20) + '" y="' + (D.y + D.h / 2 + (k - (D.lines.length - 1) / 2) * DEC_LH + 0.5) + '" dominant-baseline="central">' + esc(t) + '</text>'; });
    h += '</g>';
    return '<svg class="gr fv" viewBox="0 0 ' + L.w + ' ' + L.h + '" width="' + Math.floor(L.w * L.scale) + '" height="' + Math.floor(L.h * L.scale) + '" role="img" aria-label="' + esc('What led to ' + D.name + ' and what each option would change') + '">' + h + '</svg>';
  }
  /* the Graph's second drawing for what is selected: a decision's, or none */
  function view(id, area) {
    if (!isDecision(id)) return null;
    if (ST.id !== id) ST = { id: id, opt: -1, hover: -1, read: '' };   // another decision: read from its start
    if (ST.read && !DB.row(ST.read)) ST.read = '';
    var L = layout(id, area);
    return { key: id, label: (isOpen(id) ? 'Deciding: ' : 'Decided: ') + plain(DB.name(id)), html: viewSVG(L), w: Math.floor(L.w * L.scale), h: Math.floor(L.h * L.scale) };
  }

  /* ---------- a decision in the pane ---------- */
  function head(id, ui) {
    var p = DB.scopeOf(id), a = DB.askedBy(id), lines = askLines(id), first = plain(lines[0] || '').trim(), rest = askRest(id), h = '';
    if (p && p !== id && DB.row(p)) h += '<div class="ctx">' + C.go(p, ui, esc(plain(DB.name(p)))) + '</div>';
    h += '<h2>' + esc(plain(DB.name(id))) + '</h2>';
    if (first && first !== plain(DB.name(id)).trim()) rest = DB.data(id).ask;   // a decision named apart from its ask: the ask whole
    if (rest) h += C.text(rest, ui, 'ask', 'stmt');
    h += '<div class="quiet">' + (a && DB.row(a) ? C.whoHTML(a, ui) + ' asked · ' : 'Asked · ') + esc(C.when(DB.when(id))) + '</div>';
    if (!isOpen(id)) {
      var ev = answeredBy(id), os = options(id), ci = chosenIdx(id);
      h += '<p class="rec chz">' + C.mark('checked') + (ev ? esc(C.whoName(ev.actor_id)) + ' chose ' : 'Chosen: ') +
        (ci.length ? ci.map(function (i) { return '<b>“' + esc(plain(os[i].text)) + '”</b>'; }).join(', ') : esc(DB.state(id))) + (ev ? ', ' + esc(C.when(ev.at)) : '') + '.' +
        (ev && ev.note ? ' ' + esc(plain(ev.note)) : '') + '</p>';
    }
    return h;
  }
  /* one option written out: its text, recommended or chosen, its cost, what it would change; while open, its button */
  function optionHTML(id, i, ui, on) {
    var o = options(id)[i], open = isOpen(id), chosen = chosenIdx(id).indexOf(i) >= 0, rec = recIdx(id) === i, ch = changes(o), t = plain(o.text);
    var h = '<section class="od' + (chosen ? ' chosen' : '') + (on ? ' on' : '') + '"><div class="odh"><span class="onum">' + (i + 1) + '.</span> <b>' + esc(t) + '</b>' +
      (chosen ? '<span class="rtag chosen">' + C.mark('checked') + 'chosen</span>' : '') + (rec ? '<span class="rtag">recommended</span>' : '') + '</div>';
    if (o.cost) h += '<div class="ol"><span class="lb">Costs</span><span>' + esc(plain(o.cost)) + '</span></div>';
    if (ch.length) h += '<div class="ol"><span class="lb">Changes</span><span>' + ch.map(function (x) { return C.go(x, ui, C.mark(C.markOf(x)) + esc(plain(DB.name(x))), 'rn'); }).join('') + '</span></div>';
    if (open && SHELL.live()) h += '<button type="button" class="pick" data-a="n-choose" data-x="' + esc(id + '|' + (i + 1)) + '"' + dis() + '>Choose “' + esc(C.cut(t, LINE_CUT)) + '”</button>';
    return h + '</section>';
  }
  function optionsHTML(id, ui, cur) {
    var os = options(id);
    return os.length ? '<h3>Options</h3>' + os.map(function (o, i) { return optionHTML(id, i, ui, i === cur); }).join('') : '';
  }
  /* outside the drawing: the decision, with the door to its drawing */
  function card(id, ui) {
    return '<article class="card dec">' + head(id, ui) + '<div class="doors">' + C.go(id, ui, isOpen(id) && SHELL.live() ? 'Decide on the graph' : 'Show it on the graph', 'door') + '</div>' + optionsHTML(id, ui, -1) + C.tagsHTML(id) + '</article>';
  }
  /* beside the drawing: the decision with the option under the pointer, or the one clicked, marked; or a thing of the
     drawing, with a line back to the decision */
  function focusPane(id, ui) {
    var n = options(id).length, cur = ST.hover >= 0 && ST.hover < n ? ST.hover : ST.opt >= 0 && ST.opt < n ? ST.opt : -1;
    if (ST.read && DB.row(ST.read) && ST.hover < 0) {
      var u = { open: ui.open, key: 'pane:' + ST.read, sel: true, needs: ui.needs, drawn: false };
      return '<a class="fback" data-a="n-read" data-x="" href="#">‹ ' + esc(plain(DB.name(id))) + '</a>' + PANE.html(ST.read, u);
    }
    return '<article class="card dec dfo">' + head(id, ui) + optionsHTML(id, ui, cur) + '</article>';
  }

  /* ---------- the lists of the bar's doors ---------- */
  function needsHTML(ui) {
    var ds = DB.openDecisions();
    if (!ds.length) return '<article class="card"><h2>Needs you</h2><p class="quiet">Nothing is waiting for a decision.</p></article>';
    return '<article class="card nds"><h2>Needs you</h2>' + ds.map(function (x) {
      var p = DB.scopeOf(x), a = DB.askedBy(x), sit = plain(situation(x));
      var inner = '<span class="dn">' + esc(plain(DB.name(x))) + newMark(x) + '</span><span class="nw">' + (p && DB.row(p) ? '<span class="np">' + esc(plain(DB.name(p))) + '</span> · ' : '') +
        (a && DB.row(a) ? esc(C.whoName(a)) + ' asked, ' : 'Asked ') + esc(C.when(DB.when(x))) + '</span>' + (sit ? '<span class="ns">' + esc(sit) + '</span>' : '');
      var open = a ? SHELL.openButton(a, 'n-open') : '';
      return '<div class="ndw">' + C.go(x, ui, inner, 'ndr') + (open ? '<div class="ndo">' + open + '</div>' : '') + '</div>';
    }).join('') + '</article>';
  }
  /* each session's latest event in the record whose actor is the session or one of its helpers (not one done for it,
     as the user's answer to its decision), read in one pass for all of them: {session: its time}; the record keeps no
     time of a turn's end */
  function lastEventsAt(ss) {
    var whose = Object.create(null), at = Object.create(null), es = DB.rows('event');
    ss.forEach(function (s) { whose[s] = s; DB.helpers(s).forEach(function (h) { whose[h] = s; }); });
    for (var i = es.length - 1; i >= 0; i--) { var s = whose[es[i].actor_id]; if (s && !at[s]) at[s] = es[i].at; }
    return at;
  }
  /* a waiting session's last message: whole when short, else cut with "more" (and "less" once unfolded) */
  function lastHTML(s, ui) {
    var msg = String(DB.worker(s).last_message || ''), line = plain(msg).replace(/\s+/g, ' ').trim();
    if (!line) return '';
    if (line.length <= LAST_CUT + LAST_SLACK) return C.names(C.para(msg), false, ui);
    var k = C.key(ui, 'wm:' + s), open = C.isOpen(ui, k);
    var b = '<button type="button" class="act quiet" data-a="tog" data-x="' + esc(k) + '" aria-expanded="' + open + '">' + (open ? 'less' : 'more') + '</button>';
    return open ? C.names(C.para(msg), false, ui) + '<div class="tfold">' + b + '</div>' : '<p>' + esc(C.cut(line, LAST_CUT)) + ' ' + b + '</p>';
  }
  /* the sessions that wait: the list of the bar's door "Waiting" */
  function waitingHTML(ui) {
    var ws = DB.waiting();
    if (!ws.length) return '<article class="card"><h2>Waiting</h2><p class="quiet">No session is waiting.</p></article>';
    var last = lastEventsAt(ws);
    return '<article class="card wts"><h2>Waiting</h2>' + ws.map(function (s) {
      var w = DB.worker(s), p = DB.scopeOf(s), at = last[s] || '';
      return '<div class="wait wte"><div class="wl">' + C.mark('waiting') + C.go(s, ui, esc(plain(DB.name(s))), 'wn') + '</div>' +
        '<div class="quiet">' + (p && DB.row(p) ? esc(plain(DB.name(p))) + ' · ' : '') + esc(at ? 'last recorded ' + C.when(at) : 'started ' + C.when(w.started_at)) + '</div>' +
        lastHTML(s, ui) + '<div class="acts">' + SHELL.openButton(s, 'n-open') + '</div></div>';
    }).join('') + '</article>';
  }

  /* ---------- the buttons on findings and questions ---------- */
  function dis() { return BUSY ? ' disabled' : ''; }
  function button(a, id, label, quiet) {
    return '<button type="button" class="act' + (quiet ? ' quiet' : '') + '" data-a="' + a + '" data-x="' + esc(id) + '" aria-label="' + esc(label + ' “' + plain(DB.name(id)) + '”') + '"' + dis() + '>' + esc(label) + '</button>';
  }
  function quoted(id) { return '“' + C.cut(plain(DB.name(id)), LINE_CUT) + '”'; }
  /* Raise on a minor finding, Lower on a major one, nothing on a withdrawn one (or one with no handle). which: 'raise'
     or 'lower', a place that offers only that one; '' either. */
  function level(id, which, quiet) {
    if (!SHELL.live() || DB.type(id) !== 'finding' || DB.state(id) === WITHDRAWN || !DB.handle(id)) return '';
    var w = DB.level(id) === MAJOR ? 'lower' : 'raise';
    if (which && which !== w) return '';
    return button('n-' + w, id, w === 'lower' ? 'Lower' : 'Raise', quiet);
  }
  function filled(t) { return String(t || '').trim() !== ''; }
  /* the line of why, open on a question: the input keeps what was typed (and the focus, after a draw) */
  function reasonLine(id) {
    var drop = REASON.drop, a = typeof document !== 'undefined' ? document.activeElement : null;
    if (a && a.id === REASON_INPUT) REFOCUS = { s: a.selectionStart, e: a.selectionEnd };
    return '<div class="rsn"><label for="' + REASON_INPUT + '">' + (drop ? 'Why is it dropped? One line, kept with the question.' : 'Why is it closed? One line, kept with the question.') + '</label>' +
      '<div class="rsr"><input id="' + REASON_INPUT + '" type="text" autocomplete="off" spellcheck="true" value="' + esc(REASON.text) + '">' +
      '<button type="button" id="' + REASON_OK + '" class="act" data-a="n-send" data-x="' + esc(id) + '"' + (BUSY || !filled(REASON.text) ? ' disabled' : '') + '>' + (drop ? 'Drop' : 'Close') + '</button>' +
      '<button type="button" class="act quiet" data-a="n-cancel" data-x="">Cancel</button></div></div>';
  }
  /* a question no longer open: who closed or dropped it, when, and why (its latest `closed` event) */
  function closedLine(id, ui) {
    var ev = DB.eventsOf(id).filter(function (e) { return e.verb === 'closed' && e.field === 'state'; }).pop();
    if (!ev) return '';
    return '<p class="rec cls">' + (ev.after === QUESTION_DROPPED ? 'Dropped' : 'Closed') + ' by ' + C.whoHTML(ev.actor_id, ui) + ', ' + esc(C.when(ev.at)) +
      (ev.note ? ': ' + C.names(esc(ev.note), false, ui) : '.') + '</p>';
  }
  /* a question's Close and Drop, or its line of why; on a question no longer open, who closed it and why */
  function questionPart(id, ui) {
    if (DB.state(id) !== QUESTION_OPEN) { if (REASON && REASON.id === id) REASON = null; return closedLine(id, ui); }
    if (!DB.handle(id) || !SHELL.live()) return '';
    if (REASON && REASON.id === id) return reasonLine(id);
    return '<div class="acts">' + button('n-close', id, 'Close') + button('n-drop', id, 'Drop', true) + '</div>';
  }
  /* what a piece's card in the pane adds under its text (CONTENT.card's acts hook): a finding's Raise or Lower, a
     question's Close and Drop */
  function acts(id, ui) {
    var t = DB.type(id);
    if (t === 'finding') { var b = level(id, '', DB.level(id) === MAJOR); return b ? '<div class="acts">' + b + '</div>' : ''; }
    if (t === 'question') return questionPart(id, ui);
    return '';
  }
  /* the left column's button (PARTS.under) */
  function backupHTML() { return !SHELL.live() ? '' : '<div class="pbk"><button type="button" data-a="p-backup"' + dis() + '>Take a backup</button></div>'; }
  /* what the pane reads, asked first by PANE.html: the two lists and a decision; '' for anything else */
  function pane(id, ui) {
    opened(id === 'needs');
    if (id === 'needs') return '<div class="needs">' + needsHTML(ui) + '</div>';
    if (id === 'waiting') return waitingHTML(ui);
    if (!isDecision(id)) return '';
    return ui && ui.drawn && ST.id === id ? focusPane(id, ui) : card(id, ui);
  }

  /* ---------- where decisions show inside other things: one line each, to its drawing ---------- */
  function lineHTML(id, ui) {
    return '<div class="dln">' + C.go(id, ui, esc(plain(DB.name(id))), 'dn') + ' ' + C.go(id, ui, SHELL.live() ? 'Decide on the graph' : 'Show it on the graph', 'door') + '</div>';
  }
  function inReport(sid, ui) {
    var ds = DB.decisionsOf(sid, true);
    return ds.length ? '<section class="rs needs"><h3>Needs you</h3>' + ds.map(function (d) { return lineHTML(d, ui); }).join('') + '</section>' : '';
  }
  function inScope(scope, ui) {
    var ds = DB.openDecisions().filter(function (d) { return DB.scopeOf(d) === scope; });
    return ds.length ? '<div class="needs"><h3>Needs you</h3>' + ds.map(function (d) { return lineHTML(d, ui); }).join('') + '</div>' : '';
  }

  /* ---------- a button's words, sent ---------- */
  /* press(words, id, done): words go to the service (SHELL.send); the page is drawn with the button disabled until
     the answer; the status line then says done (the page's own sentence) when the call was done, else the service's
     sentence (its first line) or the request's failure, with the handle sent as the piece's name. */
  function press(words, id, done) {
    if (BUSY || !SHELL.live()) return false;
    BUSY = { id: id };
    var sent = words[1] || '';
    function end(line) { BUSY = null; SHELL.confirm(line); SHELL.draw(); }
    SHELL.send(words).then(function (a) {
      end(a.exit === EXIT_DONE ? (typeof done === 'function' ? done(a) : done) : C.unhandle(String(a.text).split('\n')[0], sent));
    }, function (e) {
      end(C.unhandle(e && e.line ? e.line : String(e), sent));
    });
    return true;
  }
  /* Raise or Lower (which: 'raise', 'lower'), offered as level() offers it */
  function relevel(which, id) {
    if (!level(id, which, false)) return false;
    var name = quoted(id);
    if (which === 'lower') return press(['lower', DB.handle(id)], id, name + ' is minor now.');
    return press(['raise', DB.handle(id)], id, function (a) {
      return name + ' is major now' + (String(a.text).indexOf(CHECKS_STARTED) >= 0 ? ', and its checks started: it is being checked.' : '.');
    });
  }
  function isOpenQuestion(id) { return DB.type(id) === 'question' && DB.state(id) === QUESTION_OPEN && !!DB.handle(id); }
  /* the line of why's confirm: close the question with the line as its reason (dropped, for Drop) */
  function sendReason(id) {
    if (!REASON || REASON.id !== id || !filled(REASON.text) || !isOpenQuestion(id)) return false;
    var drop = REASON.drop, name = quoted(id);
    return press(['close', DB.handle(id), '--reason', REASON.text].concat(drop ? ['--dropped'] : []), id, function () {
      REASON = null;
      return (drop ? 'You dropped ' : 'You closed ') + name + '.';
    });
  }
  /* Take a backup: the line names the copy as the service's answer does (its first line, "Backup written: <copy>") */
  function backup() {
    return press(['backup'], '', function (a) {
      var first = String(a.text).split('\n')[0], at = first.indexOf(': ');
      return 'A backup of the record was written: ' + (at >= 0 ? first.slice(at + 2) : first);
    });
  }
  function choose(x) {
    var bar = x.lastIndexOf('|'), id = x.slice(0, bar), n = Number(x.slice(bar + 1)), o = options(id)[n - 1];
    if (bar < 0 || !isDecision(id) || !isOpen(id) || !o || n !== Math.floor(n)) return false;
    var h = DB.handle(id); if (!h) return false;
    return press(['answer', h, String(n)], id, 'You chose “' + C.cut(plain(o.text), LINE_CUT) + '” for “' + C.cut(plain(DB.name(id)), LINE_CUT) + '”.');
  }

  /* ---------- actions ---------- */
  function act(a, x) {
    if (a === 'n-choose') return choose(x);
    if (a === 'n-raise' || a === 'n-lower') return relevel(a.slice(2), x);
    if (a === 'n-close' || a === 'n-drop') {
      if (!isOpenQuestion(x) || !SHELL.live()) return false;
      REASON = { id: x, drop: a === 'n-drop', text: '' }; REFOCUS = { s: 0, e: 0 };
      return true;
    }
    if (a === 'n-send') return sendReason(x);
    if (a === 'n-open') return SHELL.openSession(x);
    if (a === 'n-cancel') { REASON = null; return true; }
    if (!ST.id || !isDecision(ST.id)) return false;
    if (a === 'n-opt') { var i = +x; if (!(i >= 0 && i < options(ST.id).length)) return false; ST.opt = i; ST.read = ''; return true; }
    if (a === 'n-read') { ST.read = x && DB.row(x) && x !== ST.id ? x : ''; return true; }
    if (a === 'n-dec') { ST.read = ''; ST.opt = -1; return true; }
    return false;
  }
  /* the option under the pointer: a branch of the drawing carries data-opt; the pane follows after the dwell */
  function listen() {
    var timer = 0, want = -1;
    document.addEventListener('mouseover', function (ev) {
      var el = ev.target; while (el && el.getAttribute && el.getAttribute('data-opt') === null) el = el.parentNode;
      var i = el && el.getAttribute ? +el.getAttribute('data-opt') : -1;
      if (i === want) return;
      want = i; window.clearTimeout(timer);
      timer = window.setTimeout(function () { if (ST.id && ST.hover !== want) { ST.hover = want; SHELL.draw(); } }, i < 0 ? LEAVE : DWELL);
    });
  }
  if (typeof document !== 'undefined' && document.addEventListener && document.querySelector) listen();
  /* the line of why, typed: kept, and its confirm enabled while it holds more than spaces, without drawing the page;
     Enter confirms. These need only the document's listeners and getElementById. */
  function listenLine() {
    document.addEventListener('input', function (ev) {
      var t = ev.target; if (!t || t.id !== REASON_INPUT || !REASON) return;
      REASON.text = t.value;
      var ok = document.getElementById(REASON_OK); if (ok) ok.disabled = !!BUSY || !filled(REASON.text);
    });
    document.addEventListener('keydown', function (ev) {
      var t = ev.target; if (ev.key !== 'Enter' || !t || t.id !== REASON_INPUT || !REASON) return;
      ev.preventDefault();
      SHELL.confirm('');
      if (sendReason(REASON.id)) SHELL.draw();
    });
  }
  if (typeof document !== 'undefined' && document.addEventListener) listenLine();
  /* after the Graph's draw: the line of why that had the focus (or was just opened) has it, with its caret */
  function after() {
    var r = REFOCUS; REFOCUS = null;
    var el = r && typeof document !== 'undefined' && document.getElementById(REASON_INPUT);
    if (!el || document.activeElement === el) return;
    el.focus({ preventScroll: true });
    try { el.setSelectionRange(r.s, r.e); } catch (e) { /* an input that holds no selection keeps its caret at the end */ }
  }

  var SPEC = { view: view, pane: pane, inReport: inReport, inScope: inScope, act: act, level: level, acts: acts, after: after };
  GRAPH.second(SPEC);
  PARTS.under({ html: backupHTML, act: function (a) { return a === 'p-backup' && backup(); } });
  return { view: view, pane: pane, inReport: inReport, inScope: inScope, act: act, press: press, layout: layout, waitingHTML: waitingHTML,
    level: level, acts: acts };
})();
