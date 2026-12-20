/* cards.js: Cards, an entry of Explore's "Show as" (EXPLORE.drawing): the selection in the arrangement as a grid of
   cards. In Questions, one heading per package (and the project, when it holds pieces of its own), with what it asks,
   then a card per piece it holds: a question with its findings inside (major first, each with its badge and what it
   holds), a decision, a note, a finding with no question. In Who did it, one card per session (and You), with what it
   recorded and its helpers, each helper with what it recorded. A card: its kind, its badge (and "new"), its name and
   its own text, whole; its rows; its counts where it is closed or holds more than is shown; who recorded it and when.
   A row: its kind, its name whole, its badge, what it holds where it is closed, and the rows under it. A card or a
   row there as context only (it leads to a match) is quieter; a card shows no text then.

   Open and closed, as in the Outline, but kept for Cards alone: with nothing selected, the levels down to "Open to"
   are laid out (Packages: the headings alone; Questions: the cards; Findings: their rows; Evidence: the rows under
   those); with a selection, the matches and their chains, a match's own children down to that level, and "+N not
   matching" shows the rest. Each heading, card and row that holds anything has its ▸/▾. A name opens the piece
   where it lives (CONTENT.go), with its card on pointing.

   State: what is opened and closed, the "+N not matching" pressed; keep() and restore() hand them to the page's
   history (the view area's scroll is the shell's). A change of the selection or of "Open to" starts them again.
   Actions: d-tog <key>, d-all <key>. */
(function () {
  'use strict';
  var C = CONTENT, esc = C.esc;
  var UI = {};   // a name is a link to where it lives, with its card (CONTENT.go)
  var TXT = { whole: true, key: 'cd' };   // a card's text whole, never folded
  var ST = { open: {}, all: {}, at: '' };

  function tog(v, n, shown) {
    return n.kids.length ? '<button type="button" class="xt" data-a="d-tog" data-x="' + esc(n.key) + '" aria-expanded="' + !!shown + '" aria-label="' + esc((shown ? 'Close ' : 'Open ') + v.name(n)) + '">' + (shown ? '▾' : '▸') + '</button>' : '';
  }
  /* what a heading, card or row says it holds: its counts, or its children by kind, while they are not all shown */
  function counts(v, n, shown, more) { return shown && !more ? '' : v.summary(n) || (n.kids.length && !shown ? '<span class="xs">' + esc(v.inside(n.kids)) + '</span>' : ''); }
  function moreHTML(n, more) { return more ? '<button type="button" class="xmore" data-a="d-all" data-x="' + esc(n.key) + '">+' + more + ' not matching</button>' : ''; }
  function rowsHTML(v, o, list) {
    return list.map(function (n) {
      var ks = v.kids(n, o), more = v.notShown(n, o);
      return '<div class="cd-r' + (v.context(n) ? ' ctx' : '') + (v.match(n) ? ' hit' : '') + (v.sel(n) ? ' sel' : '') + '">' +
        '<div class="cd-rl">' + (tog(v, n, ks.length) || '<span class="xt"></span>') + '<span class="xk k-' + v.cls(n) + '">' + esc(v.kind(n)) + '</span>' +
        '<span class="cd-rn">' + C.go(n.id, UI, esc(v.name(n)), 'xna') + (v.fresh(n) ? ' <span class="xnew">new</span>' : '') + ' ' + v.badge(n.id) + ' ' + counts(v, n, ks.length, more) + moreHTML(n, more) + '</span></div>' +
        (ks.length ? '<div class="cd-rk">' + rowsHTML(v, o, ks) + '</div>' : '') + '</div>';
    }).join('');
  }
  function cardHTML(v, o, n) {
    var ks = v.kids(n, o), more = v.notShown(n, o), ctx = v.context(n), tx = ctx ? '' : v.text(n);
    return '<article class="cd-c k-' + v.cls(n) + (ctx ? ' ctx' : '') + (v.match(n) ? ' hit' : '') + (v.sel(n) ? ' sel' : '') + '">' +
      '<div class="cd-h">' + tog(v, n, ks.length) + '<span class="xk k-' + v.cls(n) + '">' + esc(v.kind(n)) + '</span>' + (v.fresh(n) ? '<span class="xnew">new</span>' : '') + '<span class="cd-sp"></span>' + v.badge(n.id) + '</div>' +
      '<div class="cd-n">' + C.go(n.id, UI, esc(v.name(n)), 'xna') + '</div>' + (tx ? C.text(tx, TXT, 'c:' + n.id, 'xtx') : '') +
      (ks.length ? '<div class="cd-rows">' + rowsHTML(v, o, ks) + '</div>' : '') +
      '<div class="cd-f">' + counts(v, n, ks.length, more) + moreHTML(n, more) + '<span class="xw">' + esc(v.who(n)) + '</span></div></article>';
  }
  function grid(v, o, list) { return list.length ? '<div class="cd-g">' + list.map(function (n) { return cardHTML(v, o, n); }).join('') + '</div>' : ''; }
  function html(sel) {
    var v = sel.view, at = sel.stamp + '|' + v.level, o = { open: ST.open, all: ST.all };
    if (ST.at !== at) { if (ST.at) { ST.open = {}; ST.all = {}; } ST.at = at; }
    if (!v.top.length) return '<p class="empty">' + (sel.active ? 'Nothing in this arrangement matches.' : 'Nothing has been recorded in this project yet.') + '</p>';
    if (v.arrange !== 'q') return '<div class="cdv">' + grid(v, o, v.top) + '</div>';
    return '<div class="cdv">' + v.top.map(function (s) {   // Questions: a heading per package, its pieces as cards
      var ks = v.kids(s, o), more = v.notShown(s, o), tx = v.context(s) ? '' : v.text(s);
      return '<section class="cd-s' + (v.context(s) ? ' ctx' : '') + '"><div class="cd-sh">' + tog(v, s, ks.length) + '<span class="xk k-' + v.cls(s) + '">' + esc(v.kind(s)) + '</span>' +
        '<span class="cd-sn">' + C.go(s.id, UI, esc(v.name(s)), 'xna') + '</span>' + v.badge(s.id) + counts(v, s, ks.length, more) + moreHTML(s, more) + '<span class="xw">' + esc(v.who(s)) + '</span></div>' +
        (tx ? C.text(tx, TXT, 's:' + s.id, 'xtx cd-st') : '') + grid(v, o, ks) + '</section>';
    }).join('') + '</div>';
  }

  EXPLORE.drawing({
    name: 'cards',
    label: 'Cards',
    style: 'cards.css',
    arranged: true,
    phone: true,   // it fits a phone's width (Explore offers it there)
    draw: html,
    keep: function () { return JSON.parse(JSON.stringify({ open: ST.open, all: ST.all })); },
    restore: function (k) { ST.open = k.open || {}; ST.all = k.all || {}; ST.at = ''; },   // not started again for the selection put back
    act: function (a, x) {
      var v = EXPLORE.selection().view; if (!v) return false;
      var n = v.tree.by[x]; if (!n) return false;
      if (a === 'd-tog') { ST.open[x] = !v.open(n, { open: ST.open, all: ST.all }); return true; }
      if (a === 'd-all') { ST.all[x] = true; ST.open[x] = true; return true; }
      return false;
    }
  });
})();
