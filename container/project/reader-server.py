#!/opt/conda/bin/python
"""reader-server.py — file reader for a project workspace, which also saves uploads and
renames, deletes and zips what its tree shows.

Serves a project's workspace to a browser, on a phone or beside other tabs. Every
page is a frame of a top bar, the workspace's tree and the item itself: a folder as
a table with its README below, markdown rendered via python-markdown (or as its
source), a notebook rendered via nbconvert, a CSV, TSV or Parquet file as a table, any
other text file as escaped text with line numbers and Pygments' colours, an image fitted
to the pane, a document the browser shows (PDF, HTML, video) in a pane. What
neither the reader nor the browser shows, and text above the render ceiling
(rendered markdown, notebooks and Parquet files have no such ceiling), gets a page that
says so. Ships in the reader dist (`tools/`), which RS puts into a project's container, and
runs from there under the container conda python (reader-deploy.sh).

Addresses: /tree/<path> a folder, /view/<path> a file (/view/<path>?source a
markdown file's source), /raw/<path> its bytes,
/download/<path> its bytes as an attachment, a folder as a zip (_send_zip), /list/<path> one folder's rows for the
tree, /rows/<path> a range of a table's rows for its page (_rows). /search?q=<text>&in=names|files the results of a search, /names?q=<text> the tree
narrowed to matching names, /lines/<path>?q=<text> the rest of one file's matching lines.
Any page's address may carry the search box's `q` and `in`; the page's script reads them.
A POST to /upload/<folder> saves one file there, or says which names are taken (_upload).
A POST to /rename gives a file or folder another name, one to /delete deletes it (_change).

Every workflow gets the same view — the workspace minus a short deny-list — rather
than a curated per-workflow surface. A curated allowlist of research folder names
was the original design and it made the reader useless on every other workflow: a
dev project's files are its repo clone and its worktrees, none of which a research
allowlist can name, so the whole tab rendered as one empty folder.

Design (settled with the PI):
- **Three ways to write: upload, rename, delete.** A POST to /upload/ saves one new file,
  with the folders it needs, or replaces a file when the request says the user agreed to
  it. A file is written beside its place under a name of its own and gets its real name
  only when it is whole (_save). A POST to /rename changes the name of one file or folder,
  which stays in its folder, and never replaces anything; one to /delete deletes one, a
  folder with everything in it (_remove_folder). A link is renamed or deleted itself. The
  Reader cannot move or edit, touches nothing its tree does not show but what lies in a
  folder it deletes, and gives no name it does not show. Every other address takes GET and
  HEAD alone; any other method → 405. Previews are cached compute, never materialized in
  the tree.
- **Rendered previews are cached, invalidated by mtime.** A `stat()` on each
  request IS the freshness check (no inotify watcher, no watch descriptors over
  thousands of worker files) — a changed file re-renders lazily on next read. The
  cache holds a file's rendered content alone; the frame around it, with the tree
  and the folder table, is built for each request.
- **Cache is thread-safe.** ThreadingHTTPServer serves requests concurrently, so
  one lock guards every cache lookup / insert / evict (byte-accounting + eviction
  ordering race across threads even though CPython dicts won't corrupt). Rendering
  runs OUTSIDE the lock — a concurrent double-render is idempotent and cheap.
- **Path containment is the one security-critical surface.** Every request path is
  resolved to its realpath (symlinks followed), which must land under WORKSPACE
  AND survive the deny-list — a symlink pointing outside the workspace or at a
  denied path is rejected (404). `..` segments are rejected before resolution.
  Because the deny test runs on the RESOLVED path, an innocently-named symlink
  cannot smuggle a denied target. A search walks the workspace through the function
  that lists a folder (_entries), so it finds nothing a folder's page does not show.
- **Isolation.** Notebook outputs can embed arbitrary HTML/JS; this server runs on
  its own per-project origin port (the webui origin-isolation lane), so embedded
  scripts are contained to that origin and can't reach the webui/vault origin. Within
  it they can do what the page can: read what the Reader shows, upload, rename and delete
  (accepted by the PI; the user guide says not to open an HTML file or a notebook one does
  not trust).

nbconvert, markdown, DuckDB and Pygments are imported lazily on the first file that needs
them, so the idle footprint is a bare stdlib process. Pygments is a dependency of
nbconvert: it is in the reader dist or, as the conda base already carries it, there.
"""
from __future__ import annotations

import contextlib
import csv
import errno
import functools
import html
import http.server
import io
import itertools
import json
import logging
import mimetypes
import os
import re
import shutil
import socket
import socketserver
import stat
import threading
import time
import urllib.parse
import uuid
import zipfile
from collections import Counter, OrderedDict
from collections.abc import Callable, Collection, Iterator
from pathlib import Path
from typing import BinaryIO, NamedTuple

# ---- knobs (named, with reasoning — see CLAUDE.md "no magic numbers") -------

# The listen port on the project container's netns; the webui reaches it via container DNS
# (rs-project-<proj>:<port>). Fixed at the reader service's default_port; the env
# override exists only for the harness. Mirrors CODE_SERVER_STUB_PORT's shape.
READER_PORT = int(os.environ.get("READER_PORT", "8445"))

# The project root. Only an upload, a rename and a delete write in it (_save, _rename, _delete).
WORKSPACE = Path(os.environ.get("READER_WORKSPACE", "/workspace")).resolve()

# Rendered-preview cache budget (total bytes across all entries). Rendered
# notebooks run ~100 KB–5 MB once base64 figures are inlined, so 256 MiB holds
# dozens warm at once; halving it would thrash on a figure-heavy project (evicting
# a notebook the PI is still scrolling), while 10x would start contending with the
# project's own --memory limit. The cache is pure recomputable derived state — an
# eviction only costs one re-render on the next view.
READER_CACHE_MAX_BYTES = 256 * 1024 * 1024

# How a file the Reader does not render itself is shown, decided on its NAME and
# BEFORE the content sniff. The sniff alone cannot decide this: SVG and PostScript
# are NUL-free text, and an uncompressed PDF often is for its first page of bytes,
# so a content-only rule would turn a figure into its own source — and `results/`
# is where a worker's accepted .pdf/.svg figures land, i.e. exactly what the
# reader exists to show.
#   image/*           an <img> in the page, fitted to the pane.
#   _PANE_MIME_TYPES  the browser's own viewer, in a frame that fills the pane.
#   _NO_VIEW_*        the "No preview" page: the browser shows none of the other
#                     video and audio types, nor PostScript, and a frame on one
#                     starts a download the moment the page opens.
# Which of the two a type is in was measured in Chromium, one frame per type.
# HTML is in the pane on the same terms as a rendered notebook: this server
# already serves notebook output that can embed arbitrary markup, and origin
# isolation (not escaping) is what contains it, so escaping a worker's plotly
# export would cost the figure and buy nothing. Everything else — including the
# application/* configs (.json, .toml, .xml) — falls through to the sniff.
_PANE_MIME_TYPES = frozenset({
    "application/pdf", "text/html", "application/xhtml+xml",
    "video/mp4", "video/webm", "video/ogg", "video/matroska", "video/x-matroska",
    "audio/mpeg", "audio/mp4", "audio/aac", "audio/ogg", "audio/flac", "audio/webm",
    "audio/wav", "audio/x-wav",
})
# In the web interface's tab, a sandboxed frame, Chromium shows every one of the pane's
# types but PDF, for which it draws a grey box: a PDF's page says what to do then.
_NO_VIEW_MIME_PREFIXES = ("video/", "audio/")
_NO_VIEW_MIME_TYPES = frozenset({"application/postscript"})

# Text render (see _text_view). A file the reader can't render specially is
# still usually TEXT — source, config, a Dockerfile, a LICENSE — and handing it to
# the browser raw means a download on a phone rather than a read, because a
# guessed mimetype for those is either an odd text/* subtype or nothing at all.
# So the choice is made on CONTENT: read the first chunk and look for a NUL byte,
# the same test git uses to call a blob binary. One page-sized window is the
# whole heuristic (git reads a longer one; this is our own number) — a
# binary format carrying no NUL in its first 4 KiB is not one this reader could
# usefully display anyway, and a larger window only costs latency on every file.
READER_TEXT_SNIFF_BYTES = 4096

# Ceiling above which a TEXT file is not rendered. It bounds this
# branch only — markdown and notebook rendering are unbounded, as they were before
# this branch existed, so a huge .ipynb can still buffer whole. The render path
# holds the whole body in memory and caches it, while a research project's
# mnt/ (the mounted folders) routinely holds multi-GB files. 4 MiB clears any real source file
# by several times (the largest tracked file in this repo is 585 KB) and is about
# as much monospace as a phone browser will lay out; ten times higher
# would start evicting a notebook the operator is still scrolling out of the cache
# budget above — and the cached entry is the ESCAPED body, which a quote-dense
# file inflates several-fold, so the budget is spent faster than the ceiling
# suggests. Nothing becomes unreachable — over the ceiling the page says so and
# offers Raw and Download.
READER_TEXT_RENDER_MAX_BYTES = 4 * 1024 * 1024

# How many coloured pieces a text's page may hold; a text with more is shown without
# colours, and its page says so. Each piece is an element the browser lays out, and
# their number, not the file's size, is what a page costs: 98,000 (a data file of 1 MB)
# opened in 3 s on a desktop and 8 on a phone's processor, 194,000 in 6 and 28, 387,000
# in more than 20 (measured in Chromium). Half would leave a source file of 2 MB bare,
# which has 67,000; ten times is more than text under the ceiling above can hold.
READER_COLOUR_MAX_PIECES = 100_000

# ---- a table (CSV, TSV, Parquet) sends its page the columns' names alone; the page asks for
# the rows and columns near the screen (_rows). A Parquet file has no ceiling on its size. ----

# How many cells one answer may hold: any address of the Reader can be asked for anything,
# and a file has billions. The page asks for a hundred rows of the columns on screen, 1,500
# cells, and holds itself to this bound. It is a hundred rows of 250 columns, more than the
# largest screen shows at the browser's smallest zoom. Half would make such a screen
# load in two steps; ten times is an answer of half a gigabyte where every value is as long
# as the next bound allows.
READER_ROWS_MAX_CELLS = 25_000
# How much of one value of a Parquet file is shown, in characters; a cut one ends in an
# ellipsis and the line above the table says so. It holds a paper's abstract. Half would cut
# abstracts; ten times makes an answer of 2 MB out of a hundred rows of one column of long
# texts, and without a bound a column of pictures (200 KB each) is one of 70 MB.
READER_PARQUET_VALUE_CHARS = 2000
# How much memory DuckDB may take for one file; past it the page says so. Values are read
# whole before they are cut, and so is much of a block around them: a file of 377 MB in one
# block takes 0.9 GB, one of many blocks under 0.1; 40 million rows sorted by a short text
# take 1.3 far down the table. Half refuses such a file; DuckDB's own
# bound is 80% of the machine, which ten times is on many, and there one file can starve the
# project's own work.
READER_PARQUET_MEMORY = "2 GB"

# ---- the bounds of a search. It has no index: each one reads the workspace anew, so each
# one ends at the first of these, and its page says where it ended. ----

# How long one search may take, in seconds, names and contents alike. Measured, it reads
# 10,000 small files in one to four seconds and long ones at 120 to 560 MB a second (the
# slower where letters are not plain English), so ten reach some 25,000 files or a gigabyte. Half
# would stop in a project that holds a few large repositories; ten times is a page that
# looks dead, and a processor kept from the project's own work for as long.
SEARCH_MAX_SECONDS = 10
# How many files with a match a page of results lists; the search ends at the next one.
# Two hundred are some twenty screens. Half would end a search for a common name in a
# medium repository; ten times is a page of megabytes that nobody reads to its end.
SEARCH_MAX_FILES = 200
# How many of a file's matching lines are shown before "n more in this file": the approved
# design's value. Two hide what kind of match it is; forty put one file on each screen.
SEARCH_FILE_LINES = 4
# How many more that button brings: enough for a name in any source file. A tenth would
# leave out lines of a long log one does read; ten times is a list as long as the file,
# which is the better place to read them.
SEARCH_MORE_LINES = 1000
# How many matching names the tree or the page lists; the count goes on past it. A thousand
# rows are some thirty screens and 300 KB, sent again at each pause in typing. Half would
# cut a plain listing such as ".png" in a project of figures; ten times is felt at each pause.
SEARCH_MAX_NAMES = 1000
# The largest notebook a search reads. One is parsed whole, in about three times its size
# of memory, and figures make most of its size. This holds some hundred figures; half
# would leave out notebooks people do have, ten times could take a gigabyte from the
# project's container for one file.
SEARCH_NOTEBOOK_MAX_BYTES = 32 * 1024 * 1024
# How much of a matching line is shown, in characters, and how much of it may stand before
# the match. A results row on a wide page holds about 115 characters, so the match is on
# it; the rest is for a phone, where the row wraps. A tenth shows no context, ten times
# makes one line of a data file a screen of its own.
SEARCH_LINE_CHARS = 200
SEARCH_LINE_BEFORE = 80

# ---- the deny-list (see _classify) -----------------------------------------

# Build residue: machine-generated, never authored, and pure noise in a listing —
# a clone of this repo grows one per package dir the moment anything runs in it,
# each landing right where the source files are. Matched as a path SEGMENT anywhere,
# because both nest arbitrarily deep in a repo.
_DENY_DIRS = {"__pycache__", "node_modules"}

# Worker process residue, denied ONLY inside a worker's own work dir (below) —
# never as bare names anywhere, because a repo may legitimately carry a folder
# called `scratch`, and hiding something the operator authored is a worse failure
# than showing some noise. `scratch/` is created per worker and defined by the
# worker role doc as exploration and dead ends; `log.jsonl` (the stream-json
# transcript) and `terminal.log` (the terminal capture) are megabytes of
# one-event-per-line text that no one opens a phone to read.
_DENY_WORKER_RESIDUE = {"scratch", "log.jsonl", "terminal.log"}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s reader-server %(levelname)s %(message)s")
log = logging.getLogger("reader")


# ---------------------------------------------------------------------------
# The deny-list — what of the workspace the reader refuses to show.
# ---------------------------------------------------------------------------
#
# Everything in the workspace is viewable EXCEPT what this function denies. That
# is the whole model: a workspace's shape differs per workflow (a research project
# has logbook/plan/results/workers, a dev project has a repo clone and worktrees,
# a management project has box workspaces), and any allowlist of names is wrong
# for every workflow it was not written for.
#
# What carries the containment is the dot rule, and it carries it alone: every
# credential-bearing path any flavor writes into a workspace is dot-leading —
# .claude/.credentials.json (the project's agent + each worker), the rebuild stashes
# (.creds-stash, .creds-stash-home.json, .creds-stash-pi, .ssh-stash,
# .gitconfig-stash),
# .role-mcps/<role>/.creds/, the .orchestrator control plane, a box's staged
# .claude/, and a clone's .git. Box secrets and the dev consumer's git credentials
# live in $HOME, outside the mount entirely. Since the test below runs on the
# RESOLVED path, a non-dot symlink aimed at any of them is denied too.
#
#   "ok"  — viewable, and listable if it is a directory.
#   None  — denied, both in listings and on a direct /view/ or /raw/ fetch.
def _classify(rel: str) -> str | None:
    """Classify a workspace-relative POSIX path (already '..'-free, no leading
    '/'). Returns "ok" | None."""
    if rel == "":
        return "ok"
    segs = rel.split("/")
    # Dotfiles/dot-dirs are ALWAYS hidden — on direct /view/ and /raw/ requests,
    # not just in listings. This is where the control plane / creds / .claude live;
    # denying any dot-leading segment on the RESOLVED path is the single carve that
    # keeps a direct-URL fetch from reaching them.
    if any(s.startswith(".") for s in segs):
        return None
    if any(s in _DENY_DIRS for s in segs):
        return None
    # Worker process residue, scoped to workers/<name>/work/ so the names mean
    # what the research workflow says they mean and nowhere else.
    if len(segs) > 3 and segs[0] == "workers" and segs[2] == "work" \
            and segs[3] in _DENY_WORKER_RESIDUE:
        return None
    return "ok"


def _resolve(req_path: str) -> tuple[Path, str] | None:
    """Map a URL sub-path to a contained, permitted (realpath, rel) pair, or
    None if it escapes the workspace, contains '..', or is denied by the
    deny-list. The classification runs on the RESOLVED path so a symlink can't
    smuggle access to a denied/outside target."""
    rel = urllib.parse.unquote(req_path or "").strip("/")
    if rel:
        parts = rel.split("/")
        if any(p in ("", ".", "..") for p in parts):
            return None
    # A percent-encoded NUL (%00) survives unquote as an embedded null byte, which
    # makes Path.resolve()/relative_to raise ValueError (not OSError) — catch it
    # here so it 404s rather than escaping the handler as a per-request traceback.
    try:
        real = (WORKSPACE / rel).resolve()
        # Containment: the resolved path must be WORKSPACE or below it.
        if real != WORKSPACE and WORKSPACE not in real.parents:
            return None
        rel_real = real.relative_to(WORKSPACE).as_posix()
    except (ValueError, OSError):
        return None
    rel_real = "" if rel_real == "." else rel_real
    if _classify(rel_real) is None:
        return None
    return real, rel_real


# ---------------------------------------------------------------------------
# Rendered-preview cache (thread-safe, mtime-invalidated, byte-budgeted LRU).
# ---------------------------------------------------------------------------
class _View(NamedTuple):
    """A file's rendered content, without the page around it."""
    body: bytes
    facts: str            # what the strip says of it after its size and date, as HTML
    lines: bool = False   # lines of text, which the strip's switch can wrap


class _RenderCache:
    """Keyed by the file's path AND which of its renderings it is (_route_view)."""

    def __init__(self, max_bytes: int) -> None:
        self._max = max_bytes
        self._lock = threading.Lock()
        # key -> (mtime_ns, size, view)
        self._d: "OrderedDict[tuple[str, bool], tuple[int, int, _View]]" = OrderedDict()
        self._total = 0

    def get(self, key: tuple[str, bool], mtime_ns: int, size: int) -> _View | None:
        with self._lock:
            hit = self._d.get(key)
            if hit and hit[0] == mtime_ns and hit[1] == size:
                self._d.move_to_end(key)
                return hit[2]
            return None

    def put(self, key: tuple[str, bool], mtime_ns: int, size: int, view: _View) -> None:
        with self._lock:
            old = self._d.pop(key, None)
            if old is not None:
                self._total -= len(old[2].body)
            self._d[key] = (mtime_ns, size, view)
            self._total += len(view.body)
            while self._total > self._max and len(self._d) > 1:
                _, ev = self._d.popitem(last=False)
                self._total -= len(ev[2].body)


_CACHE = _RenderCache(READER_CACHE_MAX_BYTES)


# ---------------------------------------------------------------------------
# The look — the page's styles, its colours, its script and its icons. All of it is
# inline in every page: the Reader itself asks the network for nothing but this
# server's own addresses. (What a notebook asks for: see _NB_TEMPLATE.)
# ---------------------------------------------------------------------------
#
# The colours are the web interface's: it sends the page a theme, and the head script
# (_HEAD_JS) derives every --rd-* colour from it, before the body is drawn. A page
# that was never sent one follows the system, with RS's Light and Dark.
#
# The button cannot be labelled by the server: one page is built for every viewer
# and the theme lives in the viewer's browser, so a server-written label is stale
# for anyone whose theme differs from the default. Both labels ship in the markup
# and data-theme, set by the head script, chooses between them, which also means
# there is no flash of the wrong word. The accessible name is deliberately
# state-neutral — an aria-label cannot be swapped by CSS, and a stale one is worse
# than a general one.

# At this page width and below the Reader is one column with the tree in a drawer.
# The PAGE's width decides, not the screen's: the Reader is a tab that can stand
# in a narrow column of a wide screen. 700 is the approved design's value: the
# 300 px tree beside less than 400 px of page would leave each less room than a
# phone gives one of them. Half of it would put two panes on a large phone, ten
# times it would never show the tree beside the page.
_PHONE_MAX_PX = 700

# The tree pane's narrowest and widest, in px, from the approved design: narrower
# cuts off most file names, wider leaves too little of the page. (The styles also
# hold the pane to half the page, for a width stored on a wider screen.)
_TREE_MIN_PX = 190
_TREE_MAX_PX = 520
# One press of an arrow key on the pane's edge: about two characters of a name, so
# the 330 px of range take some twenty presses, not hundreds.
_TREE_STEP_PX = 16

# How long "Path copied" stays up, in ms, from the approved design: time to read
# one line. Half is gone before the eye reaches it; ten times covers the page long
# after it was read. A copy that FAILED stays until the next click, because its
# text holds the path to copy by hand.
_TOAST_MS = 2600

# How long after the last key the names are looked through, in ms: shorter than the pause
# after a word, longer than the one between two letters, so a word asks once or twice and
# not once per letter. Half would ask for most letters; ten times reads as a tree that
# does not answer.
_TYPE_MS = 150
# How long a search inside the files, or the sort of a table, runs before the page says so,
# in ms. A short one answers sooner, and the line would only flash; ten times leaves the reader
# of a large workspace wondering whether Enter was taken.
_BUSY_MS = 400

# ---- a table's page (rdTable) ----
# How many rows one request brings, and how far beyond the screen they are loaded ahead: a
# window shows some thirty, a tall one seventy-five, so most requests are for one screen
# and the next three. Half asks twice as often, which a file written as one block, at a
# second for each request however few the rows, makes felt; ten times is a megabyte for
# a phone to fetch before the first row of a wide file is there.
_TABLE_ROWS = 100
# The widest a column's values and name are drawn, in px: some forty-five letters. Half cuts
# a time stamp with its zone, ten times is a column wider than most screens.
_TABLE_COLUMN_MAX_PX = 320
# The narrowest a column's values are drawn, in px: nine digits. A column gets its width from
# the first of its values to arrive, and further down a counter or a sum has more digits.
# Half cuts those numbers off in a table of ten thousand rows, ten times shows one column.
_TABLE_COLUMN_PX = 80
# How long the page must rest after a jump before rows are asked for, in ms: longer than
# between two moves of a dragged scrollbar, so that the places it passes are not loaded.
# Half would load some of them, ten times is felt after each jump.
_TABLE_REST_MS = 100
# How long the list of rows or columns in one address may be, in characters. It holds the 100
# rows of any piece, or 1,000 columns of a selected row. The web interface, through which the
# Reader is opened, refuses an address of more than 8,190, of which a file's path may need
# some. Half asks twice as often for a selection in a very wide table.
_TABLE_NAMES_CHARS = 6000
# The highest a page is made, in px. Browsers end at 17 million (Firefox) or 33 million
# (Chromium, in the screen's own dots, of which a zoomed page on a phone has six to one).
# It holds 156,000 rows; in a longer table the scrollbar's middle half stands for more rows
# than its length has room for, see place() in rdTable.
_PAGE_MAX_PX = 5_000_000

_CSS = """
/* The colours, which the head script puts into these two rules (THE FIRST TWO, in this
   order: it finds them by their place): the theme for the screen, and dark on white for
   paper, whatever the theme. */
@media screen { :root { color-scheme: light; } }
@media print { :root { color-scheme: light; } }
:root { --rd-shadow: 0 8px 28px rgba(0,0,0,.16); } :root[data-theme="dark"] { --rd-shadow: 0 8px 28px rgba(0,0,0,.6); }
* { box-sizing: border-box; }
/* THE DOCUMENT SCROLLS, not a pane inside it: the top bar, the tree and a file's
   strip are held in place around it. So the browser itself brings Back to the place
   the reader was at, prints the whole document, and scrolls on a key without a click.
   --rd-th is the top bar's height, --rd-sh a one-line strip's, which a file's page
   replaces by its own strip's (rdStrip), --rd-hh a table's line and head (rdTable). The padding keeps a
   `#part` link's target clear of both and PageDown from skipping the lines they cover;
   it is off while the focus is IN one of the parts held in place, where the browser
   would take the padding for a reason to scroll the document to a button on screen. */
:root { --rd-th: 50px; --rd-sh: 60px; --rd-hh: 0px; --rd-vh: 100vh; scroll-padding-top: calc(var(--rd-th) + var(--rd-sh) + var(--rd-hh)); }
:root:has(:is(.rd-top, .rd-tree, .rd-split, .rd-fh, .rd-tn, .rd-pick):focus-within) { scroll-padding-top: 0; }
@supports (height: 100dvh) { :root { --rd-vh: 100dvh; } }
/* Framed by another page of this Reader (_HEAD_JS): the content alone. */
:root[data-framed] { --rd-th: 0px; --rd-sh: 0px; }
:root[data-framed] :is(.rd-top, .rd-tree, .rd-split, .rd-shade, .rd-fh) { display: none !important; }
body { margin: 0; color: var(--rd-fg); background: var(--rd-bg);
  font: 15px/1.55 -apple-system, system-ui, "Segoe UI", Roboto, sans-serif; }
button { font: inherit; color: inherit; cursor: pointer; background: none; border: 0; padding: 0; }
a { color: var(--rd-link); text-decoration: none; }
a:hover { text-decoration: underline; }
:focus-visible { outline: 2px solid var(--rd-link); outline-offset: 1px; }
[hidden] { display: none !important; }
code, pre { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace; }
.rd-i { width: 16px; height: 16px; flex: none; fill: none; stroke: currentColor;
  stroke-width: 1.4; stroke-linecap: round; stroke-linejoin: round; }
/* A row's icon (_row_icon): its own colour, cut out by the drawing. Paper and a
   high-contrast theme drop background colours; the last two lines keep this one. */
.rd-r { width: 16px; height: 16px; flex: none; background: currentColor;
  -webkit-mask: var(--rd-r) center / 100% no-repeat; mask: var(--rd-r) center / 100% no-repeat;
  -webkit-print-color-adjust: exact; print-color-adjust: exact; forced-color-adjust: none; }
.rd-g-dir { color: var(--rd-blue); fill: color-mix(in srgb, var(--rd-blue) 22%, transparent); }
.rd-g-md, .rd-g-txt, .rd-g-bin { color: var(--rd-muted); } .rd-g-code { color: var(--rd-cyan); }
.rd-g-nb { color: var(--rd-yellow); } .rd-g-csv { color: var(--rd-green); }
.rd-g-img { color: var(--rd-magenta); } .rd-g-pdf { color: var(--rd-red); }

/* top bar */
.rd-top { display: flex; align-items: center; background: var(--rd-bg); height: var(--rd-th);
  border-bottom: 1px solid var(--rd-rule); position: sticky; top: 0; z-index: 5; }
.rd-ib { display: inline-flex; align-items: center; justify-content: center; gap: .4rem;
  border-radius: 7px; color: var(--rd-muted); }
.rd-ib:hover { background: var(--rd-hover); color: var(--rd-fg); }
/* The word names the theme a press gives. */
.rd-to-dark, .rd-to-light { display: inline-flex; align-items: center; gap: .4rem; }
:root[data-theme="dark"] .rd-to-dark, :root:not([data-theme="dark"]) .rd-to-light { display: none; }

/* search */
.rd-find { display: flex; align-items: center; }
.rd-find input { flex: 1; min-width: 0; border: 0; outline: 0; background: none; font: inherit; color: inherit; }
.rd-find input::placeholder { color: var(--rd-muted); opacity: 1; }
:is(.rd-tree, .rd-res) mark { background: var(--rd-mark); color: var(--rd-mark-fg); border-radius: 2px; }

/* tree. A folder's rows stand in a .rd-kids that carries their depth, --d; the
   rows inherit it. */
.rd-body { display: flex; align-items: flex-start; }
.rd-tree { flex: none; display: flex; flex-direction: column; background: var(--rd-pane); }
.rd-thead { flex: none; display: flex; align-items: center; justify-content: space-between;
  padding: .45rem .5rem .3rem .9rem; font-size: 12.5px; font-weight: 600; color: var(--rd-muted); }
.rd-tlist { flex: 1; min-height: 0; overflow: auto; overflow-anchor: none; overscroll-behavior: contain;
  padding: 0 .4rem 1.5rem; }
.rd-kids { position: relative; }
.rd-kids .rd-kids::before { content: ""; position: absolute; top: 0; bottom: 0; width: 1px;
  background: var(--rd-line); z-index: 1; pointer-events: none;
  left: calc((var(--d) - 1) * var(--rd-step) + var(--rd-guide)); }
.rd-tr { display: flex; align-items: center; border-radius: 6px; padding-left: calc(var(--d) * var(--rd-step)); }
.rd-tr:hover { background: var(--rd-hover); }
.rd-tr.rd-cur { background: var(--rd-sel); } .rd-tr.rd-cur a { color: var(--rd-sel-fg); font-weight: 600; }
.rd-tw { flex: none; align-self: stretch; display: grid; place-items: center;
  color: var(--rd-muted); border-radius: 5px; }
.rd-tw i { width: 12px; height: 12px; transition: transform .12s; }
.rd-tw[aria-expanded=true] i { transform: rotate(90deg); }
.rd-tr a { flex: 1; min-width: 0; height: 100%; display: flex; align-items: center; gap: .42rem;
  color: var(--rd-fg); padding-right: .5rem; text-decoration: none; }
.rd-tr a span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rd-tnone { padding: .3rem .6rem .3rem calc(var(--d) * var(--rd-step) + 20px); font-size: 13.5px;
  color: var(--rd-muted); overflow-wrap: anywhere; }
.rd-tnone button { color: var(--rd-link); } .rd-tnone button:hover { text-decoration: underline; }

/* main pane: the strip, then the item. A page whose item is fitted to the pane
   (.rd-fit: a picture, the browser's own viewer) is as high as the window. */
.rd-main { flex: 1; min-width: 0; }
.rd-main:has(> .rd-fit:not([hidden])) { height: calc(var(--rd-vh) - var(--rd-th)); display: flex; flex-direction: column; }
.rd-fit { flex: 1; min-height: 0; }
.rd-fh { flex: none; display: flex; align-items: center; gap: .4rem 1rem; background: var(--rd-bg);
  border-bottom: 1px solid var(--rd-line); position: sticky; top: var(--rd-th); z-index: 3; }
.rd-note { flex: none; font-size: 13px; color: var(--rd-muted); background: var(--rd-row);
  border-bottom: 1px solid var(--rd-line); }
.rd-fh h1 { margin: 0; font-size: 16px; font-weight: 650; line-height: 1.35; display: flex;
  align-items: center; gap: .45rem; min-width: 0; overflow-wrap: anywhere; }
.rd-who { min-width: 0; }
.rd-meta { font-size: 13px; color: var(--rd-muted); white-space: nowrap; font-variant-numeric: tabular-nums; }
.rd-acts { margin-left: auto; display: flex; align-items: center; gap: .4rem; position: relative; flex: none; }
.rd-btn { display: inline-flex; align-items: center; gap: .35rem; padding: .2rem .6rem; font-size: 13px;
  border: 1px solid var(--rd-rule); border-radius: 6px; background: var(--rd-bg);
  color: var(--rd-fg); white-space: nowrap; }
.rd-btn:hover { background: var(--rd-hover); text-decoration: none; }
.rd-btn svg { width: 14px; height: 14px; color: var(--rd-muted); }
.rd-btn[aria-pressed=true] { background: var(--rd-sel); border-color: transparent; color: var(--rd-sel-fg); font-weight: 600; }
.rd-btn[aria-pressed=true] svg { color: inherit; }
.rd-seg { display: flex; border: 1px solid var(--rd-rule); border-radius: 6px; overflow: hidden; flex: none; }
.rd-seg :is(a, button) { display: flex; align-items: center; justify-content: center; padding: .1rem .6rem; font-size: 12.5px; color: var(--rd-muted); white-space: nowrap; }
.rd-seg :is(a, button):hover { text-decoration: none; background: var(--rd-hover); } .rd-seg :is(a + a, button + button) { border-left: 1px solid var(--rd-rule); }
.rd-seg :is([aria-current], [aria-pressed=true]) { background: var(--rd-sel); color: var(--rd-sel-fg); font-weight: 600; }
.rd-seg :is(a, button):focus-visible { outline-offset: -2px; }
.rd-pop { position: absolute; z-index: 40; background: var(--rd-bg); border: 1px solid var(--rd-rule);
  border-radius: 10px; box-shadow: var(--rd-shadow); padding: .35rem; }
.rd-pop > * { display: flex; width: 100%; align-items: center; gap: .6rem; border-radius: 6px;
  color: var(--rd-fg); text-align: left; white-space: nowrap; }
.rd-pop > :hover { background: var(--rd-hover); text-decoration: none; }
/* the tree's menu, which the script puts where the pointer is */
#rd-menu { position: fixed; right: auto; z-index: 50; } #rd-menu svg { color: var(--rd-muted); }

/* folder */
.rd-ft { border-collapse: collapse; width: 100%; }
.rd-ft th { text-align: left; font-size: 13px; font-weight: 600; padding: 0; border-bottom: 1px solid var(--rd-rule); }
.rd-ft th button { padding: .4rem .7rem; width: 100%; text-align: inherit; color: var(--rd-muted);
  font-weight: 600; border-radius: 5px; }
.rd-ft th button:hover { color: var(--rd-fg); background: var(--rd-hover); }
.rd-ft th[aria-sort] button { color: var(--rd-fg); }
.rd-ft th i { font-style: normal; display: inline-block; width: 1.4em; text-align: center; }
.rd-ft th[aria-sort=ascending] i::before { content: "\\2191"; }
.rd-ft th[aria-sort=descending] i::before { content: "\\2193"; }
.rd-ft td { border-bottom: 1px solid var(--rd-line); }
.rd-ft tbody tr { cursor: pointer; } .rd-ft tbody tr:hover { background: var(--rd-row); }
.rd-nm a { display: flex; align-items: center; gap: .55rem; color: var(--rd-fg); }
.rd-nm span { overflow-wrap: anywhere; }
.rd-sz, .rd-mo { font-variant-numeric: tabular-nums; white-space: nowrap; }
.rd-readme > header { display: flex; align-items: center; gap: .45rem; font-size: 13px; font-weight: 600; }
.rd-readme > header a { color: var(--rd-fg); }
.rd-empty { padding: 4rem 1.5rem; text-align: center; color: var(--rd-muted); }
.rd-empty svg { width: 34px; height: 34px; stroke-width: .9; color: inherit; fill: none; }
.rd-empty h2 { margin: .6rem 0 .2rem; font-size: 17px; color: var(--rd-fg); }
.rd-empty p { margin: 0 auto; max-width: 30rem; overflow-wrap: anywhere; } .rd-empty .rd-btn { margin-top: 1rem; }

/* the results of a search */
.rd-res { max-width: 62rem; }
.rd-res h2 { margin: 0 0 .2rem; font-size: 16px; overflow-wrap: anywhere; }
.rd-res .rd-sub { margin: 0 0 1.2rem; font-size: 13.5px; color: var(--rd-muted); }
.rd-rf { border: 1px solid var(--rd-line); border-radius: 8px; margin: 0 0 .9rem; overflow: hidden; }
.rd-rf > .rd-rh { display: flex; align-items: center; gap: .5rem; padding: .45rem .8rem; background: var(--rd-pane);
  color: var(--rd-fg); font-weight: 600; font-size: 14px; }
.rd-rh span { overflow-wrap: anywhere; } .rd-rh small { flex: none; max-width: 50%; margin-left: auto; font-weight: 400; color: var(--rd-muted);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rd-rl { display: flex; gap: .9rem; padding: .3rem .8rem; border-top: 1px solid var(--rd-line); color: var(--rd-fg); font-size: 13px; }
:is(a, button).rd-rl:hover { background: var(--rd-hover); text-decoration: none; }
.rd-rl b { flex: none; min-width: 3.1rem; text-align: right; font-weight: 400; color: var(--rd-muted); }
.rd-rl span { overflow: hidden; text-overflow: ellipsis; white-space: pre; min-width: 0; }
.rd-rl :is(b, span) { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace; }
.rd-rest { color: var(--rd-link); padding-left: 4.8rem; width: 100%; } div.rd-rest { color: var(--rd-muted); }

/* rendered markdown */
.rd-md { max-width: 46rem; font-size: 16px; line-height: 1.62; overflow-wrap: anywhere; }
.rd-md > :first-child { margin-top: 0; }
.rd-md h1 { font-size: 1.7em; line-height: 1.25; margin: 0 0 .7em; letter-spacing: -.01em; }
.rd-md h2 { font-size: 1.28em; line-height: 1.3; margin: 1.7em 0 .5em; }
.rd-md h3 { font-size: 1.08em; margin: 1.4em 0 .4em; }
.rd-md p, .rd-md ul, .rd-md ol { margin: 0 0 .9em; } .rd-md ul, .rd-md ol { padding-left: 1.5em; }
.rd-md li { margin: .25em 0; }
.rd-md img, .rd-md svg, .rd-md table { max-width: 100%; } .rd-md img { height: auto; }
/* A figure is drawn for paper: it keeps white behind it in every theme, so that dark
   lines on a transparent ground can be read, and so can the words that stand in for one
   that does not load. One that stands alone gets an edge. */
:is(.rd-md, .rd-imgv, .rd-nb) img, .rd-md svg { color: #1a1a1a; }
.rd-md img, .rd-md svg { background: #fff; } .rd-md p > img:only-child { border: 1px solid var(--rd-line); border-radius: 4px; }
.rd-md code { background: var(--rd-soft); padding: .1em .35em; border-radius: 4px; font-size: .88em; }
.rd-md pre { overflow-x: auto; padding: .75rem .9rem; background: var(--rd-soft); border-radius: 6px;
  font-size: 13.5px; line-height: 1.55; margin: 0 0 1em; }
.rd-md pre code { padding: 0; background: none; font-size: 1em; overflow-wrap: normal; }
.rd-md blockquote { margin: 0 0 1em; padding: .1em 1em; border-left: 3px solid var(--rd-rule); color: var(--rd-muted); }
.rd-md blockquote p { margin: .5em 0; }
.rd-md table { border-collapse: collapse; display: block; overflow-x: auto; margin: 0 0 1.1em; }
.rd-md th, .rd-md td { border: 1px solid var(--rd-rule); padding: .35rem .7rem; text-align: left; overflow-wrap: normal; }
.rd-md th { background: var(--rd-soft); }

/* Code, coloured on the server. The class names are Pygments' own short ones, of which
   the Reader's text view uses six and nbconvert all: the first letter tells the group. */
:is(.rd-hl, .highlight) [class^=c] { color: var(--rd-comment); font-style: italic; }
:is(.rd-hl, .highlight) [class^=s] { color: var(--rd-green); }
:is(.rd-hl, .highlight) :is([class^=k], .ow, .cp, .gh, .gu) { color: var(--rd-magenta); font-style: normal; }
:is(.rd-hl, .highlight) [class^=m] { color: var(--rd-yellow); }
:is(.rd-hl, .highlight) :is(.nf, .fm, .nc, .nd, .nt, .na) { color: var(--rd-blue); }
:is(.rd-hl, .highlight) :is(.nb, .bp, .ne, .nv, .kt) { color: var(--rd-cyan); }

/* text, one block per line. The numbers are counted by the browser: they cost the page
   nothing and are not copied with the text. */
.rd-code { overflow-x: auto; font: 13px/1.6 ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
  --rd-no: calc(var(--rd-digits) * 1ch + 2rem); }
.rd-lines { width: max-content; min-width: 100%; padding: .6rem 0 3rem; tab-size: 4; counter-reset: line; overflow-anchor: none; }
.rd-lines > div { white-space: pre; padding: 0 1.5rem 0 var(--rd-no); }
.rd-lines > div::before { counter-increment: line; content: counter(line); position: sticky; left: 0;   /* off where it has no use: it costs a long file time */
  display: inline-block; box-sizing: border-box; width: var(--rd-no); margin-left: calc(-1 * var(--rd-no)); padding-right: 1rem;
  text-align: right; color: var(--rd-muted); background: var(--rd-bg); }
/* The line the address names (#L43), a little below the bars so that what leads to it shows. */
.rd-lines > :target { scroll-margin-top: 20vh; }
.rd-lines > :target, .rd-lines > :target::before { background: var(--rd-on-yellow); }
:root[data-wrap] .rd-lines { width: auto; } :root[data-wrap] .rd-lines > div::before { position: static; }
:root[data-wrap] .rd-lines > div { white-space: pre-wrap; overflow-wrap: anywhere; }
:root[data-wrap] .rd-wrap-on, :root:not([data-wrap]) .rd-wrap-off { display: none; }

/* A table (CSV, Parquet). The page is as high as its rows (.rd-tv), while what is on screen
   stands still below the strip (.rd-tb): rdTable draws there the rows and columns for the
   place the page is scrolled to. Sideways the table scrolls in its own box, .rd-csvw;
   .rd-csvc in it is as wide as all columns. Every row is --rd-rh high, so a row's place is
   known before it is loaded. */
.rd-tv { overflow-anchor: none; --rd-rh: 32px; --rd-aw: 34px; --rd-ew: 5px; }
.rd-tb { position: sticky; top: calc(var(--rd-th) + var(--rd-sh)); z-index: 2; display: flex; flex-direction: column;
  max-height: calc(var(--rd-vh) - var(--rd-th) - var(--rd-sh)); }
.rd-tn { display: flex; align-items: center; gap: .3rem .8rem; flex-wrap: wrap; }
.rd-tn [role=alert] { color: var(--rd-fg); } .rd-tn [role=alert] button { color: var(--rd-link); margin-left: .5rem; }
.rd-tn #rd-cols { margin-left: auto; }
.rd-ts { min-width: 0; color: var(--rd-fg); overflow-wrap: anywhere; } .rd-ts:empty { display: none; } .rd-tn :disabled { opacity: .5; cursor: default; }
.rd-csvw { position: relative; min-height: 0; overflow: auto hidden; } .rd-csvw:focus-visible { outline-offset: -2px; }
.rd-csvc { position: absolute; inset: 0 auto 0 0; overflow: clip; }
.rd-csv { position: absolute; table-layout: fixed; border-collapse: separate; border-spacing: 0; font-size: 13.5px; font-variant-numeric: tabular-nums; }
.rd-csv th, .rd-csv td { padding: 0 .95rem; border: solid var(--rd-line); border-width: 0 1px 1px 0; text-align: left;
  white-space: pre; overflow: hidden; text-overflow: ellipsis; }
.rd-csv td { height: var(--rd-rh); }
.rd-csv th { position: sticky; top: 0; z-index: 1; height: var(--rd-rh); background: var(--rd-soft); font-weight: 600; border-bottom-color: var(--rd-rule); }
.rd-csv .rd-num { text-align: right; }
/* a column's name, which selects it, and its arrow, --rd-aw wide with the gap before it, which sorts by it; a row's number, which selects the row.
   A heading stands above the place the browser scrolls to (scroll-padding-top): the margin says
   it is in sight there, or the page would move up each time Tab reaches one */
.rd-csv th button { --rd-up: calc(var(--rd-th) + var(--rd-sh) + var(--rd-hh)); scroll-margin: calc(0px - var(--rd-up)) 0 var(--rd-up); position: absolute; inset: 0 var(--rd-ew) 0 auto; width: calc(var(--rd-aw) - 5px); color: var(--rd-muted); font-size: 12px; }
.rd-csv th .rd-cn { inset: 0 calc(var(--rd-aw) - 5px + var(--rd-ew)) 0 0; width: auto; padding: 0 5px 0 .95rem; color: inherit; font-size: inherit; text-align: inherit; }
.rd-csv th span { display: block; overflow: hidden; text-overflow: ellipsis; }
.rd-by::before { content: "\\2191\\2193"; letter-spacing: -.15em; }
.rd-csv th[aria-sort] .rd-by { color: var(--rd-link); font-size: 15px; }
.rd-csv th[aria-sort=ascending] .rd-by::before { content: "\\2191"; } .rd-csv th[aria-sort=descending] .rd-by::before { content: "\\2193"; }
.rd-csv td button { position: absolute; inset: 0; width: 100%; padding: inherit; text-align: right; font-variant-numeric: inherit; }
.rd-csv :not(.rd-on) > button:hover { background: var(--rd-hover); color: var(--rd-fg); } .rd-csv button:focus-visible { outline-offset: -2px; }
/* the right edges of the headings, which are dragged to resize a column: --rd-ew on each side of the border, above the
   headings and below that of the row numbers. A phone shows them always, it has no pointer to find them with. */
.rd-edges { position: absolute; top: 0; left: 0; z-index: 1; cursor: col-resize; }
.rd-edges span { position: absolute; top: 0; height: 100%; width: calc(2 * var(--rd-ew)); margin-left: calc(0px - var(--rd-ew)); touch-action: none; }
.rd-edges span::before { content: ""; position: absolute; inset: 25% calc(50% - 1px); border-radius: 2px; }
.rd-edges :is(span:hover, .rd-drag)::before { inset: 0 calc(50% - 2px); background: var(--rd-link); }
/* a Parquet file's: a column's type under its name, and a value that is not there */
.rd-csv th:has(small) { padding-top: .25rem; padding-bottom: .3rem; }
.rd-csv th small { display: block; margin-top: -.2rem; overflow: hidden; text-overflow: ellipsis; color: var(--rd-muted); font-weight: 400; font-size: 11.5px; }
.rd-csv td i { color: var(--rd-muted); }
.rd-csv .rd-rn { position: sticky; left: 0; z-index: 1; background: var(--rd-pane); color: var(--rd-muted); text-align: right; font-size: 12px; }
.rd-csv th.rd-rn { background: var(--rd-soft); z-index: 2; }
/* a value that is on its way, and one with more to it than the cell shows, which a click opens */
.rd-csv .rd-wait::before { content: ""; display: inline-block; width: min(4rem, 70%); height: .5em; border-radius: 3px; background: var(--rd-rule); }
.rd-csv .rd-on { background: var(--rd-sel); color: var(--rd-sel-fg); } .rd-csv .rd-on :is(button, small, i) { color: inherit; }
.rd-csv .rd-cut { cursor: pointer; } .rd-csv .rd-cut:hover { background: var(--rd-hover); } .rd-csv td:focus-visible { outline-offset: -2px; }
.rd-val p { max-height: 60vh; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
/* the list of columns; its rows are drawn as the table's are */
.rd-pick { position: absolute; z-index: 3; right: .7rem; width: min(22rem, 100% - 1.4rem); padding: .6rem; background: var(--rd-bg);
  border: 1px solid var(--rd-rule); border-radius: 10px; box-shadow: var(--rd-shadow); }
.rd-pick input { width: 100%; height: 34px; padding: 0 .6rem; font: inherit; font-size: 14px; color: inherit; background: var(--rd-bg);
  border: 1px solid var(--rd-btn-rule); border-radius: 7px; }
.rd-pick input::placeholder { color: var(--rd-muted); opacity: 1; }
.rd-pick > div:not(.rd-pl) { display: flex; align-items: center; gap: .4rem; margin: .5rem 0; font-size: 13px; color: var(--rd-muted); }
.rd-pick [role=status] { margin-left: auto; }
.rd-pl { position: relative; max-height: 45vh; overflow: auto; overscroll-behavior: contain; } .rd-pl:focus-visible { outline-offset: -2px; }
.rd-pl [role=option] { position: absolute; left: 0; right: 0; height: var(--rd-rh); padding: 0 .4rem; display: flex; align-items: center; gap: .5rem;
  font-size: 14px; white-space: pre; border-radius: 5px; cursor: pointer; }
.rd-pl [role=option]:hover { background: var(--rd-hover); } .rd-pl:focus-visible .rd-at { background: var(--rd-sel); }
.rd-pl [role=option]::before { content: ""; flex: none; width: 16px; height: 16px; line-height: 15px; text-align: center; font-size: 12px;
  border: 1px solid var(--rd-btn-rule); border-radius: 4px; }
.rd-pl [aria-selected=true]::before { content: "\\2713"; color: var(--rd-bg); background: var(--rd-link); border-color: var(--rd-link); }
.rd-pl span { overflow: hidden; text-overflow: ellipsis; } .rd-pl small { flex: none; max-width: 40%; margin-left: auto; overflow: hidden; text-overflow: ellipsis; color: var(--rd-muted); }

/* notebook: nbconvert's markup in the Reader's look. The containment keeps an output
   that places itself over the window (position: fixed) inside the notebook. */
.rd-nb { max-width: 56rem; contain: layout paint; }
.rd-nb .cell { margin: 0 0 1.15rem; } .rd-nb .text_cell > .prompt { display: none; }
.rd-nb .rd-md > :last-child { margin-bottom: 0; } .rd-nb .rd-md h2 { margin-top: 1.1em; }
.rd-nb .anchor-link { visibility: hidden; padding-left: .35em; } .rd-nb :is(h1, h2, h3, h4, h5, h6):hover > .anchor-link { visibility: visible; }
.rd-nb .input_prompt { font: 12px/1.55 ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
  color: var(--rd-muted); white-space: nowrap; }
.rd-nb .input_area { border: 1px solid var(--rd-line); border-left: 3px solid var(--rd-link); border-radius: 5px; background: var(--rd-soft); }
.rd-nb .input_area pre { margin: 0; padding: .65rem .85rem; overflow-x: auto; font-size: 13px; line-height: 1.55; }
.rd-nb .output_area { padding: .6rem 0 0; }
.rd-nb .output_subarea { overflow-x: auto; }
.rd-nb .output_text pre { margin: 0; font-size: 13px; line-height: 1.5; }
.rd-nb .output_subarea > img { display: block; max-width: min(100%, 44rem); height: auto; background: #fff;
  border: 1px solid var(--rd-line); border-radius: 4px; }
.rd-nb .output_html:not(.rd-own) table { border-collapse: collapse; border: 0; font-size: 13.5px; font-variant-numeric: tabular-nums; }
.rd-nb .output_html:not(.rd-own) :is(th, td) { padding: .28rem .9rem; border: 0; border-bottom: 1px solid var(--rd-line);
  text-align: right; white-space: nowrap; }
.rd-nb .output_html:not(.rd-own) thead th { border-bottom-color: var(--rd-rule); }
.rd-nb .output_html:not(.rd-own) :is(th, td):first-child { text-align: left; font-weight: 600; }
/* An output that brings its own look or program was made for a white page: it gets one,
   in every theme, with the colours of Jupyter's light theme for those that ask for them
   and a link's colour for white. */
.rd-nb :is(.output_widget_view, .mermaid, :is(.rd-own, .output_javascript):has(> :not(script, style, link, title))) { background: #fff; color: #1a1a1a;
  color-scheme: light; padding: .5rem; border-radius: 4px; --rd-link: #0b5ed7;
  --jp-content-font-color0: #000; --jp-content-font-color1: #1a1a1a; --jp-content-font-color2: #5f6368;
  --jp-content-font-color3: #8a8f94; --jp-layout-color0: #fff; --jp-layout-color1: #fff; --jp-layout-color2: #eee;
  --jp-border-color1: #ccc; --jp-border-color2: #ddd; }
:where(.rd-own, .output_widget_view, .output_javascript) button { background: revert; border: revert; padding: revert; }
@ANSI@
.ansi-bold { font-weight: 700; } .ansi-underline { text-decoration: underline; }
.rd-nb [data-ink] { color: var(--rd-ink) !important; }
/* swapped: whole when both are the page's own, else the one colour given as text or as ground */
.ansi-default-inverse-bg { background: var(--rd-soft); } .ansi-default-inverse-fg.ansi-default-inverse-bg { color: var(--rd-bg); background: var(--rd-fg); }
.rd-nb .output_stderr { border-left: 3px solid var(--rd-yellow); padding-left: .7rem; }
.rd-nb .output_error { border-left: 3px solid var(--rd-red); padding-left: .7rem; }

/* An image keeps white behind it in every theme: a figure with a transparent
   ground is drawn for paper. A drawing (.rd-vec) fills the pane, a picture is
   only ever made smaller. */
.rd-imgv { display: flex; align-items: center; justify-content: center; background: var(--rd-soft); }
.rd-imgv img { max-width: 100%; max-height: 100%; background: #fff; border-radius: 4px;
  box-shadow: 0 1px 5px rgba(0,0,0,.18); }
.rd-imgv img.rd-vec { width: 100%; max-width: 66rem; object-fit: contain; }
/* What the browser shows itself assumes a white page, whatever the theme. */
.rd-panev { display: flex; background: var(--rd-soft); }
.rd-panev iframe { flex: 1; min-width: 0; border: 0; border-radius: 4px; background: #fff; color-scheme: light; }

.rd-toast { position: fixed; left: 50%; bottom: 20px; transform: translateX(-50%); z-index: 60;
  width: max-content; max-width: 92%; max-height: 60vh; overflow: auto; padding: .45rem .9rem; border-radius: 8px; background: var(--rd-fg);
  color: var(--rd-bg); font-size: 13.5px; overflow-wrap: anywhere; white-space: pre-line; }

/* Upload: where a drop would go. The boxes: about names that are taken, for a new name,
   and before a delete. */
.rd-into { outline: 2px solid var(--rd-link); outline-offset: -2px; } :is(.rd-tr, tr).rd-into { background: var(--rd-sel); }
.rd-ask { width: min(32rem, 92vw); padding: 1.1rem 1.2rem; border: 1px solid var(--rd-rule); border-radius: 10px;
  background: var(--rd-bg); color: var(--rd-fg); box-shadow: var(--rd-shadow); }
.rd-ask::backdrop { background: rgba(0,0,0,.45); }
.rd-ask h2 { margin: 0 0 .6rem; font-size: 16px; overflow-wrap: anywhere; } .rd-ask p { margin: 0 0 1rem; font-size: 14px; }
.rd-ask ul { margin: 0 0 .8rem; padding: .5rem .8rem; max-height: 40vh; overflow: auto; list-style: none; font-size: 14px;
  background: var(--rd-soft); border-radius: 6px; overflow-wrap: anywhere; }
.rd-ask input { width: 100%; height: 38px; margin: 0 0 1rem; padding: 0 .6rem; font: inherit; font-size: 16px; color: inherit;
  background: var(--rd-bg); border: 1px solid var(--rd-btn-rule); border-radius: 7px; }
.rd-ask p { overflow-wrap: anywhere; } .rd-ask p:empty { display: none; }
.rd-ask form > div { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: .5rem; }
.rd-ask .rd-btn { padding: .4rem .9rem; font-size: 14px; }
@media (prefers-reduced-motion: reduce) { * { transition: none !important; } }

/* ---- wide: the tree beside the page ---- */
@media (min-width: @PHONE@.02px) {
  .rd-phone { display: none !important; }
  .rd-top { gap: .55rem; padding: 0 .7rem; }
  .rd-top .rd-ib { height: 32px; min-width: 32px; padding: 0 .45rem; font-size: 13.5px; }
  .rd-top .rd-theme { border: 1px solid var(--rd-btn-rule); background: var(--rd-soft);
    color: var(--rd-fg); padding: 0 .7rem; }
  .rd-crumb { flex: 1; min-width: 0; display: flex; align-items: center; gap: .4rem; font-size: 14px;
    padding-left: .35rem; overflow: hidden; white-space: nowrap; }
  .rd-crumb a { overflow: hidden; text-overflow: ellipsis; flex-shrink: 3; min-width: 1.5em; padding: .2rem 0; }
  .rd-crumb b { overflow: hidden; text-overflow: ellipsis; font-weight: 600; }
  .rd-crumb i { color: var(--rd-muted); font-style: normal; }
  .rd-find { flex: 0 1 27rem; min-width: 15rem; height: 34px; gap: .45rem; padding: 0 .3rem 0 .6rem; font-size: 14px;
    border: 1px solid var(--rd-btn-rule); border-radius: 8px; background: var(--rd-bg); }
  .rd-find:focus-within { border-color: var(--rd-link); box-shadow: 0 0 0 1px var(--rd-link); } .rd-find > svg { color: var(--rd-muted); }
  .rd-top #rd-clear { width: 22px; height: 22px; min-width: 0; padding: 0; }
  .rd-tree, .rd-split { position: sticky; top: var(--rd-th); height: calc(var(--rd-vh) - var(--rd-th)); }
  .rd-tree { width: var(--rd-tw, 300px); max-width: 50%; --rd-step: 15px; --rd-guide: 10px; }
  :root[data-tree=hidden] .rd-tree, :root[data-tree=hidden] .rd-split { display: none; }
  .rd-split { flex: none; width: 7px; margin: 0 -3px; z-index: 4; cursor: col-resize; touch-action: none; }
  .rd-split::before { content: ""; position: absolute; inset: 0 3px; background: var(--rd-rule); }
  .rd-split:hover::before, .rd-split.rd-drag::before, .rd-split:focus-visible::before {
    inset: 0 2px; background: var(--rd-link); }
  .rd-thead .rd-ib { width: 26px; height: 26px; }
  .rd-tr { height: 27px; font-size: 14px; } .rd-tw { width: 20px; }
  #rd-menu > * { padding: .3rem 1.2rem .3rem .6rem; font-size: 14px; }
  /* The strip gives way by its OWN width, which the tree's edge changes too: first the
     buttons drop their words (sooner beside a markdown file's switch), then, where the
     facts and the buttons do not fit side by side, the buttons take a second row. */
  .rd-fh { min-height: 60px; padding: .45rem 1.5rem; column-gap: .7rem; flex-wrap: wrap; container-type: inline-size; }
  .rd-who { flex: 1 1 min-content; } .rd-acts { flex: 0 1 auto; flex-wrap: wrap; justify-content: flex-end; }
  .rd-note { padding: .4rem 1.5rem; }
  .rd-meta { display: block; padding-left: calc(16px + .45rem); }
  .rd-pad { padding: 1.5rem 1.5rem 4rem; }
  .rd-doc { padding: 1.9rem 2rem 5rem; } .rd-doc > .rd-md { margin-inline: auto; }
  .rd-fold { padding: .6rem .8rem 4rem; }
  .rd-ft { max-width: 66rem; }
  .rd-ft td { padding: 0 .7rem; font-size: 14px; color: var(--rd-muted); }
  .rd-ft td.rd-nm { padding: 0; font-size: 14.5px; } .rd-nm a { padding: .36rem .7rem; }
  .rd-ft th:first-child { width: 48%; } .rd-ft .rd-sz { text-align: right; } .rd-ft td.rd-sz { padding-right: 1.7rem; }
  .rd-readme { margin: 2rem .7rem 0; max-width: 64.6rem; border: 1px solid var(--rd-rule); border-radius: 9px; }
  .rd-readme > header { padding: .55rem 1rem; border-bottom: 1px solid var(--rd-line);
    background: var(--rd-pane); border-radius: 9px 9px 0 0; }
  .rd-readme .rd-md { padding: 1.5rem 1.6rem 1rem; max-width: 49rem; }
  .rd-imgv { padding: 1.5rem; } .rd-panev { padding: 1.25rem; }
  .rd-doc > .rd-nb { margin-inline: auto; }
  .rd-nb .input { display: grid; grid-template-columns: 3.6rem minmax(0, 1fr); }
  .rd-nb .input_prompt { justify-self: end; padding: .7rem .6rem 0 0; } .rd-nb :is(.output_wrapper, .text_cell) { margin-left: 3.6rem; }
}
/* Two panes with little room: the theme button drops its word at the approved design's
   width; the strip's buttons do at the width where theirs no longer fit (see .rd-fh). */
@media (min-width: @PHONE@.02px) and (max-width: 1020px) {
  .rd-theme .rd-wide { display: none !important; } .rd-find { flex-basis: 21rem; } .rd-crumb { min-width: 7rem; } }
@container (max-width: 910px) { .rd-acts:has(.rd-seg) .rd-btn span { display: none; } }
@container (max-width: 740px) { .rd-acts .rd-btn span { display: none; } }
@container (max-width: 400px) { .rd-who { flex-basis: 100%; } .rd-meta { white-space: normal; } }

/* ---- phone: one column, the tree in a drawer ---- */
@media (max-width: @PHONE@px) {
  :root { --rd-th: 53px; --rd-sh: 50px; }
  :root.rd-drawer { overflow: hidden; }
  .rd-wide { display: none !important; }
  .rd-top { padding: 0 .25rem; }
  .rd-top .rd-ib { width: 44px; height: 44px; flex: none; } .rd-top .rd-ib svg { width: 20px; height: 20px; }
  /* The search takes the bar's place, in two rows: the box, then where to look. */
  .rd-find { display: none; } .rd-finding { --rd-th: 101px; } .rd-finding .rd-top > :not(.rd-find) { display: none; }
  .rd-finding .rd-find { display: flex; flex-wrap: wrap; width: 100%; }
  .rd-find input { height: 52px; font-size: 16px; } #rd-t-back svg { transform: rotate(180deg); }
  .rd-find .rd-seg { flex: 1 0 90%; margin: 0 .6rem .6rem; } .rd-find .rd-seg button { flex: 1; height: 36px; font-size: 14px; }
  .rd-here { flex: 1; min-width: 0; display: flex; align-items: center; }
  .rd-here > a { width: 36px; height: 44px; display: grid; place-items: center; flex: none; }
  .rd-here > a svg { width: 18px; height: 18px; transform: rotate(180deg); }
  .rd-here > div { min-width: 0; line-height: 1.25; padding: 0 .3rem; } .rd-here > div:first-child { padding-left: .6rem; }
  .rd-here b, .rd-here small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .rd-here b { font-size: 16px; font-weight: 650; } .rd-here small { font-size: 12px; color: var(--rd-muted); }
  .rd-shade { position: fixed; inset: var(--rd-th) 0 0; z-index: 19; background: rgba(0,0,0,.45); opacity: 0;
    pointer-events: none; transition: opacity .18s; }
  .rd-drawer .rd-shade { opacity: 1; pointer-events: auto; }
  .rd-tree { position: fixed; inset: var(--rd-th) auto 0 0; width: min(86%, 340px); z-index: 20;
    transform: translateX(-102%); visibility: hidden; transition: transform .18s, visibility 0s .18s;
    background: var(--rd-bg); --rd-step: 16px; --rd-guide: 17px; }
  .rd-drawer .rd-tree { transform: none; visibility: visible; transition: transform .18s; box-shadow: var(--rd-shadow); }
  .rd-split { display: none; }
  .rd-thead { height: 52px; padding: 0 .3rem 0 1rem; font-size: 15px; color: var(--rd-fg);
    border-bottom: 1px solid var(--rd-line); }
  .rd-thead .rd-ib { width: 44px; height: 44px; } .rd-tlist { padding-top: .4rem; }
  .rd-tr { height: 42px; font-size: 15.5px; } .rd-tw { width: 34px; }
  .rd-note { padding: .4rem 1rem; }
  .rd-fh { min-height: 46px; padding: .2rem .4rem .2rem 1rem; } .rd-fh h1 { display: none; }
  .rd-fold-h .rd-btn { height: 36px; padding: 0 .8rem; }
  .rd-who { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .rd-dots { width: 42px; height: 42px; }
  .rd-pop { right: 4px; top: 42px; } .rd-pop > * { min-height: 44px; padding: 0 1.2rem 0 .8rem; }
  .rd-pad, .rd-doc { padding: 1.1rem 1rem 4rem; } .rd-md h1 { font-size: 1.5em; }
  .rd-ft, .rd-ft tbody { display: block; } .rd-ft thead { display: none; }
  .rd-ft tr { display: grid; grid-template-columns: auto 1fr; column-gap: .45rem;
    padding: .5rem 1rem .55rem; border-bottom: 1px solid var(--rd-line); }
  .rd-ft td { border: 0; padding: 0; font-size: 13px; color: var(--rd-muted); line-height: 1.3; }
  .rd-ft td.rd-nm { grid-column: 1 / -1; font-size: 16px; line-height: inherit; } .rd-kd { display: none; }
  .rd-ft td.rd-sz { padding-left: calc(16px + .55rem); }
  .rd-ft td.rd-mo::before { content: "\\00b7"; margin-right: .45rem; }
  .rd-fold { padding-bottom: 4rem; }
  .rd-readme { padding: 0 1rem; margin-top: 1.6rem; }
  .rd-readme > header { padding-bottom: .9rem; color: var(--rd-muted); }
  .rd-imgv { padding: .6rem; } .rd-panev { padding: .7rem; }
  .rd-seg a { height: 32px; padding: 0 .7rem; font-size: 13px; }
  .rd-code { font-size: 12.5px; --rd-no: calc(var(--rd-digits) * 1ch + 1.1rem); }
  .rd-rf > .rd-rh { padding: .65rem .7rem; } .rd-rl { padding: .55rem .7rem; } .rd-rl b { min-width: 2.4rem; }
  .rd-rl span { white-space: pre-wrap; overflow-wrap: anywhere; } .rd-rest { padding-left: 4rem; }
  .rd-lines > div { padding-right: .7rem; } .rd-lines > div::before { padding-right: .6rem; }
  .rd-tv { --rd-rh: 34px; --rd-aw: 49px; --rd-ew: 12px; } .rd-edges span::before { background: var(--rd-btn-rule); } .rd-csv th { height: 44px; } .rd-csv th .rd-cn { padding-left: .7rem; } .rd-by { font-size: 14px; border-left: 1px solid var(--rd-line); }
  .rd-tn:has(.rd-ts:not(:empty)) > :first-child { display: none; } .rd-ts { flex: 1 1 0; line-height: 1.25; } .rd-csv { font-size: 13px; } .rd-csv th, .rd-csv td { padding: 0 .7rem; }
  .rd-tn > :first-child { flex: 1 1 0; } .rd-tn [role=alert] { order: 1; flex-basis: 100%; } .rd-tn [role=alert]:empty { display: none; }
  .rd-tn .rd-btn, .rd-pick .rd-btn { height: 36px; padding: 0 .8rem; } .rd-pick input { height: 42px; font-size: 16px; } .rd-pl { --rd-rh: 42px; }
  .rd-nb .input_prompt { margin: 0 0 .2rem; } .rd-nb .input_area pre { font-size: 12.5px; }
  .rd-nb .output_html:not(.rd-own) :is(th, td) { padding: .3rem .65rem; }
}

/* ---- paper: the item alone, under its name. Paper does not scroll sideways, so long
   lines wrap; a note stays, because it says what of the file is not there. ---- */
@media print {
  .rd-top, .rd-tree, .rd-split, .rd-shade, .rd-acts, .rd-note:has(+ .rd-panev), .rd-toast, #rd-menu, .rd-tn button, .rd-pick, button.rd-rest, .rd-empty .rd-btn { display: none !important; }
  .rd-fh { position: static; } .rd-fh h1 { display: flex; }
  .rd-code, .rd-csvw, .rd-nb .output_subarea { overflow: visible; }
  .rd-tv, .rd-csvw { height: auto !important; } .rd-tb, .rd-csvc, .rd-csv, .rd-csv :is(th, .rd-rn, button) { position: static; max-height: none; } .rd-csv :is(td, th, .rd-rn) > button { width: auto; padding: 0; } .rd-csv .rd-by, .rd-edges { display: none; }
  .rd-csvc, .rd-csv { width: auto !important; margin: 0 !important; overflow: visible; } .rd-csv td { white-space: pre-wrap; overflow-wrap: anywhere; }
  .rd-lines { width: auto; } .rd-lines > div, .rd-rl span, .rd-nb pre { white-space: pre-wrap; overflow-wrap: anywhere; }
  .rd-nb { contain: none; } .rd-nb [data-ink] { color: var(--rd-ink-paper) !important; background: none !important; }
}
""".replace("@PHONE@", str(_PHONE_MAX_PX))

# A terminal's eight colours, as nbconvert names them in a traceback or a program's
# coloured output, in the theme's colours. Black and white are the page's text, and as a
# ground the one of code.
_CSS = _CSS.replace("@ANSI@", "\n".join(
    f".ansi-{name}-fg, .ansi-{name}-intense-fg {{ color: var(--rd-{tone}); }} "
    f".ansi-{name}-bg, .ansi-{name}-intense-bg {{ background: var(--rd-{ground}); }}"
    for name, tone, ground in (("black", "fg", "soft"), ("white", "muted", "soft"),
                               *((c, c, "on-" + c) for c in ("red", "green", "yellow", "blue", "magenta", "cyan")))))

# The page's script. Kept OUT of the f-string in _frame: a literal brace inside
# that literal is a replacement field.
#
# IT MUST STAY SYNCHRONOUS AND IN THE HEAD, handlers included. Every page here is a
# fresh document, so a theme, a tree width or a hidden tree applied from the body
# would paint wrong first on every navigation — and the top bar is the first thing
# in the body, tappable the moment it paints, while a 4 MiB text render is still
# arriving over a phone connection. A handler defined at the END of the body does
# not exist yet for all of that time, so every early tap is silently ignored
# (measured: throttled to 250 kbps, a real click changed nothing and logged a
# ReferenceError to a console no phone user opens). So the listeners sit on the
# document, and look their element up when they fire.
#
# Every stored value is validated before it is used, so junk in a key never
# reaches the page: it then behaves as with nothing stored. Every storage access
# is wrapped. It is first-party here (the webui frames this on the same host, and
# partitioning ignores the port), but a private window, a policy, or an opaque
# origin can still make even a READ throw — in which case a control works for this
# page and the next page starts from the defaults.
#
# @NEVER@ lets a drop leave a hidden folder out without reading what is in it; the server
# refuses hidden names itself (_upload_place).
#
# What is kept, and where: the theme last sent, the button's switch, the tree's width, whether it is hidden and
# whether long lines wrap are preferences (localStorage). WHICH FOLDERS ARE OPEN and how far the tree is
# scrolled belong to this visit (sessionStorage): every folder walked through stays
# open, and each open one is a request at each page load, so a list kept for good
# would grow for as long as the project lives. What came of an upload, a rename or a delete is
# kept there too, for the one page load that shows it.

_NAME_ROOT = "workspace"     # what the Reader calls the workspace folder itself

_HEAD_JS = """
(function () {
  var root = document.documentElement;
  var phone = window.matchMedia('(max-width: @PHONE@px)');
  function one(s, within) { return (within || document).querySelector(s); }
  function read(area, key) { try { return window[area].getItem(key); } catch (e) { return null; } }
  function write(area, key, value) { try { window[area].setItem(key, value); } catch (e) { /* this page only */ } }

  /* A page opened in a frame by another page of this Reader (a markdown file with an
     <iframe> or <object>): the author meant the file, so show it alone. A page that
     only wraps a file's bytes gives way to them, any other hides what stands around
     its content (data-framed, in the styles). The web interface frames the Reader from
     another address, where reading the parent's address throws: the page stays whole. */
  var framed = false;
  try { framed = window.parent !== window && window.parent.location.host === window.location.host; }
  catch (e) { /* framed from another address */ }
  if (framed && root.hasAttribute('data-bytes')) {
    window.location.replace(window.location.pathname.replace(/^\\/(view|tree)\\//, '/raw/'));
  }
  root.toggleAttribute('data-framed', framed);

  /* ---- the colours ----
     The web interface sends them to the page it frames, at each load and at each change
     (sendReaderTheme in webui/static/app.js, whose comment has the same shape):
       {rs: 'webui', v: 1, readerTheme: {theme: COLORS, other: COLORS}}
       COLORS = {tone: 'dark' | 'light', and '#rrggbb' under each of NAMES}
     `other` is what the button switches to, of the other tone. A message that is not
     exactly this is ignored whole. What came last is kept, for the next page to start in. */
  var NAMES = ['bg', 'fg', 'muted', 'line', 'accent', 'comment', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan'];
  /* RS's Dark and Light, for a page that was never sent any: a copy of what readerColors
     in webui/static/app.js gives for them. Change both. */
  var OWN = {
    dark: { tone: 'dark', bg: '#1e1e1e', fg: '#e0e0e0', muted: '#aaaaaa', line: '#444444', accent: '#66cc99', comment: '#767676',
      red: '#cc0403', green: '#19cb00', yellow: '#cecb00', blue: '#0d73cc', magenta: '#cb1ed1', cyan: '#0dcdcd' },
    light: { tone: 'light', bg: '#fafafa', fg: '#1f1f1f', muted: '#555555', line: '#d0d0d0', accent: '#3a8a3a', comment: '#676767',
      red: '#c91b00', green: '#00c200', yellow: '#c7c400', blue: '#0225c7', magenta: '#ca30c7', cyan: '#00c5c7' }
  };
  /* The least contrast of a text with its ground: WCAG's for text of normal size (1.4.3). */
  var CONTRAST = 4.5;
  /* How much of the text's colour a grey ground has, and of the accent's a selection: what
     the Reader's grounds had before it took themes. Twice as much leaves a faint palette's
     colours no way to stay apart and be read, half of it is not seen on most screens. */
  var PANE = .03, ROW = .02, SOFT = .05, HOVER = .09, SEL = .16;
  /* A thin line's share of the border's colour, and how much of the text's the edge of a field
     has over the border's: as in the Reader's own palettes too. */
  var THIN = .6, EDGE = .25;
  /* How much yellow a search mark has: at .4 not even white can be read on Dracula's.
     And how much of its colour the ground of a program's coloured output has, and the line
     an address names: every colour of code must be readable there, so more of it turns
     them all paler (at .25 half of Nord's red is white). */
  var MARK = .3, TINT = .12;

  function has(o, names) {
    return !!o && typeof o === 'object' && Object.keys(o).length === names.length
      && names.every(function (n) { return Object.prototype.hasOwnProperty.call(o, n); });
  }
  function isTheme(t) {
    return has(t, ['tone'].concat(NAMES)) && (t.tone === 'dark' || t.tone === 'light')
      && NAMES.every(function (n) { return typeof t[n] === 'string' && /^#[0-9a-f]{6}$/i.test(t[n]); });
  }
  function isPair(p) { return has(p, ['theme', 'other']) && isTheme(p.theme) && isTheme(p.other) && p.theme.tone !== p.other.tone; }

  function parts(colour) { return [1, 3, 5].map(function (i) { return parseInt(colour.slice(i, i + 2), 16); }); }
  function blend(from, to, share) {
    var end = parts(to);
    return '#' + parts(from).map(function (v, i) {
      return Math.round(v + (end[i] - v) * share).toString(16).padStart(2, '0');
    }).join('');
  }
  /* the contrast of two colours, as WCAG defines it */
  function luminance(colour) {
    var v = parts(colour).map(function (c) { c /= 255; return c <= .04045 ? c / 12.92 : Math.pow((c + .055) / 1.055, 2.4); });
    return .2126 * v[0] + .7152 * v[1] + .0722 * v[2];
  }
  function contrast(a, b) {
    a = luminance(a); b = luminance(b);
    return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
  }
  /* `colour`, moved towards white or black, whichever is seen better there, until it can be read on each of `grounds` */
  function readable(colour, grounds) {
    var end = contrast('#ffffff', grounds[0]) > contrast('#000000', grounds[0]) ? '#ffffff' : '#000000', moved = colour;
    for (var i = 1; i <= 100 && grounds.some(function (g) { return contrast(moved, g) < CONTRAST; }); i++) moved = blend(colour, end, i / 100);
    return moved;
  }
  var HUES = ['red', 'green', 'yellow', 'blue', 'magenta', 'cyan'];
  /* what coloured text stands on: the page, a block of code, the six tints */
  function codeGrounds(c) { return [c.bg, c.soft].concat(HUES.map(function (h) { return c['on-' + h]; })); }
  /* The page's colours, each --rd-<name>, from a theme's twelve. */
  function colours(t) {
    var c = { bg: t.bg, pane: blend(t.bg, t.fg, PANE), row: blend(t.bg, t.fg, ROW), soft: blend(t.bg, t.fg, SOFT),
      hover: blend(t.bg, t.fg, HOVER), sel: blend(t.bg, t.accent, SEL), mark: blend(t.bg, t.yellow, MARK),
      rule: t.line, line: blend(t.bg, t.line, THIN), 'btn-rule': blend(t.line, t.fg, EDGE) };
    HUES.forEach(function (h) { c['on-' + h] = blend(t.bg, t[h], TINT); });
    var code = codeGrounds(c), page = code.concat(c.hover, c.sel);   /* c.pane and c.row lie between c.bg and c.soft */
    c.fg = readable(t.fg, page);
    c.muted = readable(t.muted, page);
    c.link = readable(t.accent, [c.bg, c.hover]);
    c['sel-fg'] = readable(t.accent, [c.sel, c.hover]);
    c['mark-fg'] = readable(t.fg, [c.mark]);
    HUES.forEach(function (h) { c[h] = readable(t[h], code); });
    /* a comment stands back behind the text: Solarized Light's would be its darkest colour */
    c.comment = readable(contrast(t.comment, t.bg) > contrast(t.fg, t.bg) ? t.muted : t.comment, code);
    return c;
  }
  function paint(rule, t) {
    var style = one('style').sheet.cssRules[rule].cssRules[0].style, c = colours(t);
    style.setProperty('color-scheme', t.tone);
    for (var name in c) style.setProperty('--rd-' + name, c[name]);
    return c;
  }
  var paper = paint(1, Object.assign({}, OWN.light, { bg: '#ffffff' })), screen;
  /* A program's output can have colours beyond the terminal's eight, which nbconvert writes on
     the text itself: they are moved like the theme's, for the screen and for paper. */
  function ink() {
    var known = {};
    function hex(rgb) {
      return /^rgb\\(/.test(rgb) ? '#' + rgb.match(/\\d+/g).map(function (v) { return (+v).toString(16).padStart(2, '0'); }).join('') : '';
    }
    document.querySelectorAll('.output_text pre span[style]').forEach(function (s) {
      var own = hex(s.style.color), on = hex(s.style.backgroundColor), at = own + '/' + on, k = known[at] = known[at] || {
        '--rd-ink': readable(own || screen.fg, on ? [on] : codeGrounds(screen)),
        '--rd-ink-paper': readable(own || paper.fg, codeGrounds(paper)) };
      s.setAttribute('data-ink', '');
      for (var name in k) s.style.setProperty(name, k[name]);
    });
  }
  document.addEventListener('DOMContentLoaded', ink);

  /* `sent` is the pair that came last, or null; `switched` the tone of the theme the button
     was pressed on, whose place `other` then has. */
  var sent = null, switched = '', system = window.matchMedia('(prefers-color-scheme: dark)');
  function recall() {
    try { sent = JSON.parse(read('localStorage', 'rs-reader-colours')); } catch (e) { sent = null; }
    if (!isPair(sent)) sent = null;
    switched = read('localStorage', 'rs-reader-switched');
  }
  function pair() { return sent || (system.matches ? { theme: OWN.dark, other: OWN.light } : { theme: OWN.light, other: OWN.dark }); }
  function dress() {
    var p = pair(), t = switched === p.theme.tone ? p.other : p.theme;
    root.setAttribute('data-theme', t.tone);
    screen = paint(0, t);
    ink();
  }
  function switchTheme() {
    var tone = pair().theme.tone;
    switched = switched === tone ? '' : tone;
    write('localStorage', 'rs-reader-switched', switched);
    dress();
  }
  recall();
  dress();
  system.addEventListener('change', dress);
  /* another page of this Reader was sent a theme or switched: one framed in this page, or the one that frames it */
  window.addEventListener('storage', function (e) {
    if (e.key === null || e.key === 'rs-reader-colours' || e.key === 'rs-reader-switched') { recall(); dress(); }
  });
  window.addEventListener('message', function (e) {
    if (framed || window.parent === window || e.source !== window.parent) return;
    var from;
    try { from = new URL(e.origin); } catch (_) { return; }
    if (from.protocol !== 'https:' || from.hostname !== window.location.hostname) return;
    var d = e.data;
    if (!has(d, ['rs', 'v', 'readerTheme']) || d.rs !== 'webui' || d.v !== 1 || !isPair(d.readerTheme)) return;
    var text = JSON.stringify(d.readerTheme);
    if (text === JSON.stringify(sent)) return;      /* sent again at each load: the switch holds */
    sent = d.readerTheme; switched = '';
    write('localStorage', 'rs-reader-colours', text); write('localStorage', 'rs-reader-switched', '');
    dress();
  });

  if (read('localStorage', 'rs-reader-tree') === 'hidden') root.setAttribute('data-tree', 'hidden');
  function setWidth(w) {
    w = Math.min(@TREE_MAX@, Math.max(@TREE_MIN@, w));
    root.style.setProperty('--rd-tw', w + 'px');
  }
  var stored = parseInt(read('localStorage', 'rs-reader-tree-width'), 10);
  if (stored) setWidth(stored);
  function keepWidth() {
    var w = one('#rd-tree').offsetWidth;
    one('#rd-split').setAttribute('aria-valuenow', w);
    write('localStorage', 'rs-reader-tree-width', w);
  }

  /* ---- long lines: wrapped on a phone and not on a wide page, until the reader chooses ---- */
  var wrap = read('localStorage', 'rs-reader-wrap');
  window.rdWrap = function () {
    root.toggleAttribute('data-wrap', wrap === 'on' || (wrap !== 'off' && phone.matches));
    var b = one('.rd-btn[data-wraps]');
    if (b) b.setAttribute('aria-pressed', root.hasAttribute('data-wrap'));
  };
  window.rdWrap();

  /* ---- the tree ---- */
  var open = new Set(), filled = false;
  function keepOpen() { write('sessionStorage', 'rs-reader-open', JSON.stringify(Array.from(open))); }
  function kidsOf(tw) { return tw.closest('.rd-tr').nextElementSibling; }
  function load(tw) {
    var kids = kidsOf(tw);
    if (!kids.hasAttribute('data-load')) return Promise.resolve();
    kids.removeAttribute('data-load');
    return fetch('/list/' + tw.dataset.p).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.text();
    }).then(function (rows) { kids.innerHTML = rows; }, function () {
      kids.setAttribute('data-load', '');
      kids.innerHTML = '<div class="rd-tnone">This folder could not be loaded.</div>';
    });
  }
  function show(tw, on) {
    tw.setAttribute('aria-expanded', on);
    kidsOf(tw).hidden = !on;
    return on ? load(tw) : Promise.resolve();
  }
  function toggle(tw) {
    var on = tw.getAttribute('aria-expanded') !== 'true';
    if (!tw.closest('#rd-hits')) {      /* the narrowed tree is not the one to remember */
      if (on) open.add(tw.dataset.p); else open.delete(tw.dataset.p);
      keepOpen();
    }
    show(tw, on);
  }
  function keepScroll() { write('sessionStorage', 'rs-reader-tree-scroll', one('#rd-tlist').scrollTop); }
  function scrollTree() {
    var list = one('#rd-tlist'), cur = one('.rd-cur', list);
    if (one('#rd-full').hidden) return;
    list.scrollTop = parseInt(read('sessionStorage', 'rs-reader-tree-scroll'), 10) || 0;
    if (!cur) return;
    var y = cur.getBoundingClientRect().top - list.getBoundingClientRect().top;
    if (y < 0 || y > list.clientHeight - 40) list.scrollTop += y - list.clientHeight / 3;
  }
  /* Opens the folders that were open on the last page and are not drawn yet, one
     level at a time: a folder's row exists only once its parent's rows do. Runs
     when the tree is first on screen, so a phone that never opens the drawer asks
     for nothing. */
  function fill() {
    if (filled) return;
    filled = true;
    (function level() {
      var next = Array.from(document.querySelectorAll('#rd-full .rd-tw[aria-expanded=false]'))
        .filter(function (tw) { return open.has(tw.dataset.p); });
      if (!next.length) return scrollTree();
      Promise.all(next.map(function (tw) { return show(tw, true); })).then(level);
    })();
  }
  function treeShown() { return !framed && !phone.matches && root.getAttribute('data-tree') !== 'hidden'; }
  /* Called by the page right after the tree's markup, before the rest arrives. */
  window.rdTree = function () {
    try { open = new Set(JSON.parse(read('sessionStorage', 'rs-reader-open')) || []); } catch (e) { /* junk */ }
    document.querySelectorAll('.rd-tw[aria-expanded=true]').forEach(function (tw) { open.add(tw.dataset.p); });
    keepOpen();
    one('#rd-t-tree').setAttribute('aria-expanded', root.getAttribute('data-tree') !== 'hidden');
    one('#rd-split').setAttribute('aria-valuenow', one('#rd-tree').offsetWidth);
    scrollTree();
    narrow();
  };
  window.addEventListener('pagehide', function () { if (filled && !one('#rd-full').hidden) keepScroll(); });
  phone.addEventListener('change', function () { drawer(false); window.rdWrap(); narrow(); });
  function drawer(on) { root.classList.toggle('rd-drawer', on); }

  /* ---- search. What is looked for (q) and where (in) stand in the page's address, so that
     Back and a reload keep them; the box is filled from there. Names narrow the tree as they
     are typed where a tree is on screen. Everything else is a page of results, /search,
     which knows the page it was asked from (at) and leads back to it. ---- */
  var mode = 'names', results = window.location.pathname === '/search', typing, asking, busy;
  root.classList.toggle('rd-finding', results);
  function text() { return one('#rd-q').value.trim(); }
  function address(to, q) {
    var u = new URL(to, window.location.href);
    if (q) { u.searchParams.set('q', q); u.searchParams.set('in', mode); }
    else { u.searchParams.delete('q'); u.searchParams.delete('in'); }
    return u;
  }
  function drawBox() {
    one('#rd-q').placeholder = mode === 'names' ? 'Filter file names' : 'Search inside files';
    one('#rd-clear').hidden = !one('#rd-q').value;
    document.querySelectorAll('[data-in]').forEach(function (b) { b.setAttribute('aria-pressed', b.dataset.in === mode); });
  }
  /* Called by the page right after the box's markup. */
  window.rdFind = function () {
    var asked = new URLSearchParams(window.location.search);
    if (asked.get('in') === 'files') mode = 'files';
    one('#rd-q').value = asked.get('q') || '';
    drawBox();
  };
  /* The tree as the box asks for it: whole, or narrowed to the names that match. */
  function narrow() {
    var q = mode === 'names' && treeShown() ? text() : '', full = one('#rd-full'), hits = one('#rd-hits');
    if (asking) asking.abort();
    if (q && !full.hidden && filled) keepScroll();
    var back = !q && full.hidden;
    full.hidden = !!q;
    hits.hidden = !q;
    if (back) scrollTree();
    if (!q) { if (treeShown()) fill(); return Promise.resolve(); }
    asking = new AbortController();
    return fetch(address('/names', q), { signal: asking.signal }).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.text();
    }).then(function (rows) {
      var cur = one('.rd-cur a', full);
      hits.innerHTML = rows;
      hits.querySelectorAll('.rd-tr').forEach(function (row) {
        row.classList.toggle('rd-cur', !!cur && one('a', row).getAttribute('href') === cur.getAttribute('href'));
      });
      one('#rd-tlist').scrollTop = 0;
    }).catch(function (e) {
      if (e.name !== 'AbortError') hits.innerHTML = '<div class="rd-tnone" style="--d:0">The names could not be looked through.</div>';
    });
  }
  function search() {
    var q = text(), form = one('#rd-find'), to;
    clearTimeout(typing);
    if (q && (mode === 'files' || !treeShown())) {
      to = address('/search', q);
      to.searchParams.set('at', form.dataset.at);
      clearTimeout(busy);
      busy = setTimeout(function () { if (one('#rd-toast')) toast('Searching\u2026', true); }, @BUSY@);
      window.location.assign(to);
    } else if (results) {
      window.location.assign(address(form.dataset.back, q));
    } else {
      window.history.replaceState(null, '', address(window.location.href, q));
      return narrow();
    }
    return Promise.resolve();
  }
  window.addEventListener('pageshow', function (e) {       /* a page the browser kept, brought back */
    if (e.persisted) { clearTimeout(busy); one('#rd-toast').hidden = true; }
  });
  document.addEventListener('input', function (e) {
    if (e.target.id !== 'rd-q') return;
    drawBox();
    clearTimeout(typing);
    if (!results && (!text() || (mode === 'names' && treeShown()))) typing = setTimeout(search, @TYPE@);
  });
  document.addEventListener('submit', function (e) {
    if (e.target.id !== 'rd-find') return;
    e.preventDefault();
    var first = !results && text() && mode === 'names' && treeShown();
    search().then(function () {
      var hit = first && (one('#rd-hits .rd-tr:not(:has(button)) a') || one('#rd-hits mark'));
      if (hit) hit.closest('a').click();
    });
  });
  function look(where) {
    mode = where;
    drawBox();
    if (text()) search(); else if (!results) narrow();
    one('#rd-q').focus({ preventScroll: true });
  }
  /* The numbered line the address names (#L43) gets its name when it is there: the browser
     then goes to it by itself, and Back to a place further on stays the browser's too. */
  window.rdLine = function () {
    var n = /^#L([0-9]+)$/.exec(window.location.hash), line = n && one('.rd-lines').children[n[1] - 1];
    if (line) line.id = n[0].slice(1);
  };

  /* ---- the folder table ---- */
  function sort(button) {
    var th = button.closest('th'), col = th.cellIndex, body = one('tbody', th.closest('table'));
    var way = th.getAttribute('aria-sort') === 'ascending' ? -1 : 1;
    function key(row, i) { var c = row.cells[i]; return c.dataset.v ? +c.dataset.v : c.textContent.toLowerCase(); }
    function cmp(a, b) { return a < b ? -1 : a > b ? 1 : 0; }
    Array.from(body.rows, function (row) {
      return { row: row, file: row.dataset.d, by: key(row, col), name: key(row, 0) };
    }).sort(function (a, b) {
      return cmp(a.file, b.file) || way * cmp(a.by, b.by) || cmp(a.name, b.name);
    }).forEach(function (r) { body.appendChild(r.row); });
    th.parentNode.querySelectorAll('th').forEach(function (t) { t.removeAttribute('aria-sort'); });
    th.setAttribute('aria-sort', way > 0 ? 'ascending' : 'descending');
  }

  /* ---- a file ---- */
  window.rdImage = function (img) {
    document.querySelectorAll('.rd-dim').forEach(function (d) {
      d.textContent = ' \\u00b7 ' + img.naturalWidth + ' \\u00d7 ' + img.naturalHeight + ' pixels';
    });
  };
  window.rdNoImage = function (img) {   /* a type this browser does not draw, or a damaged file */
    var view = img.parentNode;
    view.hidden = true;
    view.nextElementSibling.hidden = false;
  };
  /* Called by the page right after a file's strip: what is held below it, and what the
     browser scrolls to, starts where the strip ends, however many rows it takes. */
  window.rdStrip = function () {
    var strip = one('.rd-fh');
    function keep() { root.style.setProperty('--rd-sh', strip.offsetHeight + 'px'); }
    new ResizeObserver(keep).observe(strip);
    keep();
  };
  /* ---- a table. The page is as high as its rows, and on screen stand only the cells near the
     place it is scrolled to. A row and a column are counted from 0: a cell's column is its
     data-c, its row's place in the table the data-r of its line, and at(place, column) its
     value. In a sorted table a row's place is not its number in the file, which is number(place). ---- */
  window.rdTable = function () {
    var view = one('.rd-tv'), pane = one('.rd-tb', view), note = one('.rd-tn', view), box = one('.rd-csvw', view), area = one('.rd-csvc', view), edges = one('.rd-edges', view);
    var table = one('table', view), head = table.tHead.rows[0], body = table.tBodies[0];
    var file = JSON.parse(one('script', view).textContent), cols = file.columns, rows = file.rows;
    var from = window.location.pathname.replace(/^\\/(view|tree)\\//, '/rows/');
    var typed = cols.some(function (c) { return c[1]; });
    function num(n) { return n.toLocaleString('en-US'); }
    /* A cell is one line, so that every row is as high as the next: of a value of several it
       shows the first. The whole value is a click away (whole). */
    function line(text) {
      var end = text.search(/[\\n\\r\\v\\f\\u2028\\u2029]/);
      return end < 0 ? text : text.slice(0, end) + ' \\u2026';
    }

    /* ---- what was loaded: data[column][n] is that column's n-th piece of @ROWS@ rows, null when
       it could not be loaded. Nothing loaded is dropped. ---- */
    var data = cols.map(function () { return []; }), pieces = new Set(), loaded = 0, cut = false;
    function at(r, c) { var piece = data[c][Math.floor(r / @ROWS@)]; return piece && piece[r % @ROWS@]; }
    /* The table is sorted by the column sorted.by, or by none (null). Of a sorted one numbers[n]
       holds the rows' numbers of the n-th piece: they came with the first of its values, and
       its other columns are asked for by them (load). */
    var sorted = { by: null, down: false }, numbers = [];
    function numbered(n) {
      return sorted.by !== null ? numbers[n] : Array.from({ length: Math.min(@ROWS@, rows - n * @ROWS@) }, function (x, i) { return n * @ROWS@ + i; });
    }
    function number(r) {
      var piece = numbers[Math.floor(r / @ROWS@)];
      return sorted.by === null ? r : piece && piece[r % @ROWS@];
    }
    function many(n, word) { return num(n) + ' ' + word + (n === 1 ? '' : 's'); }
    function name(c) { return line(cols[c][0]) || '(no name)'; }
    function put(e, text) { if (e.textContent !== text) e.textContent = text; }     /* one that stays is not read out again */
    function say() {
      put(note.firstChild, (loaded < rows ? num(loaded) + ' of ' : '') + many(rows, 'row') + ' loaded.'
        + (cut ? ' Of a longer value, the first @VALUE@ characters are shown.' : ''));
      var where = sel && (sel.column < 0 ? 'row ' + (number(sel.row) + 1) : 'column ' + name(sel.column));
      var chosen = !sel ? '' : sel.whole ? many(sel.size, 'value') + ' selected in ' + where : 'Loading ' + many(sel.size, 'value') + ' of ' + where + '\\u2026';
      put(one('.rd-ts', note), late ? 'Sorting by ' + (want.by === null ? 'the file\\u2019s order' : name(want.by)) + '\\u2026' : chosen);
      one('#rd-copy', note).hidden = !sel;
      one('#rd-copy', note).disabled = !sel || !sel.whole;
    }

    /* ---- widths. A column gets its own from the first of its values to arrive and keeps it;
       it has room for its name and its arrow and never less than @COLUMN@. left[i] is where the i-th shown column starts,
       after the one of the row numbers. hand[c] is a width set by hand (pulled), which stands
       instead of the column's own. ---- */
    var pen = document.createElement('canvas').getContext('2d'), look = getComputedStyle(table), size = parseFloat(look.fontSize);
    function width(text, font) {
      pen.font = font;
      return pen.measureText(line(text).replace(/[0-9]/g, '0')).width;    /* its digits are drawn all as wide as a 0 */
    }
    var plain = size + 'px ' + look.fontFamily, sized = cols.map(function () { return false; });
    var titles = cols.map(function (c) { return Math.max(width(c[0], '600 ' + plain), width(c[1], plain)) + 1; });
    var widths = cols.map(function () { return @COLUMN@; }), hand = [], pulled = null, spare = false, pad = 0, least = 0;
    var on = cols.map(function () { return true; }), shown = cols.map(function (c, i) { return i; }), left = [0], first = 0;
    function columnAt(x) {                   /* the shown column at this place, or the nearest */
      var a = 0, b = shown.length - 1;
      while (a < b) { var m = Math.ceil((a + b) / 2); if (left[m] <= x) a = m; else b = m - 1; }
      return a;
    }

    /* ---- the place. `v` is how far down the table the first line on screen is, in px, `deep`
       the farthest it goes, `y` how far the page is scrolled, `long` the farthest that goes.
       They are the same up to the highest page a browser makes. In a longer table a page
       scrolled by hand moves the table as far as itself, and one that jumps (the scrollbar,
       the End key) goes to the row that stands there in proportion; near both ends that is
       again the same. When the page comes to rest it is put where its row stands, so that the
       browser's Back, which knows the page's place alone, finds the row. ---- */
    var v = 0, deep = 0, y = 0, long = 0, high = 0, room = 0, edge = 0;
    function place(y) {
      var end = long / 4;
      return deep === long || y <= end ? y : y >= long - end ? deep - long + y : end + (y - end) * (deep - 2 * end) / (long - 2 * end);
    }
    function pageAt(v) {
      var end = long / 4;
      return deep === long || v <= end ? v : v >= deep - end ? long - deep + v : end + (v - end) * (long - 2 * end) / (deep - 2 * end);
    }
    function scrolledTo() { return Math.min(Math.max(window.scrollY, 0), long); }
    function goTo(to) { window.scrollTo(0, to); y = scrolledTo(); }
    window.addEventListener('scroll', function () {
      var by = scrolledTo() - y, dot = long / window.innerHeight / window.devicePixelRatio;   /* the least a scrollbar moves */
      y += by;
      v = Math.round(deep === long || Math.abs(by) >= dot ? place(y) : Math.min(Math.max(v + by, 0), deep));
      draw();
    });
    window.addEventListener('scrollend', function () { if (Math.abs(pageAt(v) - y) >= 1) goTo(pageAt(v)); });
    box.addEventListener('scroll', function () { if (spare) spread(); draw(); });
    /* The table is as wide as its columns. One made narrower at its right end leaves the room
       it had until the table is scrolled back, or all columns would move to the right. */
    function spread() {
      area.style.width = Math.max(first + left[shown.length] + edge, spare ? box.scrollLeft + box.clientWidth : 0) + 'px';
    }

    /* Measures what stands around the rows. Runs when the window, the strip or the columns change. */
    function fit() {
      var tall = parseFloat(getComputedStyle(view).getPropertyValue('--rd-rh')), style = getComputedStyle(head.cells[0]);
      var now = parseFloat(getComputedStyle(table).fontSize), top;
      var arrow = parseFloat(getComputedStyle(view).getPropertyValue('--rd-aw')), side;
      edge = parseFloat(getComputedStyle(view).getPropertyValue('--rd-ew'));
      side = arrow + edge - parseFloat(style.paddingLeft);
      pad = 2 * parseFloat(style.paddingLeft) + 1;
      least = arrow + 2 * edge;                                             /* its arrow, and the halves of two edges */
      function grown(w) { return w * now / size; }                          /* a phone turned to a wide page */
      widths = widths.map(grown);
      titles = titles.map(grown);
      hand = hand.map(grown);
      size = now;
      first = Math.max(Math.ceil(width(String(rows), plain)) + pad, arrow);
      left = [0];
      shown.forEach(function (c, i) {
        left.push(left[i] + (c in hand ? Math.round(Math.max(hand[c] + pad, least)) : Math.ceil(Math.min(Math.max(widths[c], titles[c] + side), @COLUMN_MAX@)) + pad));
      });
      spread();
      top = table.tHead.getBoundingClientRect().height;
      edges.style.height = top + 'px';
      box.style.height = Math.min(top + rows * tall, @PAGE@) + box.offsetHeight - box.clientHeight + 'px';
      room = area.getBoundingClientRect().height - top;
      deep = Math.max(0, Math.round(rows * tall - room));
      long = Math.min(deep, @PAGE@);
      view.style.height = pane.offsetHeight + long + 'px';
      root.style.setProperty('--rd-hh', note.offsetHeight + top + 'px');
      if (high && high !== tall) { v = Math.min(Math.round(v * tall / high), deep); goTo(pageAt(v)); }
      else if (deep === long) { y = scrolledTo(); v = Math.round(y); }
      else v = Math.min(v, deep);
      high = tall;
      stale = true;
      draw();
    }

    /* ---- drawing: the rows on screen, and the columns there with half a screen more on each
       side, because the browser scrolls sideways before it tells the page. ---- */
    var stale = true, a = 0, b = 0, start = 0, end = 0, top = 0, bottom = 0, lines = new Map(), anew = false;
    function cell(kind, c) {
      var e = document.createElement(kind);
      if (c === undefined) { e.className = 'rd-rn'; return e; }
      e.dataset.c = c;
      e.setAttribute('aria-colindex', c + 1);
      if (cols[c][2]) e.className = 'rd-num';
      return e;
    }
    function push(cell, kind, label) {
      var button = cell.appendChild(document.createElement('button'));
      button.type = 'button';
      button.className = kind;
      button.setAttribute('aria-label', label);
      return button;
    }
    function heading(c) {
      var th = cell('th', c);
      var title = c === undefined ? th : push(th, 'rd-cn', 'Select the values of column ' + name(c));
      title.appendChild(document.createElement('span')).textContent = c === undefined ? '\\u00a0' : line(cols[c][0]) || '\\u00a0';
      if (typed) title.appendChild(document.createElement('small')).textContent = c === undefined ? '\\u00a0' : cols[c][1];
      if (c === undefined) return th;
      th.scope = 'col';
      th.setAttribute('aria-label', name(c));
      title.title = cols[c][0] + (typed ? '\\n' + cols[c][1] : '');
      push(th, 'rd-by', 'Sort by ' + name(c)).title = c !== sorted.by ? 'Sort, smallest first' : sorted.down ? 'Back to the file\\u2019s order' : 'Sort, largest first';
      if (c === sorted.by) th.setAttribute('aria-sort', sorted.down ? 'descending' : 'ascending');
      return th;
    }
    function fill(td, r) {
      if (td.cellIndex === 0) {              /* the row's number, which selects the row */
        var n = number(r);
        td.classList.toggle('rd-wait', n === undefined);
        td.firstChild.textContent = n === undefined ? '' : n === null ? '\\u2013' : n + 1;
        td.firstChild.setAttribute('aria-label', 'Select row ' + td.firstChild.textContent);
        return;
      }
      var c = +td.dataset.c, value = at(r, c), piece = data[c][Math.floor(r / @ROWS@)];
      td.classList.toggle('rd-wait', piece === undefined);
      if (piece === undefined) return;
      if (piece && value !== null) td.textContent = line(value);
      else td.appendChild(document.createElement('i')).textContent = piece ? 'null' : '\\u2013';
    }
    function row(r) {
      var tr = document.createElement('tr');
      tr.dataset.r = r;
      tr.setAttribute('aria-rowindex', r + 2);
      push(tr.appendChild(cell('td')), '', '');
      fill(tr.firstChild, r);
      for (var i = start; i < end; i++) fill(tr.appendChild(cell('td', shown[i])), r);
      return tr;
    }
    /* Marks the cells that show less than their value: a click or Enter opens it. */
    function markCut(tds) {
      tds.filter(function (td) {
        var value = td.dataset.c && at(td.parentNode.dataset.r, td.dataset.c);
        return value && (td.scrollWidth > td.clientWidth || line(value) !== value);
      }).forEach(function (td) { td.classList.add('rd-cut'); td.tabIndex = 0; td.title = 'Show the whole value'; });
    }
    function cells(trs) {
      return [].concat.apply([], trs.map(function (tr) { return Array.from(tr.querySelectorAll('td[data-c]:not(.rd-wait)')); }));
    }
    function draw() {
      var x = box.scrollLeft, wide = box.clientWidth - first, last = { a: a, b: b, top: top, bottom: bottom }, r;
      a = columnAt(x);
      b = shown.length && columnAt(x + wide - 1) + 1;
      var held = document.activeElement, cellHeld = table.contains(held) && held.closest('th, td');
      if (stale || (start && a <= start) || (end < shown.length && b >= end)) {       /* one more on each side, for Tab */
        start = Math.max(Math.min(columnAt(x - wide / 2), a - 1), 0);
        end = Math.min(Math.max(columnAt(x + 1.5 * wide), b) + 1, shown.length);
        head.replaceChildren(heading());
        head.cells[0].style.width = first + 'px';
        for (var i = start; i < end; i++) head.appendChild(heading(shown[i])).style.width = left[i + 1] - left[i] + 'px';
        table.style.width = first + left[end] - left[start] + 'px';
        table.style.left = left[start] + 'px';
        edges.replaceChildren.apply(edges, shown.slice(start, end).map(function (c, i) {
          var e = document.createElement('span');
          e.dataset.c = c;
          e.style.left = first + left[start + i + 1] + 'px';
          e.classList.toggle('rd-drag', !!pulled && pulled.c === c);
          return e;
        }));
        body.replaceChildren();
        lines.clear();
        stale = false;
      }
      top = Math.floor(v / high);
      bottom = Math.min(rows, Math.ceil((v + room) / high));
      table.style.top = top * high - v + 'px';
      lines.forEach(function (tr, r) { if (r < top || r >= bottom) { tr.remove(); lines.delete(r); } });
      var fresh = [], next = body.firstChild;
      for (r = top; r < bottom; r++) {
        var tr = lines.get(r);
        if (tr) next = tr.nextSibling;
        else { tr = row(r); lines.set(r, tr); fresh.push(tr); body.insertBefore(tr, next); }
      }
      markCut(cells(fresh));
      mark();
      /* A heading or a cell that was drawn anew keeps the keyboard. */
      if (cellHeld && !table.contains(held)) {
        var home = cellHeld.tagName === 'TH' ? head : lines.get(+cellHeld.parentNode.dataset.r);
        var again = home && Array.from(home.cells).find(function (e) { return e.dataset.c === cellHeld.dataset.c; });
        anew = true;
        if (again) (held === cellHeld ? again : again.children[Array.from(cellHeld.children).indexOf(held)]).focus({ preventScroll: true });
        anew = false;
      }
      /* After a jump the page has to rest before it asks, so that a dragged scrollbar does
         not load the places it passes. */
      if (last.bottom && !(top < last.bottom && bottom > last.top && a < last.b && b > last.a)) {
        clearTimeout(rest);
        rest = setTimeout(function () { rest = 0; load(); }, @REST@);
      } else load();
    }

    /* ---- loading, one request at a time: first what is on screen now, then the drawn columns
       of the next rows down and up. ---- */
    var busy = false, rest = 0, stopped = false, failed = [];     /* sorting and selecting go through it too */
    function missing(r, until, some) {
      for (var n = Math.floor(Math.max(r, 0) / @ROWS@); n * @ROWS@ < Math.min(until, rows); n++) {
        var need = some.filter(function (c) { return data[c][n] === undefined; }).slice(0, @CELLS@ / @ROWS@);
        if (!need.length && sorted.by !== null && numbers[n] === undefined) need = [sorted.by];     /* no column is shown */
        if (need.length) return { n: n, columns: need };
      }
      return null;
    }
    /* The next request: `n` is the piece it is for, `numbers` the rows it names where it does. */
    function next() {
      var near = shown.slice(start, end);
      if (want) return { sort: want, n: 0, columns: near.length ? near.slice(0, @CELLS@ / @ROWS@) : [want.by || 0] };
      if (rest) return null;
      var ask = missing(top, bottom, shown.slice(a, b)) || lacking() || missing(top, bottom + @ROWS@, near) || missing(top - @ROWS@, top, near);
      if (ask && !ask.numbers && sorted.by !== null) ask.numbers = numbers[ask.n];
      return ask;
    }
    function load() {
      var ask = !busy && !stopped && next();
      say();
      if (!ask) return;
      var to = ask.sort || sorted, about = { version: file.version, columns: ask.columns.join() };
      if (ask.numbers) about.rows = ask.numbers.join();
      else {
        about.first = ask.n * @ROWS@;
        about.count = @ROWS@;
        if (to.by !== null) { about.by = to.by; about.order = to.down ? 'desc' : 'asc'; }
      }
      busy = true;
      fetch(from + '?' + String(new URLSearchParams(about)).replace(/%2C/g, ','))
        .then(function (r) { return r.json().then(function (said) { return { code: r.status, said: said }; }); })
        .catch(function () { return { said: { why: 'The connection to the project broke off.' } }; })
        .then(function (r) {
          busy = false;
          if (r.code === 409) {
            stopped = true;
            sortTo(null);
            if (sel && !sel.whole) choose(null);
            tell(r.said.why, 'Reload', function () { window.location.reload(); });
          } else if (ask.sort) {
            if (ask.sort !== want) return load();              /* the arrow was pressed again meanwhile */
            sortTo(null);
            if (r.code === 200) turn(ask, r.said);
            else tell('The table could not be sorted. ' + r.said.why, !r.code && 'Try again', function () { tell(''); sortTo(ask.sort); });
            load();
          } else if (r.code === 200) {
            if (ask.sel) picked(ask, r.said); else arrived(ask, r.said);
            load();
          } else if (ask.sel) {
            if (ask.sel === sel) choose(null);
            tell('The selected values could not be loaded. ' + r.said.why);
          } else {
            ask.columns.forEach(function (c) { data[c][ask.n] = null; failed.push([c, ask.n]); });
            numbers[ask.n] = numbers[ask.n] || null;
            refill();
            tell('Some rows could not be loaded. ' + r.said.why, 'Try again', function () {
              failed.forEach(function (f) {
                delete data[f[0]][f[1]];
                if (!numbers[f[1]]) delete numbers[f[1]];
              });
              failed = [];
              tell('');
              stale = true;
              draw();
            });
          }
        });
    }

    /* ---- sorting. The table on screen stays until the first rows of the sorted one are there,
       so a sort that fails changes nothing. ---- */
    var want = null, late = false, slow = 0;
    function sortTo(to) {
      clearTimeout(slow);
      want = to;
      late = false;
      if (to) slow = setTimeout(function () { late = true; say(); }, @BUSY@);
      if (to) load(); else say();
    }
    /* A press of a column's arrow: smallest first, largest first, the file's order. */
    function press(c) {
      var is = want || sorted;
      sel = null;
      mark();
      if (stopped) say();
      else sortTo(is.by !== c ? { by: c, down: false } : is.down ? { by: null, down: false } : { by: c, down: true });
    }
    function turn(ask, said) {
      sorted = ask.sort;
      numbers = [];
      data = cols.map(function () { return []; });
      sized = cols.map(function () { return false; });
      pieces = new Set();
      failed = [];
      loaded = v = 0;
      cut = false;
      tell('');
      goTo(0);
      arrived(ask, said);
    }

    function arrived(ask, said) {
      var fresh = ask.columns.filter(function (c) { return !sized[c]; }), x = box.scrollLeft, held = pulled ? shown.indexOf(pulled.c) : a, by = x - left[held];
      if (said.rows) numbers[ask.n] = said.rows;
      ask.columns.forEach(function (c) { data[c][ask.n] = said.values[c]; });
      if (!pieces.has(ask.n)) { pieces.add(ask.n); loaded += Math.min(@ROWS@, rows - ask.n * @ROWS@); }
      cut = cut || said.cut;
      fresh.forEach(function (c) {
        sized[c] = true;
        widths[c] = said.values[c].reduce(function (w, value) { return Math.max(w, width(value === null ? 'null' : value, plain) + 1); }, widths[c]);
      });
      if (!fresh.length) return refill();
      fit();                                 /* the first column on screen stays where it is, or the one being resized */
      if (left[held] + by !== x) { box.scrollLeft = left[held] + by; draw(); }
    }
    function refill() {
      var tds = Array.from(body.querySelectorAll('.rd-wait'));
      tds.forEach(function (td) { fill(td, td.parentNode.dataset.r); });
      markCut(tds.filter(function (td) { return !td.classList.contains('rd-wait'); }));
    }
    function tell(why, does, act) {
      var place = note.children[1];
      place.textContent = why;
      if (!does) return;
      var button = place.appendChild(document.createElement('button'));
      button.type = 'button';
      button.textContent = does;
      button.addEventListener('click', act);
    }

    /* ---- a column's width set by hand: the right edge of its heading is dragged. The edges are
       drawn anew at each step, so their layer holds the pointer; it lies beside the headings,
       so no press there reaches a name or an arrow. pulled.grab is how far beside the border
       the pointer took hold. ---- */
    function borderAt(i) { return area.getBoundingClientRect().left + first + left[i]; }
    edges.addEventListener('pointerdown', function (e) {
      if (pulled || e.button) return;
      var c = +e.target.dataset.c;
      e.preventDefault();
      edges.setPointerCapture(e.pointerId);
      pulled = { c: c, id: e.pointerId, grab: e.clientX - borderAt(shown.indexOf(c) + 1) };
      e.target.classList.add('rd-drag');
    });
    edges.addEventListener('pointermove', function (e) {
      if (!pulled || e.pointerId !== pulled.id) return;
      hand[pulled.c] = Math.max(e.clientX - pulled.grab - borderAt(shown.indexOf(pulled.c)), least) - pad;
      spare = true;
      fit();
    });
    edges.addEventListener('lostpointercapture', function () {
      pulled = null;
      var e = one('.rd-drag', edges);
      if (e) e.classList.remove('rd-drag');
    });

    /* ---- the selection: a row, at the place sel.row, or the values of the column sel.column in
       the pieces of the table that were loaded when it was chosen. What of it is not loaded is
       fetched (lacking); a row's values are kept in sel.values, a column's with all others.
       Both ask for rows by their numbers, so an address names as many as it has room for. ---- */
    var sel = null;
    function choose(to) {
      sel = to;
      if (sel && lacking() && stopped) sel = null;
      if (sel) window.getSelection().removeAllRanges();        /* a text marked by hand would be copied before it */
      mark();
      load();
    }
    function chooseRow(r) {
      if (sel && sel.row === r) choose(null);
      else if (typeof number(r) === 'number' && shown.length) choose({ row: r, column: -1, values: {}, size: shown.length });
    }
    function chooseColumn(c) {
      var some = Array.from(pieces).sort(function (a, b) { return a - b; });
      if (sel && sel.column === c) choose(null);
      else if (some.length && rows) {
        choose({ row: -1, column: c, pieces: new Set(some), size: some.reduce(function (sum, n) { return sum + numbered(n).length; }, 0) });
      }
    }
    function lacking() {
      if (!sel || sel.whole) return null;
      var room = @NAMES@, ask;
      function fits(names) { room -= String(names).length + 1; return room >= 0; }
      if (sel.column < 0) {
        var piece = Math.floor(sel.row / @ROWS@);
        ask = { numbers: [number(sel.row)], columns: shown.filter(function (c) { return !data[c][piece] && !(c in sel.values); }).filter(fits) };
      } else {
        ask = { pieces: Array.from(sel.pieces).filter(function (n) { return !data[sel.column][n]; }).filter(function (n) { return fits(numbered(n)); }) };
        ask.columns = ask.pieces.length ? [sel.column] : [];
        ask.numbers = [].concat.apply([], ask.pieces.map(numbered));
      }
      ask.sel = sel;
      sel.whole = !ask.columns.length;
      return sel.whole ? null : ask;
    }
    function picked(ask, said) {
      cut = cut || said.cut;
      if (ask.pieces) {
        var values = said.values[ask.columns[0]];
        ask.pieces.forEach(function (n) { data[ask.columns[0]][n] = values.splice(0, @ROWS@); });
        refill();
      } else ask.columns.forEach(function (c) { ask.sel.values[c] = said.values[c][0]; });
    }
    function mark() {
      var r = sel ? sel.row : -1, c = sel ? sel.column : -1;
      function set(e, to) {
        e.classList.toggle('rd-on', to);
        if (e.firstChild && e.firstChild.type === 'button') e.firstChild.setAttribute('aria-pressed', to);
      }
      Array.from(head.cells).forEach(function (th) { set(th, +th.dataset.c === c); });
      lines.forEach(function (tr, place) {
        var here = c >= 0 && sel.pieces.has(Math.floor(place / @ROWS@));
        Array.from(tr.cells).forEach(function (td) { set(td, place === r || (here && +td.dataset.c === c)); });
      });
    }
    /* As a spreadsheet takes it: tabs between a row's values, a line for each of a column's. */
    function sheet() {
      function plain(value) {
        return value === null ? '' : /[\\t\\n\\r"]/.test(value) ? '"' + value.replace(/"/g, '""') + '"' : value;
      }
      if (sel.column < 0) return shown.map(function (c) { return plain(c in sel.values ? sel.values[c] : at(sel.row, c)); }).join('\\t');
      return Array.from(sel.pieces, function (n) { return data[sel.column][n].map(plain).join('\\n'); }).join('\\n');
    }
    /* The browser leaves a heading reached with Tab half below the row numbers. One that only
       was drawn anew stays where it is, on the screen or not. */
    head.addEventListener('focusin', function (e) {
      var i = shown.indexOf(+e.target.parentNode.dataset.c);
      if (!anew && e.target.matches(':focus-visible')) box.scrollLeft = Math.min(Math.max(box.scrollLeft, left[i + 1] - box.clientWidth + first), left[i]);
    });
    head.addEventListener('click', function (e) {
      var button = e.target.closest('button'), c = button && +button.parentNode.dataset.c;
      if (button) (button.className === 'rd-by' ? press : chooseColumn)(c);
    });
    document.addEventListener('click', function (e) {         /* after the page's own, which takes the last toast away */
      if (e.target.id === 'rd-copy') copy(sheet(), 'Copied ' + many(sel.size, 'value') + '.', phone.matches ? '' : 'Press Ctrl+C or Cmd+C instead.');
    });
    /* The keys, and Copy in the browser's menu, which Safari offers only where beforecopy is
       taken. A text marked by hand, in the page or in a box to type in, is copied as always. */
    ['beforecopy', 'copy'].forEach(function (type) {
      document.addEventListener(type, function (e) {
        var typing = document.activeElement;
        if (!sel || !window.getSelection().isCollapsed || (typing && typing.selectionStart !== typing.selectionEnd)) return;
        e.preventDefault();
        if (type === 'beforecopy') return;
        if (!sel.whole) return toast('These values are still loading.');
        e.clipboardData.setData('text/plain', sheet());
        toast('Copied ' + many(sel.size, 'value') + '.');
      });
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && sel && !e.defaultPrevented && !one('dialog[open]')) choose(null);
    });

    /* ---- a value in full ---- */
    function whole(td) {
      var box = one('.rd-val', view), c = +td.dataset.c, r = +td.parentNode.dataset.r;
      one('h2', box).textContent = line(cols[c][0]) + ' \\u00b7 row ' + num(number(r) + 1);
      one('p', box).textContent = at(r, c);
      box.showModal();
      one('p', box).scrollTop = 0;
    }
    body.addEventListener('click', function (e) {
      var td = e.target.closest('.rd-cut'), own = e.target.closest('.rd-rn');
      if (own) return chooseRow(+own.parentNode.dataset.r);
      if (sel) choose(null);
      if (td && window.getSelection().isCollapsed) whole(td);      /* not at the end of marking a text */
    });
    body.addEventListener('keydown', function (e) {
      if (e.target.closest('.rd-cut') && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); whole(e.target); }
    });

    /* ---- the list of columns. A tick acts at once. All and None are for the columns the
       list shows, so that a name can be typed and its columns taken together. ---- */
    var button = one('#rd-cols', view), pick = one('#rd-pick', view), filter = one('input', pick), list = one('.rd-pl', pick);
    var listed = shown, active = 0, step = 0;
    function drawList() {
      var from = Math.floor(list.scrollTop / step), sheet = list.firstChild;
      sheet.style.height = listed.length * step + 'px';
      pick.style.top = note.offsetHeight + 'px';      /* the line above may take a second row */
      sheet.replaceChildren.apply(sheet, listed.slice(from, Math.ceil((list.scrollTop + list.clientHeight) / step)).map(function (c, i) {
        var e = document.createElement('div');
        e.id = 'rd-c' + c;
        e.dataset.i = from + i;
        e.style.top = (from + i) * step + 'px';
        e.setAttribute('role', 'option');
        e.setAttribute('aria-selected', on[c]);
        e.setAttribute('aria-setsize', listed.length);
        e.setAttribute('aria-posinset', from + i + 1);
        e.classList.toggle('rd-at', from + i === active);
        e.appendChild(document.createElement('span')).textContent = line(cols[c][0]) || '(no name)';
        if (typed) e.appendChild(document.createElement('small')).textContent = cols[c][1];
        return e;
      }));
      if (listed.length) list.setAttribute('aria-activedescendant', 'rd-c' + listed[active]);
      else list.removeAttribute('aria-activedescendant');
      one('[role=status]', pick).textContent = num(shown.length) + ' of ' + num(cols.length) + ' shown';
    }
    function tick(some, to) {
      var held = shown[a];
      choose(null);
      some.forEach(function (c) { on[c] = to; });
      shown = cols.map(function (c, i) { return i; }).filter(function (c) { return on[c]; });
      button.textContent = shown.length < cols.length ? 'Columns: ' + num(shown.length) : 'Columns';
      spare = false;
      fit();
      var i = shown.findIndex(function (c) { return c >= held; });
      if (i >= 0 && box.scrollLeft) { box.scrollLeft = left[i]; draw(); }
      drawList();
    }
    function openList(to) {
      if (pick.hidden !== to) return;
      pick.hidden = !to;
      button.setAttribute('aria-expanded', to);
      if (!to) return;
      step = parseFloat(getComputedStyle(list).getPropertyValue('--rd-rh'));
      drawList();                            /* once for its height, once for the rows in it */
      drawList();
      if (!phone.matches) filter.focus({ preventScroll: true });
    }
    button.addEventListener('click', function () { openList(pick.hidden); });
    document.addEventListener('pointerdown', function (e) { if (!e.target.closest('#rd-pick, #rd-cols')) openList(false); });
    pane.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !pick.hidden) { e.preventDefault(); openList(false); button.focus({ preventScroll: true }); }
    });
    pick.addEventListener('focusout', function (e) {
      if (e.relatedTarget && !pick.contains(e.relatedTarget) && e.relatedTarget !== button) openList(false);
    });
    filter.addEventListener('input', function () {
      var text = filter.value.trim().toLowerCase();
      listed = cols.map(function (c, i) { return i; }).filter(function (c) { return cols[c][0].toLowerCase().indexOf(text) >= 0; });
      active = list.scrollTop = 0;
      drawList();
      drawList();
    });
    pick.addEventListener('click', function (e) {
      var all = e.target.closest('button'), option = e.target.closest('[role=option]');
      if (all) tick(listed, !!all.value);
      else if (option) { active = +option.dataset.i; tick([listed[active]], !on[listed[active]]); }
    });
    list.addEventListener('scroll', drawList);
    list.addEventListener('keydown', function (e) {
      var page = Math.floor(list.clientHeight / step), c = listed[active];
      var to = { ArrowUp: active - 1, ArrowDown: active + 1, PageUp: active - page, PageDown: active + page, Home: 0, End: listed.length - 1 }[e.key];
      if (c === undefined || (to === undefined && e.key !== ' ' && e.key !== 'Enter')) return;
      e.preventDefault();
      if (to === undefined) return tick([c], !on[c]);
      active = Math.min(Math.max(to, 0), listed.length - 1);
      list.scrollTop = Math.min(Math.max(list.scrollTop, (active + 1) * step - list.clientHeight), active * step);
      drawList();
    });
    filter.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); list.focus({ preventScroll: true }); }
    });

    head.replaceChildren(heading());         /* its height is measured before the first row is drawn */
    table.setAttribute('aria-rowcount', rows + 1);
    table.setAttribute('aria-colcount', cols.length);
    fit();
    var watch = new ResizeObserver(fit);
    [pane, note].forEach(function (e) { watch.observe(e); });
  };
  var timer;
  function toast(text, stay) {
    var t = one('#rd-toast');
    t.textContent = text;
    t.hidden = false;
    clearTimeout(timer);
    if (!stay) timer = setTimeout(function () { t.hidden = true; }, @TOAST@);
  }
  function copy(text, done, instead) {
    (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(
      function () { toast(done); },
      function () { toast('This browser did not allow the copy. ' + instead, true); });
  }

  /* ---- upload: files and folders dropped on the page, or chosen with the Upload button.
     A folder here is its address below /tree/, still quoted; data-into is the page's own. ---- */
  var NEVER = @NEVER@, marked = null, own = false, waiting = 0, queue = Promise.resolve(), told = [];
  function named(folder) { return '@ROOT@' + (folder && '/' + decodeURIComponent(folder)); }
  function count(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }
  function under(e) { return e.target.closest ? e.target : e.target.parentElement; }   /* some browsers name a text */
  /* What a drop at this place goes into: [the element to mark, the folder]. */
  function aim(e) {
    var row = under(e).closest('.rd-tr, .rd-ft tbody tr'), link = row && one('a', row);
    if (link && link.pathname === '/') return [row, ''];
    if (link && link.pathname.indexOf('/tree/') === 0) return [row, link.pathname.slice('/tree/'.length)];
    return [one('.rd-main'), root.dataset.into];
  }
  function mark(to) {
    if ((to && to[0]) === marked) return;
    if (marked) marked.classList.remove('rd-into');
    marked = to && to[0];
    if (marked) { marked.classList.add('rd-into'); toast('Save in ' + named(to[1]), true); }
    else one('#rd-toast').hidden = true;
  }
  /* Only a drag that carries files, and not one that began on this page (a picture of
     it, which some browsers offer as a file too). */
  function carries(e) { return !framed && !own && Array.from(e.dataTransfer.types).indexOf('Files') >= 0; }
  document.addEventListener('dragstart', function () { own = true; });
  document.addEventListener('dragend', function () { own = false; });
  ['dragenter', 'dragover'].forEach(function (kind) {
    document.addEventListener(kind, function (e) {
      if (!carries(e)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
      mark(under(e).closest('.rd-panev') ? null : aim(e));
    });
  });
  /* Off when the drag leaves the window or enters a frame, whose document gets the drop
     itself. The browser's PDF viewer tells nothing of it, so the edge around a pane counts. */
  document.addEventListener('dragleave', function (e) {
    if (marked && (!e.relatedTarget || e.relatedTarget.tagName === 'IFRAME')) mark(null);
  });
  document.addEventListener('drop', function (e) {
    if (!carries(e)) return;
    e.preventDefault();
    var to = aim(e)[1];
    mark(null);
    /* taken now: the browser empties the drop when this handler returns */
    upload(Array.from(e.dataTransfer.items).filter(function (i) { return i.kind === 'file'; })
      .map(function (i) { return i.webkitGetAsEntry() || i.getAsFile(); }).filter(Boolean), to);
  });
  document.addEventListener('change', function (e) {
    if (e.target.id !== 'rd-files') return;
    var files = Array.from(e.target.files);
    e.target.value = '';                    /* so that the same file can be chosen again */
    upload(files, root.dataset.into);
  });

  /* One after the other. When the last one is through and something was saved, the page is
     loaded again, which shows the new files in the tree and the table; what came of it
     is told there (rdTold). */
  function upload(from, to) {
    waiting++;
    queue = queue.then(function () { return send(from, to); }).catch(function (e) {
      return { text: 'The upload stopped: ' + e.message, stay: true };
    }).then(function (now) {
      told.push(now);
      if (--waiting) return;
      var all = { text: told.map(function (t) { return t.text; }).join('\\n'),
                  stay: told.some(function (t) { return t.stay; }) };
      if (told.some(function (t) { return t.saved; })) {
        write('sessionStorage', 'rs-reader-told', JSON.stringify(all));
        window.location.reload();
      } else toast(all.text, all.stay);
      told = [];
    });
  }
  /* Called by the page right after the line at its bottom. */
  window.rdTold = function () {
    try {
      var last = JSON.parse(read('sessionStorage', 'rs-reader-told'));
      if (last) toast(String(last.text), last.stay);
      window.sessionStorage.removeItem('rs-reader-told');
    } catch (e) { /* junk, or no storage */ }
  };
  /* Everything in a dropped file or folder, into drop.items as { name, file }; a folder with
     nothing to save in it as { name: 'its/name/' }. `item` is an entry of a drop or a File. */
  async function gather(item, above, drop) {
    if (item.name[0] === '.' || NEVER.indexOf(item.name) >= 0) { drop.left++; return; }
    var name = above + item.name;
    try {
      if (item.isDirectory) {
        var reader = item.createReader(), before = drop.items.length, batch;
        do {                                /* a browser hands over a folder in batches */
          batch = await new Promise(function (ok, no) { reader.readEntries(ok, no); });
          for (var i = 0; i < batch.length; i++) await gather(batch[i], name + '/', drop);
        } while (batch.length);
        if (drop.items.length === before) drop.items.push({ name: name + '/' });
      } else {
        drop.items.push({ name: name, file: item.isFile ? await new Promise(function (ok, no) { item.file(ok, no); }) : item });
      }
    } catch (e) { drop.failed.push(name + ': the browser could not read it.'); }
  }
  /* One request that writes, to one of the Reader's addresses. `why` says what went wrong; `stop` is set when
     the next request would end the same way. */
  function post(to, body, moved) {
    return new Promise(function (done) {
      var x = new XMLHttpRequest();
      x.open('POST', to);
      x.responseType = 'json';
      x.upload.onprogress = moved;
      x.onloadend = function () {
        var said = x.response, ok = x.status === 200 && !!said;
        done({ said: said, why: ok ? '' : said && said.why || 'the connection to the project broke off. Reload the page and try again.',
               stop: !ok && !(said && x.status < 500) });
      };
      x.send(body);
    });
  }
  /* The one question of an upload. Its answer is 'replace', 'skip' or, for Cancel and for
     Escape, something else: only the button that says so may replace a file. */
  function ask(names, to) {
    var box = one('#rd-ask'), list = one('ul', box);
    one('h2', box).textContent = count(names.length, 'file') + (names.length === 1 ? ' is' : ' are') + ' already in ' + named(to);
    list.textContent = '';
    names.forEach(function (name) { list.appendChild(document.createElement('li')).textContent = name; });
    one('#rd-toast').hidden = true;
    return new Promise(function (done) {
      box.returnValue = '';                 /* an Escape leaves what the last question set */
      box.addEventListener('close', function () { done(box.returnValue); }, { once: true });
      box.showModal();
      one('[value=cancel]', box).focus();
    });
  }
  async function send(from, to) {
    var drop = { items: [], left: 0, failed: [] }, skipped = 0, files = 0, folders = 0, rest = 0, i, item, r;
    toast('Reading the files\u2026', true);
    for (i = 0; i < from.length; i++) await gather(from[i], '', drop);
    var items = drop.items;
    if (items.length) {
      r = await post('/upload/' + to, items.map(function (item) { return item.name; }).join('\\0'));
      if (r.why) return { text: 'Nothing was saved: ' + r.why, stay: true };
      items = items.filter(function (item, n) {
        var state = r.said[n];
        item.there = state === 'exists';
        if (state === 'hidden') drop.left++;
        else if (state && !item.there) drop.failed.push(item.name + ': ' + state);
        return !state || item.there;
      });
      var there = items.filter(function (item) { return item.there; });
      if (there.length) {
        var answer = await ask(there.map(function (item) { return item.name; }), to);
        if (answer !== 'replace' && answer !== 'skip') return { text: 'Nothing was uploaded.' };
        if (answer === 'skip') {
          skipped = there.length;
          items = items.filter(function (item) { return !item.there; });
        }
      }
    }
    for (i = 0; i < items.length; i++) {
      item = items[i];
      var part = 'Uploading ' + (i + 1) + ' of ' + items.length + ': ' + item.name, last = '';
      function progress(e) {
        var text = part + (e.total ? ', ' + Math.floor(100 * e.loaded / e.total) + '%' : '');
        if (marked || text === last) return;        /* a drag shows its target there */
        toast(last = text, true);
      }
      progress({});
      if (item.file) {
        /* tells a file this computer cannot read from a connection that broke */
        try { await item.file.slice(0, 1).arrayBuffer(); }
        catch (e) { drop.failed.push(item.name + ': the browser could not read it.'); continue; }
      }
      r = await post('/upload/' + to + '?' + new URLSearchParams(Object.assign({ name: item.name }, item.file && { size: item.file.size },
        item.there && { replace: 1 })), item.file, progress);
      if (!r.why) { if (item.file) files++; else folders++; }
      else drop.failed.push(item.name + ': ' + r.why);
      if (r.stop) { rest = items.length - i - 1; break; }
    }
    var saved = [files && count(files, 'file'), folders && count(folders, 'empty folder')].filter(Boolean).join(' and ');
    if (saved && to) {                      /* the tree opens down to them */
      to.split('/').forEach(function (part, n, parts) { open.add(parts.slice(0, n + 1).join('/')); });
      keepOpen();
    }
    return { saved: !!saved, stay: !saved || !!(skipped + drop.left + drop.failed.length), text: [
      saved ? 'Saved ' + saved + ' in ' + named(to) + '.' : 'Nothing was saved.',
      skipped && count(skipped, 'file') + ' already there: skipped.',
      drop.left && count(drop.left, 'name') + ' left out: the Reader never shows such names.'
    ].concat(drop.failed.length && 'Not saved:', drop.failed, rest && 'Not sent: ' + count(rest, 'more file') + '.').filter(Boolean).join('\\n') };
  }

  /* ---- the tree's own menu, on a right-click or the menu key, and its two boxes. `item` is
     what they are about: a row, its place in the tree (quoted, as in data-p) and its name. ---- */
  var item = null;
  function quoted(path) {                  /* as the server quotes a place */
    return encodeURIComponent(path).replace(/%2F/g, '/').replace(/[!'()*]/g, function (c) { return '%' + c.charCodeAt(0).toString(16).toUpperCase(); });
  }
  function closeMenu(back) {
    var menu = one('#rd-menu');
    if (!menu || menu.hidden) return;
    menu.hidden = true;
    if (back) one('a', item.row).focus({ preventScroll: true });
  }
  document.addEventListener('contextmenu', function (e) {
    var row = under(e).closest('.rd-tr'), menu = one('#rd-menu');
    closeMenu(false);
    if (!row) return;
    e.preventDefault();
    var tw = one('.rd-tw', row), box = row.getBoundingClientRect(), x = e.clientX, y = e.clientY;
    item = { row: row, place: tw.dataset.p, name: decodeURIComponent(tw.dataset.p.split('/').pop()),
             folder: tw.hasAttribute('aria-expanded'), link: 'link' in tw.dataset };
    one('[value=rename]', menu).hidden = one('[value=delete]', menu).hidden = !item.place;    /* not on the workspace itself */
    one('[value=download] span', menu).textContent = item.folder ? 'Zip & Download' : 'Download';
    menu.hidden = false;
    /* A key names no place on the row, or one of the browser's choice: then it opens below the name. */
    if (e.button < 0 || x < box.left || x > box.right || y < box.top || y > box.bottom) {
      x = one('a', row).getBoundingClientRect().left;
      y = box.bottom;
    }
    menu.style.left = Math.max(0, Math.min(x, root.clientWidth - menu.offsetWidth)) + 'px';
    menu.style.top = Math.max(0, Math.min(y, root.clientHeight - menu.offsetHeight)) + 'px';
    one('button:not([hidden])', menu).focus({ preventScroll: true });
  });
  document.addEventListener('scroll', function () { closeMenu(false); }, true);
  ['blur', 'resize'].forEach(function (kind) { window.addEventListener(kind, function () { closeMenu(false); }); });
  function menuKey(e) {
    var all = Array.from(document.querySelectorAll('#rd-menu button:not([hidden])')), step = { ArrowUp: -1, ArrowDown: 1 }[e.key];
    if (step) { e.preventDefault(); all[(all.indexOf(document.activeElement) + step + all.length) % all.length].focus(); }
    else if (e.key === 'Escape') { e.preventDefault(); closeMenu(true); }
    else if (e.key === 'Tab') closeMenu(true);
  }
  function choose(does) {
    closeMenu(true);
    if (does === 'download') { window.location.assign('/download/' + item.place); return; }
    var box = one('#rd-' + does), field = one('input', box);
    one('h2', box).textContent = does === 'rename' ? 'Rename ' + named(item.place) : 'Delete ' + named(item.place) + '?';
    one('[role=alert]', box).textContent = '';
    if (field) field.value = item.name;
    else one('p', box).textContent = item.link ? 'It is a link: only the link goes, and what it leads to stays. The link cannot be brought back.'
      : item.folder ? 'Everything inside goes with it, files the Reader does not show included. It cannot be brought back.'
      : 'It cannot be brought back.';
    box.showModal();
    (field || one('[value=cancel]', box)).focus();
    if (field) field.select();
  }
  /* Only the button that says so renames or deletes. A name that is refused stays in the box;
     a delete that is refused may have taken a part of a folder, so the page is loaded again. */
  document.addEventListener('submit', function (e) {
    var box = e.target.closest('#rd-rename, #rd-delete'), button = e.submitter, does = button && button.value;
    if (!box || does === 'cancel') return;
    e.preventDefault();
    var field = one('input', box), name = field ? field.value : undefined, place = item.place;
    if (name === item.name) { box.close(); return; }
    button.disabled = true;
    (waiting ? Promise.resolve({ why: 'an upload is still running. Try again when it has ended.' })
      : post('/' + does, JSON.stringify({ place: decodeURIComponent(place), name: name }))).then(function (r) {
      button.disabled = false;
      var not = (field ? 'Not renamed: ' : 'Not deleted: ') + r.why;
      if (r.why && (field || !r.said)) {
        one('[role=alert]', box).textContent = not;
        (field || one('[value=cancel]', box)).focus();
        return;
      }
      if (field) {                          /* the folders open in it stay open under its new name */
        var now = place.replace(/[^/]*$/, '') + quoted(name);
        open = new Set(Array.from(open, function (p) { return p === place || p.indexOf(place + '/') === 0 ? now + p.slice(place.length) : p; }));
        keepOpen();
      }
      write('sessionStorage', 'rs-reader-told', JSON.stringify(r.why ? { text: not, stay: true }
        : { text: field ? 'Renamed ' + named(place) + ' to ' + name + '.' : 'Deleted ' + named(place) + '.' }));
      goOn(r.said, !!field);
    });
  });
  /* Loads the page again after a change. The page of the item, or of something in it, goes on at
     the new address, or at the folder that held what was deleted. `moved` says, in the
     workspace's own paths, where the item was (from) and where to go instead (to). */
  function goOn(moved, renamed) {
    var u = new URL(window.location.href), at = one('#rd-find').dataset.at;
    var inside = !!moved.from && (at === moved.from || at.indexOf(moved.from + '/') === 0);
    if (inside) at = moved.to + (renamed ? at.slice(moved.from.length) : '');
    if (results) u.searchParams.set('at', at);
    else if (at || inside) u.pathname = at ? (u.pathname.indexOf('/view/') === 0 && (renamed || !inside) ? '/view/' : '/tree/') + quoted(at) : '/';
    if (u.href === window.location.href) window.location.reload(); else window.location.replace(u);
  }

  /* ---- clicks, keys, the pane's edge ---- */
  document.addEventListener('click', function (e) {
    function by(s) { return e.target.closest(s); }
    var b, more = one('#rd-more'), dots = one('#rd-dots');
    /* On a wide page what is looked for goes along to the page a link opens. */
    var link = by('a[href]'), asked = new URLSearchParams(window.location.search).get('q');
    if (link && asked && !phone.matches && link.host === window.location.host && /^\\/$|^\\/(view|tree)\\//.test(link.pathname)) {
      link.href = address(link.href, asked);
    }
    one('#rd-toast') && (one('#rd-toast').hidden = true);
    if (more) {
      more.hidden = !(by('#rd-dots') && more.hidden);
      dots.setAttribute('aria-expanded', !more.hidden);
    }
    if (by('#rd-theme')) {
      switchTheme();
    } else if ((b = by('#rd-t-tree'))) {
      var hide = root.getAttribute('data-tree') !== 'hidden';
      root.setAttribute('data-tree', hide ? 'hidden' : 'shown');
      b.setAttribute('aria-expanded', !hide);
      write('localStorage', 'rs-reader-tree', hide ? 'hidden' : 'shown');
      if (mode === 'names' && text()) search(); else narrow();
    } else if (by('#rd-t-find')) {
      root.classList.add('rd-finding'); one('#rd-q').focus({ preventScroll: true });
    } else if (by('#rd-t-back')) {
      one('#rd-q').value = ''; drawBox(); root.classList.remove('rd-finding'); search();
    } else if (by('#rd-clear')) {
      one('#rd-q').value = ''; drawBox(); one('#rd-q').focus({ preventScroll: true });
      if (!results || !phone.matches) search();       /* on a phone the box stays, for the next text */
    } else if ((b = by('[data-in]'))) {
      look(b.dataset.in);
    } else if (by('[data-inside]')) {
      look('files');
    } else if ((b = by('[data-rest]'))) {
      b.disabled = true;
      fetch(address('/lines/' + b.dataset.rest, asked)).then(function (r) {
        if (!r.ok) throw new Error(r.status);
        return r.text();
      }).then(function (rows) { b.insertAdjacentHTML('afterend', rows); b.remove(); },
        function () { b.textContent = 'The other lines could not be loaded.'; });
    } else if (by('#rd-t-drawer')) {
      drawer(true); fill(); one('#rd-t-close').focus();
    } else if (by('#rd-t-close, .rd-shade')) {
      drawer(false); one('#rd-t-drawer').focus();
    } else if (by('#rd-t-fold')) {
      open = new Set(['']); keepOpen();
      document.querySelectorAll('.rd-tw[aria-expanded]').forEach(function (tw) { show(tw, tw.dataset.p === ''); });
    } else if ((b = by('.rd-tw[aria-expanded]'))) {
      toggle(b);
    } else if ((b = by('.rd-cur a')) && !phone.matches && !(e.ctrlKey || e.metaKey || e.shiftKey)) {
      /* the page is already this one: a second click on a folder opens or closes it */
      e.preventDefault();
      b = one('.rd-tw[aria-expanded]', b.parentNode);
      if (b && b.dataset.p) toggle(b);
    } else if ((b = by('.rd-ft th button'))) {
      sort(b);
    } else if ((b = by('#rd-menu button'))) {
      choose(b.value);
    } else if (by('#rd-upload')) {
      one('#rd-files').click();
    } else if (by('[data-wraps]')) {
      wrap = root.hasAttribute('data-wrap') ? 'off' : 'on';
      write('localStorage', 'rs-reader-wrap', wrap);
      /* keeps the line below the bars where it is */
      var edge = one('.rd-fh').getBoundingClientRect(), under = document.elementFromPoint(edge.right - 1, edge.bottom + 1);
      var line = under && under.closest('.rd-lines > div'), top = line && line.getBoundingClientRect().top;
      window.rdWrap();
      if (line) window.scrollBy(0, line.getBoundingClientRect().top - top);
    } else if ((b = by('[data-copy]'))) {
      copy(b.dataset.copy, 'Path copied: ' + b.dataset.copy, 'The path is ' + b.dataset.copy);
    } else if ((b = by('.rd-ft tbody tr')) && !by('a')) {
      one('a', b).click();
    }
  });
  document.addEventListener('keydown', function (e) {
    if (one('dialog[open]')) return;        /* its keys are its own */
    if (one('#rd-menu:not([hidden])')) { menuKey(e); return; }
    var arrow = { ArrowUp: -1, ArrowDown: 1, ArrowLeft: -1, ArrowRight: 1 }[e.key];
    var row = e.target.closest('.rd-tr');
    if (e.key === 'Escape') {
      var more = one('#rd-more');
      if (more) { more.hidden = true; one('#rd-dots').setAttribute('aria-expanded', false); }
      if (root.classList.contains('rd-drawer')) { drawer(false); one('#rd-t-drawer').focus(); }
      else if (e.target.id === 'rd-q' && e.target.value) one('#rd-clear').click();
    } else if (arrow && e.target.id === 'rd-split' && /Left|Right/.test(e.key)) {
      setWidth(one('#rd-tree').offsetWidth + arrow * @TREE_STEP@);
      keepWidth();
    } else if (arrow && row && /Up|Down/.test(e.key)) {
      e.preventDefault();
      var rows = Array.from(document.querySelectorAll('.rd-tr')).filter(function (r) { return r.offsetParent; });
      var to = rows[rows.indexOf(row) + arrow];
      if (to) one('a', to).focus();
    } else if (arrow && row) {
      var tw = one('.rd-tw[aria-expanded]', row);
      if (tw && (tw.getAttribute('aria-expanded') === 'false') === (arrow > 0)) { e.preventDefault(); toggle(tw); }
    }
  });
  document.addEventListener('pointerdown', function (e) {
    if (!under(e).closest('#rd-menu')) closeMenu(false);
    if (e.target.id !== 'rd-split') return;
    var split = e.target;
    function move(m) { setWidth(m.clientX); }
    function end() {
      split.classList.remove('rd-drag');
      split.removeEventListener('pointermove', move);
      keepWidth();
    }
    e.preventDefault();
    split.setPointerCapture(e.pointerId);
    split.classList.add('rd-drag');
    split.addEventListener('pointermove', move);
    split.addEventListener('lostpointercapture', end, { once: true });
  });
})();
"""
for _token, _value in (("@PHONE@", _PHONE_MAX_PX),
                       ("@TREE_MIN@", _TREE_MIN_PX), ("@TREE_MAX@", _TREE_MAX_PX),
                       ("@TREE_STEP@", _TREE_STEP_PX), ("@TOAST@", _TOAST_MS),
                       ("@TYPE@", _TYPE_MS), ("@BUSY@", _BUSY_MS),
                       ("@ROWS@", _TABLE_ROWS), ("@CELLS@", READER_ROWS_MAX_CELLS), ("@VALUE@", f"{READER_PARQUET_VALUE_CHARS:,}"), ("@COLUMN_MAX@", _TABLE_COLUMN_MAX_PX),
                       ("@COLUMN@", _TABLE_COLUMN_PX), ("@REST@", _TABLE_REST_MS), ("@NAMES@", _TABLE_NAMES_CHARS), ("@PAGE@", _PAGE_MAX_PX),
                       ("@NEVER@", json.dumps(sorted(_DENY_DIRS))), ("@ROOT@", _NAME_ROOT)):
    _HEAD_JS = _HEAD_JS.replace(_token, str(_value))

_VIEWPORT = '<meta name="viewport" content="width=device-width, initial-scale=1">'

# Icons, drawn on a 16x16 grid. Each use carries its whole drawing: a shared
# <symbol> would be reached by `href="#id"`, which a page with a <base> (a folder
# with a README, see _readme_section) sends to another address in some browsers.
_ICONS = {
    "dir": '<path d="M1.75 4.2a1 1 0 0 1 1-1h3.2l1.5 1.7h5.8a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H2.75a1 1 0 0 1-1-1z"/>',
    "txt": '<path d="M3.5 1.75h6L12.5 5v9.25h-9zM5.7 7.2h4.6M5.7 9.4h4.6M5.7 11.6h2.8"/>',
    "md": '<rect x="1.5" y="3.5" width="13" height="9" rx="1.2"/>'
          '<path d="M4 10.2V6l1.9 2.3L7.8 6v4.2M11.2 6v4M9.7 8.6l1.5 1.6 1.5-1.6"/>',
    "code": '<path d="M5.2 4.2 1.6 8l3.6 3.8M10.8 4.2 14.4 8l-3.6 3.8M9.2 3 6.8 13"/>',
    "nb": '<rect x="3" y="1.75" width="10.2" height="12.5" rx="1.2"/>'
          '<path d="M5.8 1.75v12.5M1.8 4.6h2M1.8 8h2M1.8 11.4h2M8 5.2h3M8 7.6h3"/>',
    "csv": '<rect x="1.75" y="2.75" width="12.5" height="10.5" rx="1"/>'
           '<path d="M1.75 6.2h12.5M1.75 9.7h12.5M6 6.2v7"/>',
    "img": '<rect x="1.75" y="2.75" width="12.5" height="10.5" rx="1"/><circle cx="5.3" cy="6" r="1.1"/>'
           '<path d="m2.2 12 3.6-3.4 2.3 2 2.7-3 3.2 3.4"/>',
    "pdf": '<path d="M3.5 1.75h6L12.5 5v9.25h-9z"/><path d="M5.6 11.6c2-1.2 3.2-4 2.3-5.3-.8-.6-1 '
           '1.7.6 3.3.8.7 2 .8 1.9.2-.2-.9-3.6-.2-4.8 1.8z"/>',
    "bin": '<path d="M3.5 1.75h6L12.5 5v9.25h-9z"/><path d="M6 8h.01M8 8h.01M10 8h.01M6 11h.01M8 11h.01M10 11h.01"/>',
    "chev": '<path d="m6 3.2 4.8 4.8L6 12.8"/>',
    "pane": '<rect x="1.75" y="2.75" width="12.5" height="10.5" rx="1.4"/><path d="M6.2 2.75v10.5M3.5 5.5h1M3.5 7.8h1"/>',
    "tree": '<path d="M2 3.2h5M3.5 3.2v9.3h3M3.5 7.8h3M8.8 7.8H14M8.8 12.5H14"/>',
    "find": '<circle cx="7" cy="7" r="4.5"/><path d="m10.4 10.4 3.8 3.8"/>',
    "x": '<path d="m3.8 3.8 8.4 8.4M12.2 3.8l-8.4 8.4"/>',
    "moon": '<path d="M13.5 9.7A6 6 0 0 1 6.3 2.5a6 6 0 1 0 7.2 7.2z"/>',
    "sun": '<circle cx="8" cy="8" r="2.8"/><path d="M8 1.3v1.6M8 13.1v1.6M1.3 8h1.6M13.1 8h1.6M3.3 3.3l1.1 '
           '1.1M11.6 11.6l1.1 1.1M12.7 3.3l-1.1 1.1M4.4 11.6l-1.1 1.1"/>',
    "dots": '<path d="M3.2 8h.01M8 8h.01M12.8 8h.01" stroke-width="2.4"/>',
    "raw": '<path d="M9 2.5h4.5V7M13.2 2.8 7.5 8.5M11.5 9.5v3.8H2.7V4.5h3.8"/>',
    "up": '<path d="M8 10.3V2.3M4.7 5.3 8 2l3.3 3.3M2.5 13.5h11"/>',
    "down": '<path d="M8 2v8M4.7 7 8 10.3 11.3 7M2.5 13.5h11"/>',
    "pen": '<path d="m2.8 13.2.7-3.1 7.4-7.4a1.2 1.2 0 0 1 1.7 0l.7.7a1.2 1.2 0 0 1 0 1.7l-7.4 7.4zM9.7 3.9l2.4 2.4"/>',
    "trash": '<path d="M2.5 4.2h11M6 4V2.5h4V4M4 4.2l.6 9.3h6.8l.6-9.3M6.8 6.8v4M9.2 6.8v4"/>',
    "copy": '<rect x="5.5" y="5.5" width="8.2" height="8.7" rx="1.2"/>'
            '<path d="M10.5 5.5V2.8a1 1 0 0 0-1-1H3.3a1 1 0 0 0-1 1v7a1 1 0 0 0 1 1h2.2"/>',
    "wrap": '<path d="M2 3.5h12M2 8h9.7a2.3 2.3 0 0 1 0 4.6H8.5M10.2 10.9l-1.8 1.7 1.8 1.7M2 12.5h3.5"/>',
    "fold": '<path d="m4.5 6.5 3.5-3.5 3.5 3.5M4.5 13 8 9.5l3.5 3.5"/>',
}


# The icons of the ROWS (a folder's table, the tree) are drawn from one definition per
# page: the page's styles hold each drawing once, as a mask the row's icon is cut from,
# and a row only names it. Two whole drawings per file, one in the tree and one in
# the table, were about half of the page of a folder of 10,000 files. A mask keeps the drawing's transparency, so the
# folder's tint is its own colour at 22%, as in .rd-g-dir.
_ROW_ICONS = ("dir", "txt", "md", "code", "nb", "csv", "img", "pdf", "bin", "chev")


def _row_icon_css() -> str:
    rules = []
    for name in _ROW_ICONS:
        fill = 'fill="#000" fill-opacity=".22"' if name == "dir" else 'fill="none"'
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" {fill} stroke="#000" stroke-width="1.4"'
               f' stroke-linecap="round" stroke-linejoin="round">{_ICONS[name]}</svg>')
        rules.append(f'.rd-r.rd-g-{name}{{--rd-r:url("data:image/svg+xml,{urllib.parse.quote(svg)}")}}')
    return "\n".join(rules)


_CSS += _row_icon_css()


def _row_icon(name: str) -> str:
    return f'<i class="rd-r rd-g-{name}"></i>'


def _icon(name: str) -> str:
    return (f'<svg class="rd-i rd-g-{name}" viewBox="0 0 16 16" aria-hidden="true">'
            f'{_ICONS[name]}</svg>')


# What a file is, by its extension: the icon and the words of the Kind column. It
# only names files; how one is SHOWN is decided by _view_as and the content sniff.
_KINDS = {
    ext: (icon, label) for icon, label, exts in (
        ("md", "Markdown", "md"), ("nb", "Notebook", "ipynb"), ("pdf", "PDF", "pdf"),
        ("csv", "CSV table", "csv"), ("csv", "TSV table", "tsv"),
        ("csv", "Parquet table", "parquet"),
        ("txt", "Text", "txt"), ("txt", "Log", "log"), ("txt", "BibTeX", "bib"),
        ("code", "Python", "py"), ("code", "R", "r"), ("code", "Julia", "jl"),
        ("code", "Shell script", "sh bash"), ("code", "SQL", "sql"), ("code", "LaTeX", "tex"),
        ("code", "JavaScript", "js mjs"), ("code", "TypeScript", "ts tsx"),
        ("code", "HTML", "html htm"), ("code", "CSS", "css"), ("code", "XML", "xml"),
        ("code", "C", "c h"), ("code", "C++", "cpp cc hpp"), ("code", "Rust", "rs"),
        ("code", "Go", "go"), ("code", "Java", "java"),
        ("code", "YAML", "yml yaml"), ("code", "TOML", "toml"), ("code", "JSON", "json"),
        ("code", "JSON lines", "jsonl"), ("code", "Settings", "ini cfg conf"),
        ("bin", "NumPy data", "npy npz"), ("bin", "HDF5 data", "h5 hdf5"), ("bin", "Excel workbook", "xlsx xls"),
        ("bin", "Word document", "docx doc"), ("bin", "Archive", "zip tar gz bz2 xz 7z zst"),
    ) for ext in exts.split()}


def _kind(name: str) -> tuple[str, str]:
    """(icon, words) for a file's Kind."""
    ext = name.rpartition(".")[2].lower() if "." in name else ""
    if ext in _KINDS:
        return _KINDS[ext]
    major = (mimetypes.guess_type(name)[0] or "").partition("/")[0]
    if major == "image":
        return "img", "Image"
    if major in ("video", "audio"):
        return "bin", major.capitalize()
    if not ext:
        return "txt", "File"          # Makefile, LICENSE, Dockerfile
    return "bin", f"{ext.upper()} file" if ext.isalnum() and not ext.isdigit() else "File"


def _size(n: int) -> str:
    """Bytes in the units a browser's download list and a disk's label use."""
    if n < 1000:
        return f"{n} B"
    if n < 1000 ** 2:
        return f"{n / 1000:.{1 if n < 10_000 else 0}f} KB"
    if n < 1000 ** 3:
        return f"{n / 1000 ** 2:.1f} MB"
    return f"{n / 1000 ** 3:.1f} GB"


def _when(mtime: float, short: bool = False) -> str:
    """A modification time in this machine's own time zone, i.e. what `ls -l` in
    the project's terminal says."""
    try:
        t = time.localtime(mtime)
    except (OverflowError, ValueError, OSError):   # a time stamp outside the calendar
        return "date out of range"
    return f"{t.tm_mday} " + time.strftime("%b" if short else "%b %Y, %H:%M", t)


def _plural(n: int, word: str, many: str = "") -> str:
    return f"{n:,} {word if n == 1 else many or word + 's'}"


def _frame(title: str, rel: str | None, main: str, base: str | None = None,
           wraps_bytes: bool = False, back: str = "") -> bytes:
    """Every document this server draws itself: the top bar, the tree and `main`
    beside it.

    Built fresh for every request, never cached: the tree and the folder table
    show what is on disk now. `rel` is the item the page shows, None on an error
    page. `base` sets the URL the page's RELATIVE links resolve against; only a
    folder that embeds a README passes one (see _readme_section). Every link this
    server writes itself is an absolute path, so a base moves nothing but the
    author's relative links. `wraps_bytes` marks a page around a file the browser
    could have shown alone (see _HEAD_JS). `back` is given by a page of search results:
    the address of `rel`, the page the search was asked from, which is then not the page
    on screen, so the tree marks nothing.

    data-into is the folder an upload to this page goes to: the one it shows, the shown
    file's, or the workspace itself where it shows neither."""
    parts = rel.split("/") if rel else []
    names = [_NAME_ROOT] + parts
    hrefs = ["/"] + ["/tree/" + urllib.parse.quote("/".join(parts[:i + 1]))
                     for i in range(len(parts))]
    if rel is None:
        names, hrefs = [_NAME_ROOT, title], ["/", ""]
    esc = [html.escape(n) for n in names]
    crumb = "".join(f'<a href="{h}">{n}</a><i>/</i>' for n, h in zip(esc[:-1], hrefs)) + f"<b>{esc[-1]}</b>"
    up = above = ""
    if len(names) > 1:
        up = f'<a href="{hrefs[-2]}" aria-label="Up to {esc[-2]}">{_icon("chev")}</a>'
        above = f'<small>{" / ".join(esc[:-1])}</small>'
    into = "" if back or not rel else rel if (WORKSPACE / rel).is_dir() else rel.rpartition("/")[0]
    base_tag = f'<base href="{html.escape(base)}">' if base is not None else ""
    return (
        f'<!doctype html><html lang="en" data-into="{urllib.parse.quote(into)}"{" data-bytes" if wraps_bytes else ""}>'
        '<head><meta charset="utf-8">'
        f'{_VIEWPORT}{base_tag}<link rel="icon" href="data:,"><title>{html.escape(title)}</title>'
        f'<style>{_CSS}</style><script>{_HEAD_JS}</script></head><body>'
        '<header class="rd-top">'
        '<button class="rd-ib rd-wide" id="rd-t-tree" type="button" aria-controls="rd-tree"'
        f' aria-label="Show or hide the file tree" title="Show or hide the file tree">{_icon("pane")}</button>'
        '<button class="rd-ib rd-phone" id="rd-t-drawer" type="button"'
        f' aria-label="Open the file tree">{_icon("tree")}</button>'
        f'<nav class="rd-crumb rd-wide" aria-label="Path">{crumb}</nav>'
        f'<div class="rd-here rd-phone">{up}<div><b>{esc[-1]}</b>{above}</div></div>'
        f'<button class="rd-ib rd-phone" id="rd-t-find" type="button" aria-label="Search">{_icon("find")}</button>'
        f'<form class="rd-find" id="rd-find" role="search" data-at="{html.escape(rel or "")}" data-back="{back}">'
        f'{_icon("find").replace("rd-i ", "rd-i rd-wide ")}'
        f'<button class="rd-ib rd-phone" id="rd-t-back" type="button" aria-label="Close search">{_icon("chev")}</button>'
        '<input id="rd-q" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" enterkeyhint="search"'
        f' aria-label="Search"><button class="rd-ib" id="rd-clear" type="button" aria-label="Clear" hidden>{_icon("x")}</button>'
        '<span class="rd-seg" role="group" aria-label="Where to look"><button type="button" data-in="names">Names</button>'
        '<button type="button" data-in="files">Inside files</button></span></form><script>rdFind()</script>'
        '<button class="rd-ib rd-theme" id="rd-theme" type="button"'
        ' aria-label="Switch between light and dark theme">'
        f'<span class="rd-to-dark">{_icon("moon")}<span class="rd-wide">Dark</span></span>'
        f'<span class="rd-to-light">{_icon("sun")}<span class="rd-wide">Light</span></span></button>'
        # The tree's menu and its boxes stand before the tree, so that they are there when it is.
        '</header><div class="rd-pop" id="rd-menu" role="menu" aria-label="File actions" hidden>'
        + "".join(f'<button type="button" role="menuitem" value="{does}">{_icon(icon)}<span>{word}</span></button>'
                  for does, icon, word in (("rename", "pen", "Rename"), ("download", "down", "Download"), ("delete", "trash", "Delete")))
        + '</div><dialog class="rd-ask" id="rd-rename" aria-labelledby="rd-rename-h"><form method="dialog"><h2 id="rd-rename-h"></h2>'
        '<input type="text" aria-label="New name" autocomplete="off" autocapitalize="off" spellcheck="false"><p role="alert"></p>'
        '<div><button class="rd-btn" value="rename">Rename</button><button class="rd-btn" value="cancel">Cancel</button></div></form></dialog>'
        '<dialog class="rd-ask" id="rd-delete" aria-labelledby="rd-delete-h" aria-describedby="rd-delete-p"><form method="dialog">'
        '<h2 id="rd-delete-h"></h2><p id="rd-delete-p"></p><p role="alert"></p>'
        '<div><button class="rd-btn" value="delete">Delete</button><button class="rd-btn" value="cancel">Cancel</button></div></form></dialog>'
        '<div class="rd-body"><div class="rd-shade rd-phone"></div>'
        '<nav class="rd-tree" id="rd-tree" aria-label="Files"><div class="rd-thead"><span>Files</span><span>'
        '<button class="rd-ib" id="rd-t-fold" type="button" aria-label="Collapse all folders"'
        f' title="Collapse all folders">{_icon("fold")}</button>'
        '<button class="rd-ib rd-phone" id="rd-t-close" type="button"'
        f' aria-label="Close the file tree">{_icon("x")}</button></span></div>'
        f'<div class="rd-tlist" id="rd-tlist"><div id="rd-full">{_tree(None if back else rel)}</div>'
        '<div id="rd-hits" hidden></div></div></nav>'
        '<div class="rd-split" id="rd-split" role="separator" aria-orientation="vertical"'
        f' aria-label="Width of the file tree" aria-valuemin="{_TREE_MIN_PX}" aria-valuemax="{_TREE_MAX_PX}"'
        ' tabindex="0"></div><script>rdTree()</script>'
        f'<main class="rd-main">{main}</main></div>'
        '<dialog class="rd-ask" id="rd-ask" aria-labelledby="rd-ask-h"><form method="dialog"><h2 id="rd-ask-h"></h2><ul></ul>'
        '<p>A replaced file cannot be brought back from the Reader.</p><div><button class="rd-btn" value="replace">Replace</button>'
        '<button class="rd-btn" value="skip">Skip those</button><button class="rd-btn" value="cancel">Cancel</button>'
        '</div></form></dialog><div class="rd-toast" id="rd-toast" role="status" hidden></div><script>rdTold()</script>'
        '</body></html>').encode("utf-8")


def _empty(icon: str, head: str, text: str, action: str = "") -> str:
    return f'<div class="rd-empty">{_icon(icon)}<h2>{html.escape(head)}</h2><p>{html.escape(text)}</p>{action}</div>'


def _file_main(rel: str, st: os.stat_result, view: str, facts: str = "", short_facts: str = "",
               switch: str = "", lines: bool = False) -> str:
    """A file's page below the top bar: the strip (name, size, date, `facts`, the
    three actions) and `view`. `facts` is already HTML. `switch` is markup that
    stands before the actions, `lines` adds the switch that wraps long lines."""
    name = rel.rpartition("/")[2]
    url = urllib.parse.quote(rel)
    path = html.escape(f"{WORKSPACE}/{rel}")
    acts = ((f'a href="/raw/{url}" target="_blank" rel="noopener"', "raw", "Raw"),
            (f'a href="/download/{url}"', "down", "Download"),
            (f'button type="button" data-copy="{path}"', "copy", "Copy path"))
    wide = "".join(f'<{tag} class="rd-btn rd-wide" title="{t}">{_icon(i)}<span>{t}</span></{tag.split()[0]}>'
                   for tag, i, t in acts)
    menu = "".join(f'<{tag}>{_icon(i)}{t}</{tag.split()[0]}>' for tag, i, t in acts)
    state, mark = "<script>rdStrip()</script>", ""
    if lines:
        # Whether lines wrap is the browser's to say: rdWrap, run as soon as the
        # button is there, sets its state; the menu's two wordings are the styles'.
        wide = (f'<button type="button" class="rd-btn rd-wide" data-wraps title="Wrap lines">{_icon("wrap")}'
                '<span>Wrap lines</span></button>') + wide
        menu = (f'<button type="button" data-wraps>{_icon("wrap")}<span class="rd-wrap-on">Wrap lines</span>'
                '<span class="rd-wrap-off">Do not wrap lines</span></button>') + menu
        state, mark = "<script>rdWrap(); rdStrip()</script>", "<script>rdLine()</script>"
    return (
        f'<div class="rd-fh"><div class="rd-who"><h1>{_icon(_kind(name)[0])}{html.escape(name)}</h1>'
        f'<span class="rd-meta rd-wide">{_size(st.st_size)} · {_when(st.st_mtime)}{facts}</span>'
        f'<span class="rd-meta rd-phone">{_size(st.st_size)} · {_when(st.st_mtime, short=True)}{short_facts}</span>'
        f'</div><div class="rd-acts">{switch}{wide}'
        '<button class="rd-ib rd-dots rd-phone" id="rd-dots" type="button" aria-label="File actions"'
        f' aria-haspopup="true" aria-expanded="false">{_icon("dots")}</button>'
        f'<div class="rd-pop rd-phone" id="rd-more" hidden>{menu}</div></div></div>{state}{view}{mark}')


def _source_switch(rel: str, source: bool) -> str:
    """A markdown file's Rendered / Source switch: two addresses, so that each can be
    linked to and the browser's Back goes from one to the other."""
    url = urllib.parse.quote(rel)
    return ('<span class="rd-seg" role="group" aria-label="Show this file">'
            f'<a href="/view/{url}"{"" if source else " aria-current=true"}>Rendered</a>'
            f'<a href="/view/{url}?source"{" aria-current=true" if source else ""}>Source</a></span>')


# Markdown inside an HTML wrapper. A README commonly wraps its title, badges and
# intro in `<div align="center">` (or a `<details>` FAQ, a `<p align>`), with blank
# lines inside; GitHub renders the markdown in there, but python-markdown keeps a
# block-level raw-HTML element opaque, so the reader showed `# Title` and the
# badge links as source. Its own md_in_html extension parses an element's inside
# only when the element carries `markdown="1"`, which no README writes — so a small
# preprocessor supplies that attribute on every block-level opening tag that does
# not already carry one, and md_in_html then does the parsing (and strips the
# attribute from the output).
#
# The elements whose content is raw text: never inject inside them, so a `<div>`
# line inside a `<pre>` or a `<script>` stays literal. Mirrors md_in_html's own
# `raw_tags`, which keeps these raw even when they carry the attribute.
_MD_RAW_TAGS = ("canvas", "math", "option", "pre", "script", "style", "textarea")
# Registration priority: after `fenced_code_block` (25), so fenced code has already
# been stashed into placeholders and a `<div>` line inside a fence is invisible
# here; before md_in_html's `html_block` (20), which reads the attribute.
_MD_WRAPPER_PRIORITY = 22
# An opening tag's attribute run, quote-aware: a `>` inside a quoted value is part
# of the value, not the end of the tag. The three alternatives start with disjoint
# characters, so matching is linear.
_MD_ATTR_RUN = r"""((?:"[^"]*"|'[^']*'|[^'">])*)"""
# Quoted attribute values, blanked before reading the run's attribute NAMES, so a
# value such as `title="rendered with markdown"` is never read as the attribute.
_MD_QUOTED_VALUE = re.compile(r""""[^"]*"|'[^']*'""")
# An author-written `markdown` attribute (any value, `markdown="0"` included): the
# author decided, so nothing is injected. Matched on the blanked run, where a
# quoted value reads `""`, hence the quote characters in the lookbehind class.
_MD_ATTR_NAME = re.compile(r"""(?:^|[\s"'])markdown(?=\s*=|\s|/?$)""", re.I)
_MD_EXTENSIONS: list | None = None


def _md_ends_html_at_blank(lines: list, i: int, name: str, rest: str) -> bool:
    """Whether markdown inside the `<name>` element opened on `lines[i]` (`rest`
    is that line after the opening tag) is parsed, by GitHub's rule: an HTML block
    runs to the first blank line and stays raw HTML up to it; markdown resumes
    after it. md_in_html parses an attributed element's WHOLE inside, so the
    attribute is supplied only when that reads the same as GitHub: a blank line
    comes before the element closes, and no line before that blank line is
    indented 4+ columns (md_in_html would make such a line, typically
    pretty-printed HTML, an escaped code block; GitHub and the plain render keep
    it as HTML). An element closed before any blank line (a one-line
    `<div>**x**</div>`, an all-contributors `<table>`) keeps today's raw render.
    The scan stops at the first blank line or the close, whichever comes first."""
    tag_open = re.compile(r"<" + re.escape(name) + r"(?=[\s/>])", re.I)
    tag_close = re.compile(r"</" + re.escape(name) + r"\s*>", re.I)
    depth = 1 + len(tag_open.findall(rest)) - len(tag_close.findall(rest))
    if depth <= 0:
        return False
    for line in lines[i + 1:]:
        if not line.strip():
            return True
        flat = line.expandtabs(4)
        if len(flat) - len(flat.lstrip(" ")) >= 4:
            return False
        depth += len(tag_open.findall(line)) - len(tag_close.findall(line))
        if depth <= 0:
            return False
    return False


def _markdown_extensions() -> list:
    """The extension list `_render_markdown` passes to python-markdown, built on
    first use: the classes subclass python-markdown's, and the module must stay
    importable without the package (it is imported lazily, like nbconvert)."""
    global _MD_EXTENSIONS
    if _MD_EXTENSIONS is not None:
        return _MD_EXTENSIONS
    from markdown.extensions import Extension
    from markdown.preprocessors import Preprocessor

    raw = "|".join(_MD_RAW_TAGS)
    raw_open = re.compile(r"^ {0,3}<(?:" + raw + r")(?=[\s/>])", re.I)
    raw_close = re.compile(r"</(?:" + raw + r")\s*>", re.I)

    class _WrapperMarkdown(Preprocessor):
        def run(self, lines):
            # Longest name first, so `<details>` is never read as `<del>`-ish
            # prefixes; the lookahead after the name rejects `<divider>`.
            tags = sorted(set(self.md.block_level_elements) - set(_MD_RAW_TAGS),
                          key=len, reverse=True)
            # Column 0-3, as python-markdown starts an HTML block; 4+ spaces is
            # an indented code block and is never touched.
            open_tag = re.compile(r"^( {0,3})<(" + "|".join(map(re.escape, tags))
                                  + r")(?=[\s/>])" + _MD_ATTR_RUN + ">", re.I)
            depth = 0
            out = []
            for i, line in enumerate(lines):
                if depth == 0:
                    m = open_tag.match(line)
                    if m:
                        names = _MD_QUOTED_VALUE.sub('""', m.group(3))
                        if (not _MD_ATTR_NAME.search(names)
                                and not names.rstrip().endswith("/")
                                and _md_ends_html_at_blank(
                                    lines, i, m.group(2), line[m.end():])):
                            line = (f'{m.group(1)}<{m.group(2)}{m.group(3)}'
                                    f' markdown="1">' + line[m.end():])
                # A raw element opens only where a raw HTML block would start
                # (the line opens with it); a `<script>` mentioned in prose or a
                # code span is not one. Its closes count anywhere on the line.
                if raw_open.match(line):
                    depth += 1
                if depth > 0:
                    depth = max(depth - len(raw_close.findall(line)), 0)
                out.append(line)
            return out

    class _WrapperMarkdownExtension(Extension):
        def extendMarkdown(self, md):
            md.preprocessors.register(_WrapperMarkdown(md), "rs_md_in_wrappers",
                                      _MD_WRAPPER_PRIORITY)

    _MD_EXTENSIONS = ["fenced_code", "tables", "sane_lists", "md_in_html",
                      _WrapperMarkdownExtension()]
    return _MD_EXTENSIONS


def _markdown_body(text: str) -> str:
    """The rendered HTML of a markdown text, without the page around it: the ONE
    markdown renderer, used by a viewed `.md` file and by a folder's README alike.
    Renders as GitHub would, including markdown inside a block-level HTML wrapper
    (see `_markdown_extensions`).

    Trust posture, unchanged by the wrapper handling: raw HTML in a `.md` has
    always passed through verbatim (python-markdown has no sanitizer and none is
    configured — the same posture as a rendered notebook, contained by the
    reader's own per-project origin). The wrapper handling only decides whether
    the markdown INSIDE that HTML is parsed, so it widens nothing.

    Only an element whose HTML block ends at a blank line before the element
    closes is parsed (`_md_ends_html_at_blank`); pretty-printed HTML with no
    blank line inside, or indented 4+ columns before the first one, renders
    exactly as before.

    Accepted traces, all invisible: an injected `markdown="1"` can remain in the
    DOM on inner elements of an author's `markdown="0"` element, in comment text,
    and on a block tag inside a `<pre>`/`<script>` that opened after another tag
    on the same line (`<div><pre>`) or after a same-line close
    (`<pre>a</pre><pre>`). md_in_html keeps raw-tag content raw, so what the
    reader sees is what it saw before. Known differences from GitHub:
    non-block content between the opening tag and the first blank line (an
    `<img>`, text) is parsed as a markdown paragraph where GitHub keeps it raw,
    and a `<td>` with a blank line inside gets span-level parsing. As on GitHub,
    a line indented 4+ columns AFTER that blank line is a code block. A
    multi-line opening tag is left as it was."""
    import markdown  # stdlib-cheap once installed; part of the dist
    return _MD_FENCE.sub(_coloured_fence, markdown.markdown(text, extensions=_markdown_extensions()))


# A fenced block that names its language, as python-markdown writes one. Its content is
# escaped, so a `<` inside means an author's own HTML, which is left as it is.
_MD_FENCE = re.compile(r'<pre><code class="language-([^"]+)">([^<]*)</code></pre>')


def _coloured_fence(m: re.Match) -> str:
    from pygments.lexers import get_lexer_by_name
    from pygments.util import ClassNotFound
    try:
        lexer = get_lexer_by_name(html.unescape(m[1]), stripnl=False, ensurenl=False)
    except ClassNotFound:
        return m[0]
    code = "\n".join(_coloured_lines(html.unescape(m[2]), lexer))
    return f'<pre class="rd-hl"><code class="language-{m[1]}">{code}</code></pre>'


def _view_as(name: str) -> str | None:
    """"image", "pane" or "none" for a file whose TYPE decides how it is shown (see
    _PANE_MIME_TYPES) — asked before the content sniff — or None: its content
    decides."""
    mime, encoding = mimetypes.guess_type(name)
    if mime is None or encoding is not None:    # `plot.svg.gz` is not a picture
        return None
    if mime.startswith("image/"):
        return "image"
    if mime in _PANE_MIME_TYPES:
        return "pane"
    if mime in _NO_VIEW_MIME_TYPES or mime.startswith(_NO_VIEW_MIME_PREFIXES):
        return "none"
    return None


def _looks_like_text(path: Path) -> bool:
    """Content sniff: a file with no NUL byte in its first chunk is text."""
    try:
        with open(path, "rb") as f:
            return b"\0" not in f.read(READER_TEXT_SNIFF_BYTES)
    except OSError:
        return False


# Which of a language's tokens get a colour, by Pygments' token types (each a tuple of
# names, the general one first; a type not listed takes its parent's), and the class it
# is drawn with. Everything else is left bare: a span around every name and bracket
# would make a page of code several times as large, and most of it is not coloured.
_COLOURS = {
    ("Comment",): "c", ("Comment", "Preproc"): "k", ("Comment", "PreprocFile"): "s",
    ("Literal", "String"): "s", ("Literal", "Number"): "m", ("Literal", "Date"): "m",
    ("Keyword",): "k", ("Keyword", "Type"): "nb", ("Operator", "Word"): "k",
    ("Name", "Builtin"): "nb", ("Name", "Exception"): "nb", ("Name", "Variable"): "nb",
    ("Name", "Function"): "nf", ("Name", "Class"): "nf", ("Name", "Decorator"): "nf",
    ("Name", "Tag"): "nf", ("Name", "Attribute"): "nf",
    ("Generic", "Heading"): "k", ("Generic", "Subheading"): "k", ("Generic", "Strong"): "nb",
    ("Generic", "Inserted"): "s", ("Generic", "Deleted"): "m",
}


@functools.lru_cache(maxsize=None)       # there are fewer than a hundred token types
def _colour(kind: tuple[str, ...]) -> str:
    while kind:
        if kind in _COLOURS:
            return _COLOURS[kind]
        kind = kind[:-1]
    return ""


def _coloured_lines(text: str, lexer) -> list[str]:
    """`text` as one piece of HTML per line, escaped, in `lexer`'s colours."""
    lines, line = [], []
    for colour, tokens in itertools.groupby(lexer.get_tokens(text), key=lambda t: _colour(t[0])):
        for i, part in enumerate("".join(value for _, value in tokens).split("\n")):
            if i:
                lines.append("".join(line))
                line = []
            if part:
                part = html.escape(part, quote=False)
                line.append(f'<span class="{colour}">{part}</span>' if colour else part)
    return lines + ["".join(line)]


def _unix_lines(text: str) -> str:
    return text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def _text_view(text: str, name: str, note: str = "") -> _View:
    """A text file's content, one numbered block per line, in the colours of the
    language its name says (none when Pygments knows none). Unlike markdown this
    content is NEVER trusted markup — a source file full of angle brackets must
    read as source, and a workspace can hold files a worker or a cloned repo wrote.
    `note` is a line above the text."""
    from pygments.lexers import get_lexer_for_filename
    from pygments.util import ClassNotFound
    # Lines end as Pygments and an editor end them: at a line break of any of the
    # three systems, never at a form feed. The file's last one opens no new line.
    text = _unix_lines(text).removesuffix("\n")
    if name.endswith(".r"):      # to Pygments REBOL's; here, as in the Kind column, R's
        name = name[:-1] + "R"
    try:
        lines = _coloured_lines(text, get_lexer_for_filename(name, stripnl=False, ensurenl=False))
        if sum(line.count("<span") for line in lines) > READER_COLOUR_MAX_PIECES:
            lines = None
            note = note or "Shown without colours: this file would have too many of them for a browser to open it quickly."
    except ClassNotFound:
        lines = None
    if lines is None:
        lines = html.escape(text, quote=False).split("\n")
    if not text:
        lines = []
    body = "".join(f"<div>{line or '<br>'}</div>" for line in lines)     # a copy keeps no empty block
    return _View((f'{_note(note)}<div class="rd-view rd-code rd-hl" style="--rd-digits:{len(str(len(lines)))}">'
                  f'<div class="rd-lines">{body}</div></div>').encode("utf-8"), _count(len(lines), "line"), lines=True)


def _note(text: str) -> str:
    return f'<div class="rd-note">{html.escape(text)}</div>' if text else ""


def _count(n: int, word: str) -> str:
    """A fact for a file's strip."""
    return " · " + _plural(n, word)


class _NotATable(Exception):
    """Why a CSV file cannot be shown as a table, in words for its page."""


def _table_rows(text: str, name: str) -> list[list[str]]:
    """The rows of the CSV or TSV text of the file `name`, its head first. Of the delimiters
    of a CSV file the one that parts the first line into the most values is taken: a
    spreadsheet in a country with a decimal comma writes semicolons. The parser is strict
    and every row must have as many values as the first: a row with one more or less, or an
    unclosed quote, puts values under the wrong head from there on, so that text is not a
    table to show.

    Nothing of it is kept between two requests: a file of 4 MB, the most there is, is
    parsed in 0.1 s, and its values would take up to 80 MB of the project's memory."""
    text = text.removeprefix("\ufeff")

    def rows(delimiter: str):
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        try:
            for row in reader:
                if row:                      # an empty line is no row
                    yield reader.line_num, row
        except csv.Error as exc:
            raise _NotATable(f"near line {reader.line_num}: {exc}") from None

    def width(delimiter: str) -> int:
        try:
            return len(next(rows(delimiter), (0, []))[1])
        except _NotATable:
            return 0

    kept = []
    for line, row in rows("\t" if name.lower().endswith(".tsv") else max(",;\t", key=width)):
        if kept and len(row) != len(kept[0]):
            raise _NotATable(f"the row that ends on line {line:,} has {_plural(len(row), 'value')} "
                             f"where the first row has {len(kept[0]):,}")
        kept.append(row)
    if not kept:
        raise _NotATable("there is nothing in it")
    return kept


def _is_number(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


def _are_numbers(column: Collection[str]) -> bool:
    return any(column) and all(not v or _is_number(v) for v in column)


def _csv_sorted(column: list[str], down: bool) -> list[int]:
    """The numbers of a CSV file's rows, sorted by the values of one column, as DuckDB sorts a
    Parquet file's (_parquet_sorted): "nan" after every number, a text by its characters'
    numbers in Unicode, equal values in the file's order, and an empty value last both ways."""
    def number(value: str) -> tuple[bool, int | float]:
        try:
            n = int(value)                   # exact: a long id is more than a float holds
        except ValueError:
            n = float(value)
        return n != n, n

    key = number if _are_numbers(column) else str
    return (sorted((n for n, v in enumerate(column) if v), key=lambda n: key(column[n]), reverse=down)
            + [n for n, v in enumerate(column) if not v])


def _table_view(text: str, name: str, version: str) -> _View:
    """A CSV or TSV file as a table with its first row as the head, or, when it does
    not parse as one, as text under a line that says why."""
    try:
        head, *rows = _table_rows(text, name)
    except _NotATable as why:
        return _text_view(text, name, f"Shown as text, because it does not read as a table: {why}.")
    # A column of numbers, by all its rows, stands to the right.
    numbers = [_are_numbers(col) for col in (zip(*rows) if rows else [()] * len(head))]
    return _table([(name, "", number) for name, number in zip(head, numbers)], len(rows), version)


def _table(columns: list[tuple[str, str, bool]], total: int, version: str) -> _View:
    """A table of `total` rows without any of them: rdTable, in the page, asks for those near
    the screen (_rows) and draws them. A column is its name, its type ("" where the file has
    none) and whether it stands to the right. `version` is _version's word for the file."""
    file = json.dumps({"version": version, "rows": total, "columns": columns}).replace("<", "\\u003c")
    return _View((
        '<div class="rd-view rd-tv"><div class="rd-tb"><div class="rd-note rd-tn"><span></span>'
        '<span role="alert"></span><span class="rd-ts" role="status"></span><button type="button" class="rd-btn" id="rd-copy" hidden>Copy</button>'
        '<button type="button" class="rd-btn" id="rd-cols" aria-haspopup="true" aria-expanded="false"'
        ' aria-controls="rd-pick">Columns</button></div>'
        '<div class="rd-pick" id="rd-pick" hidden><input type="text" autocomplete="off" autocapitalize="off" spellcheck="false"'
        ' placeholder="Filter columns" aria-label="Filter columns"><div><button type="button" class="rd-btn" value="1">All</button>'
        '<button type="button" class="rd-btn" value="">None</button><span role="status"></span></div>'
        '<div class="rd-pl" role="listbox" aria-multiselectable="true" aria-label="Columns" tabindex="0"><div></div></div></div>'
        '<div class="rd-csvw" role="region" aria-label="Table" tabindex="0"><div class="rd-csvc"><table class="rd-csv">'
        '<thead><tr></tr></thead><tbody></tbody></table><div class="rd-edges" aria-hidden="true"></div></div></div></div>'
        '<dialog class="rd-ask rd-val" aria-labelledby="rd-val-h"><form method="dialog"><h2 id="rd-val-h"></h2><p tabindex="0"></p>'
        '<div><button class="rd-btn">Close</button></div></form></dialog>'
        f'<script type="application/json">{file}</script></div><script>rdTable()</script>').encode("utf-8"), _count(total, "row"))


class _NoPreview(Exception):
    """Why a file of a kind the Reader does show cannot be shown, in words for its page."""


@contextlib.contextmanager
def _parquet(f: BinaryIO) -> Iterator[tuple["duckdb.DuckDBPyConnection", str]]:
    """DuckDB with the open Parquet file `f`, and the name it reads that file by. What it
    cannot read there is raised as _NoPreview.

    DuckDB reads this one file and can do nothing else: no other file, no address, no
    extension beyond the ones built into it, no thread beside this one, and no statement
    could change that again. It is given the file as this process has it open
    (/proc/self/fd/<n>), never by its name, in which it would take a `*`, a `?` or a `[` for
    a pattern and a folder called `year=2024` for a column."""
    try:
        import duckdb  # lazy, like nbconvert
    except ImportError as exc:
        log.warning("no DuckDB: %s", exc)
        raise _NoPreview("The library that reads Parquet files is missing from this project's Reader.") from None
    settings = {"threads": 1, "async_threads": 0, "memory_limit": READER_PARQUET_MEMORY, "temp_directory": "",
                "autoinstall_known_extensions": False, "autoload_known_extensions": False}
    with duckdb.connect(":memory:", config=settings) as db:
        this = f"/proc/self/fd/{f.fileno()}"
        db.execute(f"SET allowed_paths = ['{this}']")        # first: DuckDB refuses it after the next one
        db.execute("SET enable_external_access = false")
        db.execute("SET lock_configuration = true")
        try:
            yield db, this
        except (duckdb.Error, RuntimeError) as exc:     # the second: a damaged name that is not UTF-8
            log.warning("cannot read %s: %s", f.name, exc)
            raise _NoPreview(
                "This file is encrypted, and the Reader has no key for it." if "encrypt" in str(exc) else
                "Its values are too large for the Reader to read." if isinstance(exc, duckdb.OutOfMemoryException) else
                "This file is damaged, or it is not a Parquet file the Reader can read.") from None


def _parquet_view(path: Path, version: str) -> _View:
    """A Parquet file as a table, from what its end says of it: no value is read here."""
    with open(path, "rb") as f, _parquet(f) as (db, this):
        import duckdb
        columns = db.execute("SELECT * FROM read_parquet(?) LIMIT 0", [this]).description
        parts = db.execute("SELECT name, num_children FROM parquet_schema(?)", [this]).fetchall()
        [total] = db.execute("SELECT count(*) FROM read_parquet(?)", [this]).fetchone()
    # The columns' own names: DuckDB gives a second `a`, an `A` beside an `a` and one without
    # a name another. The file lists each column with the parts it is made of after it.
    names, below = [], 0
    for name, children in parts[1:]:
        if not below:
            names.append(name)
        below += (children or 0) - (below > 0)
    return _table([(name, str(kind).strip('"'), kind == duckdb.NUMBER) for name, (_, kind, *_) in zip(names, columns)], total, version)


class _Asked(NamedTuple):
    """The rows of a table a request is for: those of these `numbers`, or `count` of them from
    place `first` on, in the file's own order or sorted by the column `by`, largest first when
    `down`. A row's number is its place in the file; both are counted from 0."""
    numbers: list[int] | None
    first: int
    count: int
    by: int | None
    down: bool


def _parquet_rows(f: BinaryIO, columns: list[int], asked: _Asked) -> tuple[list[int] | None, list[tuple[str | None, ...]]]:
    """These rows of a Parquet file with these of its columns, every value as the text DuckDB
    writes for it, and the rows' numbers unless they follow from the place. A column is named to
    DuckDB by its place in the file (#1 is the first), so no name, the file's or a request's,
    is ever part of a query."""
    values = ", ".join(f"left(#{c + 1}::VARCHAR, ?)" for c in columns)
    most = [READER_PARQUET_VALUE_CHARS + 1] * len(columns)
    with _parquet(f) as (db, this):
        import duckdb
        if asked.numbers is not None or asked.by is not None:
            # DuckDB knows a row's number as file_row_number. Asked to add it as a column, it
            # refuses a file with a column of that name; below, where it is only named, it would take that one.
            try:
                db.execute("SELECT #1 FROM read_parquet(?, file_row_number=true) LIMIT 0", [this])
            except duckdb.BinderException:
                raise _Refused(422, "A file with a column named file_row_number can be read here, but not sorted or selected from.") from None
        try:
            if asked.numbers is None and asked.by is None:
                return None, db.execute(f"SELECT {values} FROM read_parquet(?) LIMIT ? OFFSET ?", [*most, this, asked.count, asked.first]).fetchall()
            numbers = asked.numbers if asked.by is None else _parquet_sorted(db, this, asked)
            rows = {n: row for n, *row in db.execute(
                f"SELECT f.file_row_number, {values} FROM read_parquet(?) AS f SEMI JOIN (SELECT unnest(?::BIGINT[]) AS n) AS w ON w.n = f.file_row_number",
                [*most, this, numbers]).fetchall()}
        except duckdb.BinderException:
            raise _Refused(400, _NO_COLUMN) from None
        if not rows.keys() >= set(numbers):
            raise _Refused(400, _NO_ROW)
        return numbers, [rows[n] for n in numbers]


def _parquet_sorted(db: "duckdb.DuckDBPyConnection", this: str, asked: _Asked) -> list[int]:
    """The numbers of the rows at the places asked for in the sorted table. Equal values stand in
    the file's order, so that every request finds the same row at a place.

    The numbers alone are sorted, and the caller reads their rows after it: with the rows'
    values in the sort, the first 100 of 40 million rows took 10 s and not 0.8. As UINTEGER
    they take half the memory: with 8 bytes each, a column of short texts did not fit
    (READER_PARQUET_MEMORY) past the first rows. It counts to four billion rows."""
    import duckdb
    try:
        return [n for n, in db.execute(
            f"SELECT n FROM (SELECT file_row_number::UINTEGER AS n, #{asked.by + 1} AS v FROM read_parquet(?)) "
            f"ORDER BY v {'DESC' if asked.down else 'ASC'} NULLS LAST, n LIMIT ? OFFSET ?", [this, asked.count, asked.first]).fetchall()]
    except duckdb.OutOfMemoryException:
        raise _NoPreview(f"Sorting these values takes more than the {READER_PARQUET_MEMORY} of memory the Reader may use.") from None


# ---- a range of a table's rows ----
_NO_COLUMN = "The file has no such column."
_NO_ROW = "The file has no such row."
_NOT_UNDERSTOOD = "The Reader does not understand this request."
_CHANGED = "This file has changed since the page was opened."


def _version(st: os.stat_result) -> str:
    """What tells one state of a file from another."""
    return f"{st.st_mtime_ns}-{st.st_size}"


@contextlib.contextmanager
def _unchanged(path: Path, version: str) -> Iterator[BinaryIO]:
    """The file, open, for as long as it is the one of this `version`: a page never gets rows
    of two versions. One that is replaced meanwhile stays the old one here; one that is
    written over is told by the second look, whatever the reading made of it."""
    def look() -> None:
        if _version(os.fstat(f.fileno())) != version:
            raise _Refused(409, _CHANGED)

    with open(path, "rb") as f:
        look()
        try:
            yield f
        finally:
            look()


def _whole(text: str) -> int:
    """A number of a request. Eighteen digits stay below 2**63, which DuckDB counts to."""
    if not re.fullmatch("[0-9]{1,18}", text):
        raise _Refused(400, _NOT_UNDERSTOOD)
    return int(text)


def _asked_rows(query: dict[str, str]) -> _Asked:
    if "rows" in query:
        if query.keys() & {"first", "count", "by", "order"}:
            raise _Refused(400, _NOT_UNDERSTOOD)
        numbers = [_whole(n) for n in query["rows"].split(",")]
        return _Asked(numbers, 0, len(numbers), None, False)
    first, count, by = _whole(query.get("first", "")), _whole(query.get("count", "")), None
    if query.keys() & {"by", "order"}:
        by = _whole(query.get("by", ""))
        if query.get("order") not in ("asc", "desc"):
            raise _Refused(400, _NOT_UNDERSTOOD)
    return _Asked(None, first, count, by, query.get("order") == "desc")


def _rows(got: tuple[Path, str] | None, query: dict[str, str]) -> dict:
    """The answer of /rows/<path>?version=<_version>&columns=<n>,<n>... and one of
        &first=<place>&count=<rows>                          rows in the file's own order
        &first=<place>&count=<rows>&by=<n>&order=asc|desc    rows of the whole table sorted by a column
        &rows=<number>,<number>...                           rows by their numbers in the file
    Rows and columns are counted from 0 in the file's own order. `values` holds one list for
    each column asked for, under its number, with a value for each row (fewer than `count`
    where the file ends), null for one that is not there; `cut` says that one of them is only
    its beginning. Of a sorted table `rows` holds the rows' numbers: with them the page asks
    for further columns of the same rows, which needs no second sort."""
    if got is None or not got[0].is_file() or (suffix := got[0].suffix.lower()) not in (".csv", ".tsv", ".parquet"):
        raise _Refused(404, "There is no table at this address.")
    path, asked = got[0], _asked_rows(query)
    columns = list(dict.fromkeys(_whole(c) for c in query.get("columns", "").split(",")))
    if not 0 < asked.count * len(columns) <= READER_ROWS_MAX_CELLS:
        raise _Refused(400, f"One request is for 1 to {READER_ROWS_MAX_CELLS:,} cells.")
    most, cut = READER_PARQUET_VALUE_CHARS, False
    with _unchanged(path, query.get("version", "")) as f:
        if suffix == ".parquet":
            numbers, rows = _parquet_rows(f, columns, asked)
            values = [list(column) for column in zip(*rows)] or [[] for _ in columns]
            for column in values:
                for n, v in enumerate(column):
                    if v is not None and len(v) > most:
                        column[n], cut = v[:most] + "…", True
        else:
            if os.fstat(f.fileno()).st_size > READER_TEXT_RENDER_MAX_BYTES:
                raise _Refused(422, "This file is too long to show as a table.")
            try:
                head, *rows = _table_rows(f.read().decode("utf-8", errors="replace"), path.name)
            except _NotATable as why:
                raise _Refused(422, f"This file does not read as a table: {why}.") from None
            if max(*columns, asked.by or 0) >= len(head):
                raise _Refused(400, _NO_COLUMN)
            if asked.numbers and max(asked.numbers) >= len(rows):
                raise _Refused(400, _NO_ROW)
            numbers = asked.numbers or (range(len(rows)) if asked.by is None else _csv_sorted([row[asked.by] for row in rows], asked.down)
                                        )[asked.first:asked.first + asked.count]
            values = [[rows[n][c] for n in numbers] for c in columns]
    return {"values": dict(zip(columns, values)), "cut": cut} | ({} if asked.by is None else {"rows": numbers})


# ---- notebooks ----
#
# nbconvert renders the cells with its `basic` template: the classic page's markup
# without the page. The blocks below change what the Reader's look needs changed and
# keep the rest: the prompt without its colon, no prompt beside an output, the Reader's
# own class on rendered markdown, and a mark on HTML that brings its own look.
#
# FROM OUTSIDE a notebook gets the scripts nbconvert's classic page loads from the same
# addresses, each only when the notebook has a use for it (_nb_needs): jQuery and
# RequireJS for an output that is a program, MathJax for math, Mermaid for its diagrams,
# the widget manager for saved widgets. They stand here, not in the page's head, because
# an output's own script may ask for them while the page is still being read, and
# because the top bar, the tree and the strip are drawn by then: where the network
# refuses these addresses, the page around the notebook still works.
# MathJax would read the whole page, the file names in the tree included: it is told to
# read the notebook alone.
_NB_TEMPLATE = """
{%- extends 'basic/index.html.j2' -%}
{%- from 'mathjax.html.j2' import mathjax -%}
{%- from 'jupyter_widgets.html.j2' import jupyter_widgets -%}
{%- block header -%}
{%- if resources.rd_scripts -%}
<script src="{{ resources.jquery_url }}"></script><script src="{{ resources.require_js_url }}"></script>
{%- endif -%}
{%- if resources.rd_mermaid -%}
<script type="module">import mermaid from '{{ resources.mermaid_js_url }}'; mermaid.initialize({ startOnLoad: true });</script>
{%- endif -%}
{%- if 'widgets' in nb.metadata -%}
{{ jupyter_widgets(resources.jupyter_widgets_base_url, resources.html_manager_semver_range, resources.widget_renderer_url) }}
{%- endif -%}
{%- if resources.rd_math -%}
<script type="text/x-mathjax-config">MathJax.Hub.Config({ elements: ['rd-nb'] });</script>{{ mathjax(resources.mathjax_url) }}
{%- endif -%}
{%- endblock header -%}
{%- block in_prompt -%}
<div class="prompt input_prompt">In [{{ cell.execution_count or ' ' }}]</div>
{%- endblock in_prompt -%}
{%- block output_area_prompt -%}{%- endblock output_area_prompt -%}
{%- block markdowncell scoped -%}
{{ super() | replace('text_cell_render', 'text_cell_render rd-md', 1) }}
{%- endblock markdowncell -%}
{%- block data_markdown scoped -%}
{{ super() | replace('output_markdown', 'output_markdown rd-md', 1) }}
{%- endblock data_markdown -%}
{%- block data_html scoped -%}
{{ super() | replace('output_html', 'output_html rd-own' if output.data['text/html'] | rd_own else 'output_html', 1) }}
{%- endblock data_html -%}
"""

# HTML that brings its own look or program: a style sheet, a script, a drawing, or a
# colour on an element. A plain table (pandas writes an alignment and a style sheet
# marked `scoped` for its corners) is not, and takes the Reader's look.
_NB_OWN_LOOK = re.compile(r"""<(?:style(?!\s+scoped)|script|link|svg|canvas|img|iframe)\b"""
                          r"""|\sstyle\s*=\s*(?:"[^"]*|'[^']*)(?:color|background)""", re.I)
# Text that MathJax would typeset, or a program that asks for it.
_NB_MATH = re.compile(r"\$[^$]+\$|\\\(|\\\[|\\begin\{|MathJax")
_NB_PROGRAMS = {"application/javascript", "application/vnd.jupyter.widget-view+json"}

# What of a notebook's own HTML reaches past the notebook: a style sheet, whose rules
# would restyle the top bar and the tree, and the tags that speak for a whole page (an
# output can be one). Scripts and comments are matched first, to be left alone.
_NB_PAGE_WIDE = re.compile(r"(?P<keep><script\b.*?</script>|<!--.*?-->)|(?P<open><style\b[^>]*>)(?P<css>.*?)</style>"
                           r"|</?(?:html|head|body|base|meta|plaintext)\b[^>]*>", re.I | re.S)


def _nb_contained(m: re.Match) -> str:
    if m["keep"]:
        return m["keep"]
    if m["open"]:
        css = re.sub(r":root\b", ":scope", m["css"])     # where a package sets its colours
        return f'{m["open"]}@scope (.rd-nb) {{{css}\n}}</style>'
    return ""


def _nb_needs(nb) -> dict[str, bool]:
    """Which of the outside scripts the notebook has a use for."""
    texts, programs = [], False
    for cell in nb.cells:
        if cell.cell_type == "markdown":
            texts.append(cell.source)
        for output in cell.get("outputs", ()):
            data = output.get("data", {})
            texts += [data[kind] for kind in ("text/html", "text/markdown", "text/latex", "application/javascript")
                      if kind in data]
            programs = programs or not _NB_PROGRAMS.isdisjoint(data)
    return {"rd_math": any(map(_NB_MATH.search, texts)), "rd_mermaid": any("mermaid" in t for t in texts),
            "rd_scripts": programs or any("<script" in t.lower() for t in texts)}


def _notebook_view(path: Path) -> _View:
    """A notebook's cells, in the page like any other file. What an output holds runs
    as it would in Jupyter: the Reader's own address per project is what contains it.
    nbconvert writes the whole back from a parsed tree, so a tag an output left open is
    closed, and one it closes too often is gone, before the frame stands around it."""
    from nbconvert import HTMLExporter  # lazy — heavy import only on first .ipynb
    import nbformat
    nb = nbformat.read(str(path), as_version=4)
    exporter = HTMLExporter(template_name="basic", raw_template=_NB_TEMPLATE,
                            filters={"rd_own": lambda text: bool(_NB_OWN_LOOK.search(text))})
    cells, _ = exporter.from_notebook_node(nb, resources=_nb_needs(nb))
    return _View(f'<div class="rd-view rd-doc"><div class="rd-nb" id="rd-nb">{_NB_PAGE_WIDE.sub(_nb_contained, cells)}</div></div>'
                 .encode("utf-8"), _count(len(nb.cells), "cell"))


def _render(real: Path, st: os.stat_result, source: bool) -> _View | None:
    """A file's content as this server renders it, or None: it does not (_bytes_page).
    Raises _NoPreview for a file it would show if it could. `st` is from before the reading,
    so a table never claims to be of a later version than it is."""
    suffix = real.suffix.lower()
    if suffix == ".md" and not source:
        text = real.read_text(errors="replace")
        return _View(f'<div class="rd-view rd-doc"><article class="rd-md">{_markdown_body(text)}</article></div>'
                     .encode("utf-8"), _count(len(text.splitlines()), "line"))
    if suffix == ".ipynb":
        return _notebook_view(real)
    if suffix == ".parquet":
        return _parquet_view(real, _version(st))
    if _view_as(real.name) is not None or st.st_size > READER_TEXT_RENDER_MAX_BYTES or not _looks_like_text(real):
        return None
    # Bytes, not read_text: that would turn every line break into \n, in a table's cells too.
    text = real.read_bytes().decode("utf-8", errors="replace")
    return _table_view(text, real.name, _version(st)) if suffix in (".csv", ".tsv") else _text_view(text, real.name)


# ---------------------------------------------------------------------------
# A folder's entries, and what is drawn from them: the tree and the folder's page.
# ---------------------------------------------------------------------------
class _Entry(NamedTuple):
    name: str
    is_dir: bool
    rel: str            # the RESOLVED workspace path; differs from the folder's for a link
    item: os.DirEntry

    @property
    def href(self) -> str:
        return ("/tree/" if self.is_dir else "/view/") + urllib.parse.quote(self.rel)


def _entries(real: Path, rel: str) -> list[_Entry]:
    """The visible entries of the folder _resolve gave as (`real`, `rel`), folders
    first, then by name: the ONE answer to what a folder shows, used by its page,
    by its count in the page above it and by the tree, so they cannot disagree.
    Raises OSError when the folder cannot be read."""
    out = []
    with os.scandir(real) as it:
        for e in it:
            if e.name.startswith("."):
                continue
            child = f"{rel}/{e.name}" if rel else e.name
            # _resolve unquotes (its callers hand it URL sub-paths), so a real
            # filename containing '%' must be quoted on the way in or it is decoded
            # as an escape — which yields a dead link, or points the row at an
            # unrelated file, or drops the row.
            try:
                if e.is_symlink():
                    got = _resolve(urllib.parse.quote(child))    # classify the realpath
                    if got is None:
                        continue
                    child = got[1]
                elif _classify(child) is None:
                    # Not a link, in a folder that is resolved already: its real path
                    # IS `child`, so the hide rules alone decide, as they do last in
                    # _resolve. Asking _resolve costs 44 us an entry against under 1,
                    # and a folder's page counts the entries of every folder in it.
                    continue
                urllib.parse.quote(child)
            except UnicodeEncodeError:
                # scandir decodes names with surrogateescape, so a name carrying
                # non-UTF-8 bytes has no URL form at all. Skip the row rather than
                # lose the whole page to one foreign file (a clone, a share in mnt/).
                continue
            try:
                is_dir = e.is_dir()
            except OSError:       # a link whose target cannot be looked at
                is_dir = False
            out.append(_Entry(e.name, is_dir, child, e))
    return sorted(out, key=lambda e: (not e.is_dir, e.name.lower()))


def _tree_rows(real: Path, rel: str, shown: str, current: str | None) -> str:
    """The tree's rows for one folder. `shown` is the folder's place IN THE TREE —
    the names clicked through to reach it, which for a folder behind a link is not
    its resolved `rel`. The open folders are remembered by that place: by the
    resolved path, a link to a folder above itself would open without end.

    Folders on the way to `current` are drawn open with their rows inside; every
    other one is drawn closed and empty (`data-load`), for the page to fill from
    /list/. `current` is a resolved path and so never runs through a link."""
    try:
        entries = _entries(real, rel)
    except OSError as exc:
        return f'<div class="rd-tnone">This folder cannot be read: {html.escape(exc.strerror or str(exc))}.</div>'
    rows = []
    for e in entries:
        place = f"{shown}/{e.name}" if shown else e.name
        cur = place == current
        inside = e.is_dir and current is not None and (cur or current.startswith(place + "/"))
        rows.append(_tree_row(e.name, e.href, _kind(e.name)[0], cur, place, inside if e.is_dir else None,
                              link=e.item.is_symlink()))
        if e.is_dir:
            depth = place.count("/") + 2
            rows.append(f'<div class="rd-kids" style="--d:{depth}">{_tree_rows(real / e.name, e.rel, place, current)}</div>'
                        if inside else f'<div class="rd-kids" style="--d:{depth}" data-load hidden></div>')
    return "".join(rows)


def _tree_row(name: str, href: str, icon: str, cur: bool, place: str, is_open: bool | None, marked: str = "",
              link: bool = False) -> str:
    """One row. `place` is the item's own place in the tree (data-p), which its menu acts
    on: `href` is where a link leads. `is_open` gives a folder the open/close button, None
    is a file. `marked` is the name as HTML with a search's matches marked."""
    label = html.escape(name)
    own = f'data-p="{urllib.parse.quote(place)}"{" data-link" if link else ""}'
    twist = f'<span class="rd-tw" {own}></span>'
    if is_open is not None:
        icon = "dir"
        twist = (f'<button class="rd-tw" type="button" {own}'
                 f' aria-expanded="{"true" if is_open else "false"}" aria-label="{label}">{_row_icon("chev")}</button>')
    return (f'<div class="rd-tr{" rd-cur" if cur else ""}">{twist}<a href="{href}" title="{label}"'
            f'{" aria-current=page" if cur else ""}>{_row_icon(icon)}<span>{marked or label}</span></a></div>')


def _tree(current: str | None) -> str:
    """The whole tree as a page carries it, drawn down to `current`."""
    return ('<div class="rd-kids" style="--d:0">'
            + _tree_row(_NAME_ROOT, "/", "dir", current == "", "", True)
            + f'<div class="rd-kids" style="--d:1">{_tree_rows(WORKSPACE, "", "", current)}</div></div>')


def _folder_row(e: _Entry) -> str:
    icon, kind = ("dir", "Folder") if e.is_dir else _kind(e.name)
    try:
        st = e.item.stat()
    except OSError:                     # a link to nothing, or a file gone since the scan
        kind, amount, size, mtime, when = "Broken link", -1, "–", 0.0, "–"
    else:
        amount, size, mtime, when = st.st_size, _size(st.st_size), st.st_mtime, _when(st.st_mtime)
        if e.is_dir:
            try:
                amount = len(_entries(WORKSPACE / e.rel, e.rel))
                size = _plural(amount, "item") if amount else "empty"
            except OSError:
                amount, size = -1, "not readable"
    return (f'<tr data-d="{0 if e.is_dir else 1}"><td class="rd-nm">'
            f'<a href="{e.href}">{_row_icon(icon)}<span>{html.escape(e.name)}</span></a></td>'
            f'<td class="rd-kd">{kind}</td><td class="rd-sz" data-v="{amount}">{size}</td>'
            f'<td class="rd-mo" data-v="{mtime:.0f}">{when}</td></tr>')


def _folder_page(real: Path, rel: str) -> bytes:
    """A folder: its entries as a table (rows on a phone), its README below them.
    Raises OSError when the folder cannot be read."""
    entries = _entries(real, rel)
    folders = sum(e.is_dir for e in entries)
    counts = ", ".join(_plural(n, w) for n, w in ((folders, "folder"), (len(entries) - folders, "file")) if n)
    name = rel.rpartition("/")[2] or _NAME_ROOT
    main = (f'<div class="rd-fh rd-fold-h"><div class="rd-who"><h1>{_icon("dir")}{html.escape(name)}</h1>'
            f'<span class="rd-meta">{counts or "Nothing here"}</span></div><div class="rd-acts">'
            f'<button type="button" class="rd-btn" id="rd-upload">{_icon("up")}Upload</button>'
            '<input type="file" id="rd-files" multiple hidden></div></div><div class="rd-view">')
    base = None
    if entries:
        heads = "".join(f'<th{attrs}><button type="button">{t}<i></i></button></th>' for t, attrs in (
            ("Name", ' aria-sort="ascending"'), ("Kind", ""), ("Size", ' class="rd-sz"'),
            ("Modified", ' class="rd-mo"')))
        main += (f'<div class="rd-fold"><table class="rd-ft"><thead><tr>{heads}</tr></thead>'
                 f'<tbody>{"".join(map(_folder_row, entries))}</tbody></table>')
        section, base = _readme_section(rel) or ("", None)
        main += section + "</div>"
    else:
        main += _empty("dir", "This folder is empty", "Files that appear here will be listed. "
                       "Names that start with a dot are never shown.")
    return _frame(rel or _NAME_ROOT, rel, main + "</div>", base=base)


# The file a listing renders below its rows, the way Gitea and GitHub show a
# folder's front page. Exact name: the generated front pages and the common
# convention both write it so.
_README_NAME = "README.md"


def _readme_section(rel: str) -> tuple[str, str] | None:
    """The folder `rel`'s README rendered for its listing, plus the base URL its
    relative links resolve against — or None, which leaves the listing as it
    would be without one.

    Shown only when a direct view of it would render it as markdown: it goes
    through _resolve (the deny-list on the RESOLVED path, so a README.md linking
    to a dot path or out of the workspace is not shown), must be a regular file
    (a FIFO would hang the read), and must resolve to a `.md` file (a link to a
    `.txt` is viewed as escaped text, never as markup, so it is not embedded).

    Relative links resolve exactly as on the README's own view page: the
    listing's README row opens /view/<resolved path>, where a browser resolves
    `other.md` against that file's folder, so the base is that same folder under
    /view/ — the RESOLVED one, which differs from the listed folder when README.md
    is a link elsewhere. A link that is only a fragment (`#part`) is the one
    target this cannot match: on the listing it leaves the page.

    Any failure (unreadable, undecodable path, a render error) leaves the
    README out and keeps the listing, as the view's own render guard does."""
    child = f"{rel}/{_README_NAME}" if rel else _README_NAME
    try:
        got = _resolve(urllib.parse.quote(child))
        if got is None:
            return None
        real, readme_rel = got
        if not real.is_file() or real.suffix.lower() != ".md":
            return None
        body = _markdown_body(real.read_text(errors="replace"))
        href = "/view/" + urllib.parse.quote(readme_rel)
        folder = readme_rel.rpartition("/")[0]
        base = "/view/" + (urllib.parse.quote(folder) + "/" if folder else "")
    except Exception as exc:  # a broken README must not take the listing down
        log.warning("README render failed for %s: %s", child, exc)
        return None
    return (f'<section class="rd-readme"><header>{_icon("md")}<a href="{href}">{_README_NAME}</a></header>'
            f'<div class="rd-md">{body}</div></section>'), base


# ---------------------------------------------------------------------------
# Search: in the names, and inside the files.
# ---------------------------------------------------------------------------
#
# Plain text, whatever its case. Both sides are folded in a way that keeps every
# character's place, so that a match found in the folded text is marked in the real one:
# the dotted capital I is the one character whose lower case is longer, and a Greek
# word's last s has a letter of its own.
def _fold(text: str) -> str:
    return text.replace("\u0130", "i").lower().replace("\u03c2", "\u03c3")


def _marked(text: str, q: str) -> str:
    """`text` as HTML with every place where the folded `q` stands in it marked."""
    folded, out, at = _fold(text), [], 0
    while (i := folded.find(q, at)) >= 0:
        out.append(f"{html.escape(text[at:i])}<mark>{html.escape(text[i:i + len(q)])}</mark>")
        at = i + len(q)
    return "".join(out) + html.escape(text[at:])


class _NotSearched(Exception):
    """A file a search would read and does not: (word for it, why)."""


def _searched_text(path: Path) -> list[tuple[str, str]] | None:
    """What a search looks through in a file: [("", its text)], for a notebook one
    ("cell 3", the cell's text) per cell, None when the Reader does not show it as text
    (the same tests as _render's). Only a regular file is opened: opening a pipe wakes or
    waits for its other end. The two flags are for a name that became a link or a pipe
    since it was looked at."""
    notebook = path.suffix.lower() == ".ipynb"
    if not notebook and (path.suffix.lower() == ".parquet" or _view_as(path.name) is not None):
        return None
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                return None
            most = SEARCH_NOTEBOOK_MAX_BYTES if notebook else READER_TEXT_RENDER_MAX_BYTES
            head = f.read(READER_TEXT_SNIFF_BYTES)
            if not notebook and b"\0" in head:
                return None
            if st.st_size > most:
                raise _NotSearched("notebook" if notebook else "text file", f"larger than {_size(most)}")
            data = head + f.read(most - len(head))
    except OSError:
        raise _NotSearched("file", "that could not be read") from None
    if not notebook:
        return [("", _unix_lines(data.decode("utf-8", errors="replace")))]
    try:
        return [(f"cell {n}", _unix_lines("".join(cell["source"])))
                for n, cell in enumerate(json.loads(data)["cells"], 1)]
    except (ValueError, LookupError, TypeError, RecursionError):
        raise _NotSearched("notebook", "that could not be read") from None


def _matching_lines(texts: list[tuple[str, str]], q: str, first: int, most: int) -> tuple[int, list[tuple[str, int, str]]]:
    """How many lines of _searched_text's answer hold the folded `q`, and `most` of them
    from the `first` on: (cell, line number, the line as HTML)."""
    count, rows = 0, []
    for cell, text in texts:
        folded = _fold(text)
        number, at, i = 1, 0, folded.find(q)
        while i >= 0:
            end = folded.find("\n", i)
            end = len(text) if end < 0 else end
            if first <= count < first + most:
                start = folded.rfind("\n", 0, i) + 1
                number += folded.count("\n", at, start)
                at = start
                rows.append((cell, number, _shown_line(text[start:end], i - start, q)))
            count += 1
            i = folded.find(q, end)
    return count, rows


def _shown_line(line: str, i: int, q: str) -> str:
    """The part of `line` around its first match, at `i`, that a results row shows."""
    begin = len(line) - len(line.lstrip())
    start = begin if i - begin <= SEARCH_LINE_BEFORE else i - SEARCH_LINE_BEFORE
    part = line[start:start + SEARCH_LINE_CHARS].encode("utf-8", errors="replace").decode()    # half a character, from a notebook
    return (("\u2026" if start > begin else "") + _marked(part, q)
            + ("\u2026" if start + SEARCH_LINE_CHARS < len(line.rstrip()) else ""))


class _Search:
    """One search: its walk through the workspace, where that ended, what it left out."""

    def __init__(self, gone: Callable[[], bool]) -> None:
        self._gone = gone                    # whether the browser still waits for the answer
        self._until = time.monotonic() + SEARCH_MAX_SECONDS
        self.stopped = ""                    # where and why it ended before the end
        self.empty = True                    # the workspace shows nothing at all
        self.left_out: Counter[tuple[str, str]] = Counter()

    def _walk(self) -> Iterator[tuple[str, _Entry]]:
        """(folder, entry) for everything the folder pages list, in the tree's order. A link
        is given like any entry, and never followed: what it leads to is in the workspace
        and not hidden, so it comes at its own place, once."""
        folders = [("", self._list(""))]
        while folders:
            folder, entries = folders[-1]
            e = next(entries, None)
            if e is None:
                folders.pop()
                continue
            self.empty = False
            if time.monotonic() > self._until or self._gone():
                self.stopped = f"Stopped after {SEARCH_MAX_SECONDS} seconds, at {self._place(folder, e)}. {_REST}"
                return
            yield folder, e
            if e.is_dir and not e.item.is_symlink():
                folders.append((e.rel, self._list(e.rel)))

    def _list(self, rel: str) -> Iterator[_Entry]:
        try:
            return iter(_entries(WORKSPACE / rel, rel))
        except OSError:
            self.left_out["folder", "that could not be read"] += 1
            return iter(())

    @staticmethod
    def _place(folder: str, e: _Entry) -> str:
        return f"{folder}/{e.name}" if folder else e.name

    def names(self, q: str) -> tuple[int, list[tuple[str, _Entry]]]:
        """How many names hold `q`, and the first SEARCH_MAX_NAMES of them."""
        total, hits = 0, []
        for folder, e in self._walk():
            if q in _fold(e.name):
                total += 1
                if total <= SEARCH_MAX_NAMES:
                    hits.append((folder, e))
        return total, hits

    def files(self, q: str) -> list[tuple[_Entry, int, list[tuple[str, int, str]]]]:
        """The files that hold `q`, each with how many of its lines do and the first ones."""
        hits = []
        for folder, e in self._walk():
            if e.is_dir or not e.item.is_file(follow_symlinks=False):
                continue
            try:
                texts = _searched_text(WORKSPACE / e.rel)
            except _NotSearched as why:
                self.left_out[why.args] += 1
                continue
            count, rows = _matching_lines(texts or [], q, 0, SEARCH_FILE_LINES)
            if count and len(hits) == SEARCH_MAX_FILES:
                self.stopped = (f"Stopped at {self._place(folder, e)}: {SEARCH_MAX_FILES} files with a match are listed. "
                                f"{_REST} A longer text finds fewer.")
                break
            if count:
                hits.append((e, count, rows))
        return hits

    def not_searched(self) -> str:
        left = ", ".join(f"{_plural(n, word)} {why}" for (word, why), n in self.left_out.items())
        return left and f"Not searched: {left}."


def _quoted(asked: str) -> str:
    """The text looked for, as a sentence names it; the box holds all of it."""
    return f"“{asked[:SEARCH_LINE_BEFORE]}{'…' if len(asked) > SEARCH_LINE_BEFORE else ''}”"


_ASK = "Type part of a name, or a text that stands in a file, into the box above and press Enter."
_REST = "What comes after it in the tree was not searched."
_INSIDE = '<button type="button" class="{}" data-inside>Search inside files instead</button>'


def _names_tree(total: int, hits: list[tuple[str, _Entry]], q: str, asked: str, search: _Search) -> str:
    """The tree narrowed to the names found, with the folders that lead to them, for the
    page's script to put in the whole one's place."""
    def says(text: str) -> str:
        return f'<div class="rd-tnone" style="--d:0">{text}</div>' if text else ""

    above, below = says(html.escape(search.stopped)), says(html.escape(search.not_searched()))
    if not hits:
        none = "None of the names searched" if search.stopped else "No file name"
        what = "The workspace is empty." if search.empty else f"{none} contains {html.escape(_quoted(asked))}. {_INSIDE.format('')}"
        return above + says(what) + below
    if total > len(hits):
        above += says(f"The first {len(hits):,} of {_plural(total, 'name')}.")
    rows, path = [], []                      # `path`: the folders whose rows are still being written

    def folder_row(place: str, name: str, href: str, inside: bool, link: bool = False) -> str:
        return (_tree_row(name, href, "dir", False, place, inside, _marked(name, q), link)
                + f'<div class="rd-kids" style="--d:{place.count("/") + 2}"' + (">" if inside else " data-load hidden></div>"))

    for i, (folder, e) in enumerate(hits):
        parts = folder.split("/") if folder else []
        same = len(os.path.commonprefix([path, parts]))
        rows.append("</div>" * (len(path) - same))
        for n in range(same, len(parts)):
            place = "/".join(parts[:n + 1])
            rows.append(folder_row(place, parts[n], "/tree/" + urllib.parse.quote(place), True))
        path = parts
        place, link = _Search._place(folder, e), e.item.is_symlink()
        if e.is_dir:
            inside = i + 1 < len(hits) and (hits[i + 1][0] + "/").startswith(place + "/")
            rows.append(folder_row(place, e.name, e.href, inside, link))
            if inside:
                path = parts + [e.name]
        else:
            rows.append(_tree_row(e.name, e.href, _kind(e.name)[0], False, place, None, _marked(e.name, q), link))
    return (f'{above}<div class="rd-kids" style="--d:0">{_tree_row(_NAME_ROOT, "/", "dir", False, "", True)}'
            f'<div class="rd-kids" style="--d:1">{"".join(rows)}{"</div>" * len(path)}</div></div>{below}')


def _result(e: _Entry, name: str, aside: str, rows: str = "") -> str:
    """One file or folder of the results; `name` is HTML."""
    return (f'<div class="rd-rf"><a class="rd-rh" href="{e.href}">{_row_icon("dir" if e.is_dir else _kind(e.name)[0])}'
            f'<span>{name}</span><small>{html.escape(aside)}</small></a>{rows}</div>')


def _line_rows(rel: str, rows: list[tuple[str, int, str]]) -> str:
    """Matching lines, each a link to its place in the file: the address names the line
    (#L43) where the file's page numbers them. That is a markdown file's source; a
    notebook opens at its top."""
    href = "/view/" + urllib.parse.quote(rel) + ("?source" if rel.lower().endswith(".md") else "")
    return "".join(f'<a class="rd-rl" href="{href}{"" if cell else f"#L{number}"}"><b>{cell or number}</b><span>{line}</span></a>'
                   for cell, number, line in rows)


def _results(asked: str, inside: bool, search: _Search) -> str:
    """The page of results for the text `asked`, below the top bar."""
    q, said = _fold(asked), _quoted(asked)
    if not asked:
        return f'<div class="rd-view">{_empty("find", "Search the workspace", _ASK)}</div>'
    if inside:
        files = search.files(q)
        head, sub = _plural(sum(n for _, n, _ in files), "match", "matches") + " for", "in " + _plural(len(files), "file")
        found = "".join(_result(e, html.escape(e.rel), f"{n:,}", _line_rows(e.rel, rows) + (
            f'<button type="button" class="rd-rl rd-rest" data-rest="{urllib.parse.quote(e.rel)}">{n - len(rows):,} more in this file</button>'
            if n > len(rows) else "")) for e, n, rows in files)
    else:
        total, hits = search.names(q)
        head, sub = _plural(total, "name") + " with", "Files and folders in this project"
        if total > len(hits):
            sub = f"The first {len(hits):,} of them"
        found = "".join(_result(e, _marked(e.name, q), folder or _NAME_ROOT) for folder, e in hits)
    if found:
        view = f'<div class="rd-pad"><div class="rd-res"><h2>{head} {html.escape(said)}</h2><p class="rd-sub">{sub}</p>{found}</div></div>'
    elif search.empty:
        view = _empty("find", "Nothing to search", "The workspace is empty. Names that start with a dot are never shown.")
    elif inside:
        none = "None of the files searched" if search.stopped else "No file"
        view = _empty("find", "Nothing matches", f"{none} contains {said}. Images, PDF files and data files that are not text are not searched.")
    else:
        none = "None of the names searched" if search.stopped else "No file or folder name"
        view = _empty("find", "Nothing matches", f"{none} contains {said}.", _INSIDE.format("rd-btn"))
    note = " ".join(filter(None, (search.stopped, search.not_searched())))
    return f'{_note(note)}<div class="rd-view">{view}</div>'


# ---------------------------------------------------------------------------
# Upload, the one way a file's content is written (_Handler._upload is its address).
# ---------------------------------------------------------------------------
_NEVER_SHOWN = "the Reader never shows this name, so it does not save it."
_NOT_WHOLE = "it did not arrive whole."
_TAKEN = "a file of this name is already there."
_NO_PERMISSION = "the project has no permission to write in this folder."
_READ_ONLY = "it belongs to a host folder, which the project can read but not change."


class _Refused(Exception):
    """A request that is not carried out: the answer's status, and why in plain words."""
    def __init__(self, code: int, why: str) -> None:
        super().__init__(why)
        self.code, self.why = code, why


def _disk_refused(exc: OSError) -> _Refused:
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return _Refused(507, "the disk is full.")
    if exc.errno == errno.EROFS:
        return _Refused(403, _READ_ONLY)
    if exc.errno in (errno.EACCES, errno.EPERM):
        return _Refused(403, _NO_PERMISSION)
    if exc.errno == errno.EBUSY:
        return _Refused(403, "a host folder is connected there, and the project cannot take it away.")
    if exc.errno == errno.ENAMETOOLONG:
        return _Refused(400, "the name is too long.")
    return _Refused(500, f"the disk refused it: {exc.strerror or exc}.")


def _upload_place(folder: tuple[Path, str], name: str, make: bool = False) -> Path:
    """Where `name`, a path below `folder` (an answer of _resolve), is saved: a file, or,
    where the name ends in a slash, a folder. Raises _Refused for a name that cannot be.

    Every folder on the way goes through _resolve, so a link is followed inside the
    workspace only, and what it leads to is shown. With `make` the missing ones are made;
    without it nothing is touched, so a refusal leaves nothing behind."""
    real, rel = folder
    *folders, last = name.split("/")
    if any(p in ("", ".", "..") for p in folders) or last in (".", "..") or name == "" or "\0" in name:
        raise _Refused(400, "a file cannot have this name.")
    there = real                              # the last folder on the way that exists
    for part in folders:
        rel = f"{rel}/{part}" if rel else part
        if _classify(rel) is None:
            raise _Refused(403, _NEVER_SHOWN)
        if make:
            try:
                os.mkdir(real / part)
            except FileExistsError:
                pass
        taken, got = os.path.lexists(real / part), _resolve(urllib.parse.quote(rel))
        if got is None:
            raise _Refused(403, f"{part} is a link to a place the Reader does not show.")
        real, rel = got
        if real.is_dir():
            there = real
        elif taken:
            raise _Refused(409, f"{part} is already there and is not a folder.")
    if last and _classify(f"{rel}/{last}" if rel else last) is None:
        raise _Refused(403, _NEVER_SHOWN)
    if last and (real / last).is_dir():
        raise _Refused(409, "a folder of this name is already there, and a file cannot replace it.")
    if (last or there != real) and not os.access(there, os.W_OK | os.X_OK):
        raise _Refused(403, _NO_PERMISSION)
    return real / last


def _upload_state(folder: tuple[Path, str], name: str) -> str:
    """What stands in the way of saving `name` in `folder`: "" nothing, "exists" a file
    the user can agree to replace, "hidden" a name the Reader never shows, else the words
    that say why it cannot be saved."""
    try:
        path = _upload_place(folder, name)
    except _Refused as exc:
        return "hidden" if exc.why is _NEVER_SHOWN else exc.why
    return "exists" if not name.endswith("/") and os.path.lexists(path) else ""


def _save(path: Path, size: int, replace: bool, body: Iterator[bytes]) -> None:
    """Writes `body`, which must be `size` bytes long, as the file `path`. It stands beside
    its place under a dot name, which the Reader does not show, until it is whole, and is
    then renamed. Without `replace` the name is claimed first with an empty file, which the
    kernel refuses where one has appeared meanwhile; a hard link would do it in one step,
    but not every disk or share has them. A `path` that is a link is replaced itself; what
    it leads to stays as it is."""
    part = path.with_name(f".rd-upload-{uuid.uuid4().hex}")
    f = open(part, "xb")
    try:
        with f:
            arrived = 0
            for piece in body:
                arrived += len(piece)
                if arrived > size:
                    break
                f.write(piece)
        if arrived != size:
            raise _Refused(400, _NOT_WHOLE)
        if not replace:
            try:
                open(path, "xb").close()
            except FileExistsError:
                raise _Refused(409, _TAKEN) from None
        try:
            os.replace(part, path)
        except OSError:
            if not replace:
                path.unlink(missing_ok=True)     # the empty file that held the name
            raise
    finally:
        part.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# The tree's menu: rename, delete, and a folder as a zip.
# ---------------------------------------------------------------------------
def _item(place: str) -> tuple[Path, str, _Entry]:
    """The file or folder the tree shows at `place`, for a change: its path, its path in the
    workspace and its entry. All three are of the item ITSELF: the folder that holds it is
    resolved like every address, and the last name is looked up among what that folder
    shows, never followed. So a link stands for itself, and `..`, a hidden name and the
    workspace itself are not found."""
    folder, _, name = place.rpartition("/")
    got = _resolve(urllib.parse.quote(folder))
    shown = _entries(*got) if got and got[0].is_dir() else []
    entry = next((e for e in shown if e.name == name), None)
    if entry is None:
        raise _Refused(404, "there is no such file or folder, or the Reader does not show it.")
    real, rel = got
    path = real / name
    if os.statvfs(path if entry.item.is_dir(follow_symlinks=False) else real).f_flag & os.ST_RDONLY:
        raise _Refused(403, _READ_ONLY)
    if not os.access(real, os.W_OK | os.X_OK):   # asked first: a folder would be emptied, and then stay
        raise _Refused(403, _NO_PERMISSION)
    return path, f"{rel}/{name}" if rel else name, entry


def _rename(place: str, name: str) -> dict[str, str]:
    """Gives the item at `place` the name `name`, in the same folder. Answers where in the
    workspace it was and is. The new name is claimed first, with an empty file or folder,
    which the kernel refuses where anything has that name: a rename alone would replace it."""
    path, rel, entry = _item(place)
    if name == "":
        raise _Refused(400, "the name is empty.")
    if "/" in name:
        raise _Refused(400, "a name cannot have a slash in it.")
    if name in (".", "..") or "\0" in name:
        raise _Refused(400, "a file or folder cannot have this name.")
    above = rel.rpartition("/")[0]
    to, new = f"{above}/{name}" if above else name, path.parent / name
    if _classify(to) is None:
        raise _Refused(403, "the Reader never shows this name, so it does not give it.")
    folder = entry.item.is_dir(follow_symlinks=False)
    try:
        if folder:
            os.mkdir(new)
        else:
            open(new, "xb").close()
    except FileExistsError:
        raise _Refused(409, "this name is already taken.") from None
    try:
        os.replace(path, new)
    except OSError:
        if folder:
            new.rmdir()
        else:
            new.unlink()
        raise
    log.info("renamed %s to %s", rel, to)
    return {"from": rel, "to": to}


def _delete(place: str) -> dict[str, str]:
    """Deletes the item at `place`. Answers where in the workspace it was, and the folder
    that held it."""
    path, rel, entry = _item(place)
    if entry.item.is_dir(follow_symlinks=False):
        _remove_folder(path)
    else:
        path.unlink()
    log.info("deleted %s", rel)
    return {"from": rel, "to": rel.rpartition("/")[0]}


def _remove_folder(path: Path) -> None:
    """Deletes a folder with everything in it, hidden files included. This is the Reader's
    ONE recursive delete, allowed by the PI for a folder the user deletes in the tree, under
    these conditions, which are checked here again: it is one named folder inside the
    workspace, never the workspace itself, and a link is never followed. `path` is no link
    and runs through none; one inside the folder is removed itself (rmtree, where the
    system lets it work without following a name that becomes a link meanwhile)."""
    if WORKSPACE not in path.parents or path.resolve() != path or not shutil.rmtree.avoids_symlink_attacks:
        raise _Refused(403, "this folder cannot be deleted here.")
    try:
        shutil.rmtree(path)
    except OSError as exc:
        why = _disk_refused(exc)
        at = os.path.relpath(exc.filename or path, WORKSPACE)
        raise _Refused(why.code, f"{_NAME_ROOT}/{at} stopped it: {why.why} Part of the folder may be gone already.") from None


def _zip_items(real: Path, rel: str) -> list[tuple[str, Path, bool]]:
    """What the zip of a folder holds, (name in it, path, whether it is a folder): exactly
    what the folder and the ones below it show (_entries), so no hidden name gets in. A
    link to a file stands for that file. Left out are a link to a folder, one that leads
    nowhere, and what is not a file (a pipe would never end). Raises _Refused, before
    anything is sent, for a file or folder that cannot be read."""
    def unread(rel: str, exc: OSError | None = None) -> _Refused:
        why = f" ({exc.strerror or exc})" if exc else ""
        return _Refused(403, f"Nothing was downloaded: {_NAME_ROOT}{rel and '/' + rel} cannot be read{why}.")

    items, folders = [], [("", real, rel)]
    for above, real, rel in folders:             # grows while it is walked
        try:
            entries = _entries(real, rel)
        except OSError as exc:
            raise unread(rel, exc) from None
        for e in entries:
            name, path = above + e.name, WORKSPACE / e.rel
            if e.is_dir:
                if not e.item.is_symlink():
                    items.append((name, path, True))
                    folders.append((name + "/", path, e.rel))
                continue
            try:
                mode = path.stat().st_mode
            except OSError as exc:
                if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
                    continue
                raise unread(e.rel, exc) from None
            if stat.S_ISREG(mode):
                if not os.access(path, os.R_OK):
                    raise unread(e.rel)
                items.append((name, path, False))
    return items


# ---------------------------------------------------------------------------
# HTTP handler.
# ---------------------------------------------------------------------------
_NOT_FOUND = "Nothing to show at this address: there is no such file or folder, or the Reader does not show it."
_UNREADABLE = "This file cannot be read: the Reader has no permission to open it."


def _attachment(name: str) -> str:
    """The Content-Disposition of a download. A file name is untrusted text and may
    hold a quote or a line break, so neither form carries it as it is: the plain
    one keeps only characters that mean nothing in a header, and the UTF-8 one,
    which every current browser prefers, is percent-encoded."""
    plain = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{urllib.parse.quote(name, safe='', errors='replace')}"


# An SVG that states its own width in a unit. One that does not (only a viewBox, or a
# percentage) has no size in pixels, and a browser asked for one answers with its
# default of 300 x 150, so the strip leaves the size out.
_SVG_WIDTH = re.compile(rb"""<svg\b[^>]*\swidth\s*=\s*["'][\d.]+[a-z]*["']""", re.I)


def _bytes_page(real: Path, rel: str, st: os.stat_result, shown: str | None, switch: str, why: str = "") -> bytes:
    """The page around a file the Reader does not render: `shown` is _view_as's
    answer for it, None for a binary or for text over the ceiling. `switch` is
    _file_main's, `why` what stands in the way of a file of a kind it does render."""
    src = "/raw/" + urllib.parse.quote(rel)
    none = _empty("bin", "No preview for this file" if why else "No preview for this kind of file",
                  why or "You can download it and open it in a program that reads it.")
    if shown == "image":
        # The browser decides whether it can draw the type; if not, the second view.
        vector, dim = "", '<span class="rd-dim"></span>'
        if real.suffix.lower() == ".svg":
            vector = ' class="rd-vec"'
            with open(real, "rb") as f:
                if not _SVG_WIDTH.search(f.read(READER_TEXT_SNIFF_BYTES)):
                    dim = ""
        return _frame(rel, rel, _file_main(
            rel, st, f'<div class="rd-fit rd-imgv"><img{vector} src="{src}" alt="{html.escape(real.name)}"'
            f' onload="rdImage(this)" onerror="rdNoImage(this)"></div><div class="rd-view" hidden>{none}</div>',
            dim, dim), wraps_bytes=True)
    if shown == "pane":
        note = ""
        if mimetypes.guess_type(real.name)[0] == "application/pdf":
            note = ('<div class="rd-note">If the document does not appear here, Raw opens it in a browser tab '
                    'of its own.</div>')
        view = note + f'<div class="rd-fit rd-panev"><iframe src="{src}" title="{html.escape(real.name)}"></iframe></div>'
        return _frame(rel, rel, _file_main(rel, st, view), wraps_bytes=True)
    if shown is None and not why and st.st_size > READER_TEXT_RENDER_MAX_BYTES and _looks_like_text(real):
        none = _empty("txt", "This text is too long to show here",
                      f"The Reader shows text up to {_size(READER_TEXT_RENDER_MAX_BYTES)}. "
                      "Raw hands it to the browser as it is; Download saves it.")
    return _frame(rel, rel, _file_main(rel, st, f'<div class="rd-view">{none}</div>', switch=switch), wraps_bytes=True)


class _Handler(http.server.BaseHTTPRequestHandler):
    server_version = "rs-reader/1"

    def log_message(self, fmt, *args):  # route through logging, not stderr spew
        log.info("%s - %s", self.address_string(), fmt % args)

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        # This server serves ONLY the workspace; deny being framed by anyone but
        # our own origin is unnecessary (the webui frames it cross-origin by
        # design), but block content-type sniffing of raw artifacts.
        self.send_header("X-Content-Type-Options", "nosniff")
        # A page shows the folders as they are now, so the browser's Back must ask
        # again too. Vary: /view/ of an image is a page or the bytes (_route_view).
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Accept")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _page(self, body: bytes) -> None:
        self._send(200, body, "text/html; charset=utf-8")

    def _fail(self, code: int, msg: str = _NOT_FOUND) -> None:
        head = f"{code} {http.HTTPStatus(code).phrase}"
        self._send(code, _frame(head, None, f'<div class="rd-view">{_empty("txt", head, msg)}</div>'),
                   "text/html; charset=utf-8")

    def _send_folder(self, real: Path, rel: str) -> None:
        try:
            body = _folder_page(real, rel)
        except OSError as exc:
            return self._fail(403, f"This folder cannot be read: {exc.strerror or exc}.")
        self._page(body)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path == "/" or path == "":
            return self._route_tree("")
        for prefix, handler in (("/tree/", self._route_tree),
                                ("/view/", self._route_view),
                                ("/raw/", self._route_raw),
                                ("/list/", self._route_list),
                                ("/lines/", self._route_lines),
                                ("/rows/", self._route_rows),
                                ("/download/", self._route_download)):
            if path.startswith(prefix):
                return handler(path[len(prefix):])
        if path == "/search":
            return self._route_search()
        if path == "/names":
            return self._route_names()
        # Bare "/tree" etc. → treat as root of that verb.
        if path in ("/tree", "/view", "/raw"):
            return self._route_tree("")
        self._fail(404, "not found")

    def do_POST(self) -> None:
        """The three addresses that write; a POST to any other is refused like every other write."""
        path = urllib.parse.urlparse(self.path).path
        body = self._body()
        if path.startswith("/upload/"):
            act = functools.partial(self._upload, path.removeprefix("/upload/"), body)
        elif path == "/rename":
            act = functools.partial(self._change, _rename, ("place", "name"), body)
        elif path == "/delete":
            act = functools.partial(self._change, _delete, ("place",), body)
        else:
            return self._reject_write()
        try:
            code, said = 200, act()
        except _Refused as exc:
            code, said = exc.code, {"why": exc.why}
        except ValueError:                   # a size that is no number, a text that is not UTF-8
            code, said = 400, {"why": "the Reader does not understand this request."}
        except OSError as exc:
            refused = _disk_refused(exc)
            code, said = refused.code, {"why": refused.why}
        # A refusal is decided before the body is read, but told after the rest of it has
        # come and been dropped. A browser reads the answer once it has sent everything, and
        # a connection closed on bytes nobody read is reset, which loses the answer; the
        # web interface in between gives up on a body it is still sending, too.
        try:
            for _ in body:
                pass
            self._send(code, json.dumps(said).encode("utf-8"), "application/json")
        except (_Refused, OSError):
            pass                             # the browser is gone: nobody is there to tell

    def _body(self) -> Iterator[bytes]:
        """The request's body in pieces, never whole in memory. The web interface passes one
        on without its length, in chunks, which http.server does not decode; a page loaded
        from here directly states a length; an empty file can come with neither. Raises
        _Refused when the connection ends before the body does."""
        def exactly(n: int) -> Iterator[bytes]:
            while n > 0:
                piece = self.rfile.read(min(n, shutil.COPY_BUFSIZE))
                if not piece:
                    raise _Refused(400, _NOT_WHOLE)
                n -= len(piece)
                yield piece

        try:
            if self.headers.get("Transfer-Encoding", "").lower() != "chunked":
                yield from exactly(int(self.headers.get("Content-Length", 0)))
                return
            while size := int(self.rfile.readline().partition(b";")[0], 16):
                yield from exactly(size)
                self.rfile.readline()        # the line break that ends a chunk
            while self.rfile.readline().strip():
                pass                         # what may follow the last chunk, up to an empty line
        except (ValueError, OSError):        # no chunk where one should begin, a broken connection
            raise _Refused(400, _NOT_WHOLE) from None

    def _upload(self, sub: str, body: Iterator[bytes]) -> dict | list[str]:
        """The upload address, for the folder `sub`. Without a `name` the body is a list of
        names, a NUL between them, and the answer says of each what stands in its way
        (_upload_state). With one, the body is saved as that file: `size` is the number of
        bytes it must have, `replace` is there when the user agreed to replace the file of
        that name. A name is a path below the folder; with a slash at its end it is a folder."""
        folder, query = _resolve(sub), self._query()
        if folder is None or not folder[0].is_dir():
            raise _Refused(404, "there is no such folder, or the Reader does not show it.")
        name = query.get("name")
        if name is None:
            return [_upload_state(folder, n) for n in b"".join(body).decode("utf-8").split("\0")]
        path, replace = _upload_place(folder, name), "replace" in query
        if name.endswith("/"):
            _upload_place(folder, name, make=True)
            return {}
        size = int(query.get("size", ""))
        if os.path.lexists(path) and not replace:
            raise _Refused(409, _TAKEN)
        _save(_upload_place(folder, name, make=True), size, replace, body)
        return {}

    @staticmethod
    def _change(act: Callable[..., dict], names: tuple[str, ...], body: Iterator[bytes]) -> dict:
        """The addresses that rename and delete. What to change is a JSON object of texts in
        the body, `place` (an item's place in the tree) and for a rename the new `name`: the
        web interface decodes an address and writes it anew, so that there a file `a%20b`
        would come as `a b`, and `a#b` as `a`, which may be another file."""
        asked = json.loads(b"".join(body))
        texts = [asked.get(n) for n in names] if isinstance(asked, dict) else [None]
        if not all(isinstance(t, str) for t in texts):
            raise ValueError("not what this address takes")
        "".join(texts).encode("utf-8")       # half a character is no name: a ValueError too
        return act(*texts)

    # Every other write is refused: the three addresses of do_POST are the only ones that take any.
    def _reject_write(self) -> None:
        self.send_response(405)
        self.send_header("Allow", "GET, HEAD")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = _reject_write

    def _route_tree(self, sub: str) -> None:
        got = _resolve(sub)
        if got is None:
            return self._fail(404)
        real, rel = got
        if real.is_dir():
            return self._send_folder(real, rel)
        # A file hit on /tree → redirect intent: just view it.
        return self._route_view(sub)

    def _route_list(self, sub: str) -> None:
        """One folder's rows for the tree, a piece of HTML. `sub` is the folder's
        place in the tree; the rows are the same ones a page draws itself."""
        got = _resolve(sub)
        if got is None or not got[0].is_dir():
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        self._page(_tree_rows(*got, urllib.parse.unquote(sub).strip("/"), None).encode("utf-8"))

    def _query(self) -> dict[str, str]:
        query = urllib.parse.urlparse(self.path).query
        return {k: v[0] for k, v in urllib.parse.parse_qs(query, keep_blank_values=True, errors="replace").items()}

    def _asked(self) -> str:
        """The text looked for. It is looked for in one line, so it is one."""
        return " ".join(self._query().get("q", "").splitlines()).strip()

    def _gone(self) -> bool:
        """Whether the browser gave up on this request: each pause in typing, and each page
        left while its search runs, would otherwise leave a search running to its bound."""
        try:
            return not self.connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
        except BlockingIOError:
            return False
        except OSError:
            return True

    def _found(self, body: bytes) -> None:
        if not self._gone():
            self._page(body)

    def _route_search(self) -> None:
        """The page of results. `at` is the page it was asked from, which the top bar goes
        on naming and which the box leads back to."""
        query = self._query()
        got = _resolve(urllib.parse.quote(query.get("at", "")))
        if got is None or not got[0].exists():
            return self._fail(404)
        if query.get("in", "names") not in ("names", "files"):
            return self._fail(400, "This address asks for a kind of search the Reader does not have.")
        real, at = got
        asked = self._asked()
        self._found(_frame(f"{asked or 'Search'} - {_NAME_ROOT}", at, _results(asked, query.get("in") == "files", _Search(self._gone)),
                           back=("/tree/" if real.is_dir() else "/view/") + urllib.parse.quote(at)))

    def _route_names(self) -> None:
        """The tree narrowed to the names that hold the text, a piece of HTML."""
        asked, search = self._asked(), _Search(self._gone)
        if not asked:
            return self._send(400, b"no text to look for", "text/plain; charset=utf-8")
        self._found(_names_tree(*search.names(_fold(asked)), _fold(asked), asked, search).encode("utf-8"))

    def _route_lines(self, sub: str) -> None:
        """One file's matching lines after the ones its place in the results shows."""
        got, q = _resolve(sub), _fold(self._asked())
        try:
            texts = _searched_text(got[0]) if got and q else None
        except _NotSearched:
            texts = None
        if texts is None:
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        count, rows = _matching_lines(texts, q, SEARCH_FILE_LINES, SEARCH_MORE_LINES)
        rest = count - SEARCH_FILE_LINES - len(rows)
        self._page((_line_rows(got[1], rows) + (f'<div class="rd-rl rd-rest">{_plural(rest, "further line")} not listed here</div>'
                                                if rest > 0 else "")).encode("utf-8"))

    def _route_rows(self, sub: str) -> None:
        """A range of a table's rows (_rows), or why there is none, as JSON."""
        try:
            code, said = 200, _rows(_resolve(sub), self._query())
        except _Refused as exc:
            code, said = exc.code, {"why": exc.why}
        except _NoPreview as exc:
            code, said = 422, {"why": str(exc)}
        except OSError as exc:
            log.warning("no rows of %s: %s", sub, exc)
            code, said = 403, {"why": _UNREADABLE}
        except Exception as exc:  # a damaged file must not end in a traceback: see _route_view
            log.warning("no rows of %s: %s", sub, exc)
            code, said = 422, {"why": "These rows could not be read."}
        if not self._gone():
            self._send(code, json.dumps(said).encode("utf-8"), "application/json")

    def _route_view(self, sub: str) -> None:
        got = _resolve(sub)
        if got is None:
            return self._fail(404)
        real, rel = got
        # A rendered markdown file lives under /view/, so its relative link to a
        # folder lands here: show the folder's page, the twin of a file hit on
        # /tree/ being viewed. (/raw/ of a folder stays a 404.)
        if real.is_dir():
            return self._send_folder(real, rel)
        # _resolve already applied the deny-list; this guard is the directory
        # check. It must stay: without it a /view/ or /raw/ of a DIRECTORY reaches
        # the raw path, which sends Content-Length + a content type and only then
        # hits IsADirectoryError — headers already on the wire, so the OSError
        # swallow below would turn a clean 404 into a truncated body.
        if not real.is_file():
            return self._fail(404)
        try:
            st = real.stat()
        except OSError:
            return self._fail(404)
        if not os.access(real, os.R_OK):
            return self._fail(403, _UNREADABLE)
        # A markdown file is shown rendered or, with ?source, as the text it is. Nothing
        # else in the query matters here (the search box's part is the script's), and any
        # other file is shown as without one.
        is_md = real.suffix.lower() == ".md"
        source = is_md and "source" in self._query()
        switch = _source_switch(rel, source) if is_md else ""
        # Only the file's rendered CONTENT is cached, with the facts read off it;
        # the page around it shows the folders as they are now (_frame).
        key = (rel, source)
        view = _CACHE.get(key, st.st_mtime_ns, st.st_size)
        # Render INSIDE the try; hand off to raw OUTSIDE it. The hand-off writes
        # headers itself, so leaving it in here would let a later failure append a
        # 422 to a response already on the wire — the same "headers are already
        # sent" hazard the is_file() guard above exists for.
        why = ""
        try:
            if view is None:
                view = _render(real, st, source)
                if view is not None:
                    _CACHE.put(key, st.st_mtime_ns, st.st_size, view)
            if view is not None:
                page = _frame(rel, rel, _file_main(rel, st, view.body.decode("utf-8"), view.facts,
                                                   "" if is_md else view.facts, switch, view.lines))
        except _NoPreview as exc:
            why = str(exc)
        except Exception as exc:  # a corrupt notebook / bad markdown must not 500 opaque
            log.warning("render failed for %s: %s", rel, exc)
            return self._fail(422, "This file could not be rendered.")
        if view is not None:
            return self._page(page)
        # Not rendered here: an image, a document the browser shows, a binary, text
        # over the ceiling. Someone OPENING the address gets a page around it. A
        # figure EMBEDDED in a markdown file or a notebook by a relative link comes
        # to this same address and must get the bytes: a browser says which by its
        # Accept header, which names text/html for a page and never for an <img>, a
        # <video> or a stylesheet. (A frame or an <object> asks like a page does;
        # _HEAD_JS sends those on.)
        if "text/html" not in self.headers.get("Accept", ""):
            return self._route_raw(sub)
        try:
            page = _bytes_page(real, rel, st, _view_as(real.name), switch, why)
        except UnicodeEncodeError:
            return self._fail(422, "This file's name is not valid UTF-8, so the Reader has no address for it.")
        except OSError as exc:
            return self._fail(403, f"This file cannot be read: {exc.strerror or exc}.")
        self._page(page)

    def _route_download(self, sub: str) -> None:
        got = _resolve(sub)
        if got is not None and got[0].is_dir():
            return self._send_zip(*got)
        self._route_raw(sub, download=True)

    def _send_zip(self, real: Path, rel: str) -> None:
        """A folder as a zip, made while it is sent: nothing of it is kept on the disk or in
        memory, so its size is not known beforehand."""
        try:
            items = _zip_items(real, rel)
        except _Refused as exc:
            return self._fail(exc.code, exc.why)
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition", _attachment((rel.rpartition("/")[2] or _NAME_ROOT) + ".zip"))
        self.end_headers()
        if self.command == "HEAD":
            return
        archive = zipfile.ZipFile(self.wfile, "w")
        try:
            for name, path, folder in items:
                if folder:
                    info = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
                    info.CRC = 0                 # mkdir writes it and does not set it
                    archive.mkdir(info)
                    continue
                # The flags are for a name that became a link or a pipe since the walk.
                with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                        raise OSError(f"{name} is no longer a file")
                    info = zipfile.ZipInfo.from_file(f.fileno(), name, strict_timestamps=False)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    with archive.open(info, "w") as out:
                        shutil.copyfileobj(f, out)
            archive.close()
        except Exception as exc:  # headers already sent: the browser left, or a file changed meanwhile
            log.warning("zip of %s broke off: %s", rel or _NAME_ROOT, exc)
            archive.fp = None                    # or it would still write the end that makes it look whole

    def _route_raw(self, sub: str, download: bool = False) -> None:
        got = _resolve(sub)
        if got is None:
            return self._fail(404)
        real, rel = got
        if not real.is_file():          # see the same guard in _route_view
            return self._fail(404)
        # STREAM raw bytes rather than read the whole file into memory: mnt/
        # routinely holds multi-GB research files, and a few concurrent large GETs
        # would OOM the memory-capped project container. stat FIRST (a failure there 404s
        # cleanly, before any header is sent); then stream the body in kernel-sized
        # chunks (HEAD sends headers only). A failure mid-stream can't be recovered
        # into a status — headers are already on the wire — so it just aborts.
        try:
            size = real.stat().st_size
        except OSError:
            return self._fail(404)
        if not os.access(real, os.R_OK):
            return self._fail(403, _UNREADABLE)
        ctype = mimetypes.guess_type(real.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Accept")       # the same address as a page: see _send
        if download:
            self.send_header("Content-Disposition", _attachment(real.name))
        self.end_headers()
        if self.command != "HEAD":
            try:
                with open(real, "rb") as f:
                    shutil.copyfileobj(f, self.wfile)
            except OSError:
                pass   # headers already sent; nothing to do but drop the connection


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> None:
    # What an upload makes is the project's group's to write, as the agent's own files are:
    # the containers set this umask, but a Reader switched on later is started without it.
    os.umask(0o002)
    srv = _Server(("0.0.0.0", READER_PORT), _Handler)
    log.info("reader-server listening on 0.0.0.0:%d, workspace=%s",
             READER_PORT, WORKSPACE)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
