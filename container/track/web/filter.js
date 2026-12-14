/* filter.js: the filter the Research page's views share (FILTER): its state, which pieces and which events it keeps,
   the values of each facet with their counts, the panel of the left column and the chips line above a view.
   The Timeline and the Table read it; the Graph will too. It is kept in memory: not in the address, empty when the
   page is loaded.

   A filter is a plain object: one list of values per facet (kind: the type, pkg: the package, q: the question,
   level, standing, state, who: the kind of the worker that recorded the piece, tag, fig: with a figure), a range
   of days (d0, d1: yyyy-mm-dd, the reader's local days) and words (text: "names with these words", set by the Find
   box's last line). A piece is kept when, for every facet that has values, one of its values is among them, with a
   range the day it was recorded is in it, and with words every word is in its name (any case). An event is kept
   when its piece is, and, with a range, the day it happened is in it.

   What a view calls:
     FILTER.pieces()            the ids of DB.universe() the filter keeps
     FILTER.events(skip)        the events it keeps, in time order (skip: a facet left out, as the chart leaves the date)
     FILTER.counts(facet, ev)   {value: how many} for a facet, with that facet itself left out: events (ev true) or pieces
     FILTER.panelHTML(ev)       the left column: the "Filters" button, the saved views, the facets with their counts
     FILTER.chipsHTML()         the chips of what is set, each with its ×, and "clear"; '' when nothing is set
     FILTER.act(a, x)           the panel's, the chips' and a card's tag's actions (data-a starting with "f-"); true when
                                it handled one (the view draws again), false otherwise
     FILTER.pickDay(d), FILTER.setDays(d0, d1)   choose a day (the range grows to it, or is dropped when it holds it);
                                set a range
     FILTER.stamp()             a number that moves at every change of the filter (a view goes back to its first lines)
     FILTER.get(), FILTER.set(f), FILTER.clear(), FILTER.isEmpty(f), FILTER.same(a, b), FILTER.matches(id, f, skip, at),
     FILTER.eventMatches(e, f, skip), FILTER.values(facet), FILTER.dayOf(event), FILTER.FACETS, FILTER.VIEWS
   Actions: f-show (the panel), f-open <facet> (a facet folds or unfolds), f-val <facet|value>, f-day <yyyy-mm-dd>,
   f-unchip <facet|value> (text|: the words), f-clear, f-view <key> (a saved view; the active one again clears), f-tag
   <tag> (a card's tag: the filter becomes that tag), f-text <words> (the filter keeps names with these words, the
   rest of it as it is).
   The pass over the events and the counts are made once per filter and per version of the record, and the counts
   only for the facets that are open. */
var FILTER = (function () {
  'use strict';
  var esc = CONTENT.esc, cut = CONTENT.cut, plain = CONTENT.plain;
  var FACETS = [['kind', 'Type'], ['pkg', 'Package'], ['q', 'Question'], ['level', 'Level'], ['standing', 'Standing'],
    ['state', 'State'], ['who', 'Who'], ['tag', 'Tag'], ['date', 'Date'], ['fig', 'Figure']];
  var LISTS = ['kind', 'pkg', 'q', 'level', 'standing', 'state', 'who', 'tag', 'fig'];
  /* the saved views of the mock: what needs the user, the sessions that wait for them, the findings a check objects to */
  var VIEWS = [{ key: 'needs', name: 'Needs you', f: { kind: ['decision'], state: ['open'] } },
    { key: 'waiting', name: 'Waiting', f: { kind: ['worker'], state: ['waiting'] } },
    { key: 'objected', name: 'Objected', f: { standing: ['objected'] } }];
  /* the words of a type in the facet and the Table's strip */
  var KINDWORD = { worker: 'sessions and helpers', run: 'runs' };
  /* a value's name in a facet or a chip: package, question and tag names are cut to what a chip shows whole */
  var VALUE_CUT = 40;

  function empty() { return { kind: [], pkg: [], q: [], level: [], standing: [], state: [], who: [], tag: [], fig: [], d0: '', d1: '', text: '' }; }
  function words(t) { return String(t || '').toLowerCase().split(/\s+/).filter(Boolean); }
  function norm(f) {
    var o = empty(); f = f || {};
    LISTS.forEach(function (k) { if (f[k] && f[k].length) o[k] = f[k].slice(); });
    o.d0 = f.d0 || ''; o.d1 = f.d1 || f.d0 || '';
    o.text = words(f.text).join(' ');
    return o;
  }
  function isEmpty(f) { f = f || F; return LISTS.every(function (k) { return !f[k] || !f[k].length; }) && !f.d0 && !f.text; }
  function same(a, b) { return JSON.stringify(norm(a)) === JSON.stringify(norm(b)); }

  var F = empty(), UI = { show: false, open: {} }, STAMP = 0, MEMO = {}, MEMOKEY = '';
  function changed(f) { F = norm(f); STAMP++; }
  /* what is worked out for one filter and one version of the record */
  function memo(k, fn) {
    var at = DB.version() + '|' + JSON.stringify(F);
    if (at !== MEMOKEY) { MEMO = {}; MEMOKEY = at; }
    if (MEMO[k] === undefined) MEMO[k] = fn();
    return MEMO[k];
  }

  /* ---------- the values of a piece ---------- */
  function dayOf(e) { return dayIndex()[e.id] || ''; }
  var DAYS = null, DAYS_OF = null;
  function dayIndex() {   // each event's local day, kept while the events stay the same
    var evs = DB.events();
    if (DAYS_OF !== evs) { DAYS = Object.create(null); evs.forEach(function (e) { DAYS[e.id] = CONTENT.dayKey(e.at); }); DAYS_OF = evs; }
    return DAYS;
  }
  function valuesOf(id, facet) {
    var t = DB.type(id), w = DB.worker(id);
    if (facet === 'kind') return t ? [t] : [];
    if (facet === 'pkg') { var s = DB.scopeOf(id); return s ? [s] : []; }
    if (facet === 'q') { var q = DB.questionOf(id); return q ? [q] : []; }
    if (facet === 'level') return t === 'finding' && DB.level(id) ? [DB.level(id)] : [];
    if (facet === 'standing') return t === 'finding' ? [DB.standing(id)] : [];
    if (facet === 'state') { var st = DB.state(id); return st ? [st] : []; }
    if (facet === 'who') { if (w) return [w.kind]; var a = DB.worker(DB.actor(id)); return a ? [a.kind] : []; }
    if (facet === 'tag') return DB.tags(id);
    if (facet === 'fig') return t === 'finding' && DB.figures(id).length ? ['yes'] : [];   // any figure
    if (facet === 'date') return [CONTENT.dayKey(DB.when(id))];
    return [];
  }
  /* every word of the filter's text is in the name (as the page shows it), in any case */
  function nameHas(id, ws) { var t = plain(DB.name(id)).toLowerCase(); return ws.every(function (w) { return t.indexOf(w) >= 0; }); }
  function listsMatch(id, f, skip) {   // the facets' lists and the words: what does not depend on a day
    for (var i = 0; i < LISTS.length; i++) {
      var k = LISTS[i]; if (k === skip || !f[k] || !f[k].length) continue;
      var vs = valuesOf(id, k), hit = false;
      for (var j = 0; j < vs.length && !hit; j++) if (f[k].indexOf(vs[j]) >= 0) hit = true;
      if (!hit) return false;
    }
    if (f.text && skip !== 'text' && !nameHas(id, words(f.text))) return false;
    return true;
  }
  function inRange(d, f) { return d >= f.d0 && d <= (f.d1 || f.d0); }
  function matches(id, f, skip, at) {
    f = f || F;
    if (!listsMatch(id, f, skip)) return false;
    if (f.d0 && skip !== 'date' && !inRange(at || CONTENT.dayKey(DB.when(id)), f)) return false;
    return true;
  }
  function eventMatches(e, f, skip) {
    f = f || F; if (isEmpty(f)) return true;
    if (!e.work_id) return false;
    return matches(e.work_id, f, skip, dayOf(e));
  }

  /* ---------- the passes ---------- */
  function pieces() { return memo('pieces', function () { return DB.universe().filter(function (id) { return matches(id, F); }); }); }
  function events(skip) {
    skip = skip || '';
    return memo('events|' + skip, function () {
      var evs = DB.events(), lists = LISTS.some(function (k) { return k !== skip && F[k].length; }) || (!!F.text && skip !== 'text'), dates = F.d0 && skip !== 'date';
      if (!lists && !dates) return evs;
      var days = dayIndex(), keep = Object.create(null);   // a piece is matched once in a pass, not at each of its events
      return evs.filter(function (e) {
        if (!e.work_id) return false;
        var k = keep[e.work_id];
        if (k === undefined) k = keep[e.work_id] = !lists || listsMatch(e.work_id, F, skip);
        return k && (!dates || inRange(days[e.id], F));
      });
    });
  }
  function counts(facet, ev) {
    return memo('counts|' + facet + '|' + !!ev, function () {
      var c = {};
      function add(v) { c[v] = (c[v] || 0) + 1; }
      if (ev) {
        var per = Object.create(null);   // a piece's values, once per pass
        events(facet).forEach(function (e) {
          if (facet === 'date') { add(dayOf(e)); return; }
          if (!e.work_id) return;
          var vs = per[e.work_id] || (per[e.work_id] = valuesOf(e.work_id, facet));
          vs.forEach(add);
        });
      } else DB.universe().forEach(function (id) { if (matches(id, F, facet)) valuesOf(id, facet).forEach(add); });
      return c;
    });
  }
  /* every value the record holds for a facet, in a steady order; the date: every day from the first event's to the
     record's now, stepped by the calendar */
  var VMEMO = {}, VMEMO_AT = -1;
  function values(facet) {
    if (VMEMO_AT !== DB.version()) { VMEMO = {}; VMEMO_AT = DB.version(); }
    if (VMEMO[facet]) return VMEMO[facet];
    var seen = {}, out = [];
    function add(v) { if (v !== '' && v !== undefined && v !== null && !seen[v]) { seen[v] = 1; out.push(v); } }
    if (facet === 'pkg') { if (DB.root()) add(DB.root()); DB.packages().forEach(add); }
    else if (facet === 'q') DB.questions().forEach(add);
    else if (facet === 'tag') DB.rows('work').forEach(function (p) { if (p.type === 'tag') add(p.id); });
    else if (facet === 'date') {
      var evs = DB.events();
      if (evs.length) {
        var d = new Date(evs[0].at), end = CONTENT.dayKey(DB.now() && DB.now() > evs[evs.length - 1].at ? DB.now() : evs[evs.length - 1].at);
        d = new Date(d.getFullYear(), d.getMonth(), d.getDate());
        for (var k = CONTENT.dayKey(d); k <= end; d.setDate(d.getDate() + 1), k = CONTENT.dayKey(d)) add(k);
      }
    } else DB.universe().forEach(function (id) { valuesOf(id, facet).forEach(add); });
    VMEMO[facet] = out;
    return out;
  }
  function kindWord(t) { return KINDWORD[t] || CONTENT.plural(t); }
  function valueLabel(facet, v) {
    if (facet === 'kind') return kindWord(v);
    if (facet === 'pkg' || facet === 'q' || facet === 'tag') return cut(plain(DB.name(v)), VALUE_CUT);
    if (facet === 'fig') return 'with a figure';
    if (facet === 'date') return CONTENT.day(v + 'T12:00:00');   // noon of that local day: its date where the reader is
    return v;
  }
  function facetText(facet) {
    if (facet === 'date') return F.d0 ? valueLabel('date', F.d0) + (F.d1 && F.d1 !== F.d0 ? ' to ' + valueLabel('date', F.d1) : '') : '';
    return F[facet].map(function (x) { return valueLabel(facet, x); }).join(', ');
  }

  /* ---------- the panel and the chips ---------- */
  function tagHTML(facet, v, n, on) {
    var label = valueLabel(facet, v), full = facet === 'pkg' || facet === 'q' || facet === 'tag' ? plain(DB.name(v)) : label;
    return '<span class="tag' + (on ? ' on' : '') + (n ? '' : ' zero') + '" role="button" tabindex="0" aria-pressed="' + on + '" data-a="f-val" data-x="' + esc(facet + '|' + v) + '" title="' + esc(full) + '">' +
      '<span class="tl">' + esc(label) + '</span><span class="c">' + (n || 0) + '</span></span>';
  }
  function facetBody(facet, ev) {
    var c = counts(facet, ev), sel = F[facet] || [], vals = values(facet), h;
    if (facet === 'date') {
      var pad = vals.length ? (new Date(vals[0] + 'T12:00:00').getDay() + 6) % 7 : 0;   // the calendar's weeks start on Monday
      h = '<div class="days">';
      for (var i = 0; i < pad; i++) h += '<span></span>';
      vals.forEach(function (d) {
        var on = !!F.d0 && inRange(d, F);
        h += '<span class="tag' + (on ? ' on' : '') + (c[d] ? '' : ' zero') + '" role="button" tabindex="0" aria-pressed="' + on + '" data-a="f-day" data-x="' + esc(d) + '" title="' + esc(CONTENT.dayLong(d + 'T12:00:00')) + '">' + (+d.slice(8)) + '<span class="c">' + (c[d] || 0) + '</span></span>';
      });
      return h + '</div>';
    }
    h = '<div class="tags">';
    vals.forEach(function (v) { if (c[v] || sel.indexOf(v) >= 0 || facet === 'kind' || facet === 'pkg' || facet === 'tag') h += tagHTML(facet, v, c[v], sel.indexOf(v) >= 0); });
    return h + '</div>';
  }
  function panelHTML(ev) {
    var set = !isEmpty(F);
    var h = '<div class="fpanel"><button type="button" class="fbtn' + (set ? ' set' : '') + '" data-a="f-show" aria-expanded="' + UI.show + '">' + (UI.show ? '▾ ' : '▸ ') + 'Filters</button>';
    if (!UI.show) return h + '</div>';
    h += '<div class="views">' + VIEWS.map(function (v) { var on = same(v.f, F); return '<button type="button" class="vw' + (on ? ' on' : '') + '" data-a="f-view" data-x="' + v.key + '" aria-pressed="' + on + '">' + esc(v.name) + '</button>'; }).join('') + '</div>';
    FACETS.forEach(function (fc) {
      if (!values(fc[0]).length) return;   // a facet the record holds no value for is not offered
      var k = fc[0], isSet = k === 'date' ? !!F.d0 : F[k].length > 0, open = !!UI.open[k], txt = facetText(k);
      h += '<div class="facet"><button type="button" class="fh" data-a="f-open" data-x="' + k + '" aria-expanded="' + open + '"><span class="fn">' + (open ? '▾ ' : '▸ ') + esc(fc[1]) + '</span><span class="fv' + (isSet ? ' set' : '') + '"' + (txt ? ' title="' + esc(txt) + '"' : '') + '>' + esc(txt) + '</span></button>';
      if (open) h += facetBody(k, ev);
      h += '</div>';
    });
    return h + '</div>';
  }
  function chip(label, x) { return '<span class="chip" title="' + esc(label) + '">' + esc(label) + '<button type="button" data-a="f-unchip" data-x="' + esc(x) + '" aria-label="' + esc('Remove ' + label) + '">×</button></span>'; }
  function chipsHTML() {
    if (isEmpty(F)) return '';
    var h = '<div class="chips">';
    FACETS.forEach(function (fc) {
      var k = fc[0];
      if (k === 'date') { if (F.d0) h += chip(facetText('date'), 'date|'); return; }
      F[k].forEach(function (v) { h += chip((k === 'kind' ? '' : fc[1] + ': ') + valueLabel(k, v), k + '|' + v); });
    });
    if (F.text) h += chip('Names with “' + F.text + '”', 'text|');
    return h + '<button type="button" class="clr" data-a="f-clear">clear</button></div>';
  }

  /* ---------- changes ---------- */
  function toggle(facet, v) { var f = norm(F), i = f[facet].indexOf(v); if (i >= 0) f[facet].splice(i, 1); else f[facet].push(v); changed(f); }
  function pickDay(d) {
    var f = norm(F);
    if (!f.d0) { f.d0 = d; f.d1 = d; } else if (inRange(d, f)) { f.d0 = ''; f.d1 = ''; } else { f.d0 = d < f.d0 ? d : f.d0; f.d1 = d > f.d1 ? d : f.d1; }
    changed(f);
  }
  function setDays(d0, d1) { var f = norm(F); f.d0 = d0 || ''; f.d1 = d1 || d0 || ''; changed(f); }
  function unchip(x) {
    var i = x.indexOf('|'), facet = x.slice(0, i), v = x.slice(i + 1), f = norm(F);
    if (facet === 'date') { f.d0 = ''; f.d1 = ''; } else if (facet === 'text') f.text = ''; else if (f[facet]) f[facet] = f[facet].filter(function (y) { return y !== v; });
    changed(f);
  }
  function act(a, x) {
    if (a === 'f-show') { UI.show = !UI.show; return true; }
    if (a === 'f-open') { UI.open[x] = !UI.open[x]; return true; }
    if (a === 'f-val') { var i = x.indexOf('|'); if (i < 0 || LISTS.indexOf(x.slice(0, i)) < 0) return false; toggle(x.slice(0, i), x.slice(i + 1)); return true; }
    if (a === 'f-day') { pickDay(x); return true; }
    if (a === 'f-unchip') { unchip(x); return true; }
    if (a === 'f-clear') { changed(empty()); return true; }
    if (a === 'f-view') { var v = VIEWS.filter(function (y) { return y.key === x; })[0]; if (!v) return false; changed(same(v.f, F) ? empty() : v.f); return true; }
    if (a === 'f-tag') { changed({ tag: [x] }); return true; }
    if (a === 'f-text') { var t = norm(F); t.text = x; changed(t); return true; }
    return false;
  }

  return { FACETS: FACETS, VIEWS: VIEWS, get: function () { return norm(F); }, set: changed, clear: function () { changed(empty()); }, isEmpty: isEmpty, same: same,
    stamp: function () { return STAMP; }, matches: matches, eventMatches: eventMatches, pieces: pieces, events: events, counts: counts, values: values,
    valuesOf: valuesOf, dayOf: dayOf, kindWord: kindWord, valueLabel: valueLabel, panelHTML: panelHTML, chipsHTML: chipsHTML, act: act, pickDay: pickDay, setDays: setDays };
})();
