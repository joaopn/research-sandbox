/* sessions.js: the Sessions tab of the Research page. A list of every session, newest first; a click opens a
   session's whole record, as the tracking service reads it from the runtime's own file or from the record it saved
   (api/session/<id>); a helper the session started opens its own record the same way.

   The list: one line per session: what it was asked (the first line of its brief; a session that was asked nothing
   yet is named by its runtime and when it started), its runtime, when it ran, its state and its last message (two
   lines at most; a longer one unfolds in place). The left column filters it by state; none ticked is all.
   The filter stays in the left column while a record is open; changing it there shows the list.

   A record: a head that stays in view while the record scrolls (what it was asked; for a helper, the session that
   started it; the runtime; when it ran; its state; for a session the button that copies the command resuming it in
   the project's terminal, or the sentence why there is none; the three checkboxes), then the entries in order:
   what the user (for a helper: its session) said, what the agent said, each tool call on one line that opens to its
   input, and a helper where the session started it, which leads to the helper's own record. The checkboxes "Tool
   output", "Thinking" and "Runtime entries", all off at first, show those entries too, in a quieter style, each with
   how many it would show; turning one on or off keeps the entry being read where it was on the screen.

   Addresses: #sessions (the list), #sessions/<session> (its record), #sessions/<session>/<helper> (a helper's).
   A record is asked for when it is opened (once its worker is done, and its row is as it was when the record was
   read, the answer read before is shown again), and again while it is open, whenever its worker's row changed in its
   state, last message, end or file and the worker is not done or was not when the record was asked for;
   what is shown is redrawn in place, so the place being read and the checkboxes stay as they were.

   Every text that comes from a record (what was said, a tool's input and output, the runtime's entries) is put in
   the page through CONTENT.esc, as text: a link in it is not made a link, markup in it is not markup.

   A handle (w12, the short name the service prints for a piece of work) in an entry is shown as the piece's name, in
   a quiet chip whose title is what the piece is (its kind: note, question, project, source...): in what the user
   and the agent said, in a tool call's line, in a tool's output, in the thinking and in a helper's entry (what it
   was asked, its last message). In a call's input, opened, and
   in the runtime's entries, which are shown as they were written so that a copy of them is exact, the handle stays
   and the name follows it, left out of a copy. A handle that names no piece of the record stays as written.
   Outside the entries the list's session names and last messages show the chip too; a title, a record's heading, the
   path's steps and a helper's link to its session show the piece's name as plain text. */
(function () {
  'use strict';
  var esc = CONTENT.esc, cut = CONTENT.cut, day = CONTENT.day, hm = CONTENT.hm;
  /* How long the copy button says "Copied": long enough to read one word, short enough not to linger. */
  var COPIED_MS = 1600;
  /* A last message longer than this many characters gets "Show all" in the list: two lines of the list's last
     column at its narrowest (about 280 px at 1240 px wide, some 45 characters of 13 px text a line) hold about 90;
     a shorter one is whole within the two lines it may take. */
  var LM_FOLD = 90;
  var STATES = ['running', 'waiting', 'done'];
  var BOXES = [['out', 'Tool output'], ['think', 'Thinking'], ['run', 'Runtime entries']];
  var QUIET = { result: 'out', think: 'think', runtime: 'run' };   // the entry kinds a checkbox shows, and its key

  var UI = { states: [], show: { out: false, think: false, run: false }, open: {}, lm: {}, copied: '', uncopied: '' };
  var REC = {};          // id: {answer, asking, failed}
  var SHOWN = '';        // the address last drawn, to ask for a record again when it is opened again
  var PENDING = null;    // the entry being read when a checkbox changed, and where it was on the screen

  /* ---------- the facts of a worker ---------- */
  function label(id) {   // what the page calls a session or a helper: what it was asked, else its runtime and start
    var w = DB.worker(id); if (!w) return '';
    if (String(w.brief || '').trim()) return DB.name(id);
    return (DB.runtimeName(id) || 'A') + ' ' + (w.mode === 'session' ? 'session' : 'helper') + ', started ' + day(w.started_at) + ' ' + hm(w.started_at);
  }
  function ran(w) {   // when it ran: its start, and its end when it has one, in the browser's time
    var a = w.started_at, b = w.ended_at;
    if (!a) return '';
    if (!b) return 'from ' + day(a) + ', ' + hm(a);
    return day(a) + ', ' + hm(a) + ' – ' + (day(b) === day(a) ? '' : day(b) + ', ') + hm(b);
  }
  function stateHTML(w) { return '<span class="st st-' + esc(w.state) + '">' + esc(w.state) + '</span>'; }
  function isSession(id) { var w = DB.worker(id); return !!w && w.mode === 'session'; }
  function isHelperOf(h, s) { var w = DB.worker(h); return !!w && w.mode === 'subagent' && w.parent_id === s; }
  function oneLine(t) { return String(t || '').replace(/\s+/g, ' ').trim(); }

  /* ---------- handles in a record's texts ---------- */
  /* A handle is "w" and digits standing as a word of its own, so that a file name or a path holding such a word is
     left as it is: not after a letter, a digit, "_", "-", ".", "/" or "\" (how2, my-w2, ./w2, /tmp/w2), and not
     before a letter, a digit, "_", "/" or "\", nor before a "." or "-" that a letter, a digit or "_" follows (w2x,
     w2/, w2.txt, w2-old.csv); a "w2." that ends a sentence is a handle. */
  var HANDLE = /(?<![\p{L}\p{N}_.\/\\-])w[0-9]+(?![\p{L}\p{N}_\/\\]|[.-][\p{L}\p{N}_])/gu;
  /* names(html, keep): html is escaped text, with tags of the page's own; the handles in its text (never inside a
     tag) become their pieces' names, or, keep on, stay and have the name after them. Escaping turns only & < > " '
     into entities, and a handle may stand beside each of them alike, so reading the escaped text finds the same
     handles as reading the text. */
  function names(html, keep) {
    return html.split(/(<[^>]*>)/).map(function (part, i) {
      if (i % 2) return part;
      return part.replace(HANDLE, function (h) {
        var p = DB.byHandle(h); if (!p) return h;
        var chip = '<span class="ref' + (keep ? ' after' : '') + '" title="' + esc(p.kind || p.type) + '">' + esc(p.name) + '</span>';
        return keep ? h + chip : chip;
      });
    }).join('');
  }
  /* plain(text): the same replacement as text, no markup: each handle that names a piece becomes the piece's name. For
     what cannot hold a chip: a title, the record's heading, a step of the path, the link to a helper's session. */
  function plain(t) {
    return String(t || '').replace(HANDLE, function (h) { var p = DB.byHandle(h); return p ? p.name : h; });
  }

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
    h += '<div class="sl sh" aria-hidden="true"><span>Session</span><span>Runtime</span><span>Ran</span><span>State</span><span>Last message</span></div>';
    if (!rows.length) return h + '<p class="empty">No session is in this state.</p></div>';
    return h + rows.map(function (s) {
      var w = DB.worker(s), lm = oneLine(w.last_message), open = !!UI.lm[s], long = plain(lm).length > LM_FOLD;   // measured as shown: each handle as its piece's name
      return '<div class="sl' + (w.state === 'running' ? ' running' : '') + '" data-a="s-go" data-x="' + esc(s) + '">' +
        '<span class="snm"><a href="#sessions/' + esc(s) + '" title="' + esc(plain(label(s))) + '">' + names(esc(label(s))) + '</a></span>' +
        '<span class="q">' + esc(DB.runtimeName(s)) + '</span><span class="q">' + esc(ran(w)) + '</span>' + stateHTML(w) +
        '<span class="lm' + (open ? ' open' : '') + '">' + (lm ? '<span class="lmt">' + names(esc(lm)) + '</span>' : '<span class="none">nothing yet</span>') +
        (long ? '<button type="button" class="act quiet" data-a="s-lm" data-x="' + esc(s) + '" aria-expanded="' + open + '">' + (open ? 'Show less' : 'Show all') + '</button>' : '') + '</span></div>';
    }).join('') + '</div>';
  }

  /* ---------- a record ---------- */
  /* what of a worker's row its record depends on: its state, last message, end and file (not the mark of what others
     changed, which moves at each of its rs-track calls) */
  function facts(w) { return w ? JSON.stringify([w.state, w.last_message, w.ended_at, w.data && w.data.file]) : ''; }
  function ask(id) {
    var r = REC[id] || (REC[id] = {});
    if (r.asking) { r.again = true; return; }   // a change seen while an answer is on its way: ask once more after it
    r.asking = true; r.again = false; r.facts = facts(DB.worker(id)); r.done = DB.worker(id).state === 'done';   // the row as it was asked for
    SHELL.ask('api/session/' + encodeURIComponent(id)).then(function (answer) {
      r.asking = false; r.answer = answer; r.failed = '';
      if (r.again) ask(id);
      SHELL.draw();
    }, function (e) {
      r.asking = false; r.failed = (e && e.line) || 'The record could not be read.'; SHELL.draw();
    });
  }
  function inputText(input) {   // a tool's input as given, as text: each field on its line, a text field as it is
    if (input === null || typeof input !== 'object' || Array.isArray(input)) return JSON.stringify(input, null, 2);
    return Object.keys(input).map(function (k) {
      var v = input[k];
      if (typeof v === 'string') return v.indexOf('\n') >= 0 ? k + ':\n' + v : k + ': ' + v;
      return k + ': ' + JSON.stringify(v, null, 2);
    }).join('\n');
  }
  function entryHTML(id, sid, e, i) {
    var helper = !isSession(id), li = function (cls, who, body) { return '<li class="e ' + cls + '" data-i="' + i + '"><div class="who">' + esc(who) + '</div><div class="eb">' + body + '</div></li>'; };
    var k = e.kind, key = id + ':' + i;
    if (k === 'user') return li('e-user', helper ? 'Session' : 'You', names(CONTENT.foldText(e.text, UI, 'e' + key)));
    if (k === 'agent') return li('e-agent', helper ? 'Helper' : 'Agent', names(CONTENT.foldText(e.text, UI, 'e' + key)));
    if (k === 'call') {
      var open = CONTENT.isOpen(UI, 'c' + key);
      return li('e-call', e.tool || 'Tool', '<button type="button" class="cl" data-a="tog" data-x="c' + esc(key) + '" aria-expanded="' + open + '"><span class="tw" aria-hidden="true">' + (open ? '▾' : '▸') + '</span><code>' + names(esc(oneLine(e.short))) + '</code></button>' + (open ? '<pre class="cin">' + names(esc(inputText(e.input)), true) + '</pre>' : ''));
    }
    if (k === 'result') return li('e-out' + (e.failed ? ' failed' : ''), e.failed ? 'Output, failed' : 'Output', '<pre class="cout">' + (e.text ? names(esc(e.text)) : '<span class="none">nothing</span>') + '</pre>');
    if (k === 'think') return li('e-think', 'Thinking', e.text ? '<p>' + names(esc(e.text)) + '</p>' : '<p class="none">The runtime kept none of its words.</p>');
    if (k === 'runtime') return li('e-run', 'Runtime', '<div class="rw">' + esc(e.what) + '</div><pre class="rout">' + names(esc(e.text), true) + '</pre>');
    if (k === 'helper') {
      var hw = DB.worker(e.worker);
      var inner = '<span class="hn"><b>' + names(esc(hw ? label(e.worker) : e.name)) + '</b>' + (hw ? ' <span class="hk">' + esc(DB.kind(e.worker)) + '</span> ' + stateHTML(hw) : '') + '</span>' +
        (hw && hw.last_message ? '<span class="hl">' + names(esc(oneLine(hw.last_message))) + '</span>' : '') +
        (e.placed ? '' : '<span class="hl">Started at a point this record does not show.</span>');
      return li('e-help', 'Helper', '<a class="hc" href="#sessions/' + esc(sid) + '/' + esc(e.worker) + '">' + inner + '</a>');
    }
    return '';
  }
  function headHTML(id, sid, r) {
    var w = DB.worker(id), helper = id !== sid, h = '<div class="srh"><h1 title="' + esc(plain(label(id))) + '">' + esc(plain(label(id))) + '</h1>';
    var bits = [];
    if (helper) bits.push('helper (' + esc(DB.kind(id)) + ') started by <a href="#sessions/' + esc(sid) + '">' + esc(cut(plain(label(sid)), 60)) + '</a>');
    else bits.push('session');
    bits.push(esc(DB.runtimeName(id)), esc(ran(w)), stateHTML(w));
    h += '<div class="sq">' + bits.join(' · ') + '</div>';
    var a = r && r.answer;
    if (!helper && a) {
      if (a.resume) {
        var done = UI.copied === id, failed = UI.uncopied === id;
        h += '<div class="sres"><button type="button" class="act cpy' + (done ? ' done' : '') + '" data-a="s-copy" data-x="' + esc(id) + '" aria-live="polite">' + (done ? 'Copied' : failed ? 'Could not copy: select the command by hand' : 'Copy resume command') + '</button><code class="cmd">' + esc(a.resume) + '</code></div>' +
          '<p class="snote">Run it in the project\'s terminal. It works only while the runtime still has its own file of this session.</p>';
      } else if (a.no_resume) h += '<p class="snote">' + esc(a.no_resume) + '</p>';
    }
    if (a && a.entries.length) {
      var n = { out: 0, think: 0, run: 0 };
      a.entries.forEach(function (e) { var q = QUIET[e.kind]; if (q) n[q]++; });
      h += '<div class="sbox" role="group" aria-label="Show also">' + BOXES.map(function (b) {
        return '<label class="ck"><input type="checkbox" data-a="s-show" data-x="' + b[0] + '"' + (UI.show[b[0]] ? ' checked' : '') + '><span class="cl">' + esc(b[1]) + '</span><span class="n">' + n[b[0]] + '</span></label>';
      }).join('') + '</div>';
    }
    return h + '</div>';
  }
  function recordHTML(id, sid) {
    var r = REC[id], h = '<div class="ses srec">' + headHTML(id, sid, r);
    if (!r || !r.answer) {
      if (r && r.failed) return h + '<p class="empty">' + esc(r.failed) + ' <button type="button" class="act" data-a="s-retry" data-x="' + esc(id) + '">Read it again</button></p></div>';
      return h + '<p class="empty">Reading the record…</p></div>';
    }
    var a = r.answer;
    if (a.unread) h += '<p class="empty">' + esc(a.unread) + '</p>';
    else if (!a.entries.length) h += '<p class="empty">The record holds nothing yet.</p>';
    h += '<ol class="sre">' + a.entries.map(function (e, i) { var q = QUIET[e.kind]; return !q || UI.show[q] ? entryHTML(id, sid, e, i) : ''; }).join('') + '</ol>';
    return h + '</div>';
  }

  /* ---------- keeping the entry being read in place when a checkbox changes ---------- */
  function anchor() {   // the first always-shown entry below the head, and where it is on the screen
    var hd = document.querySelector('.srec .srh'); if (!hd) return null;
    var top = hd.getBoundingClientRect().bottom, es = document.querySelectorAll('.srec .sre > li.e-user, .srec .sre > li.e-agent, .srec .sre > li.e-call, .srec .sre > li.e-help');
    for (var i = 0; i < es.length; i++) { var b = es[i].getBoundingClientRect(); if (b.bottom > top + 4) return { i: es[i].getAttribute('data-i'), y: b.top }; }
    return null;
  }
  function settle() {
    var p = PENDING; PENDING = null; if (!p) return;
    var v = document.getElementById('view'), el = document.querySelector('.srec .sre > li[data-i="' + p.i + '"]'); if (!v || !el) return;
    v.scrollTop += el.getBoundingClientRect().top - p.y;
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
      // asked again when the current row moved in what the record depends on and it or the row asked with is not
      // done; on opening, the earlier answer is reused only when the row is done and as it was asked with
      var id = h || s, r = REC[id], w = DB.worker(id), done = w.state === 'done', same = !!r && r.facts === facts(w);
      if (!r || (opened && !(r.answer && done && same)) || (!same && !(done && r.done))) ask(id);
      return { main: recordHTML(id, s), side: side(), steps: steps };
    },
    act: function (a, x, el) {
      if (a === 's-go') { location.hash = '#sessions/' + x; return false; }
      // the filter, changed while a record is open, shows the list it filters
      if (a === 's-state') { var i = UI.states.indexOf(x); if (i >= 0) UI.states.splice(i, 1); else UI.states.push(x); return toList(); }
      if (a === 's-clear') { UI.states = []; return toList(); }
      if (a === 's-lm') { UI.lm[x] = !UI.lm[x]; return true; }
      if (a === 'tog') { UI.open[x] = !UI.open[x]; return true; }
      if (a === 's-show') { PENDING = anchor(); UI.show[x] = !UI.show[x]; window.setTimeout(settle, 0); return true; }
      if (a === 's-retry') { ask(x); return true; }
      if (a === 's-copy') {
        var r = REC[x]; if (!r || !r.answer || !r.answer.resume) return false;
        copyText(r.answer.resume, function (ok) {   // "Copied" only when it was; otherwise it says so until the next try
          UI.copied = ok ? x : ''; UI.uncopied = ok ? '' : x; SHELL.draw();
          if (ok) window.setTimeout(function () { if (UI.copied === x) { UI.copied = ''; SHELL.draw(); } }, COPIED_MS);
        });
        return false;
      }
      return false;
    }
  });
})();
