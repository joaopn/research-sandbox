/* peek.js: the card on pointing (PEEK). Pointing at a name that leads to a piece or a worker (any element with
   data-peek="<id>": every name CONTENT.go links, the Graph's boxes, the Timeline's lines, the Table's rows) shows,
   after PEEK_MS, a small card floating beside it: what kind of thing it is, its standing or its state, its name, the
   first lines of its text (a finding's statement, a decision's ask, a report's headline and context, a session's last
   message), and who recorded it and when (who asked, for a decision; when it started, for a session or a helper),
   with its package. Every word is the record's, escaped; handles read as their pieces' names (CONTENT.plain); no id
   and no handle is in it.

   The card is one element of its own at the end of the page's body, outside every region a draw rewrites, so the
   record read again every few seconds neither removes nor moves it. It takes no pointer (a click goes to what is
   under it) and goes away when the pointer leaves the name (onto anything without the same data-peek), at a press,
   a turn of the wheel, a key, or another address. Only a mouse shows it: a touch or a pen goes straight to the
   name's place, as a click does. */
(function () {
  'use strict';
  var C = CONTENT, esc = C.esc, plain = C.plain;
  /* How long the pointer rests on a name before its card shows: the mock's value. A pointer that only crosses names on
     its way (a list read with the pointer moving down it) shows nothing; at twice it the card feels late to a reader
     who stopped on a name to look; at a tenth every crossing flashes a card. */
  var PEEK_MS = 350;
  /* Characters of a text taken into the card: about five lines of the card's 340 px at 13 px (some 55 characters a
     line); the card shows at most four of them (peek's line clamp, shell.css), so a long text is never laid out whole. */
  var TEXT_CUT = 280;
  /* px between the name and the card, and kept from the window's edges */
  var GAP = 6, EDGE = 8;
  var EL = null, TIMER = 0, AT = null, ID = '';

  /* ---------- what the card says ---------- */
  function firstLines(t) { return C.cut(plain(String(t || '')).replace(/\s+/g, ' ').trim(), TEXT_CUT); }
  function pieceHTML(id) {
    var p = DB.work(id), d = p.data || {}, t = p.type, what = WPAGES.whatIs(id), stand = '', text = '', who = '', s = DB.scopeOf(id);
    if (t === 'finding') stand = C.standingHTML(id);
    else if (p.state) stand = '<span class="pk-st' + (t === 'decision' && p.state === 'open' ? ' pk-need' : '') + '">' + C.mark(C.markOf(id)) + esc(p.state) + '</span>';
    var main = DB.typeInfo(t).main, nm = plain(DB.name(id));
    if (t === 'decision') text = String(d.ask || '').split('\n').slice(plain(String(d.ask || '').split('\n')[0]).trim() === nm.trim() ? 1 : 0).join('\n');
    else if (t === 'report') text = [d.headline && plain(d.headline) !== nm ? d.headline : '', d.context || ''].filter(Boolean).join(' ');
    else if (main && typeof d[main] === 'string') text = plain(d[main]) !== nm ? d[main] : '';
    else if (t === 'file' && typeof d.caption === 'string') text = d.caption;
    var by = t === 'decision' ? DB.askedBy(id) : DB.actor(id);
    who = (by && DB.row(by) ? (t === 'decision' ? 'Asked by ' : 'Recorded by ') + C.whoName(by) + ', ' : t === 'decision' ? 'Asked ' : 'Recorded ') + C.when(p.made_at);
    if (s && s !== id && DB.work(s)) who += ' · ' + plain(DB.name(s));
    return head(what, stand) + '<div class="pk-n">' + esc(nm) + '</div>' + (text ? '<div class="pk-t">' + esc(firstLines(text)) + '</div>' : '') + '<div class="pk-w">' + esc(who) + '</div>';
  }
  function workerHTML(id) {
    var w = DB.worker(id), rt = DB.runtimeName(id), what = DB.kind(id) + (rt ? ' · ' + rt : ''), s = DB.scopeOf(id);
    var stand = '<span class="pk-st">' + C.mark(C.markOf(id)) + esc(w.state) + '</span>';
    var who = 'Started ' + C.when(w.started_at) + (w.ended_at ? ', ended ' + C.when(w.ended_at) : '') + (s && DB.work(s) ? ' · ' + plain(DB.name(s)) : '');
    return head(what, stand) + '<div class="pk-n">' + esc(plain(DB.name(id))) + '</div>' + (w.last_message ? '<div class="pk-t">' + esc(firstLines(w.last_message)) + '</div>' : '') + '<div class="pk-w">' + esc(who) + '</div>';
  }
  function head(what, stand) { return '<div class="pk-h"><span class="pk-k">' + esc(C.cap(what)) + '</span>' + stand + '</div>'; }
  function html(id) {
    if (!DB.loaded()) return '';
    if (DB.worker(id)) return DB.worker(id).mode === 'researcher' ? '' : workerHTML(id);
    return DB.work(id) ? pieceHTML(id) : '';
  }

  /* ---------- showing it ---------- */
  function card() {
    if (EL) return EL;
    EL = document.createElement('div'); EL.className = 'peek'; EL.setAttribute('aria-hidden', 'true'); EL.hidden = true;
    document.body.appendChild(EL);
    return EL;
  }
  function hide() { window.clearTimeout(TIMER); TIMER = 0; AT = null; ID = ''; if (EL) EL.hidden = true; }
  function show(el, id) {
    TIMER = 0;
    if (!el.isConnected) return;   // the name was drawn again under the resting pointer: the next move finds it again
    var h = html(id); if (!h) return;
    var c = card(); c.innerHTML = h; c.hidden = false;
    var b = el.getBoundingClientRect(), W = window.innerWidth, H = window.innerHeight, w = c.offsetWidth, ch = c.offsetHeight;
    var x = Math.max(EDGE, Math.min(W - w - EDGE, b.left)), y = b.bottom + GAP;
    if (y + ch > H - EDGE) y = Math.max(EDGE, b.top - ch - GAP);   // no room below the name: above it
    c.style.left = Math.round(x) + 'px'; c.style.top = Math.round(y) + 'px';
  }
  function over(ev) {
    if (ev.pointerType !== 'mouse') return;
    var el = ev.target && ev.target.closest ? ev.target.closest('[data-peek]') : null, id = el ? el.getAttribute('data-peek') : '';
    if (!id) { if (ID) hide(); return; }
    if (id === ID) { AT = el; return; }   // the same thing (another part of its name, or its name drawn again): the card stays
    hide(); AT = el; ID = id;
    TIMER = window.setTimeout(function () { if (AT === el) show(el, id); }, PEEK_MS);
  }
  function out(ev) { if (ev.pointerType === 'mouse' && !ev.relatedTarget) hide(); }   // the pointer left the window
  if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('pointerover', over);
    document.addEventListener('pointerout', out);
    ['pointerdown', 'wheel', 'keydown'].forEach(function (t) { document.addEventListener(t, hide, true); });
    window.addEventListener('hashchange', hide);
  }
})();
