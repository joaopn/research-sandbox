/* record.js: a session's or a helper's record, read and drawn (RECORD), for the Sessions tab (a record is a page of its
   own there), the one place a chat is read.

   Reading: a record is asked for from the tracking service (api/session/<id>) when it is opened (once its worker is
   done, and its row is as it was when the record was read, the answer read before is shown again), and again while it
   is open, whenever its worker's row changed in its state, last message, end or file and the worker is not done or was
   not when the record was asked for. The answers are kept here, one per worker, for both places: a record read for one
   is not read again for the other. A read that fails says why, with "Read it again". An offline copy of the page
   (SHELL.offline(), see shell.js) holds no record of a chat: nothing is asked, and the place says so in one line.

   Drawing: a head (in the tab: what it was asked; for a helper, the session that started it; the runtime; when it ran;
   its state; for a session its Open session button (SHELL.openButton, the action s-open, which the Sessions tab's act
   hands to SHELL.openSession) and the button that copies the command resuming it, or the sentence why there is none;
   in the box, whose own header names the helper: the runtime, when it ran and its state), the four checkboxes "Tool output",
   "Thinking", "Runtime entries" and "Bash commands", all off at first, each with how many entries it would show (for
   "Bash commands", the shell calls); then the entries in order: what the user (for a helper: its session) said, what the
   agent said (a long text folded), each tool call on one line that opens to its input, a helper where the session
   started it (a link to its record in the Sessions tab), and, when their checkbox is on, what a tool returned, the
   thinking and the runtime's entries, in a quieter style.

   While "Bash commands" is off, each run of shell calls (a call whose tool is bash, as pi names it, or Bash, as Claude
   Code does) is one quiet line "bash (n)", n the shell calls in it. A run starts at a shell call and goes on over every
   following shell call, tool output, and entry its own checkbox hides at the moment; it ends before the first other
   entry that is shown (what was said, another tool's call, a helper, a thinking or runtime entry whose checkbox is
   on). The outputs in a run stay folded into its line even with "Tool output" on: no output shows without its command.
   The line carries the run's first and last entry (data-i, data-last). While "Bash commands" is on, every entry is
   drawn as above.

   A place is the tab ('sessions') or a box ('box'; the Graph's box of a helper's full chat was its only user, and is
   gone: the Sessions tab is where every chat is read). Each place has its own checkboxes, its own open folds and its own
   entry kept in place: the same record open in the tab and in the box share none of them. A place's fold keys and the
   values of its actions start with its key ('' for the tab, 'box|' for the box), so that a view tells its actions apart:
   'tog' <key> (a fold), 's-show' <key>out|think|run|bash (a checkbox), 's-retry' <key><id> (read it again). When a checkbox
   changes, the first always-shown entry under the head (a "bash (n)" line among them) stays where it was on the screen
   (the tab's view area scrolls; in the box, its own scroller); a shell call now folded into a run is kept in place by
   its run's line.

   Every text that comes from a record (what was said, a tool's input and output, the runtime's entries) is put in the
   page through CONTENT.esc, as text, its markdown and the page's own syntax drawn where a person or an agent wrote
   (CONTENT.foldText: a link to a piece or a section, a mark, a placed figure; no other link). A handle in what the
   user, the session or the agent said, or in its thinking, is shown as its piece's name, a link to where the piece
   lives with its card on pointing (CONTENT.names with a ui: what the session recorded opens on its page); in a tool's
   call, its input, its output and the runtime's entries it is a quiet chip, and in a call's input, opened, and in the
   runtime's entries the handle stays and the name follows it.

     RECORD.read(id, opened)          ask for the record when the rule above says so (opened: the place just opened it)
     RECORD.html(place, id, session)  the record drawn for a place (session: the session the record is under)
     RECORD.act(place, a, x)          a fold, a checkbox or "Read it again" of that place; true when it changed something
     RECORD.answer(id)                the answer read for a worker, or null
     RECORD.state(place)              the place's state ({copied, uncopied}: the tab's copy button says so)
     RECORD.label(id), ran(w), stateHTML(w), oneLine(t)   what the page calls a worker (a session rebuilt from a
                                                          journal: DB.name), when it ran, its state, a text
                                                          on one line */
var RECORD = (function () {
  'use strict';
  var esc = CONTENT.esc, cut = CONTENT.cut, day = CONTENT.day, hm = CONTENT.hm, names = CONTENT.names, plain = CONTENT.plain;
  var BOXES = [['out', 'Tool output'], ['think', 'Thinking'], ['run', 'Runtime entries'], ['bash', 'Bash commands']];
  var QUIET = { result: 'out', think: 'think', runtime: 'run' };   // the entry kinds a checkbox shows, and its key
  var LINKS = {};   // the ui of a text's names that are links (CONTENT.names): the place a name leads, with its card
  function isShell(e) { return e.kind === 'call' && String(e.tool || '').toLowerCase() === 'bash'; }   // pi's bash, Claude Code's Bash

  /* what a record says in an offline copy of the page, where it would be read: the copy holds the record of the
     research, not the sessions' chats */
  var OFFLINE_CHAT = 'The chat is not in this offline copy: it holds the research record and its reports, not the chats.';
  var REC = {};   // id: {answer, asking, again, failed, facts, done}: one per worker, for every place
  /* the places: key (what their fold keys and action values start with), page (the tab's head, which stays in view and
     scrolls with the view area) or not (the box: the entries in a scroller of their own), region (the shell's element
     the place is drawn in); each with its state */
  function place(key, page, region) { return { key: key, page: page, region: region, ui: { open: {} }, show: { out: false, think: false, run: false, bash: false }, pending: null, copied: '', uncopied: '' }; }
  var PLACES = { sessions: place('', true, 'view'), box: place('box|', false, 'box') };

  /* ---------- the facts of a worker ---------- */
  function label(id) {   // what the page calls a session or a helper: what it was asked (or, rebuilt from a journal, DB.name's kind and dates), else its runtime and start
    var w = DB.worker(id); if (!w) return '';
    if (String(w.brief || '').trim() || DB.rebuilt(id)) return DB.name(id);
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
  function oneLine(t) { return String(t || '').replace(/\s+/g, ' ').trim(); }

  /* ---------- reading ---------- */
  /* what of a worker's row its record depends on: its state, last message, end and file (not the mark of what others
     changed, which moves at each of its rs-track calls) */
  function facts(w) { return w ? JSON.stringify([w.state, w.last_message, w.ended_at, w.data && w.data.file]) : ''; }
  function ask(id) {
    if (SHELL.offline()) return;   // an offline copy holds no chat: html says so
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
  // asked again when the current row moved in what the record depends on and it or the row asked with is not done; on
  // opening, the earlier answer is reused only when the row is done and as it was asked with
  function read(id, opened) {
    var r = REC[id], w = DB.worker(id); if (!w) return;
    var done = w.state === 'done', same = !!r && r.facts === facts(w);
    if (!r || (opened && !(r.answer && done && same)) || (!same && !(done && r.done))) ask(id);
  }

  /* ---------- drawing ---------- */
  function inputText(input) {   // a tool's input as given, as text: each field on its line, a text field as it is
    if (input === null || typeof input !== 'object' || Array.isArray(input)) return JSON.stringify(input, null, 2);
    return Object.keys(input).map(function (k) {
      var v = input[k];
      if (typeof v === 'string') return v.indexOf('\n') >= 0 ? k + ':\n' + v : k + ': ' + v;
      return k + ': ' + JSON.stringify(v, null, 2);
    }).join('\n');
  }
  function entryHTML(P, id, sid, e, i) {
    var helper = !isSession(id), li = function (cls, who, body) { return '<li class="e ' + cls + '" data-i="' + i + '"><div class="who">' + esc(who) + '</div><div class="eb">' + body + '</div></li>'; };
    var k = e.kind, key = id + ':' + i, ek = P.key + 'e' + key, ck = P.key + 'c' + key;   // a long text's fold, a call's
    if (k === 'user') return li('e-user', helper ? 'Session' : 'You', names(CONTENT.foldText(e.text, P.ui, ek, '', { ui: LINKS }), false, LINKS));
    if (k === 'agent') return li('e-agent', helper ? 'Helper' : 'Agent', names(CONTENT.foldText(e.text, P.ui, ek, '', { ui: LINKS }), false, LINKS));
    if (k === 'call') {
      var open = CONTENT.isOpen(P.ui, ck);
      return li('e-call', e.tool || 'Tool', '<button type="button" class="cl" data-a="tog" data-x="' + esc(ck) + '" aria-expanded="' + open + '"><span class="tw" aria-hidden="true">' + (open ? '▾' : '▸') + '</span><code>' + names(esc(oneLine(e.short))) + '</code></button>' + (open ? '<pre class="cin">' + names(esc(inputText(e.input)), true) + '</pre>' : ''));
    }
    if (k === 'result') return li('e-out' + (e.failed ? ' failed' : ''), e.failed ? 'Output, failed' : 'Output', '<pre class="cout">' + (e.text ? names(esc(e.text)) : '<span class="none">nothing</span>') + '</pre>');
    if (k === 'think') return li('e-think', 'Thinking', e.text ? '<p>' + names(esc(e.text), false, LINKS) + '</p>' : '<p class="none">The runtime kept none of its words.</p>');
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
  function boxesHTML(P, a) {   // the checkboxes, each with how many entries it would show
    var n = { out: 0, think: 0, run: 0, bash: 0 };
    a.entries.forEach(function (e) { var q = QUIET[e.kind]; if (q) n[q]++; if (isShell(e)) n.bash++; });
    return '<div class="sbox" role="group" aria-label="Show also">' + BOXES.map(function (b) {
      return '<label class="ck"><input type="checkbox" data-a="s-show" data-x="' + esc(P.key + b[0]) + '"' + (P.show[b[0]] ? ' checked' : '') + '><span class="cl">' + esc(b[1]) + '</span><span class="n">' + n[b[0]] + '</span></label>';
    }).join('') + '</div>';
  }
  function headHTML(P, id, sid, r) {
    var w = DB.worker(id), helper = id !== sid, a = r && r.answer, h;
    if (!P.page) return '<div class="rbh"><div class="sq">' + [esc(DB.runtimeName(id)), esc(ran(w)), stateHTML(w)].join(' · ') + '</div>' + (a && a.entries.length ? boxesHTML(P, a) : '') + '</div>';
    h = '<div class="srh"><h1 title="' + esc(plain(label(id))) + '">' + esc(plain(label(id))) + '</h1>';
    var bits = [];
    if (helper) bits.push('helper (' + esc(DB.kind(id)) + ') started by <a href="#sessions/' + esc(sid) + '">' + esc(cut(plain(label(sid)), 60)) + '</a>');
    else bits.push('session');
    bits.push(esc(DB.runtimeName(id)), esc(ran(w)), stateHTML(w));
    h += '<div class="sq">' + bits.join(' · ') + '</div>';
    var rep = helper ? '' : reportLink(id);   // the report it wrote, beside its Open session (shown while the record is read too)
    if (!helper && !a && rep) h += '<div class="sres">' + rep + '</div>';
    if (!helper && a) {
      var open = rep + SHELL.openButton(id, 's-open');
      if (a.resume) {
        var done = P.copied === id, failed = P.uncopied === id;
        h += '<div class="sres">' + open + '<button type="button" class="act cpy' + (done ? ' done' : '') + '" data-a="s-copy" data-x="' + esc(id) + '" aria-live="polite">' + (done ? 'Copied' : failed ? 'Could not copy: select the command by hand' : 'Copy resume command') + '</button><code class="cmd">' + esc(a.resume) + '</code></div>' +
          '<p class="snote">Run it in the project\'s terminal. It works only while the runtime still has its own file of this session.</p>';
      } else {
        if (open) h += '<div class="sres">' + open + '</div>';
        if (a.no_resume) h += '<p class="snote">' + esc(a.no_resume) + '</p>';
      }
    }
    if (a && a.entries.length) h += boxesHTML(P, a);
    return h + '</div>';
  }
  /* a session's report: a link to the page of the report it wrote last, with its card on pointing ('' when none) */
  function reportLink(id) { var r = PANE.reportOf(id), to = r ? CONTENT.placeOf(r) : ''; return to ? '<a class="srep" href="#' + esc(to) + '" data-peek="' + esc(r) + '">Read its report</a>' : ''; }
  /* the entries as the place's checkboxes show them: each shown entry, and, while "Bash commands" is off, each run of
     shell calls as one "bash (n)" line holding its first and last entry */
  function entriesHTML(P, id, sid, es) {
    var shown = function (e) { var q = QUIET[e.kind]; return !q || P.show[q]; }, h = '', i = 0;
    while (i < es.length) {
      if (P.show.bash || !isShell(es[i])) { if (shown(es[i])) h += entryHTML(P, id, sid, es[i], i); i++; continue; }
      var j = i, n = 0;
      for (; j < es.length; j++) { var e = es[j]; if (isShell(e)) n++; else if (e.kind !== 'result' && shown(e)) break; }
      h += '<li class="e e-bash" data-i="' + i + '" data-last="' + (j - 1) + '"><div class="who"></div><div class="eb"><code>bash (' + n + ')</code></div></li>';
      i = j;
    }
    return h;
  }
  function html(place, id, sid) {
    var P = PLACES[place], r = REC[id];
    var h = (P.page ? '<div class="ses srec">' : '<div class="srec rbox">') + headHTML(P, id, sid, r) + (P.page ? '' : '<div class="cbb" tabindex="-1">'), end = P.page ? '</div>' : '</div></div>';
    if (SHELL.offline()) return h + '<p class="empty">' + esc(OFFLINE_CHAT) + '</p>' + end;
    if (!r || !r.answer) {
      if (r && r.failed) return h + '<p class="empty">' + esc(r.failed) + ' <button type="button" class="act" data-a="s-retry" data-x="' + esc(P.key + id) + '">Read it again</button></p>' + end;
      return h + '<p class="empty">Reading the record…</p>' + end;
    }
    var a = r.answer;
    if (a.unread) h += '<p class="empty">' + esc(a.unread) + '</p>';
    else if (!a.entries.length) h += '<p class="empty">The record holds nothing yet.</p>';
    h += '<ol class="sre">' + entriesHTML(P, id, sid, a.entries) + '</ol>';
    return h + end;
  }

  /* ---------- keeping the entry being read in place when a checkbox changes ---------- */
  function scroller(P, root) { return P.page ? root : root.querySelector('.srec .cbb'); }
  function anchor(P) {   // the first always-shown entry below the head (the box: the top of its scroller), and where it is on the screen
    var root = document.getElementById(P.region), line = root && (P.page ? root.querySelector('.srec .srh') : scroller(P, root)); if (!line) return null;
    var b0 = line.getBoundingClientRect(), top = P.page ? b0.bottom : b0.top, es = root.querySelectorAll('.srec .sre > li.e-user, .srec .sre > li.e-agent, .srec .sre > li.e-call, .srec .sre > li.e-help, .srec .sre > li.e-bash');
    for (var i = 0; i < es.length; i++) { var b = es[i].getBoundingClientRect(); if (b.bottom > top + 4) return { i: es[i].getAttribute('data-i'), y: b.top }; }
    return null;
  }
  function settle(P) {   // onto the anchor's entry, or the "bash (n)" line whose run now holds it
    var p = P.pending; P.pending = null; if (!p) return;
    var root = document.getElementById(P.region), v = root && scroller(P, root), el = root && root.querySelector('.srec .sre > li[data-i="' + p.i + '"]'); if (!v) return;
    if (!el) {
      var k = +p.i, runs = root.querySelectorAll('.srec .sre > li.e-bash');
      for (var i = 0; i < runs.length && !el; i++) if (+runs[i].getAttribute('data-i') <= k && k <= +runs[i].getAttribute('data-last')) el = runs[i];
      if (!el) return;
    }
    v.scrollTop += el.getBoundingClientRect().top - p.y;
  }

  function act(place, a, x) {
    var P = PLACES[place]; x = String(x);
    if (!P || x.indexOf(P.key) !== 0) return false;   // not this place's
    var k = x.slice(P.key.length);
    if (a === 'tog') { P.ui.open[x] = !P.ui.open[x]; return true; }
    if (a === 's-show') { if (!BOXES.some(function (b) { return b[0] === k; })) return false; P.pending = anchor(P); P.show[k] = !P.show[k]; window.setTimeout(function () { settle(P); }, 0); return true; }
    if (a === 's-retry') { if (!DB.worker(k)) return false; ask(k); return true; }
    return false;
  }

  return { read: read, html: html, act: act, answer: function (id) { return REC[id] && REC[id].answer || null; },
    state: function (place) { return PLACES[place]; }, label: label, ran: ran, stateHTML: stateHTML, oneLine: oneLine };
})();
