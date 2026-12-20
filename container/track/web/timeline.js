/* timeline.js: the Timeline, an entry of Explore's "Show as" (EXPLORE.drawing): what happened to the selection,
   newest first, under a header per day (with nothing selected, everything the record holds), but what an empty session did (DB.empty: a sign-in, whose start took the project or a package by itself, is
   shown nowhere on the page, its take here neither): one line per action (lines(), below), saying who did what to which piece, in words (CONTENT.actionHTML); a line
   opens its piece where it lives (CONTENT.placeOf: its article in the Wiki, a check's or a figure's finding), and
   pointing at it shows the piece's card (peek.js). Above the lines a chart of how much happened on each day (from
   the first event's day to the record's now) and in each hour of the focus day, stacked by group, with its legend; a
   day's bar makes it the focus and picks it in the filter's dates (the range grows to it, or is dropped when it
   holds it), an hour's bar picks the focus day alone. The chart and every count count events. An event is the
   selection's when its piece is selected or it was done by a selected session or helper, and, with a range of days
   set, when it happened on one of them; the chart leaves the range out, so the other days keep their bars.

   Every day is the reader's local day: a line's time, a day's header, the chart's days and hours. The chart's days
   are stepped by the calendar, so a day of 23 or 25 hours is one column. The days and the hours are two drawings,
   each drawn at its own size and scaled down to fit a narrower column: side by side on a wide page, one above the
   other on a narrow one (timeline.css). The range a bar picks is one of the selection's chips. keep() and restore()
   hand the focus day and the lines shown to the page's history (Explore's).

   Actions: tl-row <piece> (the line's piece, where it lives), tl-more, tl-day <yyyy-mm-dd>, tl-hour <0-23>. */
(function () {
  'use strict';
  var esc = CONTENT.esc;
  /* How many lines a draw formats, and how many more "N more" adds: the mock's value. A record of tens of thousands
     of events would otherwise format every line at every draw. */
  var WIN = 80;
  /* The chart, in its own units (the mock's sizes): LBL the margin, DW a day's column, HW an hour's column, TOP the
     room for the titles, BH the bars' height, AX the axis labels' line, H the whole height; TW the days' drawing's
     least width, so that its title ("30 Nov to 31 Dec", 11 px) fits a record of one or two days. The gap between the
     two drawings is timeline.css's. */
  var CH = { LBL: 6, DW: 26, HW: 20, TOP: 20, BH: 70, AX: 102, H: 108, TW: 110 };
  var HOURS = 24;
  var GROUPS = [
    { id: 'find', name: 'findings and their checks' },
    { id: 'dec', name: 'decisions' },
    { id: 'qst', name: 'questions' },
    { id: 'rec', name: 'recorded' },
    { id: 'lnk', name: 'links and tags' },
    { id: 'oth', name: 'the rest' }
  ];
  /* an event's group: by its verb and its piece's type */
  function grp(e) {
    var t = DB.type(e.work_id), link = e.verb === 'linked' || e.verb === 'tagged' || e.verb === 'unlinked' || e.verb === 'untagged';
    if (t === 'check') return 'find';
    if (t === 'decision') return 'dec';
    if (link) return 'lnk';
    if (t === 'finding' && e.verb !== 'recorded') return 'find';
    if (t === 'question') return 'qst';
    if (e.verb === 'recorded') return 'rec';
    return 'oth';
  }

  /* One line per action (CONTENT.actions): made from every event of the record, so the lines do not depend on the
     filter (the filter keeps or drops events; a line shows those of its events it keeps). */
  var lines = CONTENT.actions;

  var UI = { focus: '', win: WIN, stamp: -1 };

  /* ---------- the events of the empty sessions, left out ----------
     Which sessions are empty can change with a worker's row alone (a last message kept after its end, a session
     started again), so it is worked out again whenever the record's version moves; `sig` names them, and every key
     below that depends on the events holds it. */
  var HID = { ver: -1, sig: '', set: null };
  function hidden() {
    if (HID.ver !== DB.version()) {
      var ids = DB.rows('worker').filter(function (w) { return DB.empty(w.id); }).map(function (w) { return w.id; }), set = Object.create(null);
      ids.forEach(function (id) { set[id] = 1; });
      HID = { ver: DB.version(), sig: ids.join('\u0001'), set: set };
    }
    return HID;
  }
  function shown(e) { return !hidden().set[e.actor_id]; }
  /* The selection's events, in time order (range: with the range of days applied; the chart leaves it out), without
     the empty sessions' events: kept while the record's events, the selection and the hidden sessions are the same. */
  var KE = {};
  function kept(range) {
    var b = base(), f = FILTER.get(), at = b.evs.length + '|' + b.sig + '|' + FILTER.stamp() + '|' + (FILTER.active(f, 'range') ? DB.version() : ''), k = KE[range ? 'r' : ''];
    if (k && k.at === at) return k.v;
    var v = b.evs;
    if (FILTER.active(f, 'range')) {
      var set = Object.create(null);
      FILTER.pieces('range').forEach(function (id) { set[id] = 1; });
      v = v.filter(function (e) { return set[e.work_id] || set[e.actor_id]; });
    }
    if (range && f.d0) v = v.filter(function (e) { var d = dayOf(e); return d >= f.d0 && d <= f.d1; });
    KE[range ? 'r' : ''] = { at: at, v: v };
    return v;
  }
  /* each event's local day, kept while the events stay the same */
  var DAYS = { evs: null, by: null };
  function dayOf(e) {
    var evs = DB.events();
    if (DAYS.evs !== evs) { DAYS = { evs: evs, by: Object.create(null) }; evs.forEach(function (x) { DAYS.by[x.id] = CONTENT.dayKey(x.at); }); }
    return DAYS.by[e.id] || '';
  }

  /* ---------- what depends on the events alone: kept while they and the hidden sessions are the same ---------- */
  var E = null;
  function base() {
    var all = DB.events(), sig = hidden().sig;
    if (E && E.all === all && E.sig === sig) return E;
    var evs = sig ? all.filter(shown) : all;
    E = { all: all, sig: sig, evs: evs, days: [], at: {}, group: {} };
    if (!evs.length) return E;
    evs.forEach(function (e) { E.group[e.id] = grp(e); });
    return E;
  }
  /* the days of the chart: the first event's day to the record's now (or the last event's, when later), a column each */
  function days() {
    var b = base(), now = DB.now(), last = b.evs.length ? b.evs[b.evs.length - 1].at : '';
    var end = CONTENT.dayKey(now && now > last ? now : last);
    if (b.daysTo === end) return b.days;
    var d = new Date(b.evs[0].at), out = [], at = {};
    d = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    for (var k = CONTENT.dayKey(d); k <= end; d.setDate(d.getDate() + 1), k = CONTENT.dayKey(d)) { at[k] = out.length; out.push({ key: k, date: new Date(d.getTime()) }); }
    b.days = out; b.at = at; b.daysTo = end;
    return out;
  }
  function focus() { var ds = days(); return UI.focus && base().at[UI.focus] !== undefined ? UI.focus : ds[ds.length - 1].key; }

  /* ---------- the chart ---------- */
  var CC = { key: '', v: null };
  function counts() {   // per day and per hour of the focus day, by group: the filter's events without its dates
    // with a filter set, which events pass can change with a worker's row alone (its kind, for "Who"): the record's version is in the key then
    var fk = focus(), k = FILTER.stamp() + '|' + fk + '|' + base().evs.length + '|' + base().sig + '|' + days().length + '|' + (FILTER.active(null, 'range') ? DB.version() : '');
    if (CC.key === k) return CC.v;
    var ds = days(), b = base(), dc = [], hc = [], i;
    for (i = 0; i < ds.length; i++) dc.push({});
    for (i = 0; i < HOURS; i++) hc.push({});
    kept(false).forEach(function (e) {
      var d = dayOf(e), di = b.at[d], g = b.group[e.id];
      if (di !== undefined) dc[di][g] = (dc[di][g] || 0) + 1;
      if (d === fk) { var hh = new Date(e.at).getHours(); hc[hh][g] = (hc[hh][g] || 0) + 1; }
    });
    CC = { key: k, v: { days: dc, hours: hc } };
    return CC.v;
  }
  function tot(o) { var n = 0; for (var k in o) n += o[k]; return n; }
  function tip(label, cnt) { var p = []; GROUPS.forEach(function (g) { if (cnt[g.id]) p.push(g.name + ' ' + cnt[g.id]); }); return label + (p.length ? ': ' + p.join(', ') : ': nothing'); }
  function bars(x, w, cnt, h, a, xv, title) {
    var total = tot(cnt), y = CH.TOP + CH.BH, out = '';
    if (total > 0) GROUPS.forEach(function (g) { var n = cnt[g.id] || 0; if (!n) return; var hh = h * n / total; y -= hh; out += '<rect class="tl-g-' + g.id + '" x="' + (x + 2) + '" y="' + y.toFixed(2) + '" width="' + (w - 4) + '" height="' + hh.toFixed(2) + '"></rect>'; });
    return '<g class="tl-bar" data-a="' + a + '" data-x="' + esc(xv) + '" role="button" tabindex="0" aria-label="' + esc(title) + '"><title>' + esc(title) + '</title><rect class="tl-hit" x="' + x + '" y="' + CH.TOP + '" width="' + w + '" height="' + (CH.BH + 14) + '"></rect>' + out + '</g>';
  }
  function two(n) { return (n < 10 ? '0' : '') + n; }
  /* one drawing: its own viewBox, drawn at its own width at most and scaled down to fit (its box's flex grows by that
     width, so that side by side the two are scaled alike) */
  function svg(w, label, body) {
    return '<div class="tl-cw" style="--w:' + w + '"><svg class="tl-chart" viewBox="0 0 ' + w + ' ' + CH.H + '" style="max-width:' + w + 'px" role="group" aria-label="' + esc(label) + '">' + body + '</svg></div>';
  }
  function chartHTML() {
    var c = counts(), ds = days(), f = FILTER.get(), fk = focus(), nd = ds.length, dmax = 0, hmax = 0, i, s = '';
    var DWW = Math.max(CH.LBL * 2 + nd * CH.DW, CH.TW), HX = CH.LBL, HW = HX + HOURS * CH.HW + 6, base0 = CH.TOP + CH.BH + 0.5;
    c.days.forEach(function (d) { dmax = Math.max(dmax, tot(d)); });
    c.hours.forEach(function (h) { hmax = Math.max(hmax, tot(h)); });
    s += '<text class="tl-ct" x="' + CH.LBL + '" y="12">' + esc(CONTENT.day(ds[0].date) + (nd > 1 ? ' to ' + CONTENT.day(ds[nd - 1].date) : '')) + '</text>';
    for (i = 0; i < nd; i++) if (f.d0 && ds[i].key >= f.d0 && ds[i].key <= f.d1) s += '<rect class="tl-selbg" x="' + (CH.LBL + i * CH.DW) + '" y="' + (CH.TOP - 3) + '" width="' + CH.DW + '" height="' + (CH.BH + 19) + '"></rect>';
    s += '<line class="tl-base" x1="' + CH.LBL + '" x2="' + (CH.LBL + nd * CH.DW) + '" y1="' + base0 + '" y2="' + base0 + '"></line>';
    for (i = 0; i < nd; i++) {
      var n = tot(c.days[i]), h = dmax ? CH.BH * Math.sqrt(n) / Math.sqrt(dmax) : 0, dd = ds[i].date;   // square root: a busy day does not flatten the quiet ones
      if (n && h < 2) h = 2;
      s += bars(CH.LBL + i * CH.DW, CH.DW, c.days[i], h, 'tl-day', ds[i].key, tip(CONTENT.dayLong(dd), c.days[i]));
      if (dd.getDay() === 1 || ds[i].key === fk || i === 0) s += '<text class="tl-ax' + (ds[i].key === fk ? ' tl-axf' : '') + '" x="' + (CH.LBL + i * CH.DW + CH.DW / 2) + '" y="' + CH.AX + '" text-anchor="middle">' + dd.getDate() + '</text>';
    }
    var dsvg = svg(DWW, 'What happened by day; a bar picks its day', s), fday = ds[base().at[fk]].date;
    s = '<text class="tl-ct" x="' + HX + '" y="12">' + esc(CONTENT.dayLong(fday)) + ', by hour</text>';
    s += '<line class="tl-base" x1="' + HX + '" x2="' + (HX + HOURS * CH.HW) + '" y1="' + base0 + '" y2="' + base0 + '"></line>';
    for (i = 0; i < HOURS; i++) {
      var nh = tot(c.hours[i]), hh = hmax ? CH.BH * nh / hmax : 0;
      if (nh && hh < 2) hh = 2;
      s += bars(HX + i * CH.HW, CH.HW, c.hours[i], hh, 'tl-hour', String(i), tip(CONTENT.day(fday) + ', ' + two(i) + ':00', c.hours[i]));
      if (i % 3 === 0) s += '<text class="tl-ax" x="' + (HX + i * CH.HW + 2) + '" y="' + CH.AX + '">' + two(i) + ':00</text>';
    }
    var hsvg = svg(HW, 'What happened by hour on ' + CONTENT.dayLong(fday) + '; a bar picks that day', s);
    return '<div class="tl-charts">' + dsvg + hsvg + '</div><div class="tl-legend">' + GROUPS.map(function (g) { return '<span class="tl-lg"><i class="tl-swt tl-g-' + g.id + '"></i>' + esc(g.name) + '</span>'; }).join('') + '</div>';
  }

  /* ---------- the lines ---------- */
  var LC = { key: '', v: null };
  function shownLines() {   // the lines with the events the filter keeps, newest first; a line with none of them is not shown
    var b = base(), k = b.evs.length + '|' + b.sig + '|' + FILTER.stamp() + '|' + (FILTER.active() ? DB.version() : '');   // as for the chart's counts
    if (LC.key === k) return LC.v;
    if (!b.lines) b.lines = lines(b.evs);
    var out = [], keep = null, i;
    if (FILTER.active()) { keep = Object.create(null); kept(true).forEach(function (e) { keep[e.id] = 1; }); }
    for (i = b.lines.length - 1; i >= 0; i--) {
      var l = keep ? b.lines[i].filter(function (e) { return keep[e.id]; }) : b.lines[i];
      if (l.length) out.push(l);
    }
    LC = { key: k, v: out };
    return out;
  }
  function lineHTML(l) {
    var e = l[0], id = e.work_id && DB.row(e.work_id) ? e.work_id : '', to = id ? CONTENT.placeOf(id) : '';
    return '<div class="tl-rw"><div class="tl-row' + (to ? ' tl-go' : '') + '"' + (to ? ' data-a="tl-row" data-x="' + esc(id) + '" data-peek="' + esc(id) + '" role="button" tabindex="0"' : '') + '>' +
      '<span class="tl-tm">' + esc(CONTENT.hm(e.at)) + '</span><i class="tl-swt tl-g-' + base().group[e.id] + '"></i><span class="tl-tt">' + CONTENT.actionHTML(l) + '</span></div></div>';
  }
  function streamHTML() {
    var ls = shownLines(), n = kept(true).length, win = UI.win;
    var h = '<div class="tl-count">' + n + (n === 1 ? ' event' : ' events') + (ls.length !== n ? ' in ' + ls.length + (ls.length === 1 ? ' line' : ' lines') : '') + ', newest first</div><div class="tl-stream" data-count="' + ls.length + '">';
    if (!ls.length) return h + '<div class="empty">Nothing that happened matches the selection.</div></div>';
    var lastDay = '';
    ls.slice(0, win).forEach(function (l) {
      var d = dayOf(l[0]);
      if (d !== lastDay) { lastDay = d; h += '<div class="tl-dh">' + esc(CONTENT.dayLong(l[0].at)) + '</div>'; }
      h += lineHTML(l);
    });
    if (ls.length > win) h += '<button type="button" class="tl-more" data-a="tl-more">' + Math.min(WIN, ls.length - win) + ' more</button>';
    return h + '</div>';
  }
  function html() {
    if (UI.stamp !== FILTER.stamp()) { UI.stamp = FILTER.stamp(); UI.win = WIN; }
    if (!base().evs.length) return '<div class="tl"><p class="empty">Nothing has been recorded in this project yet. What its sessions record appears here, day by day.</p></div>';
    return '<div class="tl">' + chartHTML() + streamHTML() + '</div>';
  }

  EXPLORE.drawing({
    name: 'timeline',
    label: 'Timeline',
    style: 'timeline.css',
    phone: true,   // it fits a phone's width (Explore offers it there)
    lines: shownLines,   // the lines this entry shows (newest first, each its events oldest first), for a reader of it
    keep: function () { return { focus: UI.focus, win: UI.win }; },
    restore: function (k) { UI.focus = k.focus; UI.win = k.win; UI.stamp = FILTER.stamp(); },   // the lines shown as they were, with the selection put back
    draw: function () { return '<div class="tview">' + html() + '</div>'; },
    act: function (a, x) {
      if (a === 'tl-row') { var to = DB.row(x) ? CONTENT.placeOf(x) : ''; if (to) location.hash = '#' + to; return false; }   // the line's piece, where it lives
      if (a === 'tl-more') { UI.win += WIN; return true; }
      if (a === 'tl-day') { if (base().at[x] === undefined && !days().some(function (d) { return d.key === x; })) return false; UI.focus = x; FILTER.pickDay(x); return true; }
      if (a === 'tl-hour') { var fk = focus(); FILTER.setDays(fk, fk); return true; }
      return false;
    }
  });
})();
