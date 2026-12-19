/* columns.js: Columns, an entry of Explore's "Show as" (EXPLORE.drawing): the selection in the arrangement, one column
   per level. The first column lists the arrangement's top (packages; sessions and You); picking an entry fills the
   next column with what it holds, and so on down, so that each column is one level of the picked path. The path is
   named above the columns, each step a way back to it. The columns sit in a box of the view area's height (EXPLORE.fit),
   each scrolling on its own, and the row of columns scrolls sideways when it does not fit; a pick brings the column it
   fills into view.

   What a picked entry holds: with nothing selected, all it holds; with a selection, the matches inside it and what
   leads to them, and all it holds for a match above the "Open to" level, as the Outline lays them out; "+N not
   matching" at the end of the column shows the rest. "Open to" is how far the path is picked by itself: down to that
   level, each column picks its first entry that holds something, unless an entry is picked there by hand; past the
   entry picked by hand, as far as "Open to" says. With a selection, a column that holds no match picks its first
   entry by itself too, so that the first match is in view with its chain.

   An entry: its kind, its badge (and "new"), its name whole, what it holds (its counts, or its figures and checks by
   kind), who recorded it and when; an entry there as context only is quieter. A press on the entry picks it; its name
   (and its badge) opens the piece where it lives (CONTENT.go), with its card on pointing. A column's heading says what
   it holds by kind.

   State: the entry picked by hand, per arrangement (its key: the path is its chain); the "+N not matching" pressed;
   the scroll of the row and of each column. keep() and restore() hand them to the page's history; a redraw (the record
   read again every few seconds) keeps them, the scroll put back after the draw. A change of the selection or of "Open
   to" starts the "+N not matching" and the scroll again, not the pick; with a selection, the last column is brought
   into view. Actions: c-pick <key>, c-all <key>. */
(function () {
  'use strict';
  var C = CONTENT, esc = C.esc;
  var UI = {};   // a name is a link to where it lives, with its card (CONTENT.go)
  var ST = { path: { q: '', w: '' }, all: {}, scroll: { x: 0, y: {} }, at: '', reveal: -1, kept: false };

  /* ---------- the scroll: read from the drawing in the page before it is drawn again, put back after ---------- */
  function box() { var v = document.getElementById('view'); return v ? v.querySelector('.cc') : null; }
  function readScroll() {
    var b = typeof document !== 'undefined' ? box() : null; if (!b) return;
    var y = {}; Array.prototype.forEach.call(b.querySelectorAll('.cc-list[data-k]'), function (e) { if (e.scrollTop) y[e.getAttribute('data-k')] = e.scrollTop; });
    ST.scroll = { x: b.scrollLeft, y: y };
  }
  function after() {
    var b = box(); if (!b) return;
    EXPLORE.fit(b);
    var s = ST.scroll;
    Array.prototype.forEach.call(b.querySelectorAll('.cc-list[data-k]'), function (e) { var t = s.y[e.getAttribute('data-k')] || 0; if (e.scrollTop !== t) e.scrollTop = t; });
    if (b.scrollLeft !== s.x) b.scrollLeft = s.x;
    if (ST.reveal >= 0) {   // the column a pick filled, in view
      var cols = b.querySelectorAll('.cc-col'), c = cols[Math.min(ST.reveal, cols.length - 1)];
      if (c) {
        var right = c.offsetLeft + c.offsetWidth - b.clientWidth;
        if (b.scrollLeft < right) b.scrollLeft = right;
        if (b.scrollLeft > c.offsetLeft) b.scrollLeft = c.offsetLeft;
      }
      ST.reveal = -1; ST.scroll.x = b.scrollLeft;
    }
  }

  /* ---------- the columns ---------- */
  function holds(v, sel, n) { return sel.active ? v.kids(n, { open: {}, all: ST.all }) : n.kids; }
  function columns(sel) {
    var v = sel.view, a = v.arrange, chain = (ST.path[a] || '').split('/'), out = [], list = v.top, parent = null, byHand = true;
    for (var d = 0; list && list.length; d++) {
      var want = byHand && chain.length >= d + 2 ? chain.slice(0, d + 2).join('/') : '', pk = null;
      list.forEach(function (n) { if (n.key === want) pk = n; });
      if (!pk) byHand = false;
      if (!pk && (d + 1 < v.level || sel.active && !list.some(v.match))) list.some(function (n) { if (holds(v, sel, n).length) { pk = n; return true; } return false; });   // picked by "Open to", or on the way to a match
      out.push({ key: parent ? parent.key : a, parent: parent, list: list, pick: pk });
      parent = pk; list = pk ? holds(v, sel, pk) : null;
    }
    return out;
  }
  function entryHTML(v, n, on, hand) {
    var nm = v.name(n), kids = n.kids.length, sm = v.summary(n) || (kids ? '<span class="xs">' + esc(v.inside(n.kids)) + '</span>' : '');
    /* the pick lies under the whole entry and its words over it (they let a press through, but for their links): a press
       on the name or the badge opens the piece and picks nothing */
    return '<div class="cc-e' + (on ? ' on' : '') + (v.context(n) ? ' ctx' : '') + (v.match(n) ? ' hit' : '') + (v.sel(n) ? ' sel' : '') + (kids ? ' holds' : '') + '">' +
      '<span class="cc-pk" data-a="c-pick" data-x="' + esc(n.key) + '" role="button" tabindex="0" aria-pressed="' + on + '" aria-label="' + esc((on ? (hand ? 'Picked: ' : 'Picked by Open to: ') : 'Pick ') + nm) + '"></span>' +
      '<div class="cc-h"><span class="xk k-' + v.cls(n) + '">' + esc(v.kind(n)) + '</span>' + (v.fresh(n) ? '<span class="xnew">new</span>' : '') + '<span class="cc-sp"></span>' + v.badge(n.id) + '</div>' +
      '<div class="cc-n">' + C.go(n.id, UI, esc(nm), 'xna') + '</div>' +
      '<div class="cc-f">' + sm + '<span class="xw">' + esc(v.who(n)) + '</span>' + (kids ? '<span class="cc-go" aria-hidden="true">›</span>' : '') + '</div></div>';
  }
  function html(sel) {
    var v = sel.view, at = sel.stamp + '|' + v.level + '|' + v.arrange;
    var restored = ST.kept;
    if (!restored) readScroll();
    ST.kept = false;
    var anew = ST.at !== at && !restored;
    if (anew && ST.at) { ST.all = {}; ST.scroll = { x: 0, y: {} }; }
    ST.at = at;
    var cols = columns(sel);
    if (anew && sel.active && ST.scroll.x === 0) ST.reveal = cols.length - 1;   // a new selection: its first match in view
    if (!cols.length) return '<p class="empty">' + (sel.active ? 'Nothing in this arrangement matches.' : 'Nothing has been recorded in this project yet.') + '</p>';
    var chain = ST.path[v.arrange] || '', h = '', steps = [];
    cols.forEach(function (c, i) {
      var more = c.parent && sel.active ? c.parent.kids.length - c.list.length : 0;
      h += '<section class="cc-col" aria-label="' + esc(c.parent ? 'What ' + v.name(c.parent) + ' holds' : 'The top of the arrangement') + '"><h4 class="cc-t">' + esc(v.inside(c.list)) + '</h4><div class="cc-list" data-k="' + esc(c.key) + '">' +
        c.list.map(function (n) { var on = c.pick === n; return entryHTML(v, n, on, on && chain && (chain === n.key || chain.indexOf(n.key + '/') === 0)); }).join('') +
        (more ? '<button type="button" class="xmore cc-more" data-a="c-all" data-x="' + esc(c.key) + '">+' + more + ' not matching</button>' : '') + '</div></section>';
      if (c.pick) steps.push(c.pick);
      if (i === cols.length - 1 && !c.pick && c.list.some(function (n) { return n.kids.length; })) h += '<section class="cc-col cc-hint"><p class="empty">Pick an entry to see what it holds.</p></section>';
    });
    var path = steps.length ? '<nav class="cc-path" aria-label="The path picked">' + steps.map(function (n, i) {
      return i === steps.length - 1 ? '<b>' + esc(v.name(n)) + '</b>' : '<button type="button" class="cc-step" data-a="c-pick" data-x="' + esc(n.key) + '">' + esc(v.name(n)) + '</button>';
    }).join('<span class="sep" aria-hidden="true">›</span>') + '</nav>' : '';
    return '<div class="ccv">' + path + '<div class="cc">' + h + '</div></div>';
  }

  EXPLORE.drawing({
    name: 'columns',
    label: 'Columns',
    style: 'columns.css',
    arranged: true,
    draw: html,
    after: after,
    keep: function () { readScroll(); return JSON.parse(JSON.stringify({ path: ST.path, all: ST.all, scroll: ST.scroll })); },
    restore: function (k) {
      ST.path = { q: k.path.q || '', w: k.path.w || '' }; ST.all = k.all || {}; ST.scroll = k.scroll || { x: 0, y: {} };
      ST.at = ''; ST.kept = true; ST.reveal = -1;   // as it was left: not read again from the drawing being left, not started again for the selection put back
    },
    act: function (a, x) {
      var e = EXPLORE.selection(), v = e.view; if (!v) return false;
      var n = v.tree.by[x]; if (!n) return false;
      if (a === 'c-pick') {
        if (ST.path[v.arrange] !== x) ST.path[v.arrange] = x;
        ST.reveal = x.split('/').length - 1;   // the column it fills (or its own, for an entry that holds nothing)
        return true;
      }
      if (a === 'c-all') { ST.all[x] = true; return true; }
      return false;
    }
  });
})();
