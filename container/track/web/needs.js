/* needs.js: "Needs you", "Waiting" and the buttons that change the record (NEEDS).

   The bar's door "Needs you" (#explore/needs) lists, in Explore's pane, the open decisions, oldest first: each its
   name (and a quiet "new" when it was asked after this browser last opened the list), its package, who asked and when,
   and the first sentence of its ask after the ask's first line (where things stand; nothing when the ask is one
   line). Each is a link to its decision's page in the Wiki (CONTENT.go). The door "Waiting" (#explore/waiting) lists
   the sessions that wait, in DB.waiting()'s order (the order they started, oldest first): each with its waiting mark,
   its name (a link to its record in Sessions), its package, the time of its latest event in the record (the record
   keeps no time of a turn's end), its last message, cut with "more" and "less" (the fold's key in the pane's place),
   and its Open session button (SHELL.openButton). Empty: "No session is waiting." Under "Needs you" a decision
   has, below its line (the line itself is a link, which holds no button), the Open session button of the session it is
   for, the one its `recorded` event names: the session that asked it, or, for a decision the service recorded on a
   referee's objection, the session that raised the finding; none when the event names no session. NEEDS.list(door, ui)
   draws either list.

   The buttons, drawn on the Wiki's pages of the pieces they act on (wikipages.js passes this module as ui.needs to the
   parts it shares), each sending the words of the same `rs-track` verb with the piece's handle and nothing of the
   record's texts (SHELL.send), all disabled while any one's request runs:
     Choose (`answer <handle> <n>`, the option's number counted from one) under each option of an open decision
       (choose(id, i), which CONTENT.optionsHTML asks for each option): on the decision's page, and on its package's (or
       the project's) page where that page shows its open decisions. On a decision about a referee's objection, which
       the service carries out when it is answered, the line also says the service's sentence of what was carried out.
     Raise (`raise <handle>`) on a minor finding and Lower (`lower <handle>`) on a major one, never on a withdrawn one:
       on a finding's page either (acts(id, ui)); on a report's bullets Lower and on a question's minor findings Raise
       (level(id, which, true)). After a raise the line says the finding is major now and, when the service's answer
       says its checks started, that it is being checked. A finding without a command to re-run it is refused by the
       service: its sentence shows.
     Close and Drop on an open question (its page, acts(id, ui)): each opens one line to type why, with its confirm
       (enabled only while the line holds more than spaces) and Cancel; the confirm sends `close <handle> --reason <the
       line as typed>`, and `--dropped` for Drop. The line is one word of the words, whatever it holds. A question no
       longer open reads who closed or dropped it, when, and why (its `closed` event).
     Take a backup, at the foot of Explore's filter column (EXPLORE.under): `backup`;
       the line names the copy as the service's answer names it.
     Open session, in the two lists: SHELL.openSession (shell.js), its own press and status line, disabled while it runs.
   The status line then says what was done in the page's own words, or the service's refusal with the handle the page
   sent as the piece's name (SHELL.confirm). press(words, id, done) is that step, for any button; done is the
   sentence, or a function of the service's answer that gives it. While the project is stopped and in an offline copy
   (SHELL.live() false) none of these is drawn, a question's line of why neither, and a press sends nothing; what only
   reads stays (a closed question's who and why).

   Actions (data-a, data-x: ids and numbers only): n-choose <decision>|<n>, n-raise <finding>, n-lower <finding>,
   n-close <question> and n-drop <question> (the line of why opened), n-send <question> (its confirm), n-cancel,
   n-open <session>; the left column's p-backup. A view that draws these buttons hands its n-... actions to
   NEEDS.act, and calls NEEDS.after() after its draw (the line of why keeps the focus). */
var NEEDS = (function () {
  'use strict';
  var C = CONTENT, esc = C.esc, plain = C.plain;
  var EXIT_DONE = 0;          // the service's exit code of a call that was done (service.py EXIT_DONE)
  var DECISION_OPEN = 'open'; // a decision's state while it waits for an answer (the service's DECISION_OPEN)
  /* The words of a button and of the status line are one line each: an option's text or a decision's name is cut at
     60 characters there. At 1280 px a page's button holds about 60 characters of 13 px text; the status line holds two
     such names with its words. The page says each in full above its button. */
  var LINE_CUT = 60;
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
  /* A decision the service asks on a disputed objection of the referee names the referee's check it is about
     (service.py OBJECTION_FIELD); answering it carries the choice out, and the service's answer ends its first line
     with one sentence that says what was carried out, or that nothing was changed and why, after "(version <n>)."
     (service.py v_answer): the line then says it after the page's own sentence. */
  var OBJECTION_FIELD = 'objection', CARRIED_OUT = /\(version \d+\)\.\s+(\S[\s\S]*)$/;
  /* A waiting session's last message in the Waiting list: cut at 150 characters, about two lines of the pane at
     1280 px (the mock's); one at most 20 longer is shown whole, since "more" would unfold a few words only. */
  var LAST_CUT = 150, LAST_SLACK = 20;
  /* the line of why (Close, Drop): its input and its confirm, found by the page's own listeners */
  var REASON_INPUT = 'nrsn', REASON_OK = 'nrsnok';

  /* BUSY: the press whose request runs ({id}: the piece pressed; null: none); SEEN: the list is open (open) and when it
     was opened the time before (prev, the service's time, as the record's); REASON: the line of why open on a question
     ({id, drop, text}; null: none); REFOCUS: the line's input to have the focus after the next draw, with its caret
     ({s, e}; null: none) */
  var BUSY = null, SEEN = { open: false, prev: '' }, REASON = null, REFOCUS = null;

  /* ---------- what the record says about a decision ---------- */
  function isDecision(id) { return !!id && DB.type(id) === 'decision'; }
  function options(id) { var o = DB.data(id).options; return Array.isArray(o) ? o : []; }
  function isOpen(id) { return DB.state(id) === DECISION_OPEN; }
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

  /* ---------- the "new" mark: this browser's memory of when it last opened the list ---------- */
  function opened(isList) {   // the list drawn: on opening, the last opening is read, and this one kept (the shell's guarded storage: without it, no mark)
    if (isList && !SEEN.open) { SEEN.prev = SHELL.stored(storeKey()); if (DB.now()) SHELL.store(storeKey(), DB.now()); }
    SEEN.open = isList;
  }
  /* The list's route entered (#explore/needs, the bar's door, the path's step, Back or Forward): an opening, even while
     the list was the pane's last reading (left for another view, then come back to). Before the shell draws the
     address: a capturing listener of the window's runs first. */
  function entered() { var r = SHELL.route(); if (r.view === 'explore' && r.parts.length === 1 && r.parts[0] === 'needs') SEEN.open = false; }
  if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('hashchange', entered, true);
  function isNew(id) { return !!SEEN.prev && DB.when(id) > SEEN.prev; }
  function newMark(id) { return isNew(id) ? ' <span class="newm" title="' + esc('Asked since you last opened this list, ' + C.when(SEEN.prev)) + '">new</span>' : ''; }

  /* ---------- the lists of the bar's doors ---------- */
  function needsHTML(ui) {
    var ds = DB.openDecisions();
    if (!ds.length) return '<article class="card"><h2>Needs you</h2><p class="quiet">Nothing is waiting for a decision.</p></article>';
    return '<article class="card nds"><h2>Needs you</h2>' + ds.map(function (x) {
      var p = DB.scopeOf(x), a = DB.askedBy(x), s = (DB.rec(x) || {}).session_id, sit = plain(situation(x));
      var inner = '<span class="dn">' + esc(plain(DB.name(x))) + newMark(x) + '</span><span class="nw">' + (p && DB.row(p) ? '<span class="np">' + esc(plain(DB.name(p))) + '</span> · ' : '') +
        (a && DB.row(a) ? esc(C.whoName(a)) + ' asked, ' : 'Asked ') + esc(C.when(DB.when(x))) + '</span>' + (sit ? '<span class="ns">' + esc(sit) + '</span>' : '');
      var open = s ? SHELL.openButton(s, 'n-open') : '';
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
  /* a door's list: 'needs' or 'waiting' */
  function list(door, ui) {
    opened(door === 'needs');
    if (door === 'needs') return '<div class="needs">' + needsHTML(ui) + '</div>';
    return door === 'waiting' ? waitingHTML(ui) : '';
  }

  /* ---------- the buttons ---------- */
  function dis() { return BUSY ? ' disabled' : ''; }
  function button(a, id, label, quiet) {
    return '<button type="button" class="act' + (quiet ? ' quiet' : '') + '" data-a="' + a + '" data-x="' + esc(id) + '" aria-label="' + esc(label + ' “' + plain(DB.name(id)) + '”') + '"' + dis() + '>' + esc(label) + '</button>';
  }
  function quoted(id) { return '“' + C.cut(plain(DB.name(id)), LINE_CUT) + '”'; }
  /* an open decision's Choose under its option i (counted from 0), while the project runs */
  function choose(id, i) {
    var o = options(id)[i];
    if (!o || !isDecision(id) || !isOpen(id) || !SHELL.live() || !DB.handle(id)) return '';
    return '<button type="button" class="pick" data-a="n-choose" data-x="' + esc(id + '|' + (i + 1)) + '"' + dis() + '>Choose “' + esc(C.cut(plain(o.text), LINE_CUT)) + '”</button>';
  }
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
  /* what a piece's page shows under its text: a finding's Raise or Lower, a question's Close and Drop */
  function acts(id, ui) {
    var t = DB.type(id);
    if (t === 'finding') { var b = level(id, '', DB.level(id) === MAJOR); return b ? '<div class="acts">' + b + '</div>' : ''; }
    if (t === 'question') return questionPart(id, ui);
    return '';
  }
  /* the filter column's button (EXPLORE.under) */
  function backupHTML() { return !SHELL.live() ? '' : '<div class="pbk"><button type="button" data-a="p-backup"' + dis() + '>Take a backup</button></div>'; }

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
  function answer(x) {
    var bar = x.lastIndexOf('|'), id = x.slice(0, bar), n = Number(x.slice(bar + 1)), o = options(id)[n - 1];
    if (bar < 0 || !isDecision(id) || !isOpen(id) || !o || n !== Math.floor(n)) return false;
    var h = DB.handle(id); if (!h) return false;
    var said = 'You chose “' + C.cut(plain(o.text), LINE_CUT) + '” for “' + C.cut(plain(DB.name(id)), LINE_CUT) + '”.';
    if (!DB.data(id)[OBJECTION_FIELD]) return press(['answer', h, String(n)], id, said);
    return press(['answer', h, String(n)], id, function (a) {
      var m = CARRIED_OUT.exec(String(a.text).split('\n')[0]);
      return m ? said + ' ' + C.unhandle(m[1], h) : said;
    });
  }

  /* ---------- actions ---------- */
  function act(a, x) {
    if (a === 'n-choose') return answer(x);
    if (a === 'n-raise' || a === 'n-lower') return relevel(a.slice(2), x);
    if (a === 'n-close' || a === 'n-drop') {
      if (!isOpenQuestion(x) || !SHELL.live()) return false;
      REASON = { id: x, drop: a === 'n-drop', text: '' }; REFOCUS = { s: 0, e: 0 };
      return true;
    }
    if (a === 'n-send') return sendReason(x);
    if (a === 'n-open') return SHELL.openSession(x);
    if (a === 'n-cancel') { REASON = null; return true; }
    return false;
  }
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
  /* after the draw of a page with these buttons: the line of why that had the focus (or was just opened) has it, with
     its caret */
  function after() {
    var r = REFOCUS; REFOCUS = null;
    var el = r && typeof document !== 'undefined' && document.getElementById(REASON_INPUT);
    if (!el || document.activeElement === el) return;
    el.focus({ preventScroll: true });
    try { el.setSelectionRange(r.s, r.e); } catch (e) { /* an input that holds no selection keeps its caret at the end */ }
  }

  EXPLORE.under({ html: backupHTML, act: function (a) { return a === 'p-backup' && backup(); } });
  return { list: list, act: act, press: press, level: level, acts: acts, choose: choose, after: after, waitingHTML: waitingHTML };
})();
