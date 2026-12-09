/* shell.js: the Research page's frame. The top bar (the product's logo, then the tabs), the thin line under it with
   the path (Home, then where you are, each step a link), the status line, the left column and the area where a view
   draws. It loads the record (api/record), then looks for changes (api/changes) and folds them into DB, and routes
   the addresses inside the page.

   Addresses: #<view>/<part>/<part>..., such as #sessions, #sessions/<session>, #sessions/<session>/<helper>. The
   first part names the view; the rest is the view's. Links between places are plain links (href="#<address>"), so
   the browser's Back and Forward and a reload follow them. The empty address is the first tab's. An address whose
   first part names no view says there is nothing there.

   A view registers itself with one call, from its own script, loaded after this one in index.html:
     SHELL.view({
       name: 'sessions',          // the first part of its addresses, and its tab's key
       label: 'Sessions',         // its tab's word
       style: 'sessions.css',     // (may be left out) a style sheet of this folder the view needs
       side: 'Filters',           // (may be left out) the name of its left column, read by a screen reader (SIDE_LABEL)
       draw: function (route, changed) {
         return { main: '<html of the view area>', side: '<html of the left column, or empty>',
                  steps: [{ label: 'Sessions', href: '#sessions' }, ...] };   // the path after "Home"
       },
       act: function (a, x, el) { ...; return true; },  // (may be left out) true: draw again
       after: function (route) { ... },                  // (may be left out) called after each of its draws
       piece: function (route) { ... },                  // (may be left out) the piece of the record it shows now, or ''
       tab: function (left) { ... }                      // (may be left out) where its tab's link goes, or '' (below)
     });
   draw may also give pane: '<html>' (a column at the right of the view area, present only while a draw gives one; under
   the view area on a narrow page) and box: '<html>' (one box over the dimmed page, present only while a draw gives
   one; the html is the box itself, the shell puts the dimmed page around it). Each region is rewritten only when its
   html changed. A click on the dimmed page itself (not inside the box), pressed there too, calls act('closebox', ''):
   a press inside the box released over the dimmed page (a text selection dragged past its edge) closes nothing. Escape calls
   act('esc', ''), unless a text input that has the focus takes it. after(route) is called once the regions of a draw
   are in the page: what a view keeps outside its html (a drawing's pan and zoom, the focus) is put back there. A view
   that registered after is drawn again when the size of the view area changes (the page resized, the pane appeared),
   since its drawing may depend on it.
   route = {view: 'sessions', parts: ['<session>', '<helper>'], address: 'sessions/<session>/<helper>'}.
   draw is called when the address changes or the view asks to be drawn again (changed: null), and after a look for
   changes changed rows of the record (changed: what DB.fold returned, {<table>: [keys]}). A click on an element
   with data-a (and data-x) inside the view area, the left column, the pane or the box calls act(data-a, data-x, element); so does Enter
   or Space on such an element that has the role of a button (a line, a row, a bar of a chart), under the same
   conditions. A link, a real button and an input are left to the browser, which activates them itself.
   A view that needs to be drawn again by itself (an answer of its own arrived) calls SHELL.draw(). It asks the
   service with SHELL.ask(address), which resolves with the JSON answer and, when the read fails, says so in the
   status line (as the record's own reads do) and rejects. What the page finds in the record and cannot read (a
   value that does not parse) is said with SHELL.notice(line): once, kept in the status line while no read fails.
   The tabs are in the order the views registered. A view registered under a name already taken replaces the
   earlier one in its place. A tab's link goes to its view's last address; a view that gives tab(left) may name
   another one, given the view being left: left = {view: its name, piece: what its piece(route) says it shows ('' when
   it says nothing)}. tab answers an address (without the #) or '' for the last one. This is how one current piece is
   carried between the Graph and the Wiki: each says which piece it shows, and each sends its tab to that piece.

   At the right of the bar, once the record is read, two doors: "Needs you" with the number of open decisions and
   "Waiting" with the number of sessions that wait, each a link to the Graph (#graph/needs, #graph/waiting), whose pane
   lists them. A view's draw may give door: 'needs' or 'waiting', the door marked as the one open.

   A button sends the words of a verb to the tracking service with SHELL.send(words): POST call (a relative address),
   the body JSON {"words": [...]} and nothing else, declared application/json; the browser adds the rest (its sign-in
   cookie, where the page comes from). It resolves with the service's answer {exit, text} (a refusal included: the
   service answers it as it answers the terminal) and then reads the record's changes at once, not at the next look; it
   rejects with {line} when the request fails (the sign-in ended, no service answered, an answer that is not the
   service's). What the press did is said with SHELL.confirm(line): one line in the status line (escaped, as every
   line there), kept until the next click or key that acts in the page, or another address. The page writes that line
   itself and never puts a handle in it. */
var SHELL = (function () {
  'use strict';
  var esc = CONTENT.esc;
  /* How long the page waits, after an answer to one look for changes, before it asks again. A user watching an agent
     work sees a session's state and last message change within this time. At half of it (1 s) nothing visible
     improves (an agent's turn lasts seconds to minutes; a person reading the list does not tell 1 s from 2 s) while
     every open page asks the service twice as often. At ten times (20 s) a session that ended its turn and waits for
     the user still reads as running for up to 20 s: long enough to look broken. Each look is one short transaction
     under the store's lock, the lock agents' calls take too: the events after the point (found by their number), the
     rows they name, and every worker and vocabulary row (some dozens); the answer is encoded and sent after the lock
     is released. Measured on a real record of a session with two helpers: the lock is held about 0.1 ms per look,
     so even many open pages leave agents' calls unslowed; what grows with the sessions is the answer (every worker
     row at every look), built and sent outside the lock. The next look is asked only once an answer arrived, so a slow service is never asked twice at
     once. */
  var LOOK_MS = 2000;
  var STEP_CUT = 48;   // characters of a step's name in the path: four steps still fit the bar at 1366 px
  var SIDE_LABEL = 'Filters';   // the left column's name when its view gives none
  var VIEWS = {}, ORDER = [], LASTADDR = {}, SHOWN = {}, DRAWN = '', STATUS = '', NOTICES = [], CONFIRM = '';

  /* what the page says when a read fails: one quiet line under the bar, never a dialog */
  var SAID = {
    signedOut: 'Your sign-in to the web UI has ended, so this page cannot read the record. Reloading the tab signs you in again.',
    noAnswer: 'The tracking service does not answer, or is restarting. This page keeps asking and catches up by itself.',
    lost: 'The record changed in a way this page cannot follow from where it is. Reload the tab to read it again.',
    own: 'This page hit an error of its own and keeps asking: ',
    /* a view's own read (one session's record) is not asked again by itself: what it says when it fails */
    noAnswerOnce: 'The tracking service does not answer, or is restarting, so this could not be read.',
    ownOnce: 'This page hit an error of its own: ',
    /* a button's words that could not be sent: nothing was done */
    signedOutSend: 'Your sign-in to the web UI has ended, so this was not done: sign in again there, then press again.',
    noAnswerSend: 'The tracking service does not answer, or is restarting, so this was not done.'
  };
  /* the doors in the bar: the view whose pane lists what they count, and the two places there */
  var DOORS_VIEW = 'graph', DOORS = [['needs', 'Needs you'], ['waiting', 'Waiting']];

  /* ---------- the views ---------- */
  function view(spec) {
    if (!VIEWS[spec.name]) ORDER.push(spec.name);
    VIEWS[spec.name] = spec;
    if (spec.style && typeof document !== 'undefined') {
      var l = document.createElement('link'); l.rel = 'stylesheet'; l.href = spec.style; document.head.appendChild(l);
    }
  }
  function home() { return ORDER[0] || ''; }

  /* ---------- the address ---------- */
  function address() { return location.hash.replace(/^#/, ''); }
  function route() { var a = address() || home(), p = a.split('/'); return { view: p[0], parts: p.slice(1), address: a }; }

  /* ---------- drawing: a region is rewritten only when its HTML changed, so what is being read keeps its scroll ---------- */
  function $(id) { return document.getElementById(id); }
  function set(id, h) { var e = $(id); if (e && SHOWN[id] !== h) { e.innerHTML = h; SHOWN[id] = h; } return e; }
  function skeleton() {
    return '<header class="bar" id="bar"><a class="logo" href="#' + esc(home()) + '" title="Home" aria-label="Home"><img src="logo.svg" alt="" width="36" height="36"></a>' +
      '<nav class="tabs" id="tabs" aria-label="Views"></nav><div class="bdoors" id="doors"></div><nav class="path" id="path" aria-label="Where you are"></nav></header>' +
      '<div class="status" id="status" role="status"></div>' +
      '<div class="cols" id="cols"><nav class="left" id="side" aria-label="' + SIDE_LABEL + '"></nav><main class="mid"><div class="tabview" id="view"></div></main>' +
      '<aside class="pane" id="pane" aria-label="What is selected"></aside></div><div id="box"></div>';
  }
  /* the size of the view area, as 'width x height' ('' before it is laid out): a view with an after hook is drawn
     again when it changes */
  function viewSize() { var e = $('view'); return e && e.clientWidth ? e.clientWidth + 'x' + e.clientHeight : ''; }
  var SIZE = '';
  function tabsHTML(r) {
    var cur = VIEWS[r.view], ok = DB.loaded(), left = { view: r.view, piece: ok && cur && cur.piece ? cur.piece(r) || '' : '' };
    return ORDER.map(function (n) {
      var on = r.view === n, to = !on && ok && VIEWS[n].tab ? VIEWS[n].tab(left) || '' : '';
      return '<a class="tab' + (on ? ' on' : '') + '" href="#' + esc(to || LASTADDR[n] || n) + '"' + (on ? ' aria-current="page"' : '') + '>' + esc(VIEWS[n].label) + '</a>';
    }).join('');
  }
  /* the two doors, with their counts (a count of zero shown as a number too); '' until the record is read */
  function doorsHTML(on) {
    if (!DB.loaded()) return '';
    var n = { needs: DB.openDecisions().length, waiting: DB.waiting().length };
    return DOORS.map(function (d) {
      var cur = on === d[0];
      return '<a class="cdoor' + (d[0] === 'needs' ? ' need' : '') + (cur ? ' on' : '') + '" href="#' + DOORS_VIEW + '/' + d[0] + '"' + (cur ? ' aria-current="true"' : '') + '>' + esc(d[1]) + ' <b>' + n[d[0]] + '</b></a>';
    }).join('');
  }
  function pathHTML(steps) {
    var st = [{ label: 'Home', href: '#' + home() }].concat(steps || []);
    return st.map(function (s, i) {
      var nm = CONTENT.cut(s.label, STEP_CUT), last = i === st.length - 1;
      return '<a class="ps' + (last ? ' cur' : '') + '" href="' + esc(s.href) + '"' + (last ? ' aria-current="location"' : '') + (nm !== s.label ? ' title="' + esc(s.label) + '"' : '') + '>' + esc(nm) + '</a>';
    }).join('<span class="sep" aria-hidden="true">→</span>');
  }
  /* when the path does not fit, its middle steps shorten to "…", from the second on; never the first or the last */
  function fitPath() {
    var p = $('path'); if (!p || !p.clientWidth) return;
    var as = p.querySelectorAll('a.ps');
    p.classList.remove('tight');
    for (var i = 0; i < as.length; i++) { if (as[i].getAttribute('data-full') !== null) { as[i].textContent = as[i].getAttribute('data-full'); as[i].classList.remove('short'); } }
    for (i = 1; i < as.length - 1 && p.scrollWidth > p.clientWidth + 1; i++) {
      var a = as[i]; a.setAttribute('data-full', a.textContent); if (!a.title) a.title = a.textContent; a.textContent = '…'; a.classList.add('short');
    }
    if (p.scrollWidth > p.clientWidth + 1) p.classList.add('tight');   // every middle step is "…" and it still does not fit: the last step's end gives way
  }
  function draw(changed) {
    var r = route(), v = VIEWS[r.view], out;
    if (!DB.loaded()) out = { main: '<p class="empty">Reading the record…</p>', side: '', steps: [] };
    else if (!v) out = { main: '<p class="empty">There is nothing at this address. <a href="#' + esc(home()) + '">Home</a></p>', side: '', steps: [] };
    else { LASTADDR[r.view] = r.address; out = v.draw(r, changed || null); }
    set('tabs', tabsHTML(r));
    set('doors', doorsHTML(out.door || ''));
    set('status', esc(statusLine()));
    var cols = $('cols'), hadPane = !!SHOWN.pane;
    if (cols) cols.className = 'cols' + (out.pane ? ' haspane' : '');   // before the view is laid out: the pane takes its column
    var area = set('view', out.main || '');
    set('side', out.side || '');
    var sd = $('side'); if (sd && sd.setAttribute) sd.setAttribute('aria-label', (v && v.side) || SIDE_LABEL);
    set('pane', out.pane || '');
    set('box', out.box ? '<div class="ovl" data-a="closebox" data-self="1">' + out.box + '</div>' : '');
    set('path', pathHTML(out.steps)); fitPath();
    if (DRAWN !== r.address) { if (area) area.scrollTop = 0; DRAWN = r.address; }   // another place reads from its top
    var was = SIZE; SIZE = viewSize();
    if (v && v.after && DB.loaded()) {
      v.after(r);
      if (out.pane && !hadPane && SIZE !== was) draw(null);   // the pane appeared and the view area changed: drawn for the area it has now
    }
  }
  function say(line) { if (line === STATUS) return; STATUS = line; set('status', esc(statusLine())); }
  function notice(line) { if (NOTICES.indexOf(line) >= 0) return; NOTICES.push(line); set('status', esc(statusLine())); }
  function confirm(line) { CONFIRM = String(line || ''); set('status', esc(statusLine())); }
  function unconfirm() { if (CONFIRM) confirm(''); }
  function statusLine() { return STATUS || [CONFIRM].concat(NOTICES).filter(Boolean).join(' '); }   // a failing read first; then what a button did; what the record holds that cannot be read

  /* ---------- the reads ---------- */
  /* Every address is relative (api/record, not /api/record): the page is served at the root of the web UI's forward
     and at the root of the service's own port, and a relative address reaches the reads in both, as it would under
     any folder the page were served from. */
  function ask(addr, once) {   // resolves with the answer; rejects with {line, stop}. once: a view's read, not asked again by itself
    var noAnswer = once ? SAID.noAnswerOnce : SAID.noAnswer;
    return fetch(addr, { cache: 'no-store' }).then(function (r) {
      if (r.status === 200) return r.json().catch(function () { throw { line: (once ? SAID.ownOnce : SAID.own) + 'the answer to ' + addr + ' is not JSON.' }; });
      if (r.status === 401) throw { line: SAID.signedOut };   // the web UI's forward: its session ended (plain text)
      if (r.status === 502 || r.status === 503) throw { line: noAnswer };   // the forward reaches no service, or the service is ending
      return r.text().then(function (t) {
        var sentence = ''; try { sentence = JSON.parse(t).error || ''; } catch (e) { sentence = ''; }
        if (r.status === 400 && addr.indexOf('api/changes') === 0) throw { line: SAID.lost, stop: true };   // a point this service did not give: a record replaced under the page
        throw { line: 'The tracking service answered with an error (' + r.status + ')' + (sentence ? ': ' + sentence : '.') + (once ? '' : ' This page keeps asking.') };
      });
    }, function () { throw { line: noAnswer }; });   // no answer at all: the service is not there (opened straight from it)
  }
  /* One look at a time: LOOKING while one is asked; AGAIN, a look wanted at once (a served call) while one is under way,
     made as soon as it is answered; TIMER, the next look's wait; STOPPED, the page cannot follow the record any more. */
  var LOOKING = false, AGAIN = false, TIMER = 0, STOPPED = false;
  function look() {
    var first = !DB.loaded();
    LOOKING = true;
    ask(first ? 'api/record' : 'api/changes?since=' + encodeURIComponent(DB.point())).then(function (answer) {
      var changed = first ? (DB.load(answer), null) : DB.fold(answer);
      say('');
      if (first || changed) draw(changed);
      LOOKING = false; next();
    }).catch(function (e) {
      if (!e || !e.line) { if (typeof console !== 'undefined') console.error(e); e = { line: SAID.own + String(e && e.message || e) }; }
      say(e.line);
      LOOKING = false;
      if (e.stop) STOPPED = true; else next();
    });
  }
  /* A look that comes due while the page is hidden (another browser tab in front, a minimised window) is not made: it waits, and
     is made at once when the page is shown again. */
  var WAITING = false;
  function next() {
    if (AGAIN) { AGAIN = false; look(); return; }
    TIMER = window.setTimeout(function () { TIMER = 0; if (document.hidden) WAITING = true; else look(); }, LOOK_MS);
  }
  function shown() { if (!document.hidden && WAITING) { WAITING = false; look(); } }
  /* the record read again at once (a button's call was served): the look under way is followed by another, or the
     waiting one is made now */
  function soon() {
    if (STOPPED || !DB.loaded()) return;
    if (LOOKING) { AGAIN = true; return; }
    if (TIMER) { window.clearTimeout(TIMER); TIMER = 0; }
    WAITING = false; look();
  }

  /* ---------- a button's words, sent ---------- */
  var CALL = 'call';   // the service's address for a call, relative as every address of the page
  function send(words) {
    function fail(line) { throw { line: line }; }
    return fetch(CALL, { method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ words: words }) }).then(function (r) {
      if (r.status === 200) {
        return r.json().then(function (a) {
          if (!a || typeof a.exit !== 'number' || typeof a.text !== 'string') fail(SAID.ownOnce + 'the answer to the call is not the service\'s.');
          soon();
          return { exit: a.exit, text: a.text };
        }, function () { fail(SAID.ownOnce + 'the answer to the call is not JSON.'); });
      }
      if (r.status === 401) fail(SAID.signedOutSend);   // the web UI's forward: its session ended (plain text)
      if (r.status === 502 || r.status === 503) fail(SAID.noAnswerSend);   // the forward reaches no service, or the service is ending
      return r.text().then(function (t) {
        var sentence = ''; try { var j = JSON.parse(t); sentence = j.text || j.error || ''; } catch (e) { sentence = ''; }
        fail('The tracking service answered with an error (' + r.status + ')' + (sentence ? ': ' + sentence : '.') + ' Nothing was done.');
      });
    }, function () { fail(SAID.noAnswerSend); });   // no answer at all
  }

  /* ---------- the browser ---------- */
  function closest(el, attr) { while (el && el.getAttribute) { if (el.getAttribute(attr) !== null) return el; el = el.parentNode; } return null; }
  function inside(el, id) { for (; el; el = el.parentNode) if (el.id === id) return true; return false; }
  /* the elements the browser activates by itself: a keyboard handler of the page must leave them alone, or an Enter
     or a Space would act twice */
  var NATIVE = { A: 1, BUTTON: 1, INPUT: 1, SELECT: 1, TEXTAREA: 1, OPTION: 1, SUMMARY: 1 };
  /* the regions whose elements with data-a reach the view's act */
  function inRegion(el) { return inside(el, 'view') || inside(el, 'side') || inside(el, 'pane') || inside(el, 'box'); }
  /* a text input with the focus keeps its own Escape (a search box clears) */
  var TEXT_INPUTS = { text: 1, search: 1, email: 1, url: 1, tel: 1, password: 1, number: 1 };
  function typing(el) {
    var t = el && el.tagName ? String(el.tagName).toUpperCase() : '';
    return t === 'TEXTAREA' || (t === 'INPUT' && !!TEXT_INPUTS[String((el.getAttribute && el.getAttribute('type')) || 'text').toLowerCase()]) || !!(el && el.isContentEditable);
  }
  function escaped(ev) {
    var v = VIEWS[route().view];
    if (typing(ev.target) || !v || !v.act || !DB.loaded()) return;
    if (v.act('esc', '', null)) { ev.preventDefault(); draw(null); }
  }
  function keyed(ev) {
    if (ev.key === 'Escape') { escaped(ev); return; }
    if (ev.key !== 'Enter' && ev.key !== ' ') return;
    var el = ev.target, v = VIEWS[route().view];
    if (!el || !el.getAttribute || el.getAttribute('data-a') === null || el.getAttribute('role') !== 'button' || NATIVE[String(el.tagName).toUpperCase()]) return;
    if (!v || !v.act || !DB.loaded() || !inRegion(el)) return;
    ev.preventDefault();   // Space would scroll the view
    unconfirm();
    var a = el.getAttribute('data-a'), x = el.getAttribute('data-x') || '';
    if (v.act(a, x, el)) { draw(null); refocus(a, x); }
  }
  /* drawn again, the element the key acted on is a new one: the focus goes to it, so that Tab goes on from there */
  function refocus(a, x) {
    var els = document.querySelectorAll ? document.querySelectorAll('[role="button"][data-a]') : [];
    for (var i = 0; i < els.length; i++) if (els[i].getAttribute('data-a') === a && (els[i].getAttribute('data-x') || '') === x) { els[i].focus(); return; }
  }
  function boot() {
    $('app').innerHTML = skeleton();
    if (!address() && home()) location.replace('#' + home());   // the page opens on the first tab; the replaced address leaves no history entry
    window.addEventListener('hashchange', function () { CONFIRM = ''; draw(null); });
    window.addEventListener('resize', function () {   // a view whose drawing depends on its area is drawn again for the area it has now
      fitPath();
      var v = VIEWS[route().view];
      if (v && v.after && DB.loaded() && viewSize() !== SIZE) draw(null);
    });
    document.addEventListener('visibilitychange', shown);
    var PRESSED = null, RELEASED = null;   // where the latest press started and ended: the dimmed page closes the box only when it was pressed and released itself
    document.addEventListener('pointerdown', function (ev) { PRESSED = ev.target; RELEASED = null; }, true);
    document.addEventListener('pointerup', function (ev) { RELEASED = ev.target; }, true);
    document.addEventListener('click', function (ev) {
      var el = closest(ev.target, 'data-a'), v = VIEWS[route().view];
      if (!el || !v || !v.act || !DB.loaded() || !inRegion(el)) return;
      if (el.getAttribute('data-self') !== null && (ev.target !== el || PRESSED !== el || RELEASED !== el)) return;   // the dimmed page closes the box; a click inside the box, or one pressed or released inside it (the browser gives such a click to the dimmed page, which holds both), does not
      if (el.tagName === 'A' || el.tagName === 'BUTTON') ev.preventDefault();
      unconfirm();
      if (v.act(el.getAttribute('data-a'), el.getAttribute('data-x') || '', el)) draw(null);
    });
    document.addEventListener('keydown', keyed);
    draw(null);
    look();
  }
  document.addEventListener('DOMContentLoaded', boot);

  function askFor(addr) { return ask(addr, true).then(function (answer) { say(''); return answer; }, function (e) { say(e.line); throw e; }); }

  return { view: view, draw: function () { draw(null); }, ask: askFor, notice: notice, route: route, LOOK_MS: LOOK_MS,
    send: send, confirm: confirm };
})();
