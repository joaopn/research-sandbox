/* shell.js: the Research page's frame. The top bar (the product's logo, then the tabs), the thin line under it with
   the path (Home, then where you are, each step a link), the status line, the left column and the area where a view
   draws. It loads the record (api/record), then looks for changes (api/changes) and folds them into DB, and routes
   the addresses inside the page.

   Addresses: #<view>/<part>/<part>..., such as #sessions, #sessions/<session>, #sessions/<session>/<helper>. The
   first part names the view; the rest is the view's. Links between places are plain links (href="#<address>"), so
   a reload follows them. The empty address is the Wiki's main page (HOME_VIEW: the page opens there, on a phone too).
   An address whose first part names no view says there is nothing there, unless it names an alias: a view that is
   gone, whose addresses still lead somewhere. SHELL.alias(name, to) registers one; to(parts) gives the address it
   leads to now (without the #), which replaces it in place (SHELL.replace: no entry of the page's history), so that
   an old link or bookmark (#graph, #timeline, #table) never opens an empty page.

   The page's own history (the tab sits in a frame of another page, where the browser's Back is not the page's): the
   addresses visited in this page load, in a list with a position (HIST, POS), kept in memory only. Each change of
   the address the page did not make itself is a visit: the entries after the position are dropped and the new one is
   added. Back and Forward (two buttons at the left of the bar, before the tabs, disabled when there is nothing to go
   to; and on the line under the bar, before the path, a link "← Back to <where Back leads>", on a phone a ← button
   before the current place's name) move the position and replace the address without adding an entry, and the
   place comes back as it was left: before an entry is left,
   its view's own state is taken (the view's keep(), when it gives one) with where each scrolling region was (the
   view area, the left column, the pane, the columns' area on a narrow page); going back or forward to it hands the
   state to the view's restore(state) before its draw, and puts the regions' scroll back after it, again at each draw
   and each figure that loads until the user scrolls, clicks or types, or SCROLL_SETTLE_MS passed (a figure or a
   session's chat that arrives after the draw makes the region tall enough). A view that turns one address into
   another in place (Explore's #explore/<id>) calls SHELL.replace(address): the entry takes the new address and no
   entry is added. An entry's name in the "Back to" link is the last step of the path its draw gave.

   A view registers itself with one call, from its own script, loaded after this one in index.html:
     SHELL.view({
       name: 'sessions',          // the first part of its addresses, and its tab's key
       label: 'Sessions',         // its tab's word
       style: 'sessions.css',     // (may be left out) a style sheet of this folder the view needs (SHELL.styleSheet)
       side: 'Filters',           // (may be left out) the name of its left column, read by a screen reader (SIDE_LABEL)
       draw: function (route, changed) {
         return { main: '<html of the view area>', side: '<html of the left column, or empty>',
                  steps: [{ label: 'Sessions', href: '#sessions' }, ...] };   // the path after "Home"
       },
       act: function (a, x, el) { ...; return true; },  // (may be left out) true: draw again
       after: function (route) { ... },                  // (may be left out) called after each of its draws
       piece: function (route) { ... },                  // (may be left out) the piece of the record it shows now, or ''
       tab: function (left) { ... },                     // (may be left out) where its tab's link goes, or '' (below)
       keep: function () { ... },                        // (may be left out) its own state as it is now (open folds, filters,
                                                         // what is selected), a copy the page's history holds
       restore: function (state) { ... }                 // (may be left out) that state put back, before a draw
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
   it says nothing)}. tab answers an address (without the #) or '' for the last one. This is how the Wiki's tab, from
   a piece Explore shows from its page, goes to that piece's page.

   At the right of the bar, once the record is read, two doors: "Needs you" with the number of open decisions and
   "Waiting" with the number of sessions that wait, each a link to Explore (#explore/needs, #explore/waiting), whose
   pane lists them (the only pane Explore has). A view's draw may give door: 'needs' or 'waiting', the door marked as the one open. Before them, once the
   record is read, the project's state: "Running" or "Stopped", with its mark, drawn as the doors are but plain text,
   not a button.

   Whether the project runs, and what its service offers. The meta of every read of the record (api/record,
   api/changes) says live (true: the project runs, its tracking service answers; false: the project is stopped and a
   read-only reader answers for it) and api (the read interface's version, service.py READ_API_VERSION). DB keeps the
   latest answer's meta, as it keeps its point; an answer without live is a running project's, one without api a
   service's from before the two (version 0). SHELL.live() is what every place that draws a button sending a verb asks:
   while it is false no such button is drawn (Choose, Raise, Lower, Close and Drop with their line of why, Take a
   backup, Open session) and a press that reaches an act anyway sends nothing. Open session is drawn only by a
   service whose api is at least OPEN_SINCE_API too. An answer that changes either is drawn at once, as changed rows are.

   A button sends the words of a verb to the tracking service with SHELL.send(words): POST call (a relative address),
   the body JSON {"words": [...]} and nothing else, declared application/json; the browser adds the rest (its sign-in
   cookie, where the page comes from). It resolves with the service's answer {exit, text} (a refusal included: the
   service answers it as it answers the terminal) and then reads the record's changes at once, not at the next look; it
   rejects with {line} when the request fails (the sign-in ended, no service answered, an answer that is not the
   service's). What the press did is said with SHELL.confirm(line): one line in the status line (escaped, as every
   line there), kept until the next click or key that acts in the page, or another address. The page writes that line
   itself and never puts a handle in it.

   The columns. The left column's width and the pane's are the page's own variables on #cols (--left, --pane), which
   the grid rules read (shell.css); a border sits between the left column and the view area, and one between the view
   area and the pane while there is one (both stable elements of the frame, never rewritten by a draw but for their
   button). Dragging a border sets its column's width, between the limits below; during the drag only the variable
   moves, and on release the view is drawn again (a drawing fits its new area). Each border's one button hides its
   column (not displayed at all) and shows it again; hiding and showing draw the view again. Whether the pane sits
   beside the view area or under it (the class narrow) is decided here from the widths as they are, at each draw, a
   resize of the page, the release of a drag, a hide and a show; so is whether the view area is as narrow as a narrow
   window's (the class slim, which the Wiki's narrow rule reads). A drag never brings the narrow layout on (below,
   at the limits); a narrower page does. Under the view area the pane's border is a bar between the two, with the
   same button (not dragged there); hidden, the pane leaves the view area its room. The widths set and what is
   hidden are kept in this browser's storage per record (stored, store: the guarded helpers every part of the page
   uses); before the record is read the defaults apply. On a phone (everything stacked) there is no border and nothing kept applies. A view's
   draw that must show the pane (the doors' lists) calls SHELL.showPane().

   The web UI around the page. Framed in the web UI, the page hears what the web UI tells it in a message {rs: "webui",
   v: 1, terminalSettings: null | {cursorBlink, cursorStyle, fontFamily, fontSize, theme, scrollback, copyOnSelect},
   projects: null | {list: [{name, running}], picked: "<name>"}}, accepted only from its direct parent, from an https
   address of the page's own host; anything else is ignored. A projects that is not exactly that shape (picked naming
   one of the list) counts as none. The web UI's Research page offers projects (its lab projects, and the one it
   shows); a project's own Research tab offers no projects. With projects, the right of the bar starts with a dropdown
   of them, each "<name> — Running" or "<name> — Stopped", the picked one chosen; choosing another posts {rs:
   "research", v: 1, act: "pick", project: "<name>"} to the parent at the address it heard from, and the web UI shows
   that project's view in place of this one. The dropdown is rewritten only when what the web UI offers changed, so
   one the user holds open stays open while the rest of the bar is drawn again. terminalSettings is how the user set
   the web UI's terminals up (Settings → Terminal), sent again whenever they change: a value of exactly that shape
   (booleans, strings and finite numbers where they belong, theme a plain object of strings; anything else is not
   used) is written whole into this browser's storage under TERM_SETTINGS_KEY, only when it differs from what is
   there, and the terminal below reads it from there (at its start and at each change). It is the web UI's look, the
   same for every record, so that key is the address's, not the record's. null says the web UI is on a phone: then
   the page offers no terminal.

   The project's terminal. The page shows the project's terminal itself, inside its own frame: under the bar and the
   status line (which keep the page's whole width), in the row of the columns, at its far right after the pane (or
   where the pane would be: hidden, absent, or under the view area), the whole height of that row, with a border
   between the columns and the terminal that a drag moves. The columns go on in the narrower area, laid out for the
   width they have there (pageWidth, below); the bar is laid out for the page's width. The terminal is the web UI's own
   terminal page, served by the web UI on the page's own address (TERM_ADDR), joined to the project's terminal session.
   It is offered when that address answers (asked once, at the start: a page loaded straight from the project's
   service has none), the window is wider than a phone's (PHONE_PAGE) and the web UI did not say it is on a phone.
   Then the bar's right group draws the Terminal button after the web UI's dropdown, before the project's state and
   the doors, once the record is read (when it had the focus it keeps it when drawn again): pressed while the
   terminal is open, and disabled, with TERM_STOPPED as its title, while the project is stopped. A press opens the
   terminal (the cursor goes into it) or closes it. The terminal's frame is made when it opens and removed when it
   closes, which ends this page's connection and never the session; while the project is stopped, or the terminal is
   not offered, the terminal is closed, and what the browser keeps of it is left as it was, so it comes back when it
   can. Whether it is open and its share of the row's width are kept in this browser's storage per record
   (TERM_KEY). After a press of Open session that the service did (below), the page opens the terminal if it is
   closed (never closes it) and puts the cursor in it.

   Open session. Every place that shows a session draws its button with SHELL.openButton(id, a, cls): a real button
   carrying the place's own action (data-a a, data-x the session's id), disabled while any Open session press runs, and
   disabled with the service's sentence as its title when the record says the session cannot be opened (its row's
   can_open false, no_open why); nothing for a worker that is not a session. The place's act calls
   SHELL.openSession(id), which sends `open <the session's id as its runtime names it>` with SHELL.send and says the
   service's answer or refusal (its first line) in the status line, the session's name in place of the id it sent;
   true when it sent. Neither draws nor sends while the project is stopped or its service predates the verb (above).

   An offline copy. The web UI saves a lab project's Research page as one file (⚙ → Project → Save for offline,
   webui/server.py broker_offline_handler): this page's files inlined, and the record as it stood then in an element
   <script type="application/json" id="rs-offline"> (OFFLINE_ID) holding {project, saved_at (UTC), record: the answer
   of api/record, figures: {<sha256>: "data:<type>;base64,…"}}. When that element is there the page is the copy: it
   loads the record from it and never asks the service anything (no api/changes, no look after it, no terminal's
   address, no call, no view's read), and its meta says live false, so every button that would send a verb is left
   out as for a stopped project (above); the Terminal button is never offered. The bar says "Offline copy, saved
   <when>" (in the browser's time) where the project's state stands. A figure is drawn from the copy's figures
   (figureSrc: every place that draws one asks it), the logo from the copy's icon, and a view's style sheet is
   already in the copy (view adds no link). A session's or a helper's chat (api/session/<id>) is not in the copy:
   where it would be read, one line says so (offline). The copy carries a policy that lets it reach nothing outside
   itself, so anything it would still ask for fails rather than leaves the file. */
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
  var VIEWS = {}, ALIASES = {}, ORDER = [], LASTADDR = {}, SHOWN = {}, DRAWN = '', STATUS = '', NOTICES = [], CONFIRM = '';
  /* the view of the empty address, and of the logo and the path's Home: the Wiki's main page, where what waits for the
     user is read (the first tab's when no Wiki is registered) */
  var HOME_VIEW = 'wiki';
  /* the page's own history (see the top of this file) */
  var HIST = [], POS = -1, GOING = '', REPLACING = '', SETTLE = null;
  /* Characters of a place's name in the "Back to" link: with its words it takes about a third of the path's line at
     1280 px, so the path itself keeps the rest. */
  var BACK_CUT = 40;
  /* How long after Back or Forward the page keeps putting a region's scroll back, while what fills it arrives (the
     Wiki's figures, read one by one from the service; a session's chat, read once the record is drawn): a figure of
     a few hundred kilobytes comes in well under a second from the project's own service, a long chat in about one;
     at half (1.5 s) a slow record could land under its place; at ten times (30 s) a late figure would move a page the
     user already reads (a scroll, a click or a key ends it earlier anyway). */
  var SCROLL_SETTLE_MS = 3000;
  /* the regions that scroll on their own, whose place an entry of the history keeps */
  var SCROLLERS = ['view', 'side', 'pane', 'cols'];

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
  var DOORS_VIEW = 'explore', DOORS = [['needs', 'Needs you'], ['waiting', 'Waiting']];
  /* the project's state in the bar: its word, its mark (a dot while it runs, a square once it stopped) and its title */
  var STATE_RUNNING = { cls: 'run', word: 'Running', title: 'The project runs: what you press here is done by its tracking service.',
    svg: '<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><circle cx="6" cy="6" r="3.5" fill="currentColor"/></svg>' };
  var STATE_STOPPED = { cls: 'stop', word: 'Stopped', title: 'The project is stopped: this page reads its record and changes nothing.',
    svg: '<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><rect x="2.5" y="2.5" width="7" height="7" rx="1" fill="currentColor"/></svg>' };

  /* ---------- the columns' sizes ----------
     The defaults, as shell.css sets them (--left, --pane on .cols): 208 and 460 px (the mock's), 250 and 620 px on a
     page at least 1700 px wide. They apply while the user has set nothing; a width set wins over both. */
  var LEFT_DEFAULT = 208, PANE_DEFAULT = 460, WIDE_PAGE = 1700, LEFT_WIDE = 250, PANE_WIDE = 620;
  /* shell.css's phone rule: a columns' area at most this wide has everything stacked; there are no borders, and nothing
     kept applies (the bar takes its phone look from the page's own width). A window at most this wide offers no
     terminal. */
  var PHONE_PAGE = 640;
  /* The least width the view area is given beside the pane: set for a row of three top-down boxes of the Graph that
     Explore replaced (3 x 116 and two gaps of 8, a trunk of 14 and margins), and kept: an Outline row with its kind,
     a few words of its name and its badge still fits it, and the columns lay out as before at every width. The pane goes under the view area when
     the view area would get this or less beside it: with the default widths, on a page of at most 208 + 460 + 400 =
     1068 px, as the page did before the widths could be set. */
  var VIEW_MIN = 400;
  /* The smallest width of the left column: set for the old filters' calendar of days (seven columns of two-digit days
     at 12 px, about 18 px each with their gaps) inside the column's padding (8 + 8), and kept: Explore's widest badge
     word ("being checked" with its count) fits it. The smallest width of the pane: a card's row of facts (its 120 px label column, the
     8 px gap and a few words of value beside it) inside the pane's padding. */
  var LEFT_MIN = 160, PANE_MIN = 320;
  /* The largest widths: on a page of 1280 px (the laptop's width the page is drawn for) with the other column at its
     default, a column at its largest would leave the view area exactly its least width (VIEW_MIN): 1280 - 460 - 400 =
     420 for the left column, 1280 - 208 - 400 = 672 for the pane. That is too little (narrow above is "this or
     less"), so on such a page a drag stops before it (drag, below). */
  var LEFT_MAX = 420, PANE_MAX = 672;
  /* The view area's width at or under which a view lays its content out as for a narrow window (the class slim): the
     Wiki's narrow window of 920 px less the left column's 208 px. */
  var VIEW_SLIM = 712;
  /* px: a press on a border that moves less than this is not a drag (the value the Graph's pan had) */
  var BORDER_DRAG = 4;
  /* Where this browser keeps the columns' widths and what is hidden ({left, pane: px or null, hideLeft, hidePane}),
     per record: the key ends with the project scope's id (DB.root()), as the "new" mark's does. */
  var COLS_KEY = 'research-columns';

  /* ---------- the project's terminal (see the top of this file) ---------- */
  /* the web UI's terminal page on the page's own address: relative, as every address of the page */
  var TERM_ADDR = 'rs-terminal/';
  /* where the web UI's terminal settings are written for the terminal page to read (it reads this very key) */
  var TERM_SETTINGS_KEY = 'rs-terminal-settings';
  /* Where this browser keeps the terminal's state ({open, share}: open or closed, and its share of the row's width: the
     row under the bar that holds the columns and the terminal), per record: the key ends with the project scope's id
     (DB.root()), as the columns' does. */
  var TERM_KEY = 'research-terminal';
  /* The terminal's share of the row's width until its border is dragged: half and half, neither side favoured, as
     the web UI's split of the Research tab was. */
  var TERM_SHARE = 0.5;
  /* The terminal's least width: 40 columns (half of the classic 80: a prompt and a line of output still read) at the
     web UI's default font of 13 px, a column about 7.8 px wide (312 px), with the 4 px the terminal page's pad keeps
     around it and the 14 px the terminal keeps for its scroll bar. When the row cannot give both this and the
     columns' least width (pageLeast), the terminal keeps this and the columns lay themselves out in what is left. */
  var TERM_MIN = 330;
  /* the title of the Terminal button while the project is stopped */
  var TERM_STOPPED = 'The project is stopped: its terminal opens when it runs.';

  /* ---------- an offline copy (see the top of this file) ---------- */
  /* the copy's data element: LOCKSTEP with webui/server.py OFFLINE_DATA_ID */
  var OFFLINE_ID = 'rs-offline';
  /* what the copy says in the status line when its data cannot be read (a file cut short or edited) */
  var OFFLINE_BROKEN = 'This offline copy cannot be read: its record is damaged. Save the project for offline reading again.';
  /* what a place that would ask the service says in a copy (a session's chat, any other read) */
  var OFFLINE_NO_READ = 'This is not in the offline copy.';
  /* the bar's state in a copy: its word, its mark (a page's outline) and its title */
  var STATE_OFFLINE = { cls: 'stop off', word: 'Offline copy', title: 'A copy of the research saved for reading offline: it changes nothing, and nothing in it changes.',
    svg: '<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><rect x="2.5" y="1.5" width="7" height="9" rx="1" fill="none" stroke="currentColor" stroke-width="1.3"/></svg>' };
  /* The copy's data, read once when this script runs (the element stands in the head, before every script): null on
     the live page; {project, saved_at, record, figures} in a copy; {broken: true} when the element is there and its
     data is not that shape. */
  var OFFLINE = (function () {
    var e = typeof document !== 'undefined' && document.getElementById ? document.getElementById(OFFLINE_ID) : null, d;
    if (!e) return null;
    try { d = JSON.parse(e.textContent); } catch (x) { return { broken: true }; }
    if (!d || typeof d !== 'object' || !d.record || typeof d.record !== 'object' || !d.record.meta || typeof d.record.meta !== 'object' ||
        !d.figures || typeof d.figures !== 'object') return { broken: true };
    return { project: String(d.project || ''), saved_at: String(d.saved_at || ''), record: d.record, figures: d.figures };
  })();
  function offline() { return OFFLINE !== null; }
  /* The address of a figure (its sha256) for an image element, safe inside an attribute: the read api/figure/<hash>
     on the live page, as every place drew it before; the copy's data address in a copy ('data:,' for a figure the
     copy does not hold: an empty image, never a request). */
  function figureSrc(hash) {
    if (!OFFLINE) return 'api/figure/' + encodeURIComponent(hash);
    var f = OFFLINE.figures && Object.prototype.hasOwnProperty.call(OFFLINE.figures, hash) ? OFFLINE.figures[hash] : '';
    return esc(typeof f === 'string' && f.indexOf('data:') === 0 ? f : 'data:,');
  }
  /* a figure's data address in a copy ('' when it holds none, and on the live page) */
  function figureData(hash) {
    var f = OFFLINE && OFFLINE.figures && Object.prototype.hasOwnProperty.call(OFFLINE.figures, hash) ? OFFLINE.figures[hash] : '';
    return typeof f === 'string' && f.indexOf('data:') === 0 ? f : '';
  }
  /* the logo: the page's own file; in a copy, the copy's icon (its data address) */
  function logoSrc() {
    if (!OFFLINE) return 'logo.svg';
    var l = document.querySelector ? document.querySelector('link[rel="icon"]') : null, h = l ? l.getAttribute('href') || '' : '';
    return h.indexOf('data:') === 0 ? h : 'data:,';
  }

  /* ---------- the views ---------- */
  function view(spec) {
    if (!VIEWS[spec.name]) ORDER.push(spec.name);
    VIEWS[spec.name] = spec;
    if (spec.style) styleSheet(spec.style);
  }
  /* A style sheet of this folder into the page's head, once. A copy holds it already: the web UI finds it in the
     script that asks for it, written as style: '<x>.css' (LOCKSTEP with webui/server.py OFFLINE_VIEW_STYLE), and puts
     it in the copy's head. A view's sheet comes through view(); a part of a view that brings its own (an entry of
     Explore's "Show as") asks here with the same spelling. */
  var SHEETS = {};
  function styleSheet(file) {
    if (!file || SHEETS[file] || typeof document === 'undefined' || OFFLINE) return;
    SHEETS[file] = 1;
    var l = document.createElement('link'); l.rel = 'stylesheet'; l.href = file; document.head.appendChild(l);
  }
  /* an address of a view that is gone, leading to the one that took its place (see the top of this file) */
  function alias(name, to) { ALIASES[name] = to; }
  function home() { return VIEWS[HOME_VIEW] ? HOME_VIEW : ORDER[0] || ''; }

  /* ---------- the address ---------- */
  function address() { return location.hash.replace(/^#/, ''); }
  function route() { var a = address() || home(), p = a.split('/'); return { view: p[0], parts: p.slice(1), address: a }; }

  /* ---------- drawing: a region is rewritten only when its HTML changed, so what is being read keeps its scroll ---------- */
  function $(id) { return document.getElementById(id); }
  function set(id, h) { var e = $(id); if (e && SHOWN[id] !== h) { e.innerHTML = h; SHOWN[id] = h; } return e; }
  /* The page's frame, written once at the start: the bar, the status line, then the row of the columns (crow): the
     columns' area (carea, the width the columns and every view's width rule ask, the terminal left out) holding the
     columns, then the terminal's border and pane, at the row's far right (shown while the terminal is open; its frame
     is made in the pane when it opens), then the box's place. A draw replaces only the insides of the regions, so the
     terminal's frame is never moved (a moved frame loads again). */
  function skeleton() {
    return '<header class="bar" id="bar"><a class="logo" href="#' + esc(home()) + '" title="Home" aria-label="Home"><img src="' + esc(logoSrc()) + '" alt="" width="36" height="36"></a>' +
      '<span class="bnav" role="group" aria-label="This page\u2019s history"><button type="button" class="bnv" id="navback" data-sa="back" title="Back" aria-label="Back" disabled>\u2190</button>' +
      '<button type="button" class="bnv" id="navfwd" data-sa="fwd" title="Forward" aria-label="Forward" disabled>\u2192</button></span>' +
      '<nav class="tabs" id="tabs" aria-label="Views"></nav><div class="bdoors" id="doors"><span class="bsub" id="bpick"></span><span class="bsub" id="bright"></span></div><nav class="path" id="path" aria-label="Where you are"></nav></header>' +
      '<div class="status" id="status" role="status"></div>' +
      '<div class="crow" id="crow"><div class="carea" id="carea">' +
      '<div class="cols" id="cols"><nav class="left" id="side" aria-label="' + SIDE_LABEL + '"></nav><div class="cbord cb-l" id="lbord" data-border="left"></div>' +
      '<main class="mid"><div class="tabview" id="view"></div></main><div class="cbord cb-p" id="pbord" data-border="pane"></div>' +
      '<aside class="pane" id="pane" aria-label="What is selected"></aside></div></div>' +
      '<div class="tbord" id="tbord" hidden></div><div class="term" id="term" hidden></div></div><div id="box"></div>';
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
  /* the path: where Back leads ("← Back to <its name>", while there is an entry before this one), then Home and the
     view's steps. On a phone (shell.css, by the window's width, as the bar's other phone rules) the words "Back to
     <its name>" are not shown, nor the steps before the last: the line is a ← button and the current place's name
     (the class back on the path says there is a Back). */
  function backHTML() {
    if (POS < 1) return '';
    var e = HIST[POS - 1], nm = e.label || e.addr, sh = CONTENT.cut(nm, BACK_CUT);
    return '<a class="pback" href="#' + esc(e.addr) + '" data-sa="back" aria-label="' + esc('Back to ' + nm) + '"' + (sh !== nm ? ' title="' + esc('Back to ' + nm) + '"' : '') + '>' +
      '\u2190<span class="pbw"> Back to ' + esc(sh) + '</span></a>';
  }
  function pathHTML(steps) {
    var st = [{ label: 'Home', href: '#' + home() }].concat(steps || []);
    return backHTML() + st.map(function (s, i) {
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
    if (!v && ALIASES[r.view]) { var to = ALIASES[r.view](r.parts) || home(); if (to !== r.address) { replace(to); return; } }   // drawn once the address is the new one
    if (!DB.loaded()) out = { main: '<p class="empty">Reading the record…</p>', side: '', steps: [] };
    else if (!v) out = { main: '<p class="empty">There is nothing at this address. <a href="#' + esc(home()) + '">Home</a></p>', side: '', steps: [] };
    else { LASTADDR[r.view] = r.address; out = v.draw(r, changed || null); }
    set('tabs', tabsHTML(r));
    termSync();   // the terminal opened or closed with what this draw follows (the record read, the project stopped): before the layout, which measures the columns' area
    DOOR = out.door || ''; drawRight();
    set('status', esc(statusLine()));
    var hadPane = !!SHOWN.pane;
    HASPANE = !!out.pane;
    var moved = layout();   // before the view is laid out: the pane takes its column, or goes under the view area
    var area = set('view', out.main || '');
    set('side', out.side || '');
    var sd = $('side'); if (sd && sd.setAttribute) sd.setAttribute('aria-label', (v && v.side) || SIDE_LABEL);
    set('pane', out.pane || '');
    set('box', out.box ? '<div class="ovl" data-a="closebox" data-self="1">' + out.box + '</div>' : '');
    var cur = HIST[POS], ls = out.steps && out.steps.length ? out.steps[out.steps.length - 1].label : v ? v.label : '';
    if (cur && cur.addr === r.address && ls) cur.label = ls;   // the name "Back to" gives this place, as its path names it now
    navSync();
    var pa = set('path', pathHTML(out.steps)); if (pa && pa.classList) pa.classList.toggle('back', POS >= 1); fitPath();
    if (DRAWN !== r.address) { if (area) area.scrollTop = 0; DRAWN = r.address; }   // another place reads from its top
    var was = SIZE; SIZE = viewSize();
    if (v && v.after && DB.loaded()) {
      v.after(r);
      if (((out.pane && !hadPane) || moved) && SIZE !== was) draw(null);   // the pane appeared, or the columns changed (the doors show a hidden pane), and the view area changed: drawn for the area it has now
    }
    settle();   // after Back or Forward: the regions' scroll put back as the place was left
  }

  /* ---------- the page's own history (see the top of this file) ---------- */
  function navSync() {
    var b = $('navback'), f = $('navfwd');
    if (b) b.disabled = POS < 1;
    if (f) f.disabled = POS < 0 || POS >= HIST.length - 1;
  }
  function scrolls() { var o = {}; SCROLLERS.forEach(function (id) { var e = $(id); o[id] = e ? e.scrollTop : 0; }); return o; }
  /* the entry being left keeps its view's state and the regions' scroll */
  function leave() {
    var e = HIST[POS]; if (!e) return;
    var v = VIEWS[DRAWN.split('/')[0]];
    e.state = v && v.keep && DB.loaded() && DRAWN === e.addr ? v.keep() : null;
    e.scroll = scrolls();
  }
  /* the address changed (hashchange): a visit, unless the page made the change itself (Back, Forward, a replace) */
  function moved() {
    var a = address() || home();
    if (GOING && a === GOING) { GOING = ''; arrive(); return; }
    GOING = '';
    if (REPLACING && a === REPLACING) { REPLACING = ''; if (HIST[POS]) HIST[POS].addr = a; draw(null); return; }
    REPLACING = '';
    if (!HIST[POS] || HIST[POS].addr !== a) {
      leave();
      HIST = HIST.slice(0, POS + 1); HIST.push({ addr: a, label: '', state: null, scroll: null }); POS = HIST.length - 1;
    }
    SETTLE = null;
    draw(null);
  }
  /* Back (-1) or Forward (+1): the position moves, the entry's address replaces the current one (no entry added) */
  function step(by) {
    var to = POS + by; if (to < 0 || to >= HIST.length || GOING) return;   // a press while the last one's address is still changing waits for it
    leave(); POS = to;
    var a = HIST[POS].addr;
    if ((address() || home()) === a) { arrive(); return; }   // the same address (an entry a replace made equal to the one beside it): no change of the address to wait for
    GOING = a; location.replace('#' + a);
  }
  /* an entry arrived at by Back or Forward: its view's state handed back, drawn, and its scroll put back */
  function arrive() {
    var e = HIST[POS], v = VIEWS[e.addr.split('/')[0]];
    CONFIRM = '';
    if (e.state && v && v.restore && DB.loaded()) v.restore(e.state);
    SETTLE = e.scroll ? { scroll: e.scroll, until: Date.now() + SCROLL_SETTLE_MS } : null;
    DRAWN = '';   // the regions start from the top before the scroll is put back
    draw(null);
  }
  function settle() {
    if (!SETTLE) return;
    if (Date.now() > SETTLE.until) { SETTLE = null; return; }
    SCROLLERS.forEach(function (id) { var e = $(id), t = SETTLE.scroll[id]; if (e && typeof t === 'number' && e.scrollTop !== t) e.scrollTop = t; });
  }
  function unsettle() { SETTLE = null; }
  /* a view turns its address into another in place: the entry takes it, none is added */
  function replace(addr) {
    if ((address() || home()) === addr) return;
    REPLACING = addr;
    if (typeof location !== 'undefined' && location.replace) location.replace('#' + addr);
  }

  /* ---------- the columns: widths, borders, hiding (see the top of this file) ---------- */
  var HASPANE = false, PREFS = null, PREFS_FOR = null, DRAG = null, LAID = '';
  /* the browser's storage, guarded: without it (a private window, a sandbox that forbids it, a full store) nothing is
     kept, nothing is read and nothing fails */
  function stored(key) { try { return localStorage.getItem(key) || ''; } catch (e) { return ''; } }
  function store(key, value) { try { localStorage.setItem(key, value); } catch (e) { /* no storage: nothing kept */ } }
  function colsKey() { return COLS_KEY + ':' + DB.root(); }
  function width(v) { return typeof v === 'number' && isFinite(v) ? v : null; }
  /* what this browser keeps for this record; before the record is read, the defaults (kept in memory only) */
  function prefs() {
    var on = DB.loaded() ? colsKey() : '';
    if (PREFS && PREFS_FOR === on) return PREFS;
    var p = null;
    if (on) { try { p = JSON.parse(stored(on) || 'null'); } catch (e) { p = null; } }
    if (!p || typeof p !== 'object') p = {};
    PREFS = { left: width(p.left), pane: width(p.pane), hideLeft: p.hideLeft === true, hidePane: p.hidePane === true }; PREFS_FOR = on;
    return PREFS;
  }
  function keep() { if (PREFS_FOR) store(PREFS_FOR, JSON.stringify(PREFS)); }
  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
  /* The width of the window; of the row under the bar that holds the columns and the terminal (#crow: the page's
     width); and of the columns' area (#carea: the row less the terminal while it is open). The columns' layout reads
     the columns' area, as the @container page rules inside it do (shell.css); before it is laid out, the window's.
     0: not known. */
  function windowWidth() { return typeof window !== 'undefined' && window.innerWidth > 0 ? window.innerWidth : 0; }
  function rowWidth() { var e = $('crow'); return e && e.clientWidth > 0 ? e.clientWidth : windowWidth(); }
  function pageWidth() { var e = $('carea'); return e && e.clientWidth > 0 ? e.clientWidth : windowWidth(); }
  function isPhone() { var w = pageWidth(); return w > 0 && w <= PHONE_PAGE; }
  /* the two widths that apply now: the ones set, clamped again; else the defaults for this page's width */
  function widths() {
    var p = prefs(), wide = pageWidth() >= WIDE_PAGE;
    var w = { left: p.left !== null ? clamp(p.left, LEFT_MIN, LEFT_MAX) : wide ? LEFT_WIDE : LEFT_DEFAULT,
              pane: p.pane !== null ? clamp(p.pane, PANE_MIN, PANE_MAX) : wide ? PANE_WIDE : PANE_DEFAULT };
    if (DRAG && DRAG.on) w[DRAG.which] = DRAG.w;   // a drag under way: the width being dragged (a draw meanwhile keeps it)
    return w;
  }
  /* the state of the columns: which are hidden, whether the pane sits under the view area (hidden, where it would sit
     shown: its border stays the bar under the view area), whether the view area is slim */
  function columns() {
    var p = prefs(), W = pageWidth(), phone = isPhone(), w = widths();
    var hl = !phone && p.hideLeft, hp = !phone && HASPANE && p.hidePane, beside = HASPANE && !hp && !phone;
    var left = hl ? 0 : w.left, narrow = HASPANE && (phone || (W > 0 && W - left - w.pane <= VIEW_MIN));
    var slim = phone || (W > 0 && W - left - (beside && !narrow ? w.pane : 0) <= VIEW_SLIM);
    return { phone: phone, w: w, hl: hl, hp: hp, narrow: narrow, slim: slim };
  }
  function setVar(el, name, v) { var s = el.style; if (!s || !s.setProperty) return; if (v === null) s.removeProperty(name); else s.setProperty(name, v + 'px'); }
  /* a border's one button: it hides its column, or shows it again */
  function borderHTML(which, hidden) {
    var word = (hidden ? 'Show' : 'Hide') + ' the ' + (which === 'left' ? 'left' : 'right') + ' column', glyph = (which === 'left') !== hidden ? '‹' : '›';
    return '<button type="button" class="chide" id="' + which + 'hide" data-sa="hide" data-x="' + which + '" aria-controls="' + (which === 'left' ? 'side' : 'pane') + '" aria-expanded="' + !hidden + '" aria-label="' + word + '" title="' + word + '">' + glyph + '</button>';
  }
  /* the columns laid out as they are now: the classes and the variables of #cols and the borders' buttons; true when
     anything of it changed */
  function layout() {
    var cols = $('cols'); if (!cols) return false;
    var c = columns(), p = prefs(), fe = typeof document !== 'undefined' ? document.activeElement : null, fid = fe && fe.id;
    cols.className = 'cols' + (HASPANE ? ' haspane' : '') + (c.narrow ? ' narrow' : '') + (c.hl ? ' hideleft' : '') + (c.hp ? ' hidepane' : '') + (c.slim ? ' slim' : '') + (DRAG && DRAG.on ? ' dragging' : '');
    var dw = DRAG && DRAG.on ? DRAG.which : '';   // the column being dragged: its width is written, set or not
    var l = c.phone || (p.left === null && dw !== 'left') ? null : c.w.left, r = c.phone || (p.pane === null && dw !== 'pane') ? null : c.w.pane;
    setVar(cols, '--left', l); setVar(cols, '--pane', r);
    set('lbord', borderHTML('left', c.hl)); set('pbord', borderHTML('pane', c.hp));
    if (fid === 'lefthide' || fid === 'panehide') { var b = $(fid); if (b && b !== fe && b.focus) b.focus(); }   // the button pressed, drawn again, keeps the focus
    var now = cols.className + '|' + l + '|' + r, changed = now !== LAID; LAID = now;
    return changed;
  }
  /* hide or show a column; the view drawn again for the area it has then */
  function toggle(which) {
    var p = prefs();
    if (which === 'left') p.hideLeft = !p.hideLeft; else if (which === 'pane') p.hidePane = !p.hidePane; else return;
    keep(); layout(); draw(null);
  }
  /* a view's draw that lists something in the pane shows the pane (the doors' lists); the draw lays the columns out */
  function showPane() { var p = prefs(); if (p.hidePane) { p.hidePane = false; keep(); } }
  /* a drag of a border: a press on it (not on its button), while its column is shown beside the view area */
  function press(ev) {
    if (ev.button !== 0 || DRAG) return;
    var b = closest(ev.target, 'data-border'); if (!b || closest(ev.target, 'data-sa')) return;
    var which = b.getAttribute('data-border'), c = columns();
    if (c.phone || (which === 'left' ? c.hl : !HASPANE || c.hp || c.narrow)) return;
    /* Besides its fixed limits, a drag leaves the view area MORE than its least width beside the pane, as things stand
       at the press: at most the page's width less the other column's width (the pane's also while it is hidden, since
       it comes back beside the view area; 0 for a hidden left column and for a pane under the view area) less VIEW_MIN less 1 px (VIEW_MIN itself is narrow), so a drag never brings the narrow layout on; never
       less than where the drag starts. Without a pane there is nothing to keep: the fixed limits alone. */
    var from = c.w[which], hi = which === 'left' ? LEFT_MAX : PANE_MAX, W = pageWidth();
    var other = which === 'left' ? (HASPANE ? (c.narrow ? 0 : c.w.pane) : null) : (c.hl ? 0 : c.w.left);
    if (other !== null && W > 0) hi = Math.min(hi, Math.max(W - other - VIEW_MIN - 1, from));
    DRAG = { id: ev.pointerId, which: which, el: b, x: ev.clientX, from: from, w: from, hi: hi, on: false };
    if (ev.preventDefault) ev.preventDefault();   // no text selection starts from the border (the browser would cancel the drag for it)
  }
  function drag(ev) {
    if (!DRAG || ev.pointerId !== DRAG.id) return;
    if (!(ev.buttons & 1)) { release(ev); return; }   // the button was let go where the page did not see it
    var dx = ev.clientX - DRAG.x;
    if (!DRAG.on) {
      if (Math.abs(dx) < BORDER_DRAG) return;
      DRAG.on = true; layout();   // the class dragging: the cursor and no text selection while it lasts
      try { DRAG.el.setPointerCapture(ev.pointerId); } catch (e) { /* the drag goes on without capture */ }
    }
    var left = DRAG.which === 'left';
    DRAG.w = clamp(DRAG.from + (left ? dx : -dx), left ? LEFT_MIN : PANE_MIN, DRAG.hi);
    setVar($('cols'), left ? '--left' : '--pane', DRAG.w);   // only the variable moves
  }
  /* the drag ends (the button let go, the browser cancelled it, the capture lost): the width is kept, the columns laid
     out again and the view drawn again */
  function release(ev) {
    if (!DRAG || ev.pointerId !== DRAG.id) return;
    var d = DRAG; DRAG = null;
    if (!d.on) return;
    prefs()[d.which] = d.w; keep(); layout(); draw(null);
  }

  /* ---------- the project's terminal: its pane, its border, whether it is offered (see the top of this file) ---------- */
  /* TERM_FOUND: whether the terminal's address answered (null until it did, or failed); TERM_PHONE: the latest message of
     the web UI said it is on a phone; FRAME: the terminal's frame while it is open, FRAME_READY once it loaded,
     FRAME_FOCUS: the cursor goes into it once it loaded; TERM_W: the width the pane was given; TDRAG: a drag of its
     border under way */
  var TERM_FOUND = null, TERM_PHONE = false, FRAME = null, FRAME_READY = false, FRAME_FOCUS = false, TERM_W = 0, TDRAG = null;
  var TPREFS = null, TPREFS_FOR = null;
  /* whether the terminal's address is there: asked once, at the start; any failure counts as not there */
  function probeTerminal() {
    if (typeof fetch === 'undefined') { TERM_FOUND = false; return; }
    fetch(TERM_ADDR, { cache: 'no-store', credentials: 'same-origin' }).then(function (r) { TERM_FOUND = r.status === 200; termChanged(); },
      function () { TERM_FOUND = false; termChanged(); });
  }
  /* what this browser keeps of the terminal for this record; before the record is read, closed (kept in memory only) */
  function termPrefs() {
    var on = DB.loaded() ? TERM_KEY + ':' + DB.root() : '';
    if (TPREFS && TPREFS_FOR === on) return TPREFS;
    var p = null;
    if (on) { try { p = JSON.parse(stored(on) || 'null'); } catch (e) { p = null; } }
    if (!p || typeof p !== 'object') p = {};
    var s = p.share;
    TPREFS = { open: p.open === true, share: typeof s === 'number' && isFinite(s) && s > 0 && s < 1 ? s : TERM_SHARE }; TPREFS_FOR = on;
    return TPREFS;
  }
  function termKeep() { if (TPREFS_FOR) store(TPREFS_FOR, JSON.stringify(TPREFS)); }
  /* the terminal is offered: its address answered, the window is wider than a phone's, the web UI did not say phone */
  function termOffered() { return TERM_FOUND === true && !TERM_PHONE && windowWidth() > PHONE_PAGE; }
  /* the terminal is open now: offered, the record read, the project running, and kept open */
  function termOpen() { return termOffered() && DB.loaded() && live() && termPrefs().open; }
  /* The columns' least width beside the terminal: more than a phone's (the terminal is never offered on a phone, so
     the columns beside it never stack as on one) and more than VIEW_MIN beside the left column (VIEW_MIN itself is
     narrow, as a drag of a column's border leaves it). Outside a drag the left column is taken as set, else its
     default: columns this narrow are far under WIDE_PAGE, where the wider default starts. withPane (a drag of the
     terminal's border, as things stand at its press): the columns as they are, and the pane too while it sits beside
     the view area, so a drag never brings the narrow layout on; a narrower window, or the terminal opening, may, as a
     narrower page does. */
  function pageLeast(withPane) {
    var p = prefs(), left, pane = 0;
    if (withPane) {
      var c = columns(); left = c.hl ? 0 : c.w.left;
      if (HASPANE && !c.hp && !c.narrow) pane = c.w.pane;
    } else left = p.hideLeft ? 0 : p.left !== null ? clamp(p.left, LEFT_MIN, LEFT_MAX) : LEFT_DEFAULT;
    return Math.max(PHONE_PAGE + 1, left + pane + VIEW_MIN + 1);
  }
  /* the terminal's width now: its share of the row, leaving the columns their least width, never under TERM_MIN */
  function termWidth() { var W = rowWidth(); return Math.round(Math.max(TERM_MIN, Math.min(termPrefs().share * W, W - pageLeast(false)))); }
  /* The terminal's pane as it should be now: its frame made or removed, its width set; true when the pane opened,
     closed or changed width (the columns' area changed: the caller lays the columns out again, unless it is draw
     itself, which lays them out after this). */
  function termSync() {
    var pane = $('term'), bord = $('tbord'); if (!pane || !bord) return false;
    var on = termOpen(), changed = false;
    if (on && !FRAME) {
      var f = document.createElement('iframe');
      f.src = TERM_ADDR; f.title = 'Terminal';
      f.addEventListener('load', function () { if (FRAME !== f) return; FRAME_READY = true; if (FRAME_FOCUS) { FRAME_FOCUS = false; f.focus(); } });
      FRAME = f; FRAME_READY = false; FRAME_FOCUS = false;
      pane.appendChild(f); pane.hidden = false; bord.hidden = false; changed = true;
    } else if (!on && FRAME) {
      if (TDRAG) termDragEnd(null);
      pane.removeChild(FRAME); FRAME = null; FRAME_READY = false; FRAME_FOCUS = false;
      pane.hidden = true; bord.hidden = true; pane.style.removeProperty('width'); TERM_W = 0; changed = true;
    }
    if (on && !TDRAG) { var w = termWidth(); if (w !== TERM_W) { TERM_W = w; pane.style.setProperty('width', w + 'px'); changed = true; } }
    return changed;
  }
  /* the page laid out again for the areas it has now (a window resize, the terminal opened, closed or its border
     released): the columns, the path, and a view whose drawing depends on its area drawn again */
  function relaid() {
    layout(); fitPath();
    var v = VIEWS[route().view];
    if (v && v.after && DB.loaded() && viewSize() !== SIZE) draw(null);
  }
  /* what decides the terminal changed (its address answered, the web UI's message, a press): the pane, the button */
  function termChanged() { var moved = termSync(); drawRight(); if (moved) relaid(); }
  /* the cursor into the terminal: at once once its frame loaded, else when it has */
  function termFocus() { if (!FRAME) return; if (FRAME_READY) FRAME.focus(); else FRAME_FOCUS = true; }
  /* the Terminal button's press: the terminal opens (and takes the cursor) or closes */
  function termToggle() {
    if (!termOffered() || !DB.loaded() || !live()) return;
    var p = termPrefs(); p.open = !p.open; termKeep(); termChanged();
    if (p.open) termFocus();
  }
  /* after Open session: the terminal opens if it is closed, never closes, and takes the cursor */
  function termShow() {
    if (!termOffered() || !DB.loaded() || !live()) return;
    var p = termPrefs(); if (!p.open) { p.open = true; termKeep(); termChanged(); }
    termFocus();
  }
  /* A drag of the terminal's border (pointer capture): it moves only the pane's width, between TERM_MIN and the width
     that leaves the columns their least (pageLeast, with the pane as things stand at the press), never less than where
     the drag starts; the frame takes no pointer meanwhile (the class dragging on the row). On release the share of
     the row is kept and the columns laid out again; a lost capture or a cancel ends it the same way. */
  function termPress(ev) {
    var bord = $('tbord');
    if (ev.button !== 0 || TDRAG || !FRAME || !bord) return;
    var W = rowWidth(), from = TERM_W;
    TDRAG = { id: ev.pointerId, x: ev.clientX, from: from, w: from, W: W, hi: Math.max(W - pageLeast(true), from), el: bord };
    if (ev.preventDefault) ev.preventDefault();   // no text selection starts from the border
    var row = $('crow'); if (row) row.classList.add('dragging');
    bord.addEventListener('pointermove', termMove);
    bord.addEventListener('pointerup', termDragEnd);
    bord.addEventListener('pointercancel', termDragEnd);
    bord.addEventListener('lostpointercapture', termDragEnd);
    document.addEventListener('lostpointercapture', termDocLost);
    try { bord.setPointerCapture(ev.pointerId); } catch (e) { /* the drag goes on without capture */ }
  }
  function termMove(ev) {
    if (!TDRAG || ev.pointerId !== TDRAG.id) return;
    TDRAG.w = Math.round(clamp(TDRAG.from - (ev.clientX - TDRAG.x), TERM_MIN, TDRAG.hi));
    var pane = $('term'); if (pane) pane.style.setProperty('width', TDRAG.w + 'px');
  }
  function termDocLost(ev) { if (TDRAG && ev.pointerId === TDRAG.id) termDragEnd(ev); }
  /* the drag ends (ev null: the terminal closed under it); every listener removed first, then the capture released */
  function termDragEnd(ev) {
    if (!TDRAG || (ev && ev.pointerId !== TDRAG.id)) return;
    var d = TDRAG, bord = d.el;
    bord.removeEventListener('lostpointercapture', termDragEnd);
    document.removeEventListener('lostpointercapture', termDocLost);
    bord.removeEventListener('pointermove', termMove);
    bord.removeEventListener('pointerup', termDragEnd);
    bord.removeEventListener('pointercancel', termDragEnd);
    TDRAG = null;
    try { bord.releasePointerCapture(d.id); } catch (e) { /* not captured */ }
    var row = $('crow'); if (row) row.classList.remove('dragging');
    if (!ev || d.w === d.from || !(d.W > 0)) return;
    var p = termPrefs(); p.share = d.w / d.W; termKeep();
    termSync(); relaid();
  }

  /* ---------- the web UI around the page: its message, and the dropdown it offers ---------- */
  var OFFER = null, DOOR = '';
  /* an address of the page's own host over https, or null */
  function ownHttps(s) {
    var u; try { u = new URL(s); } catch (e) { return null; }
    return u.protocol === 'https:' && u.hostname === location.hostname ? u : null;
  }
  /* the web UI's terminal settings when they are exactly their shape (a copy holding those fields alone), or null */
  function isNumber(v) { return typeof v === 'number' && isFinite(v); }
  function termSettings(t) {
    if (!t || typeof t !== 'object' || Array.isArray(t)) return null;
    if (typeof t.cursorBlink !== 'boolean' || typeof t.cursorStyle !== 'string' || typeof t.fontFamily !== 'string' || !isNumber(t.fontSize) ||
        !isNumber(t.scrollback) || typeof t.copyOnSelect !== 'boolean') return null;
    var th = t.theme, theme = {};
    if (!th || Object.prototype.toString.call(th) !== '[object Object]') return null;
    for (var k in th) {
      if (!Object.prototype.hasOwnProperty.call(th, k)) continue;
      if (typeof th[k] !== 'string') return null;
      theme[k] = th[k];
    }
    return { cursorBlink: t.cursorBlink, cursorStyle: t.cursorStyle, fontFamily: t.fontFamily, fontSize: t.fontSize, theme: theme,
      scrollback: t.scrollback, copyOnSelect: t.copyOnSelect };
  }
  /* written whole, and only when it differs from what is kept: every write reaches the terminal as a change */
  function keepTermSettings(t) { var s = JSON.stringify(t); if (stored(TERM_SETTINGS_KEY) !== s) store(TERM_SETTINGS_KEY, s); }
  /* the web UI's lab projects, {list: [{name, running}], picked}, or null when the offer is not exactly that */
  function projectsOffer(p) {
    if (!p || typeof p !== 'object' || !Array.isArray(p.list) || typeof p.picked !== 'string') return null;
    var list = [], found = false;
    for (var i = 0; i < p.list.length; i++) {
      var e = p.list[i];
      if (!e || typeof e !== 'object' || typeof e.name !== 'string' || typeof e.running !== 'boolean') return null;
      list.push({ name: e.name, running: e.running });
      if (e.name === p.picked) found = true;
    }
    return found ? { list: list, picked: p.picked } : null;
  }
  function heard(ev) {
    if (window.parent === window || ev.source !== window.parent) return;
    if (typeof ev.origin !== 'string' || !ownHttps(ev.origin)) return;
    var d = ev.data; if (!d || typeof d !== 'object' || d.rs !== 'webui' || d.v !== 1) return;
    OFFER = { origin: ev.origin, projects: projectsOffer(d.projects) };
    var t = termSettings(d.terminalSettings); if (t) keepTermSettings(t);
    TERM_PHONE = d.terminalSettings === null;
    termChanged();   // the button and the dropdown drawn again; the terminal closed when the web UI says phone
  }
  var TERMINAL_SVG = '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="1.75" y="2.75" width="12.5" height="10.5" rx="1.5"/><path d="M4.75 6.25l2 1.75-2 1.75M8.5 10h3"/></svg>';
  var PROJECT_JOIN = ' — ';   // between an option's name and its state, as the web UI's own list wrote it
  /* the web UI's dropdown of its lab projects (the Research page's), or '' */
  function projectsHTML() {
    var p = OFFER && OFFER.projects; if (!p) return '';
    return '<select class="bproj" id="projtool" aria-label="Lab project">' + p.list.map(function (e) {
      return '<option value="' + esc(e.name) + '"' + (e.name === p.picked ? ' selected' : '') + '>' + esc(e.name + PROJECT_JOIN + (e.running ? STATE_RUNNING.word : STATE_STOPPED.word)) + '</option>';
    }).join('') + '</select>';
  }
  /* the Terminal button, while the terminal is offered and the record is read; '' otherwise */
  function terminalHTML() {
    if (!termOffered() || !DB.loaded()) return '';
    var open = !!FRAME, run = live();
    return '<button type="button" class="btool' + (open ? ' on' : '') + '" id="termtool" data-sa="terminal" aria-pressed="' + open + '"' + (run ? '' : ' disabled title="' + esc(TERM_STOPPED) + '"') + '>' + TERMINAL_SVG + '<span>Terminal</span></button>';
  }
  /* ---------- whether the project runs, and the read interface's version (see the top of this file) ---------- */
  /* false only when the latest read said so; before any read, and for a read that says nothing, the project runs */
  function live() { return DB.meta().live !== false; }
  /* the read interface's version the latest read said; 0 for a service from before it said one */
  function apiVersion() { var v = DB.meta().api; return typeof v === 'number' && isFinite(v) ? v : 0; }
  /* the project's state in the bar; '' until the record is read */
  function stateHTML() {
    if (!DB.loaded()) return '';
    if (OFFLINE) {   // a copy: when it was saved, shortened in the bar (it gives way on a narrow page: shell.css .off), whole in its title
      return '<span class="cstate ' + STATE_OFFLINE.cls + '" title="' + esc(STATE_OFFLINE.title + savedWords(true)) + '">' + STATE_OFFLINE.svg +
        '<span class="cw">' + esc(STATE_OFFLINE.word + savedWords(false)) + '</span></span>';
    }
    var st = live() ? STATE_RUNNING : STATE_STOPPED;
    return '<span class="cstate ' + st.cls + '" title="' + esc(st.title) + '">' + st.svg + esc(st.word) + '</span>';
  }
  /* when a copy was saved, in the browser's time: ", saved 8 Dec 2026, 14:03", or whole (" Saved Monday 8 December 2026,
     14:03."); '' when it does not say */
  function savedWords(whole) {
    var d = new Date(OFFLINE.saved_at);
    if (isNaN(d.getTime())) return '';
    return whole ? ' Saved ' + CONTENT.dayLong(d) + ' ' + d.getFullYear() + ', ' + CONTENT.hm(d) + '.' : ', saved ' + CONTENT.day(d) + ' ' + d.getFullYear() + ', ' + CONTENT.hm(d);
  }

  /* the bar's right group: the web UI's dropdown, the Terminal button, then the project's state and the doors; one of them that had the focus,
     drawn again, keeps it (a keyboard user pressed Terminal to close it, and the press redraws it). The dropdown has its own place,
     rewritten only when its HTML changed, so a redraw for the state or the doors leaves an open dropdown open */
  function drawRight() {
    var fe = typeof document !== 'undefined' ? document.activeElement : null, fid = fe && fe.id;
    set('bpick', projectsHTML());
    set('bright', terminalHTML() + stateHTML() + doorsHTML(DOOR));
    if (fid === 'termtool' || fid === 'projtool') { var b = $(fid); if (b && b !== fe && b.focus) b.focus({ preventScroll: true }); }
  }
  /* the shell's own buttons (data-sa): a border's, the Terminal */
  function shellAct(a, x) {
    if (a === 'hide') toggle(x);
    else if (a === 'terminal') termToggle();
    else if (a === 'back') step(-1);
    else if (a === 'fwd') step(1);
  }
  /* the dropdown's choice: another of the offered projects is asked of the web UI, which shows its view */
  function pick(name) {
    var p = OFFER && OFFER.projects;
    if (!p || name === p.picked || !p.list.some(function (e) { return e.name === name; })) return;
    window.parent.postMessage({ rs: 'research', v: 1, act: 'pick', project: name }, OFFER.origin);
  }
  function say(line) { if (line === STATUS) return; STATUS = line; set('status', esc(statusLine())); }
  function notice(line) { if (NOTICES.indexOf(line) >= 0) return; NOTICES.push(line); set('status', esc(statusLine())); }
  function confirm(line) { CONFIRM = String(line || ''); set('status', esc(statusLine())); }
  function unconfirm() { if (CONFIRM) confirm(''); }
  function statusLine() { return STATUS || [CONFIRM, importLine()].concat(NOTICES).filter(Boolean).join(' '); }   // a failing read first; then what a button did, how an import stands, what the record holds that cannot be read

  /* ---------- an import of a researcher project's research, while it is not finished ----------
     The reads' meta says import ({state, reason, left, source}) only while one is not finished, from the read
     interface's version IMPORT_SINCE_API on (service.py READ_API_VERSION), and also reports (the past sessions that wait
     for their report) from REPORTS_SINCE_API on; its line stands in the status line, in plain words, and goes with the
     field. */
  var IMPORT_SINCE_API = 2, REPORTS_SINCE_API = 3;
  /* what finishes a pending import: the script the service puts at the workspace's top (service.py IMPORT_SCRIPT), run
     in the project's terminal, where the agent it starts asks the user what it cannot decide */
  var IMPORT_SCRIPT = 'bash finish-import.sh';
  function importLine() {
    var m = DB.meta()['import'];
    if (OFFLINE) return '';   // a copy: what an import waited for then is no task for its reader
    if (apiVersion() < IMPORT_SINCE_API || !m || typeof m !== 'object') return '';
    var from = typeof m.source === 'string' && m.source ? ' from ' + m.source : '';
    var n = importCount(m.left), r = apiVersion() < REPORTS_SINCE_API ? 0 : importCount(m.reports);
    if (m.state === 'failed') return 'Import' + from + ' stopped: ' + String(m.reason || 'it did not say why.');
    if (m.state === 'importing') return 'Importing the research' + from + '.';
    if (m.state !== 'pending') return '';
    var parts = [];   // only what waits; an older service says decisions alone, as before
    if (n || !r) parts.push(n + (n === 1 ? ' decision' : ' decisions'));
    if (r) parts.push(r + (r === 1 ? ' report' : ' reports'));
    return 'Import' + from + ': ' + parts.join(' and ') + (n + r === 1 ? ' waits' : ' wait') + '; run ' + IMPORT_SCRIPT + ' in the project\u2019s terminal.';
  }
  function importCount(v) { return typeof v === 'number' && isFinite(v) && v > 0 ? Math.floor(v) : 0; }

  /* ---------- the reads ---------- */
  /* Every address is relative (api/record, not /api/record): the page is served at the root of the web UI's forward
     and at the root of the service's own port, and a relative address reaches the reads in both, as it would under
     any folder the page were served from. */
  function ask(addr, once) {   // resolves with the answer; rejects with {line, stop}. once: a view's read, not asked again by itself
    if (OFFLINE) return Promise.reject({ line: OFFLINE_NO_READ, stop: true });   // a copy asks nothing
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
    if (OFFLINE) { lookOffline(); return; }
    var first = !DB.loaded();
    LOOKING = true;
    ask(first ? 'api/record' : 'api/changes?since=' + encodeURIComponent(DB.point())).then(function (answer) {
      var was = first ? '' : live() + '/' + apiVersion();   // what the buttons drawn so far follow
      var changed = first ? (DB.load(answer), null) : DB.fold(answer);
      say('');
      set('status', esc(statusLine()));   // the import's line follows every answer's meta
      if (first || changed || live() + '/' + apiVersion() !== was) draw(changed);
      LOOKING = false; next();
    }).catch(function (e) {
      if (!e || !e.line) { if (typeof console !== 'undefined') console.error(e); e = { line: SAID.own + String(e && e.message || e) }; }
      say(e.line);
      LOOKING = false;
      if (e.stop) STOPPED = true; else next();
    });
  }
  /* A copy's one look: its record loaded from the copy, as a stopped project's (live false), and never another look */
  function lookOffline() {
    if (OFFLINE.broken) { say(OFFLINE_BROKEN); STOPPED = true; return; }
    var rec = OFFLINE.record, meta = {};
    for (var k in rec.meta) if (Object.prototype.hasOwnProperty.call(rec.meta, k)) meta[k] = rec.meta[k];
    meta.live = false;
    var answer = {};
    for (k in rec) if (Object.prototype.hasOwnProperty.call(rec, k)) answer[k] = rec[k];
    answer.meta = meta;
    try { DB.load(answer); } catch (e) { if (typeof console !== 'undefined') console.error(e); say(OFFLINE_BROKEN); STOPPED = true; return; }
    STOPPED = true;   // nothing to follow: soon() and the looks stay quiet
    say('');
    draw(null);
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
    if (OFFLINE) return Promise.reject({ line: OFFLINE_NO_READ });   // a copy sends nothing (no button that sends is drawn in one)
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

  /* ---------- Open session (see the top of this file) ---------- */
  var EXIT_DONE = 0;   // the service's exit code of a call that was done (service.py EXIT_DONE)
  /* The read interface's version from which the service has the verb `open` (service.py READ_API_VERSION): a service
     from before it says no version (0) and lacks the verb, so its pages draw no Open session. */
  var OPEN_SINCE_API = 1;
  /* A session's name where a refusal names the session sent: cut as needs.js cuts a name in the status line
     (LINE_CUT, 60 characters: the line holds two such names with its words at 1280 px). */
  var NAME_CUT = 60;
  var OPENING = '';   // the session whose press runs ('' none): every Open session button is disabled meanwhile
  function isSession(id) { var w = DB.worker(id); return !!w && w.mode === 'session' && !!w.runtime_id; }
  /* whether the service that answers can open a session at all: the project runs, and its service has the verb */
  function opens() { return live() && apiVersion() >= OPEN_SINCE_API; }
  function openButton(id, a, cls) {
    if (!opens() || !isSession(id)) return '';
    var w = DB.worker(id), why = w.can_open === false ? String(w.no_open || 'This session cannot be opened.') : '';
    return '<button type="button" class="' + (cls || 'act') + ' opn" data-a="' + esc(a) + '" data-x="' + esc(id) + '"' +
      ' aria-label="' + esc('Open session “' + CONTENT.plain(DB.name(id)) + '”') + '"' + (why ? ' title="' + esc(why) + '"' : '') +
      (why || OPENING ? ' disabled' : '') + '>Open session</button>';
  }
  function openSession(id) {
    if (OPENING || !opens() || !isSession(id) || DB.worker(id).can_open === false) return false;
    var sent = DB.worker(id).runtime_id, name = '“' + CONTENT.cut(CONTENT.plain(DB.name(id)), NAME_CUT) + '”';
    function line(t) { return CONTENT.unhandle(String(t || '').split('\n')[0].split(sent).join(name), ''); }
    function end(t) { OPENING = ''; confirm(t); draw(null); }
    OPENING = id;
    SHELL.send(['open', sent]).then(function (a) {
      end(line(a.text));
      if (a.exit === EXIT_DONE) termShow();
    }, function (e) { end(line(e && e.line ? e.line : String(e))); });
    return true;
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
    if (!address() && home()) location.replace('#' + home());   // the page opens on the Wiki's main page; the replaced address leaves no history entry
    HIST = [{ addr: address() || home(), label: '', state: null, scroll: null }]; POS = 0;   // the page's own history starts here
    window.addEventListener('hashchange', function () { CONFIRM = ''; moved(); });
    ['wheel', 'touchstart', 'keydown', 'pointerdown'].forEach(function (t) { document.addEventListener(t, unsettle, { capture: true, passive: true }); });   // the user reads on: the scroll is theirs
    document.addEventListener('load', function (ev) { if (SETTLE && ev.target && ev.target.tagName === 'IMG') settle(); }, true);   // a figure came in: the place put back again
    window.addEventListener('resize', function () {   // the terminal sized for the row's new width (or closed under a phone's window), then the page laid out for the areas it has now
      termSync(); drawRight(); relaid();
    });
    var tb = $('tbord'); if (tb) tb.addEventListener('pointerdown', termPress);   // the terminal's border: its drag
    window.addEventListener('message', heard);   // the web UI's message
    document.addEventListener('change', function (ev) { var t = ev.target; if (t && t.id === 'projtool') pick(t.value); });   // the web UI's dropdown
    document.addEventListener('visibilitychange', shown);
    var PRESSED = null, RELEASED = null;   // where the latest press started and ended: the dimmed page closes the box only when it was pressed and released itself
    document.addEventListener('pointerdown', function (ev) { PRESSED = ev.target; RELEASED = null; press(ev); }, true);   // a press on a border may start its drag
    document.addEventListener('pointerup', function (ev) { RELEASED = ev.target; release(ev); }, true);
    document.addEventListener('pointermove', drag);
    document.addEventListener('pointercancel', release);
    document.addEventListener('lostpointercapture', release);
    document.addEventListener('click', function (ev) {
      var sa = closest(ev.target, 'data-sa');   // the shell's own buttons, on every tab
      if (sa) { ev.preventDefault(); shellAct(sa.getAttribute('data-sa'), sa.getAttribute('data-x') || ''); return; }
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
    if (!OFFLINE) probeTerminal();   // a copy offers no terminal
  }
  document.addEventListener('DOMContentLoaded', boot);

  function askFor(addr) { return ask(addr, true).then(function (answer) { say(''); return answer; }, function (e) { say(e.line); throw e; }); }

  return { view: view, alias: alias, styleSheet: styleSheet, draw: function () { draw(null); }, ask: askFor, notice: notice, route: route, replace: replace, LOOK_MS: LOOK_MS,
    send: send, confirm: confirm, stored: stored, store: store, showPane: showPane, openButton: openButton, openSession: openSession,
    live: live, offline: offline, isPhone: isPhone, figureSrc: figureSrc, figureData: figureData, OFFLINE_NO_READ: OFFLINE_NO_READ };
})();
