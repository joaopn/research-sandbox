/* content.js: the small helpers every view of the Research page writes its HTML with. No state and no DOM.
     esc(text)                       text made safe inside HTML, attributes included
     cut(text, n)                    text cut to n characters, the cut marked with "…"
     day(time), hm(time)             a time of the record (UTC, as the service writes it) as the day ("8 Dec") and the
                                     hour ("14:03") where the browser is
     para(text, cls)                 text as paragraphs (a blank line parts two)
     foldText(text, ui, key, cls)    a long text: its beginning and "Show all"; ui = {open: {key: true}} says which
                                     folds of a place are open. The button is data-a="tog" data-x="<key>": the view's
                                     act() turns ui.open[key] on or off and draws again.
     isOpen(ui, key)                 whether a fold is open */
var CONTENT = (function () {
  'use strict';
  var MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  function esc(s) { return String(s === null || s === undefined ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;'); }
  function cut(s, n) { s = String(s || ''); return s.length > n ? s.slice(0, Math.max(1, n - 1)).replace(/\s+$/, '') + '…' : s; }
  function two(n) { return (n < 10 ? '0' : '') + n; }
  function day(ts) { if (!ts) return ''; var d = new Date(ts); return d.getDate() + ' ' + MON[d.getMonth()]; }
  function hm(ts) { if (!ts) return ''; var d = new Date(ts); return two(d.getHours()) + ':' + two(d.getMinutes()); }
  function isOpen(ui, k) { return !!(ui && ui.open && ui.open[k]); }
  function para(text, cls) { return String(text || '').split(/\n{2,}/).filter(function (p) { return p.trim(); }).map(function (p) { return '<p' + (cls ? ' class="' + cls + '"' : '') + '>' + esc(p) + '</p>'; }).join(''); }
  /* a long text: longer than about a screen it shows its first paragraphs (a single long paragraph: up to the end of a
     sentence) and "Show all"; the text itself is unchanged */
  var FOLD_AT = 1500;   // characters: about a screen of a reading column at 1366 x 768 (some 30 lines of 50 characters)
  var KEEP = 600;       // characters shown while folded: the first paragraphs, about a third of a screen
  function foldText(text, ui, key, cls) {
    text = String(text || '');
    if (text.length <= FOLD_AT) return para(text, cls);
    var open = isOpen(ui, key), btn = '<div class="tfold"><button type="button" class="act quiet" data-a="tog" data-x="' + esc(key) + '" aria-expanded="' + open + '">' + (open ? 'Show less' : 'Show all') + '</button></div>';
    if (open) return para(text, cls) + btn;
    var ps = text.split(/\n{2,}/).filter(function (p) { return p.trim(); }), head = [], n = 0;
    for (var i = 0; i < ps.length && (!head.length || n + ps[i].length <= KEEP); i++) { head.push(ps[i]); n += ps[i].length; }
    var last = head[head.length - 1], h = head.slice(0, -1).map(function (p) { return '<p' + (cls ? ' class="' + cls + '"' : '') + '>' + esc(p) + '</p>'; }).join('');
    if (last.length > KEEP * 2) {   // one long paragraph: up to the first end of a sentence after KEEP characters
      var re = /[.?!;:](?=\s)/g, m; re.lastIndex = KEEP; m = re.exec(last);
      if (m && m.index < last.length - 40) last = last.slice(0, m.index + 1) + ' …';
    }
    return h + '<p' + (cls ? ' class="' + cls + '"' : '') + '>' + esc(last) + '</p>' + btn;
  }

  return { esc: esc, cut: cut, day: day, hm: hm, isOpen: isOpen, para: para, foldText: foldText, FOLD_AT: FOLD_AT };
})();
