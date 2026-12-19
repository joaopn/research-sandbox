/* branches.js: Branches, an entry of Explore's "Show as" (EXPLORE.drawing): the selection in the arrangement drawn as
   a tree from left to right, one card per row, each card's children in a column at its right, joined to it by lines.
   A card is wide enough for its text (branches.css) and grows in height with it: its kind, its badge (and "new"), its
   name and its own text, whole; its counts (what it holds, where it is closed or holds more than is shown), who
   recorded it and when. A card there as context only (it leads to a match) is quieter and shows no text. The drawing
   sits in a box of the view area's height (EXPLORE.fit) and pans by scrolling, both ways.

   Open and closed, as in the Outline, but kept for Branches alone: with nothing selected the cards are laid out down
   to the "Open to" level; with a selection, the matches and their chains, a match's own children down to that level,
   and "+N not matching" opens the rest of a card. A card's ▸/▾ opens or closes it. Its name opens the piece where it
   lives (CONTENT.go), with its card on pointing.

   Focus: "focus" on a card that holds anything makes it the drawing's root, "Open to" counted from it. Above the box,
   the chain it hangs from, each step a way to focus there, and "Leave focus" to draw the whole arrangement again. The
   focus is kept per arrangement, while its row is in the record.

   State: the focus, the cards opened and closed, the "+N not matching" pressed, the box's scroll. keep() and
   restore() hand them to the page's history; a redraw (the record read again every few seconds) keeps them, the
   scroll put back after the draw. A change of the selection or of "Open to" starts the cards opened and the scroll
   again (as the Outline's rows), not the focus; a new focus starts the scroll. Actions: b-tog <key>, b-all <key>,
   b-focus <key> ('' leaves it). */
(function () {
  'use strict';
  var C = CONTENT, esc = C.esc;
  var UI = {};   // a name is a link to where it lives, with its card (CONTENT.go)
  var TXT = { whole: true, key: 'br' };   // a card's text whole, never folded
  var ST = { open: {}, all: {}, focus: { q: '', w: '' }, scroll: { x: 0, y: 0 }, at: '', kept: false };

  /* ---------- the scroll ---------- */
  function box() { var v = document.getElementById('view'); return v ? v.querySelector('.bb-box') : null; }
  function readScroll() { var b = typeof document !== 'undefined' ? box() : null; if (b) ST.scroll = { x: b.scrollLeft, y: b.scrollTop }; }
  function after() {
    var b = box(); if (!b) return;
    EXPLORE.fit(b);
    if (b.scrollLeft !== ST.scroll.x) b.scrollLeft = ST.scroll.x;
    if (b.scrollTop !== ST.scroll.y) b.scrollTop = ST.scroll.y;
  }

  /* ---------- the drawing ---------- */
  function focusNode(v) { var k = ST.focus[v.arrange]; return k && v.tree.by[k] ? v.tree.by[k] : null; }
  function own(v) { var f = focusNode(v); return { open: ST.open, all: ST.all, base: f ? f.depth - 1 : 0 }; }
  function cardHTML(v, o, n, f) {
    var kids = v.kids(n, o), more = v.notShown(n, o), ctx = v.context(n), nm = v.name(n), tx = ctx ? '' : v.text(n);
    var tog = n.kids.length ? '<button type="button" class="xt" data-a="b-tog" data-x="' + esc(n.key) + '" aria-expanded="' + !!kids.length + '" aria-label="' + esc((kids.length ? 'Close ' : 'Open ') + nm) + '">' + (kids.length ? '▾' : '▸') + '</button>' : '';
    var sm = kids.length && !more ? '' : v.summary(n) || (n.kids.length && !kids.length ? '<span class="xs">' + esc(v.inside(n.kids)) + '</span>' : '');
    return '<div class="bb-card k-' + v.cls(n) + (ctx ? ' ctx' : '') + (v.match(n) ? ' hit' : '') + (v.sel(n) ? ' sel' : '') + '">' +
      '<div class="bb-h">' + tog + '<span class="xk k-' + v.cls(n) + '">' + esc(v.kind(n)) + '</span>' + (v.fresh(n) ? '<span class="xnew">new</span>' : '') + '<span class="bb-sp"></span>' + v.badge(n.id) + '</div>' +
      '<div class="bb-n">' + C.go(n.id, UI, esc(nm), 'xna') + '</div>' + (tx ? C.text(tx, TXT, 'b:' + n.id, 'xtx') : '') +
      '<div class="bb-f">' + sm + (more ? '<button type="button" class="xmore" data-a="b-all" data-x="' + esc(n.key) + '">+' + more + ' not matching</button>' : '') +
      '<span class="xw">' + esc(v.who(n)) + '</span>' + (n.kids.length && n !== f ? '<button type="button" class="bb-fo" data-a="b-focus" data-x="' + esc(n.key) + '" aria-label="' + esc('Focus on ' + nm) + '">focus</button>' : '') + '</div></div>';
  }
  function html(sel) {
    var v = sel.view, at = sel.stamp + '|' + v.level;
    if (!ST.kept) readScroll();
    ST.kept = false;
    if (ST.at !== at) { if (ST.at) { ST.open = {}; ST.all = {}; ST.scroll = { x: 0, y: 0 }; } ST.at = at; }
    var f = focusNode(v), o = own(v), top = f ? [f] : v.top;
    if (!top.length) return '<p class="empty">' + (sel.active ? 'Nothing in this arrangement matches.' : 'Nothing has been recorded in this project yet.') + '</p>';
    function br(n) { var ks = v.kids(n, o); return '<div class="bb">' + cardHTML(v, o, n, f) + (ks.length ? '<div class="bb-k">' + ks.map(br).join('') + '</div>' : '') + '</div>'; }
    var bar = '';
    if (f) {
      var ks = f.key.split('/'), steps = [];
      for (var i = 2; i < ks.length; i++) { var a = v.tree.by[ks.slice(0, i).join('/')]; if (a) steps.push('<button type="button" class="bb-step" data-a="b-focus" data-x="' + esc(a.key) + '">' + esc(v.name(a)) + '</button>'); }
      steps.push('<b>' + esc(v.name(f)) + '</b>');
      bar = '<div class="bb-bar"><span class="lbl">Focus:</span>' + steps.join('<span class="sep" aria-hidden="true">›</span>') +
        '<button type="button" class="bb-leave" data-a="b-focus" data-x="">Leave focus</button></div>';
    }
    return '<div class="bbv">' + bar + '<div class="bb-box" tabindex="0" aria-label="The drawing: scroll to move around it"><div class="bb-t">' + top.map(br).join('') + '</div></div></div>';
  }

  EXPLORE.drawing({
    name: 'branches',
    label: 'Branches',
    style: 'branches.css',
    arranged: true,
    draw: html,
    after: after,
    keep: function () { readScroll(); return JSON.parse(JSON.stringify({ open: ST.open, all: ST.all, focus: ST.focus, scroll: ST.scroll })); },
    restore: function (k) {
      ST.open = k.open || {}; ST.all = k.all || {}; ST.focus = { q: k.focus.q || '', w: k.focus.w || '' }; ST.scroll = k.scroll || { x: 0, y: 0 };
      ST.at = ''; ST.kept = true;   // as it was left: not read again from the drawing being left, not started again for the selection put back
    },
    act: function (a, x) {
      var v = EXPLORE.selection().view; if (!v) return false;
      if (a === 'b-focus') {
        if (x && !v.tree.by[x]) return false;
        ST.focus[v.arrange] = x; ST.scroll = { x: 0, y: 0 }; ST.kept = true;   // the new root at the box's top left
        return true;
      }
      var n = v.tree.by[x]; if (!n) return false;
      if (a === 'b-tog') { ST.open[x] = !v.open(n, own(v)); return true; }
      if (a === 'b-all') { ST.all[x] = true; ST.open[x] = true; return true; }
      return false;
    }
  });
})();
