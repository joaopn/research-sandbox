/* sessions.js: the Sessions tab of the Research page. A list of every session, newest first, but the empty ones
   (DB.empty: a session that ended with nothing said, asked or recorded, as a sign-in leaves; its address shows no
   record either); a click opens a session's whole record, as the tracking service reads it from the runtime's own
   file or from the record it saved (api/session/<id>); a helper the session started opens its own record the same
   way.

   The list: one line per session: what it was asked (the first line of its brief; a session that was asked nothing
   yet is named by its runtime and when it started, one the import rebuilt from a journal by its kind and its dates,
   saying so: RECORD.label), its runtime, when it ran, its state, its last message (two
   lines at most; a longer one unfolds in place), the link to the page of the report it wrote last (reportLink; also
   while the project is stopped) and its Open session button (SHELL.openButton, its press
   SHELL.openSession: the session shown in the project's terminal). The left column filters it by state; none ticked is
   all.
   The filter stays in the left column while a record is open; changing it there shows the list.

   A record: a head that stays in view while the record scrolls (what it was asked; for a helper, the session that
   started it; the runtime; when it ran; its state; for a session the button that copies the command resuming it in
   the project's terminal, or the sentence why there is none, the link to its report's page and its Open session button; the four checkboxes), then
   the entries in order:
   what the user (for a helper: its session) said, what the agent said, each tool call on one line that opens to its
   input, and a helper where the session started it, which leads to the helper's own record. The checkboxes "Tool
   output", "Thinking" and "Runtime entries", all off at first, show those entries too, in a quieter style, each with
   how many it would show; the fourth, "Bash commands", off at first and counting the shell calls, shows each shell
   call on its own line: while it is off, each run of shell calls (with their outputs) is one quiet "bash (n)" line.
   Turning one on or off keeps the entry being read where it was on the screen.

   Addresses: #sessions (the list), #sessions/<session> (its record), #sessions/<session>/<helper> (a helper's): where
   a session's and a helper's name leads from every other view (CONTENT.placeOf). keep() and restore() hand the list's
   filter and its unfolded last messages to the page's history.
   A record is read and drawn by RECORD (record.js), in this tab's place ('sessions'): its checkboxes and folds are
   this tab's own, and the answers it reads are shared with the Graph's box of a helper's full chat. It is asked for
   when it is opened and again while it is open when its worker's row changed (RECORD.read); what is shown is redrawn
   in place, so the place being read and the checkboxes stay as they were.

   Every text that comes from a record is put in the page through CONTENT.esc, as text. A handle (w12, the short name
   the service prints for a piece of work) is shown as the piece's name, in a quiet chip whose title is what the piece
   is: in the entries (RECORD), and in the list's session names and last messages; a title, a record's heading, the
   path's steps and a helper's link to its session show the piece's name as plain text. */
(function () {
  'use strict';
  var esc = CONTENT.esc, names = CONTENT.names, plain = CONTENT.plain;
  /* How long the copy button says "Copied": long enough to read one word, short enough not to linger. */
  var COPIED_MS = 1600;
  /* A last message longer than this many characters gets "Show all" in the list: two lines of the list's last
     column at its narrowest (about 280 px at 1240 px wide, some 45 characters of 13 px text a line) hold about 90;
     a shorter one is whole within the two lines it may take. */
  var LM_FOLD = 90;
  var STATES = ['running', 'waiting', 'done'];

  var UI = { states: [], lm: {} };   // the list's filter and its unfolded last messages; a record's own state is RECORD's ('sessions')
  var SHOWN = '';        // the address last drawn, to ask for a record again when it is opened again

  /* ---------- the facts of a worker (RECORD's) ---------- */
  var label = RECORD.label, ran = RECORD.ran, stateHTML = RECORD.stateHTML, oneLine = RECORD.oneLine;
  function isSession(id) { var w = DB.worker(id); return !!w && w.mode === 'session' && !DB.empty(id); }
  function isHelperOf(h, s) { var w = DB.worker(h); return !!w && w.mode === 'subagent' && w.parent_id === s; }

  /* ---------- the left column: the filter by state ---------- */
  function side() {
    var all = DB.sessions(), n = {};
    all.forEach(function (s) { var st = DB.worker(s).state; n[st] = (n[st] || 0) + 1; });
    var h = '<div class="sside"><div class="sfacet"><h3>State</h3>' + STATES.map(function (v) {
      var on = UI.states.indexOf(v) >= 0;
      return '<label class="ck"><input type="checkbox" data-a="s-state" data-x="' + v + '"' + (on ? ' checked' : '') + '><span class="cl">' + v + '</span><span class="n">' + (n[v] || 0) + '</span></label>';
    }).join('') + '</div>';
    if (UI.states.length) h += '<button type="button" class="act quiet sclr" data-a="s-clear">Clear the filter</button>';
    return h + '</div>';
  }

  /* ---------- the list ---------- */
  function listHTML() {
    var all = DB.sessions(), rows = all.filter(function (s) { return !UI.states.length || UI.states.indexOf(DB.worker(s).state) >= 0; });
    var h = '<div class="ses slist"><div class="scount">' + (rows.length === all.length ? all.length + (all.length === 1 ? ' session' : ' sessions') : rows.length + ' of ' + all.length + ' sessions') + ', newest first</div>';
    if (!all.length) return h + '<p class="empty">No session has run in this project yet. Each Claude Code or pi session started here appears in this list.</p></div>';
    h += '<div class="sl sh" aria-hidden="true"><span>Session</span><span>Runtime</span><span>Ran</span><span>State</span><span>Last message</span><span></span></div>';
    if (!rows.length) return h + '<p class="empty">No session is in this state.</p></div>';
    return h + rows.map(function (s) {
      var w = DB.worker(s), lm = oneLine(w.last_message), open = !!UI.lm[s], long = plain(lm).length > LM_FOLD;   // measured as shown: each handle as its piece's name
      return '<div class="sl' + (w.state === 'running' ? ' running' : '') + '" data-a="s-go" data-x="' + esc(s) + '">' +
        '<span class="snm"><a href="#sessions/' + esc(s) + '" title="' + esc(plain(label(s))) + '">' + names(esc(label(s))) + '</a></span>' +
        '<span class="q">' + esc(DB.runtimeName(s)) + '</span><span class="q">' + esc(ran(w)) + '</span>' + stateHTML(w) +
        '<span class="lm' + (open ? ' open' : '') + '">' + (lm ? '<span class="lmt">' + names(esc(lm)) + '</span>' : '<span class="none">nothing yet</span>') +
        (long ? '<button type="button" class="act quiet" data-a="s-lm" data-x="' + esc(s) + '" aria-expanded="' + open + '">' + (open ? 'Show less' : 'Show all') + '</button>' : '') + '</span>' +
        '<span class="sop">' + reportLink(s) + SHELL.openButton(s, 's-open') + '</span></div>';
    }).join('') + '</div>';
  }

  /* A session's report, beside its Open session: a link to the page of the report it wrote last (PANE.reportOf), with
     its card on pointing; '' when it wrote none. In a row of the list (which opens the session on a click) the link
     acts itself (s-rep <report>). Not a button that changes anything: shown while the project is stopped too. */
  function reportLink(s) {
    var r = PANE.reportOf(s), to = r ? CONTENT.placeOf(r) : '';
    return to ? '<a class="srep" href="#' + esc(to) + '" data-a="s-rep" data-x="' + esc(to) + '" data-peek="' + esc(r) + '">Read its report</a>' : '';
  }

  /* ---------- copying the resume command ---------- */
  function fallback(t) {   // a page without the clipboard API (not a secure context): a hidden text area and the copy command; true when it copied
    var ta = document.createElement('textarea'), ok = false; ta.value = t; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select(); try { ok = document.execCommand('copy') === true; } catch (e) { /* nothing more to try */ } document.body.removeChild(ta);
    return ok;
  }
  function copyText(t, then) {   // then(true) when the clipboard call or the fallback copied, then(false) when neither did
    if (navigator.clipboard && navigator.clipboard.writeText) { navigator.clipboard.writeText(t).then(function () { then(true); }, function () { then(fallback(t)); }); return; }
    then(fallback(t));
  }

  function toList() { if (SHELL.route().parts.length) { location.hash = '#sessions'; return false; } return true; }

  SHELL.view({
    name: 'sessions',
    label: 'Sessions',
    style: 'sessions.css',
    draw: function (route) {
      var s = route.parts[0] || '', h = route.parts[1] || '', steps = [{ label: 'Sessions', href: '#sessions' }];
      var opened = route.address !== SHOWN; SHOWN = route.address;
      if (!s) return { main: listHTML(), side: side(), steps: steps };
      if (!isSession(s) || route.parts.length > 2 || (h && !isHelperOf(h, s))) {
        return { main: '<p class="empty ses">There is no session at this address. <a href="#sessions">All sessions</a></p>', side: side(), steps: steps };
      }
      steps.push({ label: plain(label(s)), href: '#sessions/' + s });
      if (h) steps.push({ label: plain(label(h)), href: '#sessions/' + s + '/' + h });
      var id = h || s;
      RECORD.read(id, opened);
      return { main: RECORD.html('sessions', id, s), side: side(), steps: steps };
    },
    keep: function () { return { states: UI.states.slice(), lm: JSON.parse(JSON.stringify(UI.lm)) }; },
    restore: function (k) { UI.states = k.states.slice(); UI.lm = JSON.parse(JSON.stringify(k.lm)); },
    act: function (a, x, el) {
      if (a === 's-go') { location.hash = '#sessions/' + x; return false; }
      if (a === 's-rep') { location.hash = '#' + x; return false; }   // a session's report, from its row
      // the filter, changed while a record is open, shows the list it filters
      if (a === 's-state') { var i = UI.states.indexOf(x); if (i >= 0) UI.states.splice(i, 1); else UI.states.push(x); return toList(); }
      if (a === 's-clear') { UI.states = []; return toList(); }
      if (a === 's-lm') { UI.lm[x] = !UI.lm[x]; return true; }
      if (a === 's-open') return SHELL.openSession(x);   // the list's or a record's head
      if (a === 'tog' || a === 's-show' || a === 's-retry') return RECORD.act('sessions', a, x);   // a fold, a checkbox, "Read it again"
      if (a === 's-copy') {
        var ans = RECORD.answer(x), P = RECORD.state('sessions'); if (!ans || !ans.resume) return false;
        copyText(ans.resume, function (ok) {   // "Copied" only when it was; otherwise it says so until the next try
          P.copied = ok ? x : ''; P.uncopied = ok ? '' : x; SHELL.draw();
          if (ok) window.setTimeout(function () { if (P.copied === x) { P.copied = ''; SHELL.draw(); } }, COPIED_MS);
        });
        return false;
      }
      return false;
    }
  });
})();
