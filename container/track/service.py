"""The research tracking service: the one verb list, who may call each verb, and the port that serves them.

Agents call it through the command `rs-track`, which sends its words, its folder, its pid and who is calling as
one JSON request to `POST /call`; the answer is JSON with the exit code, the text to print, the handle of what was
recorded and what others changed since the caller's last call. Every verb is one entry of `VERBS`: its words, who
may call it and its function. The parser, the help text and the refusal of a wrong caller all come from that list.

A session holds one thing or nothing: the project (the planning session, or with the project's planner off a work
session), or one package; what it and its helpers record goes there, one holder at a time, and a session that holds
nothing records nothing. The holder is the session's agent process; a hold whose process ended is free by itself.
A session's start decides what it holds and answers with the text it starts with (`StartText`).

The runtimes' hooks (through `rs-track-hook`) tell it, by `POST /event`, when a session or a helper starts and
ends and when a session's turn starts and ends; it keeps each one's row and saves its file once it ended. It reads
those files only through `runtimes.py`.

Raising a finding starts its checks (checks.py: the list, how each is started and read, and the mark's rule): each
runs as a process of its own, the service waits for it on a thread and records its outcome and the finding's mark.

The same file runs outside the projects too, from RS's image rs-research-viewer: `--pages` serves only the Research
page's files, for every project (the shared viewer); `--reader` serves the reads of a stopped project's record from a
copy RS's host streamed into it (`--reader-load`), and nothing else (`ReaderService`).

Python standard library only. Run: `python3 service.py [--data-dir DIR] [--host HOST] [--port PORT] [--record FILE]
[--workspace DIR]`, or with `--pages`, `--reader --socket FILE`, `--reader-load --max-bytes N`, `--reader-state`,
`--import-check ROOT [--source-name NAME]` (the dry run of an import of a researcher project's research) or
`--chats-check claude|pi` (whether an archive of a researcher project's chats, on standard input, can be read).
"""
import argparse
import hashlib
import io
import ipaddress
import json
import mimetypes
import os
import queue
import re
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import traceback
import urllib.parse
import zlib
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import chats
import checks
import importer
import skills
from runtimes import READERS, Incomplete, Unreadable, open_regular
from store import DATA_DIR, DB_NAME, ReadCopy, Refused, Store, now

# ------------------------------------------------------------------ exit codes (shared with the command)

EXIT_DONE = 0          # the call was done
EXIT_REFUSED = 1       # a rule checked against the record or the caller refused it; the sentence is in `text`
EXIT_WRONG_WORDS = 2   # an unknown verb, an unknown option, a missing required argument; sentence and usage in `text`
EXIT_FAILED = 3        # the service failed unexpectedly; nothing of the call was kept
EXIT_NO_SERVICE = 4    # the command's own: no service answered, or the answer was not 200 with JSON

# ------------------------------------------------------------------ where it listens

PORT = 8446
# All interfaces: the browser's reads come through the web UI's forward, which reaches the project's container
# over its project network, not over the container's loopback. Who can reach that network is limited by the
# container and the project's network, not by this address.
HOST = '0.0.0.0'
CALL_PATH = '/call'
EVENT_PATH = '/event'       # what a runtime's hook tells the service: a session or helper started, a turn ended, ...

# ------------------------------------------------------------------ the Research page and its reads
#
# The page is the files of the folder `web/` beside this file, served on the same port: `GET /` is index.html and
# `GET /<name>` is the file of that name. The browser reaches the port through the web UI's forward, which serves it
# at the root of a port of its own and rewrites nothing, so every address the page uses is relative.
WEB_DIR = Path(__file__).with_name('web')
INDEX = 'index.html'
# The media type of each ending the folder's files have. A file with another ending is not served (its address is a 404).
WEB_TYPES = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
             '.js': 'text/javascript; charset=utf-8', '.svg': 'image/svg+xml'}
API_PREFIX = '/api/'
# The read interface's version, said in the `meta` of `api/record` and `api/changes` (`api`): the page reads it to know
# what the service that answers it offers. It moves when the page starts relying on a new read field or a new button
# verb, so that a newer page shown for a project that runs an older service leaves out what that service lacks (a
# service from before it says nothing, which the page reads as 0). 1: the reads say `api` and `live`; `open` is a verb.
# 2: the reads say `import` while an import of a researcher project's research is not finished (`ImportRunner.status`).
# 3: that `import` also says `reports`, how many past sessions still wait for their report.
# 4: a report and a scope carry the editor's `page` (and `page_problems` when it was kept although it failed the
# check), and the editor's runs are worker rows of kind `editor` whose data says their report, state and outcome.
READ_API_VERSION = 4
# A point: the number of the latest event and the id of the latest saved session record when a read was taken,
# as one text. The page only hands it back; `api/changes` reads what came after it.
POINT = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
FIGURE_HASH = re.compile(r'[0-9a-f]{64}')        # a figure's sha256, as the store keeps it
# A media type as a header may carry it: `type/subtype`, each of an HTTP token's characters. A figure's media type is
# what an agent recorded; one of another shape is not sent, application/octet-stream is.
MEDIA_TYPE = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+/[!#$%&'*+.^_`|~0-9A-Za-z-]+")
DATA_COLUMNS = ('data',)                         # the columns that hold JSON objects (work and worker)
# The command that resumes a session in the project's terminal, by its runtime: the folder it ran in and the id
# the runtime gave it fill the two places, each quoted for the shell. `claude --resume <id>` and `pi --session <id>`
# open that session again (each runtime's own help); both find it by the folder they are started in.
RESUME = {'claude': 'cd %s && claude --resume %s', 'pi': 'cd %s && pi --session %s'}
NO_RESUME_FILE = ('The runtime no longer has this session\'s own file, so it cannot resume it. '
                  'Its record saved here stays readable.')
NO_RESUME_FOLDER = 'The folder this session ran in is not known, so no command can resume it.'
# What opening or reading a session the import recorded says instead: its project's name fills the place. A session
# the import made from its chat (`data.source_id`) has its chat kept in the record, and only cannot be resumed.
IMPORTED_SESSION = 'This session was imported from %s, and its chat was not copied.'
IMPORTED_CHAT = 'This session was imported from %s: its chat can be read here, and it cannot be resumed.'


def web_files(folder=WEB_DIR):
    """The page's files: {name: path}, read once at the start. A request names a file only by one of these names."""
    files = {}
    with os.scandir(folder) as it:
        for entry in it:
            if not entry.is_file(follow_symlinks=False):
                continue
            if Path(entry.name).suffix not in WEB_TYPES:
                continue    # a stray file (an editor's swap file): not one of the page's, so not served
            files[entry.name] = Path(entry.path)
    return files


def make_point(event_number, message_id):
    return '%d.%d' % (event_number, message_id)


class ReadRefused(Exception):
    """A read the service answers with a sentence and an HTTP status (400 or 404) instead of rows."""

    def __init__(self, status, sentence):
        super().__init__(sentence)
        self.status, self.sentence = status, sentence


def for_page(rows):
    """Rows as the page reads them: the one transformation of a table's row is that its `data` column, which the
    table keeps as JSON text, is handed over as the object that text holds. Every other column is as it is."""
    for r in rows:
        for column in DATA_COLUMNS:
            if column in r:
                r[column] = json.loads(r[column])
    return rows

# ------------------------------------------------------------------ the words of the record

# States, in plain words.
QUESTION_OPEN, QUESTION_CLOSED, QUESTION_DROPPED = 'open', 'closed', 'dropped'
FINDING_KEPT, FINDING_WITHDRAWN = 'kept', 'withdrawn'
DECISION_OPEN, DECISION_ANSWERED = 'open', 'answered'
KEPT = 'kept'                          # a note, a source, a definition, a figure
MINOR, MAJOR = 'minor', 'major'        # a finding's level

# The verbs of the versions the service writes (the store writes `recorded`, `linked` and `tagged`).
RAISED, LOWERED, WITHDRAWN, CLOSED, ANSWERED, AMENDED, RESTORED, REOPENED = (
    'raised', 'lowered', 'withdrawn', 'closed', 'answered', 'amended', 'restored', 'reopened')
UPDATED = 'updated'                    # a report's appended line about one of its findings
CHECKED = 'checked'                    # a finding's check mark or its reason, set by its checks
RERUN_GIVEN = 'rerun given'            # the command that re-runs a finding, given when it is raised
# Events on a piece that are not versions of a field (the store writes them): a link or a tag added or taken off.
LINKED, TAGGED, UNLINKED, UNTAGGED = 'linked', 'tagged', 'unlinked', 'untagged'
LINK_VERBS = (LINKED, TAGGED, UNLINKED, UNTAGGED)

# The relations `link` writes and `unlink` takes off; the others are written by the verbs they belong to.
LINK_RELATIONS = ('rests on', 'contradicts', 'led to')
OTHER_RELATIONS = {
    'shows': 'a figure is joined to its piece by --figure on `rs-track add finding`, `add note`, `add question`, '
             '`add source`, `rs-track report` or `rs-track amend`',
    'keeps': "a source's file is kept with it by --file on `rs-track add source` or `rs-track amend`",
    'tagged': 'a tag is added with `rs-track tag <handle> <tag>`',
    'includes': "a report's findings are joined by the verb that writes the report (`rs-track report`, its --add)",
    'checks': 'a check is joined to its finding by the check itself',
}
# How a link `unlink` does not take off is changed instead.
OTHER_UNLINKS = {
    'shows': 'a figure is taken off its piece with `rs-track amend <handle> --drop-figure <figure> --reason <why>`',
    'keeps': "a source's file is replaced with `rs-track amend <source> --file <path> --reason <why>`",
    'tagged': 'a tag is taken off with `rs-track untag <handle> <tag>`',
    'includes': "a report's bullets are its session's major findings and the minor ones it adds: a minor finding is "
                'taken off with `rs-track report --drop <finding>` (a major one is lowered first, with `rs-track '
                'lower <handle>`) and put in with `rs-track report --add <finding>`',
    'checks': "a check's link to its finding is the checks' own: raising the finding again starts new checks",
}
# Fields that have their own verb (or option), so `amend --field` never changes them.
OWN_VERB = {
    'level': 'a finding is made major or minor with `rs-track raise` and `rs-track lower`',
    'state': 'the state changes with `rs-track withdraw`, `rs-track close`, `rs-track reopen` and `rs-track answer`',
    'chosen': 'a choice is recorded with `rs-track answer`',
    'options': "an option's text or cost is corrected with `rs-track amend <decision> --option <n>`",
    'mark': "the check mark is set by the finding's checks",
    'page': "a page is written by the editor after rs-track report, and an earlier version put back with rs-track "
            "restore",
    'page_problems': 'what a page lacks is written with the page by the editor',
}

# ------------------------------------------------------------------ who is calling

USER, SESSION, HELPER = 'user', 'session', 'helper'
ANYONE = (USER, SESSION, HELPER)
ROLE_OF_MODE = {'researcher': USER, 'session': SESSION, 'subagent': HELPER}
ROLE_WORDS = {USER: 'the user', SESSION: 'a session', HELPER: 'a helper (a subagent of a session)'}
INSTEAD = {
    HELPER: 'Put it in your last message to your session; the session can run it.',
    USER: 'Ask a session to run it in its chat.',
    SESSION: 'Ask the user to run it in the project\'s terminal.',
}
SESSION_KIND, HELPER_KIND = 'work session', 'helper'
HELPER_TYPE_WORDS = 'a type of helper'          # the vocabulary's description of a helper type seen the first time

# The states of a session's or a helper's row.
RUNNING = 'running'        # it works
WAITING = 'waiting'        # a session whose turn ended: it waits for the user
DONE = 'done'              # it ended (or the service found its process gone)

# What a runtime tells the service, by `POST /event`. A helper's events carry its id; a session's do not.
SESSION_START, TURN_START, TURN_END, SESSION_END = 'session-start', 'turn-start', 'turn-end', 'session-end'
HELPER_START, HELPER_END = 'helper-start', 'helper-end'
# A pi helper about to end asks whether it is held back (pi's rules extension, through `rs-track-hook pi
# analyst-end`): its `session` and `file` are the helper's own, as pi gives them inside the helper.
HELPER_HOLD = 'helper-hold'
EVENTS = (SESSION_START, TURN_START, TURN_END, SESSION_END, HELPER_START, HELPER_END, HELPER_HOLD)
HELPER_EVENTS = (HELPER_START, HELPER_END)
# The fields of an event besides runtime and event, with their JSON types; a field a runtime cannot give is left out.
EVENT_FIELDS = {'session': str, 'file': str, 'cwd': str, 'pid': int, 'role': str,
                'agent': str, 'agent_type': str, 'agent_file': str, 'last_message': str,
                'stop_hook_active': bool, 'for': str}
# A helper's end with `stop_hook_active` (Claude Code's mark of a stop that a stop hook already blocked) is never
# held: the runtime would not block it again, so the helper ends for real.

CLAUDE_SESSION = 'CLAUDE_CODE_SESSION_ID'
CLAUDE_HELPER = 'RS_TRACK_SUBAGENT'            # stamped on a helper's command by the hook before a shell command
PI_SESSION = 'PI_SESSION_ID'
PI_FILE = 'PI_SESSION_FILE'                    # the file of the pi session (or helper) that runs the command
PI_CHILD = 'PI_SUBAGENT_CHILD'                 # '1' in a pi background helper
PI_PARENT = 'PI_SUBAGENT_PARENT_SESSION'       # a pi background helper's session
# The mark of a helper that `rs-role` runs on an agent, `<runtime>:<session id>:<role>`: the session it was launched for
# and its type. It comes with the helper's calls (this variable) and with its events (their field `for`). The session
# the runtime names there is rs-role's own, which does nothing but the launch and has no row.
LAUNCHED_FOR = 'RS_TRACK_FOR'
CLAUDE_AGENT_PID = 'CLAUDE_PID'                # the Claude Code process that runs the command

# The analyst's hold: a helper of this kind that ends having recorded nothing (no event with it as actor) is held
# back once, with the reminder, and goes at its next end; the row keeps that it was held (data).
ANALYST_KIND = 'analyst'
HELD = 'held'
HOLD_REMINDER = ('Before you finish: record what you found with rs-track add finding --question <handle> '
                 '--rerun <the command that produces it again> <what was found> (with --figure <path> where you have '
                 'one) or rs-track add note <the note>, or say plainly in your last message that you found nothing.')
# The reminder when the helper's session holds nothing: every recording would be refused, so it is not asked for.
HOLD_REMINDER_UNHELD = ('Before you finish: your session holds nothing, so nothing can be recorded; end with your '
                        'findings in your last message, or say plainly there that you found nothing.')

# ------------------------------------------------------------------ what a session holds

# The project's record, which says whether the project works in packages (its planner). Read at each call that
# depends on it, never written here. The host writes the switch.
WORKSPACE = '/workspace'                # the workspace's top folder: where a check runs
RECORD = WORKSPACE + '/.orchestrator/project.json'
SWITCHES_KEY, PLANNER = 'research_switches', 'planner'
PLANNER_VALUES = ('off', 'on')          # a record without the key is off
CHECKS_SWITCH = 'checks'                # on: raising a finding starts its checks; off: it starts none

PROJECT_KIND, PACKAGE_KIND = 'project', 'package'
PACKAGE_OPEN, PACKAGE_DONE, PACKAGE_CLOSED = 'open', 'done', 'closed'
PACKAGE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]*')
CHARTER_SECTIONS = ('Questions', 'Data', 'Out of scope')
# The project's description (`rs-track project describe`: short prose, none of a charter's sections) is kept in the
# project scope's `charter` field, where a package keeps its charter, so the editor's inputs and the reads carry it as
# they carry a package's. A record without it is an ordinary record: no description yet.
DESCRIBE_LINE = ('No description of the project is recorded yet: after talking with the user, write in a file a few '
                 'sentences on what the project studies, the data it works on and what is outside it, and record it '
                 'with rs-track project describe --description <path>; the Wiki\'s front page shows it.')
# The same for a session that cannot record it (%s: who does, StartText.keeper).
NO_DESCRIPTION_LINE = ('No description of the project is recorded yet, so the Wiki\'s front page does not say what the '
                       'project is about. Tell the user so: %s records it with them.')
PLANNING_KIND = 'planning session'      # SESSION_KIND ('work session') is the other kind of session

# The verbs of the events the package verbs and the takes write.
TOOK, CHARTERED, MARKED_DONE = 'took', 'chartered', 'marked done'
# The event of its own every `rs-track report` writes on its report. The report whose latest such event is the newest
# in a package (or the project) is its current report; the lines appended to a report write no such event.
REPORTED = 'reported'
REPORT_FIELDS = ('headline', 'context', 'unsure')     # what a session writes; the bullets are assembled
REPORT_BODY = 'body'        # a report's written analysis (Markdown), from --body <file>; never carried over

# The role a session-role shortcut starts its agent in: `plan` or `work:<package>`. A start that names one takes
# nothing: the session's first prompt takes what the role names.
ROLE_VARIABLE = 'RS_TRACK_ROLE'

# Claude Code passes a SessionStart hook's output on to the model only up to this many characters (its documented
# hook-output limit, counted here as JavaScript counts a string's length); the rest would be lost without a word.
# The text given at a start is cut to it, with a last line that says how to read all of it, and pi gets the same
# cut so both runtimes are told the same.
START_TEXT_LIMIT = 10_000
START_CUT_LINE = '\n[cut here; rs-track start prints the rest, with what changed since the report up to its own limit]\n'
START_FIRST_LINE = 'rs-track: what this session holds and works on, at its start.'
# The last line of "what changed" when it was cut (at a start, and by `rs-track start`, whose part is bounded by
# START_TEXT_LIMIT alone): where the rest is read.
START_MORE_LINE = ('... and %d more since the report: rs-track search --all lists every piece of the record, and '
                   "rs-track show <handle> gives a piece's changes.")

# Jobs: runs a session leaves going, as workers of their own kind, named j<n>.
JOB_MODE, JOB_KIND = 'job', 'job'
JOB_KIND_WORDS = 'a run a session or helper left going, with its log'
JOB_HANDLE = re.compile(r'j([1-9][0-9]*)')
JOB_RUNNING, JOB_ENDED, JOB_GONE = 'running', 'ended', 'gone'      # and DONE when marked


def read_regular(path):
    """The bytes of the file at `path`, opened without waiting (a FIFO's open would wait for a writer) and read only
    when it is a regular file (a FIFO or a device such as /dev/zero would hold the store's lock for every caller).
    Raises FileNotFoundError, NotADirectoryError, or ValueError with what is wrong."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('it is not a regular file')
        with open(fd, 'rb', closefd=False) as f:
            return f.read()
    finally:
        os.close(fd)


def record_switches(record, cannot, repair):
    """The switches the project's record sets (its `research_switches`, {} when it has none), or None when the record
    is not an object or its switches are not one. A record that is missing or cannot be read refuses the call:
    `cannot` says what the service then cannot tell, `repair` how the file is repaired."""
    try:
        rec = json.loads(read_regular(record))
    except FileNotFoundError:
        raise Refused('The project\'s record %s is not there, so the tracking service cannot %s; this call was not '
                      'served.%s' % (record, cannot, repair)) from None
    except (OSError, ValueError, RecursionError) as e:
        why = e.strerror if isinstance(e, OSError) else str(e)
        raise Refused('The project\'s record %s cannot be read (%s), so the tracking service cannot %s; this call '
                      'was not served.%s' % (record, why, cannot, repair)) from None
    switches = rec.get(SWITCHES_KEY, {}) if isinstance(rec, dict) else None
    return switches if isinstance(switches, dict) else None


def planner_on(record):
    """Whether the project works in packages: its record's `research_switches.planner` is "on" (missing: off).
    A record that is missing or cannot be read refuses the call."""
    repair = (' The project\'s agent can repair it: the file is a JSON object, and "research_switches": '
              '{"planner": "on"} or "off" says whether the project works in packages.')
    cannot = 'tell whether this project works in packages'
    switches = record_switches(record, cannot, repair)
    value = switches.get(PLANNER, 'off') if switches is not None else None
    if value not in PLANNER_VALUES:
        raise Refused('The project\'s record %s does not say "on" or "off" for its planner in %s, so the tracking '
                      'service cannot %s; this call was not served.%s' % (record, SWITCHES_KEY, cannot, repair))
    return value == 'on'


# A session's own switches: each with its values, the first its default. A value given with `rs-track switch` is
# kept on the session's row (data, SESSION_SWITCHES_KEY) and wins over the project's record (`research_switches`),
# which wins over the default. A new switch is a new row here.
SESSION_SWITCHES = {
    'subagents': ('on', 'off'),         # on: the session hands analyses to helpers; off: it does them itself
    CHECKS_SWITCH: ('on', 'off'),       # on: a finding the session raises is checked; off: it is not
}
SESSION_SWITCHES_KEY = 'switches'
SWITCH_SOURCE_WORDS = {'session': 'switched for this session', 'project': "the project's setting",
                       'default': 'the default'}


def session_switches(record, session):
    """Each of the session's switches as it works under it, with where the value comes from: {name: (value,
    'session' | 'project' | 'default')}. A record that is missing or cannot be read, or sets a value the switch does
    not have, refuses the call."""
    repair = (' The project\'s agent can repair it: the file is a JSON object, and "research_switches" holds each '
              'switch with one of its values (%s).' % '; '.join('"%s": %s' % (k, ' or '.join('"%s"' % v for v in vs))
                                                             for k, vs in SESSION_SWITCHES.items()))
    cannot = 'tell the switches this session works with'
    switches = record_switches(record, cannot, repair)
    d = session['data'] if isinstance(session['data'], dict) else json.loads(session['data'])
    mine = d.get(SESSION_SWITCHES_KEY) or {}
    out = {}
    for name, values in SESSION_SWITCHES.items():
        if name in mine:
            out[name] = (mine[name], 'session')
            continue
        value = switches.get(name, values[0]) if switches is not None else None
        if value not in values:
            raise Refused('The project\'s record %s does not say %s for the %s switch in %s, so the tracking service '
                          'cannot %s; this call was not served.%s'
                          % (record, ' or '.join('"%s"' % v for v in values), name, SWITCHES_KEY, cannot, repair))
        out[name] = (value, 'project' if name in switches else 'default')
    return out


def project_checks_on(record):
    """Whether a raise by the user starts checks: the project's record's `research_switches.checks` is "on" (missing:
    on). A record that is missing or cannot be read, or says another value, refuses the call."""
    values = SESSION_SWITCHES[CHECKS_SWITCH]
    repair = (' The project\'s agent can repair it: the file is a JSON object, and "research_switches": {"checks": '
              '"on"} or "off" says whether a raised finding is checked.')
    cannot = 'tell whether a raised finding is checked'
    switches = record_switches(record, cannot, repair)
    value = switches.get(CHECKS_SWITCH, values[0]) if switches is not None else None
    if value not in values:
        raise Refused('The project\'s record %s does not say "on" or "off" for its checks in %s, so the tracking '
                      'service cannot %s; this call was not served.%s' % (record, SWITCHES_KEY, cannot, repair))
    return value == 'on'


def switch_words(sw):
    """The switches in plain words: "subagents on (the project's setting)"."""
    return ', '.join('%s %s (%s)' % (k, v, SWITCH_SOURCE_WORDS[src]) for k, (v, src) in sw.items())


def process_parent(pid):
    """The parent of a process (field 4 of /proc/<pid>/stat), or 0 when it is gone."""
    try:
        with open('/proc/%d/stat' % pid, 'rb') as f:
            raw = f.read().decode('ascii', 'replace')
        return int(raw[raw.rfind(')') + 2:].split()[1])
    except (OSError, IndexError, ValueError):
        return 0


def agent_from_call(runtime, env, pid, session_id):
    """The agent process (pid, start time) of a session that calls, found from the call as the memory tool finds
    it: CLAUDE_PID under Claude Code; under pi the first process above the command whose environment does not carry
    the session's PI_SESSION_ID (pi's shell tool sets it for the commands it runs; pi's own process does not have
    it). Raises Refused with why it cannot be told."""
    if runtime == 'claude':
        given = env.get(CLAUDE_AGENT_PID, '')
        if not (given.isascii() and given.isdigit()):
            raise Refused('CLAUDE_PID is not set in this call (Claude Code sets it in every command its session runs), '
                          'so the tracking service cannot tell which process is this session\'s agent. Run rs-track '
                          'from the agent\'s session.')
        start = process_start(int(given))
        if start is None:
            raise Refused('CLAUDE_PID names process %s, which is not running, so it cannot hold anything. Run '
                          'rs-track from the agent\'s session.' % given)
        return int(given), start
    if pid is None:
        raise Refused('This call names no process of its own, so the tracking service cannot tell which process is '
                      'this pi session\'s agent. Run rs-track from pi\'s shell tool.')
    want = ('%s=%s' % (PI_SESSION, session_id)).encode()
    p = process_parent(pid)
    while p > 1:
        try:
            with open('/proc/%d/environ' % p, 'rb') as f:
                environ = f.read().split(b'\0')
        except OSError as e:
            raise Refused('The tracking service cannot read the environment of process %d, above this call, so it '
                          'cannot tell which process is this pi session\'s agent (%s). Run rs-track from pi\'s shell '
                          'tool.' % (p, e.strerror)) from None
        if want not in environ:
            start = process_start(p)
            if start is None:
                break
            return p, start
        p = process_parent(p)
    raise Refused('The tracking service found no process above this call that is this pi session\'s own agent (the '
                  'processes below it carry its PI_SESSION_ID), so it cannot tell which process holds what this '
                  'session takes. Run rs-track from pi\'s shell tool.')


def alive(row):
    """Whether a session row's agent process runs: its pid with the start time kept on the row (not a zombie)."""
    d = row['data'] if isinstance(row['data'], dict) else json.loads(row['data'])
    pid, start = d.get('pid'), d.get('pid_start')
    return isinstance(pid, int) and start is not None and process_start(pid) == start


def same_agent(row, proc):
    d = row['data'] if isinstance(row['data'], dict) else json.loads(row['data'])
    return proc is not None and proc[1] is not None and (d.get('pid'), d.get('pid_start')) == proc


def utf16_len(text):
    """A text's length as JavaScript counts it (UTF-16 code units), the larger of the ways the limit could count."""
    return len(text.encode('utf-16-le')) // 2


def cut_start_text(text):
    """The text given at a start: all of it when it fits the limit, else whole characters up to the limit with the
    line that says `rs-track start` prints all of it."""
    if utf16_len(text) <= START_TEXT_LIMIT:
        return text
    room, cut = START_TEXT_LIMIT - utf16_len(START_CUT_LINE), 0
    for ch in text:
        room -= utf16_len(ch)
        if room < 0:
            break
        cut += 1
    return text[:cut] + START_CUT_LINE


def charter_sections(text, where):
    """A charter's parts: '' for the text above its first section, then each of CHARTER_SECTIONS, checked (each
    once, not empty, no other section)."""
    shape = ('A charter has the sections %s, each once and none of them empty (anything above the first is free).'
             % ', '.join('"## %s"' % h for h in CHARTER_SECTIONS))
    parts, cur = {'': []}, ''
    for line in text.split('\n'):
        if line.startswith('## '):
            cur = line[3:].strip()
            if cur not in CHARTER_SECTIONS:
                raise Refused('%s has a section a charter does not: "## %s". %s' % (where, cur, shape))
            if cur in parts:
                raise Refused('%s has "## %s" more than once. %s' % (where, cur, shape))
            parts[cur] = []
            continue
        parts[cur].append(line)
    missing = [h for h in CHARTER_SECTIONS if h not in parts]
    if missing:
        raise Refused('%s lacks %s. %s' % (where, ', '.join('"## %s"' % h for h in missing), shape))
    empty = [h for h in CHARTER_SECTIONS if not '\n'.join(parts[h]).strip()]
    if empty:
        raise Refused('%s leaves %s empty. %s' % (where, ', '.join('"## %s"' % h for h in empty), shape))
    return {k: '\n'.join(v).strip() for k, v in parts.items()}

# ------------------------------------------------------------------ the verb list's shape

OPTION, SWITCH, WORD, TEXT, WORDS = 'option', 'switch', 'word', 'text', 'words'


class Arg:
    """One argument of a verb.

    `kind`: OPTION (`--name <value>`), SWITCH (`--name`), WORD (one word in its place), TEXT (the remaining words,
    joined by spaces), WORDS (the remaining words, each a value). `repeat`: an option may be given more than once.
    `follows`: the option belongs to the latest given option of that name (an ask's `--cost` after its `--option`).
    `type`: what the value is turned into (a wrong value is wrong words).
    """

    def __init__(self, name, kind, help, *, required=False, repeat=False, follows=None, type=str, meta=None):
        self.name, self.kind, self.help = name, kind, help
        self.required, self.repeat, self.follows, self.type = required, repeat, follows, type
        self.meta = meta or name


class Verb:
    """One entry of the verb list: its name (one or two words), its arguments, who may call it, its function.

    `holds`: the verb records or changes, so a session that holds nothing, and its helpers, are refused it (the user
    never is). The verbs that only read, and those that take or give back, say False; so does `reopen`, which tells a
    session that holds nothing who reopens a package, and makes this refusal itself for any other piece.
    `reads`: the verb only reads the record, so a call from a check of a finding (which records nothing and changes
    nothing) is served; every other verb is refused to a check.
    `button`: a button of the Research tab sends the verb, so a browser may send it; no other verb is served to a
    browser. `button_options`: the options and switches the button gives (any other is refused to a browser); the
    words in their places are the button's own, one value each.
    """

    def __init__(self, name, args, who, fn, help, *, holds=True, reads=False, button=False, button_options=()):
        self.name, self.args, self.who, self.fn, self.help = name, args, who, fn, help
        self.holds, self.reads = holds, reads
        self.button, self.button_options = button, button_options


class WrongWords(Exception):
    """The words do not make a call: `sentence` says what is wrong; `verb` is the verb they named, if any."""

    def __init__(self, sentence, verb=None):
        super().__init__(sentence)
        self.sentence, self.verb = sentence, verb


def _who_words(who):
    if set(who) == set(ANYONE):
        return 'anyone'
    return ' or '.join(ROLE_WORDS[r].split(' (')[0] for r in who)


def usage(verb):
    """The verb's words, as one line."""
    parts = ['rs-track', verb.name]
    for a in verb.args:
        if a.kind == SWITCH:
            s = '--' + a.name
        elif a.kind == OPTION:
            s = '--%s <%s>' % (a.name, a.meta)
        elif a.kind == WORDS:
            s = '<%s>...' % a.meta
        else:
            s = '<%s>' % a.meta
        if a.repeat:
            s += '...'
        parts.append(s if a.required else '[%s]' % s)
    return ' '.join(parts)


# How option values and `--` work, in the full help and in each verb's help.
OPTION_LINES = ('An option takes one word: a value of several words is quoted, as --reason "a typo fixed".',
                '-- ends the options: the words after it are text, even a word that starts with --.')


def verb_help(verb):
    lines = [usage(verb), '  ' + verb.help, '  Who may run it: %s.' % _who_words(verb.who)]
    for a in verb.args:
        name = ('--' + a.name) if a.kind in (OPTION, SWITCH) else '<%s>' % a.meta
        lines.append('  %-14s %s' % (name, a.help))
    if any(a.kind == OPTION for a in verb.args):
        lines += ['  ' + line for line in OPTION_LINES]
    return '\n'.join(lines)


def full_help():
    lines = ['rs-track records the research work of this project: findings, questions, decisions, notes, sources,',
             'definitions, and how they relate. Pieces are named by their handle (w12), printed when they are recorded.',
             '', 'Verbs:']
    width = max(len(v.name) for v in VERBS)
    for v in VERBS:
        lines.append('  %-*s  %s (%s)' % (width, v.name, v.help, _who_words(v.who)))
    lines += [''] + list(OPTION_LINES)
    lines += ['', 'rs-track help <verb> shows the words a verb takes.']
    return '\n'.join(lines)


def find_verb(words):
    """The entry whose name the words start with (the longest such name), or None."""
    best = None
    for v in VERBS:
        n = v.name.split()
        if words[:len(n)] == n and (best is None or len(n) > len(best.name.split())):
            best = v
    return best


def _convert(verb, a, word):
    try:
        return a.type(word)
    except ValueError:
        raise WrongWords('%s takes a number, not %r.' % (('--' + a.name) if a.kind == OPTION else '<%s>' % a.meta, word),
                         verb) from None


def parse(verb, words):
    """The arguments of `verb` from its words (the words after the verb's name), as a dict by argument name.

    An option repeated gives a list; an option that others follow gives a list of dicts, one per time it was
    given, holding its value and the values of the options that followed it. A word `--` ends the options.
    """
    named = {a.name: a for a in verb.args if a.kind in (OPTION, SWITCH)}
    heads = {a.follows for a in verb.args if a.follows}
    values, positional, i, options_end = {}, [], 0, False
    while i < len(words):
        w = words[i]
        if not options_end and w == '--':
            options_end = True
            i += 1
            continue
        if options_end or not w.startswith('--'):
            positional.append(w)
            i += 1
            continue
        a = named.get(w[2:])
        if a is None:
            raise WrongWords('`rs-track %s` has no option %s. To write a word that starts with -- as text, put -- '
                             'before it: the words after -- are text.' % (verb.name, w), verb)
        if a.kind == SWITCH:
            values[a.name] = True
            i += 1
            continue
        if i + 1 >= len(words):
            raise WrongWords('%s needs a value after it.' % w, verb)
        value = _convert(verb, a, words[i + 1])
        i += 2
        if a.follows:
            groups = values.get(a.follows)
            if not groups:
                raise WrongWords('%s belongs to an option: give --%s <%s> first, then %s.'
                                 % (w, a.follows, named[a.follows].meta, w), verb)
            if a.name in groups[-1]:
                raise WrongWords('%s is given twice for one --%s.' % (w, a.follows), verb)
            groups[-1][a.name] = value
        elif a.name in heads:
            values.setdefault(a.name, []).append({a.name: value})
        elif a.repeat:
            values.setdefault(a.name, []).append(value)
        elif a.name in values:
            raise WrongWords('%s is given twice.' % w, verb)
        else:
            values[a.name] = value
    places = [a for a in verb.args if a.kind in (WORD, TEXT, WORDS)]
    for k, a in enumerate(places):
        if a.kind == WORD:
            if positional:
                values[a.name] = _convert(verb, a, positional.pop(0))
            continue
        after = sum(1 for b in places[k + 1:] if b.kind == WORD)
        take = max(len(positional) - after, 0)
        mine, positional = positional[:take], positional[take:]
        if mine:
            values[a.name] = ' '.join(mine) if a.kind == TEXT else [_convert(verb, a, x) for x in mine]
    if positional:
        raise WrongWords('`rs-track %s` does not take the words: %s.' % (verb.name, ' '.join(positional)), verb)
    for a in verb.args:
        if a.required and a.name not in values:
            what = ('--%s <%s>' % (a.name, a.meta)) if a.kind == OPTION else '<%s>' % a.meta
            raise WrongWords('`rs-track %s` needs %s.' % (verb.name, what), verb)
    return values


# ------------------------------------------------------------------ the call's context

class Ctx:
    """Who is calling and from where: the store, the caller's worker row, its role, its package, its folder; and
    `restart`, which ends the service once the calls in progress are answered.

    `session`: the caller's session row (the caller itself, or a helper's session; None for the user). `scope`: where
    what the caller records sits, the piece its session holds now (a helper works in what its session holds, so a
    session that takes another package takes its helpers with it), the project for the user, None for a session
    that holds nothing. `agent`: the session's agent process (pid, start time), or None with `no_agent` saying why.
    `service`, `env`: the service and the call's variables.
    """

    def __init__(self, store, worker, cwd, restart, *, service=None, agent=None, no_agent=None, env=None):
        self.store, self.worker, self.cwd, self.restart = store, worker, cwd, restart
        self.service, self.agent, self.no_agent, self.env = service, agent, no_agent, env or {}
        self.quiet = False      # set by a verb whose answer is for a program (JSON): no "what others changed" tail
        # Set by a verb whose writes are not news to its caller although other rows make them (an import decision
        # writes by the imported sessions', the user's and the import's rows): the tail leaves out all the call wrote.
        self.writes_are_own = False
        self.after = []         # what the call does once its transaction is kept (start a raise's checks)
        # A verb that acts outside the record (the project's terminal) does it once the transaction is kept, so that
        # no other call waits on the record's lock meanwhile: a function whose sentence is the answer (it may refuse).
        self.outside = None
        # What the call does once it has ended, its transaction kept or not (a lock the verb took is given back).
        self.release = []
        self.me = worker['id']
        self.role = ROLE_OF_MODE[worker['mode']]
        if worker['mode'] == 'subagent':
            self.session = store.worker(worker['parent_id'])
        elif worker['mode'] == 'session':
            self.session = worker
        else:
            self.session = None
        self.scope = self.session['holds_id'] if self.session else store.project()


def _name(a, text):
    return a.get('name') or text.split('\n')[0]


# The types of the pieces named by their main text's first line: those `_name` names when they are recorded without a
# name, and a report, by its headline.
NAMED_BY_TEXT = ('finding', 'question', 'note', 'reference', 'decision', 'report')


def rename_with_text(s, actor_id, p, text, *, verb, note):
    """After the main text of the piece `p` (as it was before) became `text`: when its name was the first line of the
    earlier text, its name becomes the first line of the new one, so that its title does not go on stating the text
    that was changed, on every page and in every line that names the piece. A name that was given stays."""
    if p['type'] not in NAMED_BY_TEXT:
        return
    before = p['data'].get(s.type_row(p['type'])['main']) or ''
    name = text.split('\n')[0]
    if p['name'] == before.split('\n')[0] and name not in ('', p['name']):
        s.edit(actor_id, p['id'], 'name', name, verb=verb, note=note)


def _piece(ctx, handle, want=None, verb=None):
    p = ctx.store.piece(ctx.store.resolve(handle))
    if want and p['type'] != want:
        raise Refused('%s is a %s, not a %s: `rs-track %s` takes the handle of a %s.' % (handle, p['type'], want, verb, want))
    return p


# Fields `amend --field` changes besides the texts its type's row marks: a finding's re-run command (a minor finding's
# too; `raise --rerun` gives it as well).
AMEND_ALSO = {'finding': ('rerun',)}
# What `restore` puts back besides those: what the options of `amend` change (a finding's question, a decision's
# options).
RESTORE_ALSO = {'finding': ('question',), 'decision': ('options',), 'report': ('page',), 'scope': ('page',)}


def _amendable(ctx, type):
    spec = ctx.store.type_row(type)['fields']
    return ['name'] + [f for f, x in spec.items() if x.get('amend')] + list(AMEND_ALSO.get(type, ()))


def _stamp():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')


def append_report_lines(ctx, finding_id, what):
    """Append one dated line to every report that includes the finding, with a version of its own, by the caller."""
    return report_lines(ctx.store, ctx.me, finding_id, what)


def report_lines(s, actor_id, finding_id, what):
    """Append one dated line to every report that includes the finding, with a version of its own by `actor_id`.

    Called whenever a finding's statement, figures, question, level, withdrawal or check mark changes. The line says
    what changed and the finding's status now: its level, its state and its mark. Returns how many reports got a line.
    """
    reports = [r['other']['id'] for r in s.relations(finding_id) if r['direction'] == 'in' and r['relation'] == 'includes']
    if not reports:
        return 0
    f = s.piece(finding_id)
    d = f['data']
    # The line is shown on the surface, which never shows handles or a runtime's ids: it names the finding and who
    # acted in words; the version's event carries the finding itself as its other piece.
    line = '%s: "%s" %s by %s. Now %s, %s, mark %s.' % (
        _stamp(), f['name'], what, actor_words(s, actor_id, ids=False), d.get('level'), f['state'],
        finding_mark(s, finding_id)[0])
    for rid in reports:
        updates = list(s.piece(rid)['data'].get('updates', [])) + [line]
        s.edit(actor_id, rid, 'updates', updates, verb=UPDATED, other_id=finding_id, note=line)
    return len(reports)


# ------------------------------------------------------------------ a finding's checks and its mark

# The versions of a finding that amend it, for its mark: a new statement, what it covers, its hedge, its re-run
# command or its question, written by these verbs; and a figure added or taken off after it was first checked
# (`linked` or `unlinked` with the relation FIGURE_RELATION; a figure shown from its recording precedes every check).
AMENDING_FIELDS = ('statement', 'covers', 'hedge', 'rerun', 'question')
AMENDING_VERBS = (AMENDED, RESTORED, RERUN_GIVEN)
FIGURE_RELATION = 'shows'
SUPERSEDED = 'superseded: the finding was raised again, and the checks of that raise count'
RESTARTED = 'the tracking service was restarted'
# The note of the amendment by which a second reading's confirmed claim replaces a finding's statement.
REPLACED_AGREES = ("A second reading agreed with the referee that the finding said more than the files show, so its "
                   "statement was replaced with the referee's narrower claim.")
REPLACED_REWORDED = ("A second reading agreed with the referee that the finding said more than the files show, so its "
                     "statement was replaced with the narrower claim in the second reader's wording.")
MARK_FIELDS = ('mark', 'mark_reason')      # a finding's mark and its line of reason, as update_mark keeps them
KEPT_OVER = 'kept_over'     # a finding's field: the ids of the referee's checks the user kept it over (`checks.mark`)


def finding_checks(store, finding_id):
    """Each check of a finding as `checks.mark` takes it: kind, state, outcome, body, its run's exit status, the
    numbers of the events that recorded it and that gave it its state last, and for a second reading the referee's
    check it reads (`reads`, from its run's row)."""
    out = []
    for r in store.relations(finding_id):
        if r['direction'] != 'in' or r['relation'] != 'checks':
            continue
        c = store.piece(r['other']['id'])
        states = [e['number'] for e in store.history(c['id']) if e['field'] == 'state']
        run = next(iter(store.runs(checks.RUN_KINDS, check=c['id'])), None)
        out.append({'id': c['id'], 'kind': c['kind'], 'state': c['state'], 'outcome': c['data'].get('outcome'),
                    'body': c['data'].get('body', ''), 'status': run['data'].get('status') if run else None,
                    'started': int(c['handle'][1:]), 'ended': states[-1] if states else None,
                    'reads': run['data'].get('reads') if run else None})
    return out


def finding_amendments(store, finding_id, found):
    """The numbers of the events that amend a finding, for its mark, given its checks (`found`, `finding_checks`). An
    amendment is a version whose value differs from the one before: the same command or text given again amends
    nothing."""
    first = min((c['started'] for c in found), default=None)
    amendments = []
    for e in store.history(finding_id):
        if e['verb'] in AMENDING_VERBS and e['field'] in AMENDING_FIELDS and e['before'] != e['after']:
            amendments.append(e['number'])
        elif (e['verb'] in (LINKED, UNLINKED) and e['field'] == FIGURE_RELATION and first is not None
              and e['number'] > first):
            amendments.append(e['number'])
    return amendments


def finding_mark(store, finding_id):
    """The finding's mark and its line of reason now (`checks.mark` over its checks, its amendments and the referee's
    checks the user kept it over)."""
    found = finding_checks(store, finding_id)
    kept = store.piece(finding_id)['data'].get(KEPT_OVER, [])
    return checks.mark(found, finding_amendments(store, finding_id, found), kept)


def update_mark(store, actor_id, finding_id, report=True):
    """Work the finding's mark out again, inside the caller's transaction: the mark and its reason, each that changed,
    are written as a version (verb `checked`) by `actor_id`; when the mark changed and `report`, every report that
    includes the finding gets a line. A finding never checked keeps no mark. Returns whether the mark changed."""
    value, reason = finding_mark(store, finding_id)
    d = store.piece(finding_id)['data']
    if d.get('mark') is None and value == checks.NOT_CHECKED:
        return False
    changed = d.get('mark') != value
    if changed:
        store.edit(actor_id, finding_id, 'mark', value, verb=CHECKED)
    if d.get('mark_reason') != reason:
        store.edit(actor_id, finding_id, 'mark_reason', reason, verb=CHECKED)
    if changed and report:
        report_lines(store, actor_id, finding_id, 'had its check mark changed')
    return changed


def checked_finding(store, check_id):
    """The id of the finding a check checks (its `checks` link)."""
    return next(r['other']['id'] for r in store.relations(check_id) if r['direction'] == 'out' and r['relation'] == 'checks')


# ------------------------------------------------------------------ a disputed objection: a decision for the user
#
# A referee's objection to a major finding that its second reading disagrees with, and a referee's objection to a text
# the service put in the finding's place (its run marked `replaced`), become a decision for the user (`Checker._decide`):
# recorded by the run whose outcome caused it, in the finding's package, for the session that raised the finding
# (`objection_session`), and joined to it by "led to" (finding -> decision). Its data names the finding (`finding`)
# and the referee's check it is about (`objection`); each option names the finding in its `changes` and says what
# choosing it does (`does`, one of OBJECTION_DOES, with the `claim` it takes). One such decision is open for a finding
# at a time. Answering it carries the choice out (`carry_out`) while that objection is still the finding's
# (`objection_gone`).

KEEP, TAKE, WITHDRAW, LEAVE = 'keep', 'take', 'withdraw', 'leave'
OBJECTION_DOES = (KEEP, TAKE, WITHDRAW, LEAVE)
OBJECTION_FIELD, OBJECTION_FINDING = 'objection', 'finding'     # a decision's fields: what it is about
KEPT_VERB = 'kept over objection'       # the verb of the version that records a finding kept over an objection
# The decision's texts, for a person: they name the finding by its name and never carry a handle or an id.
OBJECTION_NAME = 'The referee\'s objection to "%s"'
REFEREE_FOUND = {'overreaches': 'says more than the files show', 'unsupported': 'is not supported by the files'}
READING_WORDS = {'supported': 'supported by the files', 'overreaches': 'saying more than the files show',
                 'unsupported': 'not supported by the files'}
DISPUTED_ASK = ('The referee found that the finding "%s" %s%s. A second reading disagreed with the referee and read '
                'the finding as %s%s. Choose what happens to the finding.')
REPLACED_ASK = ('The statement of the finding "%s" was replaced after an earlier objection of the referee, and the '
                'referee objected to the new statement too: it found that it %s%s. Choose what happens to the finding.')
PROPOSED_NARROWER = ', and proposed a narrower claim'
PROPOSED_OWN = ', and proposed a claim of its own'
KEEP_OPTION = {'text': 'Keep the finding as it reads.',
               'cost': "The finding stands as it reads, marked as kept over the referee's objection; the referee's "
                       'reading stays in the record.'}
REFEREE_CLAIM = 'Replace its statement with the referee\'s narrower claim: "%s"'
SECOND_CLAIM = 'Replace its statement with the second reader\'s claim: "%s"'
CLAIM_COST = 'The statement is replaced with this claim, and the finding is checked again as it then reads.'
WITHDRAW_OPTION = {'text': 'Withdraw the finding.',
                   'cost': 'The finding no longer counts as a result; it stays in the record as withdrawn.'}
LEAVE_OPTION = {'text': 'Leave it objected, to be repaired later.',
                'cost': 'Nothing changes now: the finding stays objected until it is amended or raised again.'}
# The notes of the versions that carry a choice out.
CHOSEN_KEEP = "The user chose to keep the finding as it reads, over the referee's objection."
CHOSEN_CLAIM = ("The user chose this claim on the decision about the referee's objection, so the statement was "
                'replaced with it.')
CHOSEN_WITHDRAW = "The user chose to withdraw the finding on the decision about the referee's objection."


def objection_open(p):
    """Whether a finding is still one whose objection the service reads again or acts on: major, not withdrawn."""
    return p['data'].get('level') == MAJOR and p['state'] != FINDING_WITHDRAWN


def objection_gone(store, p, check_id):
    """Why the objection of the referee's check `check_id` is no longer one the service acts on for the finding `p`,
    in words, or None while it is: the finding is major and not withdrawn, the check is one of its checks with a
    result, the finding was not amended since that result, and the check is the referee's standing conclusion
    (`checks.standing_checks`), on which the finding's objection rests."""
    if p['state'] == FINDING_WITHDRAWN:
        return 'the finding was withdrawn'
    if p['data'].get('level') != MAJOR:
        return 'the finding is minor now'
    found = finding_checks(store, p['id'])
    amendments = finding_amendments(store, p['id'], found)
    read = next((c for c in found if c['id'] == check_id), None)
    if read is None or read['state'] != checks.DONE:
        return "the referee's reading it is about is not a finished check of the finding"
    if any(a > read['ended'] for a in amendments):
        return "the finding was amended after the referee's reading it is about"
    standing = checks.standing_checks(found, amendments).get(checks.REFEREE_KIND)
    if standing is None or standing['id'] != check_id:
        return "a later reading of the referee is the one the finding's standing rests on now"
    return None


def objection_decision_open(store, finding_id):
    """Whether a decision on a referee's objection to the finding is open."""
    for r in store.relations(finding_id):
        if r['direction'] == 'out' and r['relation'] == 'led to' and r['other']['type'] == 'decision':
            d = store.piece(r['other']['id'])
            if d['state'] == DECISION_OPEN and OBJECTION_FIELD in d['data']:
                return True
    return False


def objection_session(store, launcher_id):
    """The session a decision on an objection is for: the newest session continuing the worker row that launched the
    finding's checks (`session_chain`; for a helper, its session), or None when the user launched them."""
    w = store.worker(launcher_id)
    if w['mode'] == 'subagent':
        w = store.worker(w['parent_id'])
    return store.worker(session_chain(store, w['id'])[-1]) if w['mode'] == 'session' else None


def objection_decision(store, actor_id, launcher_id, p, referee, review=None):
    """Record the decision on the objection of the referee's check `referee` (a piece) to the finding `p`, inside the
    caller's transaction, by `actor_id`, for the session `objection_session` gives for `launcher_id`. `review`: the
    second reading that disagreed (`checks.parse_review`), or None when the objection is to a text the service put in
    the finding's place. Its options: keep; the referee's narrower claim (an overreaches objection); the second
    reader's own claim, when it differs from that one; withdraw; leave. The one recommended follows the second reader's
    reading (supported: keep; overreaches: its own claim, else the referee's, else leave; unsupported: leave), and with
    no second reading the referee's narrower claim, else leave. Returns the session's row, or None."""
    verdict = referee['data']['outcome']
    narrower = (checks.parse_verdict(referee['data'].get('body', '')).get('narrower', '')
                if verdict == 'overreaches' else '')
    own = review['claim'] if review is not None and review['claim'] != narrower else ''
    options = [dict(KEEP_OPTION, does=KEEP)]
    keep = len(options)
    take_referee = take_own = None
    if narrower:
        options.append({'text': REFEREE_CLAIM % narrower, 'cost': CLAIM_COST, 'does': TAKE, 'claim': narrower})
        take_referee = len(options)
    if own:
        options.append({'text': SECOND_CLAIM % own, 'cost': CLAIM_COST, 'does': TAKE, 'claim': own})
        take_own = len(options)
    options += [dict(WITHDRAW_OPTION, does=WITHDRAW), dict(LEAVE_OPTION, does=LEAVE)]
    leave = len(options)
    for o in options:
        o['changes'] = [p['id']]
    found = REFEREE_FOUND[verdict]
    if review is None:
        ask = REPLACED_ASK % (p['name'], found, PROPOSED_NARROWER if narrower else '')
        recommended = take_referee or leave
    else:
        ask = DISPUTED_ASK % (p['name'], found, PROPOSED_NARROWER if narrower else '', READING_WORDS[review['reading']],
                              PROPOSED_OWN if own else '')
        recommended = {'supported': keep, 'overreaches': take_own or take_referee or leave,
                       'unsupported': leave}[review['reading']]
    session = objection_session(store, launcher_id)
    for_session = session['id'] if session is not None else None
    did, _ = store.record(actor_id, 'decision', 'decision', OBJECTION_NAME % p['name'], state=DECISION_OPEN,
                          scope_id=p['scope_id'], session_id=for_session,
                          data={'ask': ask, 'options': options, 'recommended': recommended,
                                OBJECTION_FINDING: p['id'], OBJECTION_FIELD: referee['id']})
    store.link(actor_id, p['id'], 'led to', did, session_id=for_session)
    return session


def figure_files(store, finding_id):
    """The figures a finding shows, in the order they were joined to it, as its checks get them: [(the figure's hash,
    its file's name in the check's folder)]. One figure is `figure.<ending>`; several are `figure-1.<ending>`,
    `figure-2.<ending>`, ... (the ending of the file each was read from). The other files joined to it (not
    `is_figure`) are left out: `attached_files` gives those the record holds the bytes of."""
    # `relations` gives a piece's own links by relation, then by when each was made.
    shown = [store.piece(r['other']['id']) for r in store.relations(finding_id)
             if r['direction'] == 'out' and r['relation'] == FIGURE_RELATION]
    shown = [f for f in shown if is_figure(f)]
    out = []
    for n, f in enumerate(shown, 1):
        stem = checks.FIGURE_STEM if len(shown) == 1 else '%s-%d' % (checks.FIGURE_STEM, n)
        out.append((f['blob_hash'], stem + Path(f['data'].get('path', '')).suffix))
    return out


def attached_files(store, finding_id):
    """The files joined to a finding that are not figures (`is_figure`) and whose bytes the record holds, in the order
    they were joined to it, as its checks get them: [(the file's hash, its file's name in the check's folder, the file's
    id)]: `attached-1.<ending>`, `attached-2.<ending>`, ... (the ending of the file each was read from). A file kept by
    its path alone (an imported finding's evidence) has none."""
    out = []
    for r in store.relations(finding_id):
        if r['direction'] != 'out' or r['relation'] != FIGURE_RELATION:
            continue
        f = store.piece(r['other']['id'])
        if f['blob_hash'] and not is_figure(f):
            name = '%s-%d%s' % (checks.ATTACHED_STEM, len(out) + 1, Path(f['data'].get('path', '')).suffix)
            out.append((f['blob_hash'], name, f['id']))
    return out


def kept_file(store, source_id):
    """The file kept with a source (its `keeps` link), as a piece, or None."""
    kept = [r['other']['id'] for r in store.relations(source_id) if r['direction'] == 'out' and r['relation'] == KEEPS]
    return store.piece(kept[-1]) if kept else None


def source_files(store, finding_id):
    """The files of the sources a finding rests on, in the order of its `rests on` links, as its checks get them:
    [(the file's hash, its file's name in the check's folder, the source's id)]: `source-1.<ending>`,
    `source-2.<ending>`, ... (the ending of the file each was read from). A source without a file has none."""
    out = []
    for r in store.relations(finding_id):
        if r['direction'] != 'out' or r['relation'] != 'rests on':
            continue
        o = store.piece(r['other']['id'])
        f = kept_file(store, o['id']) if o['type'] == 'reference' and o['kind'] == SOURCE_KIND else None
        if f is not None:
            name = '%s-%d%s' % (checks.SOURCE_STEM, len(out) + 1, Path(f['data'].get('path', '')).suffix)
            out.append((f['blob_hash'], name, o['id']))
    return out


def finding_text(store, p, figure_names, source_names=None, attached_names=None):
    """The finding as recorded, as its checks are given it (FINDING_FILE in each check's GIVEN_DIR). `figure_names`: the
    files of its figures in that folder; `source_names`: {a source's id: the file of that source in that folder};
    `attached_names`: {the id of a file joined to it that is no figure: its file in that folder}. A line of their own
    names the files joined to it that are no figures, each with its file in that folder, or with its path when it has
    none there."""
    d = p['data']
    q = store.piece(p['question_id'])
    scope = store.piece(p['scope_id'])
    source_names = source_names or {}
    attached_names = attached_names or {}
    rests, attached = [], []
    for r in store.relations(p['id']):
        if r['direction'] == 'out' and r['relation'] == FIGURE_RELATION:
            f = store.piece(r['other']['id'])
            if not is_figure(f):
                name = attached_names.get(f['id'])
                attached.append('"%s", %s' % (f['name'], 'the file %s in this folder' % name if name else
                                              'not in this folder, to be read at %s' % f['data'].get('path')))
        elif r['direction'] == 'out' and r['relation'] == 'rests on':
            o = store.piece(r['other']['id'])
            where = o['data'].get('locator')
            kept = source_names.get(o['id'])
            rests.append('%s "%s"%s%s' % (o['kind'], o['name'], ', at %s' % where if where else '',
                                          ', its file %s in this folder' % kept if kept else ''))
    lines = [
        '# The finding, as recorded', '',
        'Statement: %s' % d['statement'],
        'What it covers: %s' % (d.get('covers') or 'not said'),
        'Hedge: %s' % (d.get('hedge') or 'none given'),
        'Question: %s' % q['data'].get('text', q['name']),
        'Package: %s' % ('the project' if scope['kind'] == PROJECT_KIND else scope['name']),
        'Rests on: %s' % ('; '.join(rests) or 'nothing recorded'),
        'Re-run command: %s' % d.get('rerun'),
        ('Figures: the files %s in this folder' % ', '.join(figure_names) if len(figure_names) > 1 else
         'Figure: %s' % ('the file %s in this folder' % figure_names[0] if figure_names else 'none'))]
    if attached:
        lines.append('Attached files, not figures: %s' % '; '.join(attached))
    return '\n'.join(lines + [''])


# ------------------------------------------------------------------ the verbs

HANDLE_WORD = re.compile(r'w[0-9]+')       # a word that is a handle (w12), not a file's path
SOURCE_KIND, DOCUMENT_KIND = 'source', 'document'     # a reference that is a source; the kind of a source's file
KEEPS = 'keeps'                                      # a source and its file
# The pieces that show figures (`shows`): these types, and a reference of kind source.
FIGURE_TYPES = ('finding', 'note', 'question', 'report')
FIGURE_PIECES = 'a finding, a note, a question, a source or a report'


def shows_figures(p):
    """Whether a piece may show figures: a finding, a note, a question, a source (not a definition) or a report."""
    return p['type'] in FIGURE_TYPES or (p['type'] == 'reference' and p['kind'] == SOURCE_KIND)


# The media type of an image, as the page knows one (IMAGE_TYPE in web/content.js).
IMAGE_TYPE = re.compile(r"image/[!#$%&'*+.^_`|~0-9A-Za-z-]+")


def is_figure(p):
    """Whether a piece is a figure, by the rule the page draws one by: a file of kind figure whose media type is an
    image's or is not recorded. A piece may show other files too: a file an imported finding rests on (kind
    EVIDENCE_KIND), or a file given with --figure that is no image."""
    media = p['data'].get('media_type')
    return p['type'] == 'file' and p['kind'] == 'figure' and (not media or bool(IMAGE_TYPE.fullmatch(media)))


def keep_source_file(ctx, source, given, note=''):
    """Keep the file `given` names (a relative path is read from the caller's folder, as a figure is) with the source
    `source` (a piece): its bytes as a `file` of kind document, joined by `keeps`. A source keeps one file: the file
    it kept before is taken off (it stays in the record). Returns (the file's handle, its path, the handle of the
    file taken off or None)."""
    s = ctx.store
    path, content = _skill_source(ctx, given, "The source's file", '--file')
    data = {'path': str(path)}
    media = mimetypes.guess_type(path.name)[0]
    if media:
        data['media_type'] = media
    old = kept_file(s, source['id'])
    if old is not None:
        s.unlink(ctx.me, source['id'], KEEPS, old['id'], note=note)
    fid, fhandle = s.add_figure(ctx.me, content, name=path.name, state=KEPT, scope_id=source['scope_id'], data=data,
                                kind=DOCUMENT_KIND)
    s.link(ctx.me, source['id'], KEEPS, fid, note=note)
    return fhandle, path, old['handle'] if old else None


def figure_to_show(ctx, given, caption, scope_id, kept=False):
    """The figure `given` names, for a finding to show: an image file, read and kept now as a figure of `scope_id`
    with `caption` (a relative path is read from the caller's folder), or, with `kept` and `given` a handle (w12), a
    figure kept in the record already (one taken off a finding earlier). Returns (its id, its handle, its path or
    None)."""
    s = ctx.store
    if kept and HANDLE_WORD.fullmatch(given):
        f = s.piece(s.resolve(given))
        if f['type'] != 'file' or f['kind'] != 'figure':
            raise Refused('%s is a %s, not a figure: --figure takes an image file, or the handle of a figure kept in '
                          'the record.' % (given, f['kind'] if f['type'] == 'file' else f['type']))
        if caption is not None:
            raise Refused('--caption describes an image file given with --figure; the figure %s is kept with its own '
                          'caption, which rs-track amend %s <new caption> --reason <why> corrects.' % (given, given))
        return f['id'], given, None
    path = Path(given)
    if not path.is_absolute():
        if not ctx.cwd:
            raise Refused('The figure %s is a relative path and this call names no folder to read it from: '
                          'give its full path.' % path)
        path = Path(ctx.cwd) / path
    try:
        # Opened without waiting (a FIFO's open would wait for a writer) and read only when it is a regular
        # file (a FIFO or a device such as /dev/zero would hold the store's lock for every caller).
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise Refused('The figure %s is not a regular file: give the path of an image file.' % path)
            with open(fd, 'rb', closefd=False) as f:
                content = f.read()
        finally:
            os.close(fd)
    except OSError as e:
        raise Refused('The figure %s could not be read (%s): give the path of an image file.' % (path, e.strerror)) from None
    data = {'path': str(path)}
    media = mimetypes.guess_type(path.name)[0]
    if media:
        data['media_type'] = media
    if caption is not None:
        data['caption'] = caption
    fid, fhandle = s.add_figure(ctx.me, content, name=(caption or path.name).split('\n')[0] or path.name,
                                state=KEPT, scope_id=scope_id, data=data)
    return fid, fhandle, path


def v_add_finding(ctx, a):
    s = ctx.store
    _caption_alone(a)
    question = s.resolve(a['question'])
    text = a['statement']
    data = {'statement': text, 'level': MINOR}
    for field in ('rerun', 'covers', 'hedge'):
        if field in a:
            data[field] = a[field]
    wid, handle = s.record(ctx.me, 'finding', 'finding', _name(a, text), state=FINDING_KEPT, scope_id=ctx.scope,
                           question_id=question, data=data)
    lines = ['%s recorded: a minor finding under the question %s.' % (handle, a['question'])]
    if 'figure' in a:
        lines.append(show_figure(ctx, wid, handle, a, ctx.scope))
    for t in a.get('tag', []):
        s.tag(ctx.me, wid, t)
    if a.get('tag'):
        lines.append('Tagged: %s.' % ', '.join(a['tag']))
    return '\n'.join(lines), handle


def _caption_alone(a):
    """Refuse --caption without --figure (a source's file given with --file has no caption)."""
    if 'caption' in a and 'figure' not in a:
        if 'file' in a:
            raise Refused("--caption describes a figure given with --figure; a source's file given with --file is kept "
                          'without a caption (the source\'s own text says what it is).')
        raise Refused('--caption describes a figure: give the figure with it, as --figure <path> --caption <text>.')


def show_figure(ctx, wid, handle, a, scope_id):
    """A call's --figure (with its --caption): the image file kept as a figure of `scope_id` and shown under the
    piece `wid`. Returns the answer's line, or None when no figure was given."""
    if 'figure' not in a:
        return None
    fid, fhandle, path = figure_to_show(ctx, a['figure'], a.get('caption'), scope_id)
    ctx.store.link(ctx.me, wid, FIGURE_RELATION, fid)
    return '%s recorded: the figure %s, shown under %s.' % (fhandle, path, handle)


def v_add_question(ctx, a):
    _caption_alone(a)
    data = {'text': a['text']}
    if 'expect' in a:
        data['expect'] = a['expect']
    wid, handle = ctx.store.record(ctx.me, 'question', 'question', _name(a, a['text']), state=QUESTION_OPEN,
                                   scope_id=ctx.scope, data=data)
    lines = ['%s recorded: an open question.' % handle, show_figure(ctx, wid, handle, a, ctx.scope)]
    return '\n'.join(x for x in lines if x), handle


def v_add_note(ctx, a):
    _caption_alone(a)
    kind = a.get('kind', 'note')
    if 'kind' in a:
        ctx.store.define_kind(kind, 'note')
    wid, handle = ctx.store.record(ctx.me, 'note', kind, _name(a, a['body']), state=KEPT, scope_id=ctx.scope,
                                   data={'body': a['body']})
    lines = ['%s recorded: a note of kind %s.' % (handle, kind), show_figure(ctx, wid, handle, a, ctx.scope)]
    return '\n'.join(x for x in lines if x), handle


def v_add_source(ctx, a):
    _caption_alone(a)
    data = {'body': a['body']}
    if 'locator' in a:
        data['locator'] = a['locator']
    wid, handle = ctx.store.record(ctx.me, 'reference', SOURCE_KIND, _name(a, a['body']), state=KEPT,
                                   scope_id=ctx.scope, data=data)
    lines = ['%s recorded: a source.' % handle]
    if 'file' in a:
        fhandle, path, _ = keep_source_file(ctx, ctx.store.piece(wid), a['file'])
        lines.append('%s recorded: the file %s, kept with %s.' % (fhandle, path, handle))
    lines.append(show_figure(ctx, wid, handle, a, ctx.scope))
    return '\n'.join(x for x in lines if x), handle


def v_add_definition(ctx, a):
    _, handle = ctx.store.record(ctx.me, 'reference', 'definition', _name(a, a['body']), state=KEPT, scope_id=ctx.scope,
                                 data={'body': a['body']})
    return '%s recorded: a definition.' % handle, handle


def v_ask(ctx, a):
    s = ctx.store
    given = a.get('option', [])
    if len(given) < 2:
        raise Refused('A decision offers at least two options, and this one has %d: give each as '
                      '--option <text> --cost <what choosing it costs>.' % len(given))
    for n, o in enumerate(given, 1):
        if 'cost' not in o:
            raise Refused('Option %d ("%s") says nothing of its cost: follow it with --cost <what choosing it costs>.'
                          % (n, o['option']))
    options = []
    for o in given:
        option = {'text': o['option'], 'cost': o['cost']}
        if 'changes' in o:
            option['changes'] = [s.resolve(h) for h in re.split(r'[\s,]+', o['changes'].strip()) if h]
        options.append(option)
    data = {'ask': a['ask'], 'options': options}
    if 'recommend' in a:
        if not 1 <= a['recommend'] <= len(options):
            raise Refused('--recommend %d names no option: the options are numbered 1 to %d.' % (a['recommend'], len(options)))
        data['recommended'] = a['recommend']
    _, handle = s.record(ctx.me, 'decision', 'decision', _name(a, a['ask']), state=DECISION_OPEN, scope_id=ctx.scope, data=data)
    return '%s recorded: a decision for the user, with %d options.' % (handle, len(options)), handle


def v_link(ctx, a):
    s = ctx.store
    relation = a['relation']
    if relation not in LINK_RELATIONS:
        other = OTHER_RELATIONS.get(relation)
        raise Refused('`rs-track link` writes only %s%s.' % (', '.join(LINK_RELATIONS), '; ' + other if other else ''))
    s.link(ctx.me, s.resolve(a['from']), relation, s.resolve(a['to']))
    return '%s %s %s: linked.' % (a['from'], relation, a['to']), None


def v_unlink(ctx, a):
    s = ctx.store
    relation = a['relation']
    if relation not in LINK_RELATIONS:
        other = OTHER_UNLINKS.get(relation)
        raise Refused('`rs-track unlink` takes off only what `rs-track link` writes: %s%s.'
                      % (', '.join(LINK_RELATIONS), '; ' + other if other else ''))
    from_id, to_id = s.resolve(a['from']), s.resolve(a['to'])
    if not any(r['direction'] == 'out' and r['relation'] == relation and r['other']['id'] == to_id
               for r in s.relations(from_id)):
        raise Refused('%s is not joined to %s by %s, so nothing was taken off: rs-track show %s lists its relations.'
                      % (a['from'], a['to'], relation, a['from']))
    n = s.unlink(ctx.me, from_id, relation, to_id)
    return '%s %s %s: taken off (version %d).' % (a['from'], relation, a['to'], n), None


def v_tag(ctx, a):
    wid = ctx.store.resolve(a['handle'])
    for t in a['tags']:
        ctx.store.tag(ctx.me, wid, t)
    return '%s tagged: %s.' % (a['handle'], ', '.join(a['tags'])), None


def v_untag(ctx, a):
    s = ctx.store
    wid = s.resolve(a['handle'])
    carried = {r['other']['name'] for r in s.relations(wid) if r['direction'] == 'out' and r['relation'] == 'tagged'}
    missing = [t for t in a['tags'] if t not in carried]
    if missing:
        raise Refused('%s does not carry the tag%s %s, so nothing was taken off: rs-track show %s lists its tags.'
                      % (a['handle'], 's' if len(missing) > 1 else '', ', '.join(missing), a['handle']))
    for t in dict.fromkeys(a['tags']):
        s.untag(ctx.me, wid, t)
    return '%s untagged: %s.' % (a['handle'], ', '.join(dict.fromkeys(a['tags']))), None


SCOPE_OWN_FIELDS = ('charter', 'name')       # a package's and the project's: never amended or restored


def _refuse_scope_fields(p, fields, verb):
    """A package's or the project's charter and name have a verb of their own (or none), so `amend` and `restore`
    never change them."""
    if p['type'] == 'scope' and set(fields) & set(SCOPE_OWN_FIELDS):
        raise Refused('`rs-track %s` does not change the charter or the name of a package or of the project: a '
                      'package\'s charter is changed with rs-track package charter <name> --charter <path>, the '
                      'project\'s description with rs-track project describe --description <path>, and a package '
                      'keeps the name it was added with.' % verb)


FIGURE_OPTIONS = ('figure', 'drop-figure')     # the options of `amend` that change a piece's figures (FIGURE_PIECES)
FINDING_OPTIONS = ('question',)                # the options of `amend` that change a finding only
SOURCE_OPTIONS = ('file',)                     # the options of `amend` that change a source only


def _scope_words(store, scope_id):
    p = store.piece(scope_id)
    return 'the project' if p['kind'] == PROJECT_KIND else 'package %s' % p['name']


def v_amend(ctx, a):
    s = ctx.store
    p = _piece(ctx, a['handle'])
    handle, reason = a['handle'], a['reason']
    _caption_alone(a)
    if 'cost' in a and 'option' not in a:
        raise Refused("--cost is an option's cost: give the option's number with it, as --option <n> --cost <text>.")
    figures = [o for o in FIGURE_OPTIONS if o in a]
    if figures and not shows_figures(p):
        raise Refused('%s is a %s, not a piece that shows figures: --%s changes the figures of %s only.'
                      % (handle, p['kind'] if p['type'] == 'reference' else p['type'], figures[0], FIGURE_PIECES))
    finding = [o for o in FINDING_OPTIONS if o in a]
    if finding and p['type'] != 'finding':
        raise Refused('%s is a %s, not a finding: --%s changes a finding only.' % (handle, p['type'], finding[0]))
    source = [o for o in SOURCE_OPTIONS if o in a]
    if source and not (p['type'] == 'reference' and p['kind'] == SOURCE_KIND):
        raise Refused("%s is a %s, not a source: --%s replaces a source's file only."
                      % (handle, p['kind'] if p['type'] == 'reference' else p['type'], source[0]))
    given = figures + finding + source
    if 'option' in a:
        return _amend_option(ctx, p, a), None
    if 'text' not in a and not given:
        raise WrongWords('`rs-track amend` needs <text>, the new text, unless --figure, --drop-figure, --question or '
                         '--file makes the change.', find_verb(['amend']))
    if 'text' not in a and 'field' in a:
        raise Refused('--field names the field the new text goes into: give the new text with it.')
    lines = []
    if 'text' in a:
        main = s.type_row(p['type'])['main']
        field = a.get('field') or main
        if field is None:
            raise Refused('A %s has no text of its own to amend; give --field name to rename it.' % p['type'])
        _refuse_scope_fields(p, [field], 'amend')
        amendable = _amendable(ctx, p['type'])
        if field not in amendable:
            own = OWN_VERB.get(field)
            if field == 'question' and p['type'] == 'finding':
                own = 'a finding is moved under another question with --question <handle>'
            raise Refused('amend does not change the field %r of a %s%s. amend changes: %s.'
                          % (field, p['type'], ' (%s)' % own if own else '', ', '.join(amendable)))
        n = s.edit(ctx.me, p['id'], field, a['text'], verb=AMENDED, note=reason)
        if field == main:
            rename_with_text(s, ctx.me, p, a['text'], verb=AMENDED, note=reason)
        if p['type'] == 'finding' and field == main:
            append_report_lines(ctx, p['id'], 'had its statement amended')
        if p['type'] == 'check':
            update_mark(s, ctx.me, checked_finding(s, p['id']))     # the mark's reason may come from the check's text
        lines.append('%s amended: %s (version %d).' % (handle, field, n))
    if 'drop-figure' in a:
        fid = s.resolve(a['drop-figure'])
        if not any(r['direction'] == 'out' and r['relation'] == FIGURE_RELATION and r['other']['id'] == fid
                   for r in s.relations(p['id'])):
            raise Refused('%s does not show %s, so no figure was taken off: rs-track show %s lists the figures it '
                          'shows.' % (handle, a['drop-figure'], handle))
        n = s.unlink(ctx.me, p['id'], FIGURE_RELATION, fid, note=reason)
        if p['type'] == 'finding':
            append_report_lines(ctx, p['id'], 'had a figure taken off')
        lines.append('%s: the figure %s taken off; it stays in the record (version %d).' % (handle, a['drop-figure'], n))
    if 'figure' in a:
        fid, fhandle, path = figure_to_show(ctx, a['figure'], a.get('caption'), p['scope_id'], kept=True)
        if any(r['direction'] == 'out' and r['relation'] == FIGURE_RELATION and r['other']['id'] == fid
               for r in s.relations(p['id'])):
            raise Refused('%s shows the figure %s already.' % (handle, fhandle))
        s.link(ctx.me, p['id'], FIGURE_RELATION, fid, note=reason)
        n = s.latest_event()
        if p['type'] == 'finding':
            append_report_lines(ctx, p['id'], 'had a figure added')
        lines.append('%s recorded: the figure %s, shown under %s (version %d).' % (fhandle, path, handle, n) if path
                     else '%s: the figure %s shown again (version %d).' % (handle, fhandle, n))
    if 'question' in a:
        q = s.piece(s.resolve(a['question']))
        if q['type'] != 'question':
            raise Refused('%s is a %s, not a question: --question takes the handle of a question.'
                          % (a['question'], q['type']))
        if q['scope_id'] != p['scope_id']:
            raise Refused('The question %s is in %s and the finding %s in %s: a finding moves only under another '
                          'question of its own package.' % (a['question'], _scope_words(s, q['scope_id']), handle,
                                                             _scope_words(s, p['scope_id'])))
        moved = q['id'] != p['question_id']
        n = s.edit(ctx.me, p['id'], 'question', q['id'], verb=AMENDED, note=reason)
        if moved:
            append_report_lines(ctx, p['id'], 'was moved under another question')
        lines.append('%s moved under the question %s (version %d).' % (handle, a['question'], n) if moved else
                     '%s is under the question %s already; the version is kept (version %d).' % (handle, a['question'], n))
    if 'file' in a:
        fhandle, path, old = keep_source_file(ctx, p, a['file'], note=reason)
        lines.append('%s recorded: the file %s, kept with %s (version %d)%s.'
                     % (fhandle, path, handle, s.latest_event(),
                        '; its earlier file %s was taken off and stays in the record' % old if old else ''))
    return '\n'.join(lines), None


def _amend_option(ctx, p, a):
    """`amend <decision> --option <n>`: the option's new text (the text given), its new cost, or both."""
    s, handle = ctx.store, a['handle']
    if p['type'] != 'decision':
        raise Refused("%s is a %s, not a decision: --option corrects a decision's option." % (handle, p['type']))
    if 'field' in a:
        raise Refused("--option corrects an option of the decision, and --field another field: give them in two calls.")
    options = p['data']['options']
    n = a['option']
    if not 1 <= n <= len(options):
        raise Refused('%d names no option of %s: its options are numbered 1 to %d (rs-track show %s lists them).'
                      % (n, handle, len(options), handle))
    if 'text' not in a and 'cost' not in a:
        raise Refused("--option %d needs what changes: the option's new text, --cost <its new cost>, or both." % n)
    new = [dict(o) for o in options]
    if 'text' in a:
        new[n - 1]['text'] = a['text']
    if 'cost' in a:
        new[n - 1]['cost'] = a['cost']
    v = s.edit(ctx.me, p['id'], 'options', new, verb=AMENDED, note=a['reason'])
    what = ' and '.join(k for k in ('text', 'cost') if k in a)
    return '%s amended: the %s of option %d (version %d).' % (handle, what, n, v)


def withdraw_finding(store, actor_id, finding_id, reason):
    """Withdraw a finding, inside the caller's transaction, by `actor_id` with `reason`, with a dated line in every
    report that includes it. Returns the version's number."""
    n = store.edit(actor_id, finding_id, 'state', FINDING_WITHDRAWN, verb=WITHDRAWN, note=reason)
    report_lines(store, actor_id, finding_id, 'was withdrawn')
    return n


def v_withdraw(ctx, a):
    p = _piece(ctx, a['handle'], 'finding', 'withdraw')
    n = withdraw_finding(ctx.store, ctx.me, p['id'], a['reason'])
    return '%s withdrawn (version %d).' % (a['handle'], n), None


def v_reopen(ctx, a):
    p = _piece_or_package(ctx, a['handle'])
    if p['type'] == 'scope' and p['kind'] == PACKAGE_KIND:
        return _reopen_package(ctx, p, a['reason'])
    ctx.service._check_hold(ctx)
    if p['type'] == 'finding' and p['state'] == FINDING_WITHDRAWN:
        state = FINDING_KEPT
    elif p['type'] == 'question' and p['state'] in (QUESTION_CLOSED, QUESTION_DROPPED):
        state = QUESTION_OPEN
    else:
        raise Refused('%s is a %s that is %s: `rs-track reopen` puts back a withdrawn finding, or reopens a closed or '
                      'dropped question, or a done or closed package.' % (a['handle'], p['type'], p['state']))
    n = ctx.store.edit(ctx.me, p['id'], 'state', state, verb=REOPENED, note=a['reason'])
    if p['type'] == 'finding':
        append_report_lines(ctx, p['id'], 'was put back')
    return '%s reopened: %s (version %d).' % (a['handle'], state, n), None


def _piece_or_package(ctx, word):
    """The piece `reopen` names: by its handle, or a package by its name (a word that is both is the handle)."""
    s = ctx.store
    try:
        return s.piece(s.resolve(word))
    except Refused:
        for p in s.scopes(PACKAGE_KIND):
            if p['name'] == word:
                return p
    raise Refused('%r is neither the handle of a piece of work in this record (a handle looks like w12) nor the name of '
                  'a package: rs-track search finds the pieces, and rs-track package list lists the packages.' % word)


def _reopen_package(ctx, p, reason):
    """A done or closed package is open again, to be taken: by the planning session itself or by the user."""
    _need_planner(ctx, 'reopen <package>')
    if ctx.role == HELPER:
        raise Refused('Only the planning session itself, or the user in the project\'s terminal, reopens a package, and '
                      'this call comes from a helper. Put it in your last message to your session.')
    if ctx.role == SESSION:
        _require_planning(ctx, "(or the user, in the project's terminal) reopens a package")
    if p['state'] == PACKAGE_OPEN:
        raise Refused('Package %s is open already: rs-track package list shows each package\'s state.' % p['name'])
    n = ctx.store.edit(ctx.me, p['id'], 'state', PACKAGE_OPEN, verb=REOPENED, note=reason)
    return ('Package %s is reopened: open (version %d). A session works in it after rs-track take %s.'
            % (p['name'], n, p['name'])), None


def _until_reopened(name):
    """How a done or closed package is worked in again, for the sentences that say it is not taken meanwhile."""
    return ('until it is reopened, when the user says so, with rs-track reopen %s --reason <why> (the planning session '
            'runs it, or the user in the project\'s terminal)' % name)


def v_close(ctx, a):
    p = _piece(ctx, a['handle'], 'question', 'close')
    state = QUESTION_DROPPED if a.get('dropped') else QUESTION_CLOSED
    n = ctx.store.edit(ctx.me, p['id'], 'state', state, verb=CLOSED, note=a['reason'])
    return '%s %s (version %d).' % (a['handle'], state, n), None


def v_raise(ctx, a):
    s = ctx.store
    p = _piece(ctx, a['handle'], 'finding', 'raise')
    if 'rerun' in a:
        s.edit(ctx.me, p['id'], 'rerun', a['rerun'], verb=RERUN_GIVEN)
    elif not p['data'].get('rerun'):
        raise Refused('A finding is raised with the command that re-runs it: '
                      'rs-track raise %s --rerun <the command that produces it again>.' % a['handle'])
    n = s.edit(ctx.me, p['id'], 'level', MAJOR, verb=RAISED)
    record = ctx.service.record
    on = (session_switches(record, s.worker(ctx.session['id']))[CHECKS_SWITCH][0] if ctx.session
          else 'on' if project_checks_on(record) else 'off') == 'on'
    started = ''
    if on:
        # The checks' rows, their links and their runs' rows in this transaction; they are started after it.
        ctx.after.append(ctx.service.checker.raised(ctx, p['id']))
        update_mark(s, ctx.me, p['id'], report=False)
        started = ' Its checks started: %s; rs-track news tells their outcome.' % ', '.join(c.kind for c in checks.CHECKS)
    append_report_lines(ctx, p['id'], 'was raised to major')
    return '%s raised: major (version %d).%s' % (a['handle'], n, started), None


def v_lower(ctx, a):
    p = _piece(ctx, a['handle'], 'finding', 'lower')
    n = ctx.store.edit(ctx.me, p['id'], 'level', MINOR, verb=LOWERED, note=a.get('reason', ''))
    append_report_lines(ctx, p['id'], 'was lowered to minor')
    return '%s lowered: minor (version %d).' % (a['handle'], n), None


def v_answer(ctx, a):
    s = ctx.store
    p = _piece(ctx, a['handle'], 'decision', 'answer')
    count = len(p['data']['options'])
    for n in a['options']:
        if not 1 <= n <= count:
            raise Refused('%d names no option of %s: its options are numbered 1 to %d (rs-track show %s lists them).'
                          % (n, a['handle'], count, a['handle']))
    about = OBJECTION_FIELD in p['data']
    if about and len(a['options']) != 1:
        raise Refused('%s asks what to do about a referee\'s objection, and the choice is carried out, so exactly one '
                      'option is chosen on it, and %d were given: give the number of one option.'
                      % (a['handle'], len(a['options'])))
    note = a.get('note', '')
    # The session that asked, or the latest that continues it. An answer by anyone else is done for that session: its
    # events name it as their session, so they show in its "what others changed" wherever it works now (as a check's
    # outcome does for the session that raised the finding), and it is woken once the answer is kept.
    chain = asker_chain(s, p['id'])
    asker = s.worker(chain[-1]) if chain and (ctx.session is None or ctx.session['id'] not in chain) else None
    for_session = asker['id'] if asker else None
    s.edit(ctx.me, p['id'], 'chosen', a['options'], verb=ANSWERED, note=note, session_id=for_session)
    n = s.edit(ctx.me, p['id'], 'state', DECISION_ANSWERED, verb=ANSWERED, note=note, session_id=for_session)
    done = ' ' + carry_out(ctx, p, a['options'][0]) if about else ''
    if asker:
        latest = s.latest_event()
        ctx.after.append(lambda: ctx.service.wake(asker, latest))
    return '%s answered: option %s (version %d).%s' % (a['handle'], ', '.join(map(str, a['options'])), n, done), None


def carry_out(ctx, decision, n):
    """Carry out option `n` of a decision on a referee's objection, inside the answer's transaction, by the caller,
    while the objection is still the finding's (`objection_gone`; otherwise nothing is done). Keep: the finding is
    recorded as kept over that referee's check (a version of its `kept_over`), and its mark is worked out again. Take
    a claim: the statement is replaced with it as a confirmed claim is (`Checker.replace_statement`), the checks
    recorded again by and launched by the worker row that launched the referee's run, with the `runtime` in that run's
    data, and started once the transaction is kept. Withdraw: as `withdraw` does. Leave: nothing more. Returns one
    sentence that says what was carried out."""
    s = ctx.store
    d = decision['data']
    f = s.piece(d[OBJECTION_FINDING])
    why = objection_gone(s, f, d[OBJECTION_FIELD])
    if why is not None:
        return 'Nothing was changed, because %s.' % why
    option = d['options'][n - 1]
    does = option.get('does')
    if does == KEEP:
        kept = list(dict.fromkeys(f['data'].get(KEPT_OVER, []) + [d[OBJECTION_FIELD]]))
        s.edit(ctx.me, f['id'], KEPT_OVER, kept, verb=KEPT_VERB, note=CHOSEN_KEEP)
        update_mark(s, ctx.me, f['id'])
        return 'The finding "%s" is kept as it reads: its mark is now %s.' % (f['name'], finding_mark(s, f['id'])[0])
    if does == TAKE and option.get('claim'):
        run = next(iter(s.runs(checks.RUN_KINDS, check=d[OBJECTION_FIELD])), None)
        if run is None:
            raise Refused("The referee's reading this decision is about has no run in the record, so the checks of the "
                          'chosen claim cannot be launched as the earlier ones were, and nothing was recorded.')
        ctx.after.append(ctx.service.checker.replace_statement(ctx.me, f, option['claim'], CHOSEN_CLAIM,
                                                               run['parent_id'], run['data'].get('runtime')))
        return ('The statement of the finding "%s" was replaced with the chosen claim, and its checks started again.'
                % f['name'])
    if does == WITHDRAW:
        withdraw_finding(s, ctx.me, f['id'], CHOSEN_WITHDRAW)
        return 'The finding "%s" was withdrawn.' % f['name']
    if does == LEAVE:
        return 'Nothing more was done: the finding "%s" stays objected, to be repaired.' % f['name']
    raise Refused('Option %d of this decision does not say what choosing it does (%s), so the choice cannot be carried '
                  'out and nothing was recorded.' % (n, ', '.join(OBJECTION_DOES)))


def asker_chain(store, decision_id):
    """The session that asked a decision (the session of its recording) and the sessions that continue it, oldest
    first: each later row names the one before as the session it continues (`continues_id`, the same agent process
    under a new session id), the latest started when several do. Empty for a decision no session recorded."""
    recorded = store.events('recorded', work_id=decision_id)
    if not recorded or recorded[0]['session_id'] is None:
        return []
    return session_chain(store, recorded[0]['session_id'])


def session_chain(store, session_id):
    """A session and the sessions that continue it, oldest first: each later row names the one before as the session
    it continues (`continues_id`, the same agent process under a new session id), the latest started when several
    do. What is done for a session is done for the last of them: it is the one that is told and woken."""
    chain, sessions = [session_id], [w for w in store.tracked_workers() if w['mode'] == 'session']
    while True:
        later = [w['id'] for w in sessions if w['continues_id'] == chain[-1] and w['id'] not in chain]
        if not later:
            return chain
        chain.append(later[-1])


SEARCH_FILTERS = ('type', 'kind', 'state', 'level', 'tag', 'question')


def _summary_line(r):
    level = ', %s' % r['level'] if r['level'] else ''
    line = '%s %s "%s" (%s%s) in %s' % (r['handle'], r['type'], r['name'], r['state'], level, r['scope_name'] or 'no package')
    if r['question_id']:
        line += ', question %s "%s"' % (r['question_handle'], r['question_name'])
    return line


def v_search(ctx, a):
    s = ctx.store
    filters = {k: a[k] for k in SEARCH_FILTERS if k in a}
    if 'question' in filters:
        filters['question'] = s.resolve(filters['question'])
    rows = s.search(a.get('words', []), **filters)
    if not filters and not a.get('all'):
        rows = [r for r in rows if r['type'] in ('report', 'question') or (r['type'] == 'finding' and r['level'] == MAJOR)]
    if not rows:
        return 'Nothing found.', None
    return '\n'.join(_summary_line(r) for r in rows), None


# The fields that hold ids of pieces: shown as their handles.
PIECE_FIELDS = {('finding', KEPT_OVER), ('decision', OBJECTION_FINDING), ('decision', OBJECTION_FIELD)}


def _value(s, p, field, value):
    if (p['type'], field) in PIECE_FIELDS:
        return ' '.join(s.handle(w) for w in (value if isinstance(value, list) else [value]))
    if p['type'] == 'decision' and field == 'options':
        out = []
        for n, o in enumerate(value, 1):
            changes = ' '.join(s.handle(w) for w in o.get('changes', []))
            out.append('\n  %d. %s (cost: %s%s)' % (n, o['text'], o['cost'], '; changes: ' + changes if changes else ''))
        return ''.join(out)
    if isinstance(value, list):
        return ''.join('\n  ' + (v if isinstance(v, str) else json.dumps(v)) for v in value)
    return value if isinstance(value, str) else json.dumps(value)


def _link_words(e):
    if e['verb'] in (TAGGED, UNTAGGED):
        return '%s "%s"' % (e['other_handle'], e['other_name'])
    return '%s %s "%s"' % (e['field'], e['other_handle'], e['other_name'])


def _version(v):
    return 'none' if v is None else (v if isinstance(v, str) else json.dumps(v))


def v_show(ctx, a):
    s = ctx.store
    p = _piece(ctx, a['handle'])
    level = ', ' + p['level'] if p['level'] else ''
    lines = ['%s %s "%s" (%s%s), kind %s' % (p['handle'], p['type'], p['name'], p['state'], level, p['kind'])]
    if p['scope_id']:
        lines.append('package: %s "%s"' % (s.handle(p['scope_id']), p['scope_name']))
    if p['question_id']:
        lines.append('question: %s "%s"' % (p['question_handle'], p['question_name']))
    lines.append('recorded by %s at %s' % (actor_words(s, p['made_by']), p['made_at']))
    finding = p['type'] == 'finding'
    for field, value in p['data'].items():
        if finding and field in MARK_FIELDS:
            continue            # shown once, below, as the checks give it now
        lines.append('%s: %s' % (field, _value(s, p, field, value)))
    if finding:
        mark, reason = finding_mark(s, p['id'])
        lines.append('%s: %s' % (MARK_FIELDS[0], mark))
        lines.append('%s: %s' % (MARK_FIELDS[1], reason))
    lines += page_lines(s, p)
    relations = s.relations(p['id'])
    if relations:
        lines.append('relations:')
        for r in relations:
            o = r['other']
            lines.append('  %s %s %s "%s"' % (r['reads'], o['handle'], o['type'], o['name']))
    lines.append('history (each version with its number; rs-track restore %s --version <number>):' % p['handle'])
    for e in s.history(p['id']):
        line = '  %d %s %s by %s' % (e['number'], e['at'], e['verb'], actor_words(s, e['actor_id']))
        if e['verb'] in LINK_VERBS:
            line += ': ' + _link_words(e)
        elif e['field'] == 'question':
            line += ': question from %s to %s' % tuple(s.handle(q) if q else 'none' for q in (e['before'], e['after']))
        elif (p['type'], e['field']) in PIECE_FIELDS:
            line += ': %s from %s to %s' % ((e['field'],) + tuple(_value(s, p, e['field'], v) if v else 'none'
                                                                  for v in (e['before'], e['after'])))
        elif e['field'] == PAGE:
            # A page is long: its version is named here, its text is `page` above (the current one).
            line += ': a new version of its page' + (' from report %s' % e['other_handle'] if e['other_handle'] else '')
        elif e['field'] == PAGE_PROBLEMS:
            line += ': what its page lacks, %s' % ('%d point%s' % (len(e['after']), '' if len(e['after']) == 1 else 's')
                                                   if e['after'] else 'nothing')
        elif e['field']:
            line += ': %s from %s to %s' % (e['field'], _version(e['before']), _version(e['after']))
        if e['note']:
            line += ' (%s)' % e['note']
        lines.append(line)
    return '\n'.join(lines), None


def v_restore(ctx, a):
    s = ctx.store
    p = _piece(ctx, a['handle'])
    n = a['version']
    history = s.history(p['id'])
    version = next((e for e in history if e['number'] == n), None)
    if version is None or version['verb'] in LINK_VERBS:
        raise Refused('%d is not a version of %s: rs-track show %s lists its versions with their numbers.'
                      % (n, a['handle'], a['handle']))
    amendable = _amendable(ctx, p['type']) + list(RESTORE_ALSO.get(p['type'], ()))
    if version['verb'] == 'recorded':
        targets = {}
        for e in history:
            if e['number'] > n and e['verb'] not in LINK_VERBS and e['field'] in amendable and e['field'] not in targets:
                targets[e['field']] = e['before']
    elif version['field'] not in amendable:
        raise Refused('Version %d changed %r, which restore does not put back: restore puts back only what amend can '
                      'change (%s).' % (n, version['field'], ', '.join(amendable)))
    else:
        targets = {version['field']: version['after']}
    if not targets:
        return 'Nothing of %s was changed since version %d: nothing to put back.' % (a['handle'], n), None
    _refuse_scope_fields(p, targets, 'restore')
    if 'page' in targets:
        # A page goes back with what it lacked then (written just before each version of the page, when it changed).
        lacked = [e for e in history if e['field'] == 'page_problems' and e['number'] <= n]
        then = lacked[-1]['after'] if lacked else None
        if p['data'].get('page_problems') != then:
            targets = dict({'page_problems': then}, **targets)
    for field, value in targets.items():
        last = s.edit(ctx.me, p['id'], field, value, verb=RESTORED, note='back to version %d' % n)
    main = s.type_row(p['type'])['main']
    if version['verb'] != 'recorded' and main in targets:       # back to `recorded`, the name is put back as it was
        rename_with_text(s, ctx.me, p, targets[main], verb=RESTORED, note='back to version %d' % n)
    if p['type'] == 'finding' and s.type_row('finding')['main'] in targets:
        append_report_lines(ctx, p['id'], 'had its statement restored')
    if p['type'] == 'finding' and targets.get('question', p['question_id']) != p['question_id']:
        append_report_lines(ctx, p['id'], 'was moved back under an earlier question')
    if p['type'] == 'check':
        update_mark(s, ctx.me, checked_finding(s, p['id']))     # the mark's reason may come from the check's text
    return '%s restored to version %d: %s (version %d).' % (a['handle'], n, ', '.join(targets), last), None


def v_news(ctx, a):
    # The text is what others changed since the caller's last call, which the call adds after the verb (`Service.call`).
    return '', None


def v_backup(ctx, a):
    return ('Backup written: %s\nEarned skills are files beside the record (%s) and are not in this copy.'
            % (ctx.store.backup(), skills.skills_root(ctx.store.data_dir))), None


RESTART_TEXT = 'The tracking service is restarting; the same record is served again in a moment.'


def v_restart(ctx, a):
    # The service ends as it ends on SIGTERM: this answer and every other call in progress are written first,
    # then the store is closed; the loop that runs the service starts it again.
    ctx.restart()
    return RESTART_TEXT, None


def v_help(ctx, a):
    words = a.get('verb', [])
    if not words:
        return full_help(), None
    verb = find_verb(words)
    if verb is None or len(verb.name.split()) != len(words):
        # One word that begins verbs of two words (add, package, job, skill): those verbs, each with its line.
        begun = [v for v in VERBS if len(words) == 1 and v.name.split()[0] == words[0] and v.name != words[0]]
        if not begun:
            raise WrongWords('There is no verb "%s".' % ' '.join(words))
        width = max(len(v.name) for v in begun)
        return '\n'.join(['The verbs that begin with "%s":' % words[0]]
                         + ['  %-*s  %s' % (width, v.name, v.help) for v in begun]
                         + ['Ask for one by its full name: rs-track help %s.' % begun[0].name]), None
    return verb_help(verb), None


# ------------------------------------------------------------------ what a session holds: the verbs

def _need_planner(ctx, verb):
    if not planner_on(ctx.service.record):
        raise Refused('`rs-track %s` is for a project that works in packages, and this project\'s planner is off: there '
                      'are no packages, and a session holds the project itself (rs-track take, without a name). The '
                      'user turns the planner on in the project\'s settings.' % verb)


def _valid_name(name):
    if not PACKAGE_NAME.fullmatch(name):
        raise Refused('%r is not a package name: letters, digits, - and _, a letter or digit first (station-gaps). '
                      'rs-track package list lists the packages.' % name)
    return name


def _package(ctx, name):
    for p in ctx.store.scopes(PACKAGE_KIND):
        if p['name'] == _valid_name(name):
            return p
    raise Refused('There is no package %s: rs-track package list lists the packages.' % name)


def holder(store, work_id):
    """The session row that holds a piece (its `data` a dict), or None."""
    return next((h for h in store.holders() if h['holds_id'] == work_id), None)


def is_planning(store, session):
    return bool(session) and session['holds_id'] == store.project() and session['kind'] == PLANNING_KIND


def held_words(store, session):
    """What a session holds, in words: 'package X', 'the project', or None."""
    if not session or not session['holds_id']:
        return None
    p = store.piece(session['holds_id'])
    return 'the project' if p['kind'] == PROJECT_KIND else 'package %s' % p['name']


def _require_planning(ctx, what):
    if not is_planning(ctx.store, ctx.session):
        now_ = held_words(ctx.store, ctx.session)
        raise Refused('Only the planning session %s, and this session %s. The planning session is the one that took '
                      'the project with rs-track plan.' % (what, 'holds %s' % now_ if now_ else 'holds nothing'))


def _minute(stamp):
    """A time of the record as a person reads it, to the minute (UTC): 2026-01-31 12:00."""
    return stamp[:16].replace('T', ' ')


def _runtime_words(row):
    """A session by its runtime and the id its runtime gave it: 'claude session <id>'; a session the import made from
    its chat by its runtime and that chat's id ('claude session <id>, imported from <project>'); another session the
    import recorded, which no id names, by its kind, its dates and the project it was imported from ('work session of
    2026-01-31 12:00 to 2026-01-31 15:30 UTC, imported from <project>'); a row no runtime runs by who it is: the user,
    the import's own row as 'the import from <project>', a check's run by its name."""
    d = row['data'] if isinstance(row['data'], dict) else json.loads(row['data'])
    if d.get('imported') is not None and d.get('source_id') is not None and row['runtime']:
        return '%s session %s, imported from %s' % (row['runtime'], d['source_id'], d['imported'])
    if d.get('imported') is not None:
        span = _minute(row['started_at']) + (' to %s' % _minute(row['ended_at']) if row['ended_at'] else '')
        return '%s of %s UTC, imported from %s' % (row['kind'], span, d['imported'])
    if row['runtime'] is None or row['mode'] == 'job':
        if row['mode'] == 'researcher':
            return 'the user'
        if row['kind'] == IMPORTER_KIND:
            return 'the import from %s' % d['source']
        return row['name']
    return '%s session %s' % (row['runtime'], row['runtime_id'])


def _session_words(row):
    return '%s (%s %s)' % (row['name'], row['runtime'], row['runtime_id'])


def take(store, session, target, kind, agent, no_agent):
    """Give `session` the hold of the piece `target`, as a session of `kind`, with its `took` event; returns the
    session's row. Refused while it holds something else, when its agent process cannot be told, or when another
    live session holds the piece. A holder whose process ended holds nothing any more: its row is cleared first,
    and when it was this same agent process under an earlier session id, this session continues it."""
    if session['holds_id'] == target:
        return session
    words = held_words(store, store.worker(session['id']))
    if words:
        raise Refused('This session holds %s: give it back first with rs-track release, then take another.' % words)
    if agent is None:
        raise Refused(no_agent)
    h = holder(store, target)
    continues = None
    if h is not None and h['id'] != session['id']:
        if alive(h) and not same_agent(h, agent):
            what = held_words(store, h)
            raise Refused('%s is held by another live session, %s, and one session holds it at a time. %s'
                          % (what[0].upper() + what[1:], _session_words(h),
                             'Ask the user to end that session first, or take another package (rs-track package list '
                             'lists them).' if what.startswith('package') else
                             'It records once that session gives the project back (rs-track release) or ends.'))
        continues = h['id'] if same_agent(h, agent) else None
        store.set_hold(h['id'], None)
    piece = store.piece(target)
    row = store.set_hold(session['id'], target, kind=kind, name=piece['name'], continues_id=continues)
    store.add_event(session['id'], TOOK, target)
    return row


def give_back(store, session):
    """Clear what a session holds; returns it in words, or None when it held nothing. The one place a hold ends:
    `release` (after `release_refusal`) and a session's end."""
    words = held_words(store, session)
    if words:
        store.set_hold(session['id'], None)
    return words


def _last(events):
    return events[-1]['number'] if events else 0


def continued_chain(store, session_id, scope_id):
    """The session and the earlier rows it continues in a package (or the project), newest first, and the number of
    the chain's first `took` event there: a row is in the chain as long as each took it once and the one it
    continues held it last (the same agent process under a new session id took the hold over without a release)."""
    chain, took = [session_id], _last(store.events(TOOK, session_id=session_id, work_id=scope_id))
    row = store.worker(session_id)
    while row['continues_id'] and row['continues_id'] not in chain and len(store.events(TOOK, session_id=row['id'], work_id=scope_id)) == 1:
        earlier = store.events(TOOK, session_id=row['continues_id'])
        if not earlier or earlier[-1]['work_id'] != scope_id:
            break
        chain.append(row['continues_id'])
        took = earlier[-1]['number']
        row = store.worker(row['continues_id'])
    return chain, took


def unreported_raises(store, session_id, scope_id):
    """The `raised` events of a session on findings in a package (or the project) that its report there does not
    cover: those after its latest `took` event there and after its latest `reported` event there, compared by event
    number. A finding the user raised is no session's, so it never counts.

    A session that continues an earlier one (the same agent process under a new session id, its row's
    `continues_id`) took the hold over from it without a release: the earlier row's raises and reports there count as
    this session's, along the chain of continued rows, as long as each took it once and the one it continues held it
    last (`continued_chain`)."""
    chain, took = continued_chain(store, session_id, scope_id)
    reported = max(_last(store.events(REPORTED, session_id=sid, scope_id=scope_id, type='report')) for sid in chain)
    raised = [e for sid in chain for e in store.events(RAISED, session_id=sid, scope_id=scope_id, type='finding',
                                                       after=max(took, reported))]
    return sorted(raised, key=lambda e: e['number'])


def _findings_words(events):
    """The findings of some events, each once, as handles with their names."""
    seen = {}
    for e in events:
        seen.setdefault(e['handle'], e['name'])
    return ', '.join('%s "%s"' % (h, n) for h, n in seen.items())


def release_refusal(ctx):
    """The sentence that refuses `rs-track release` for the caller's session now, or None when it may give back what
    it holds: refused while the session has raised findings there since it took it and has no report there, or its
    latest report there is older than the latest of them. There is no way to force it. A session's end gives the
    hold back without asking here."""
    s, sid, scope = ctx.store, ctx.session['id'], ctx.session['holds_id']
    raised = unreported_raises(s, sid, scope)
    if not raised:
        return None
    chain, _ = continued_chain(s, sid, scope)       # the rows it continues wrote its reports as well
    reported = sorted((e for c in chain for e in s.events(REPORTED, session_id=c, scope_id=scope, type='report')),
                      key=lambda e: e['number'])
    missing = ('has written no report there' if not reported else
               'its report there, %s, was last written before %s' % (reported[-1]['handle'],
                                                                     'it' if len(raised) == 1 else 'them'))
    return ('This session raised %s in %s since it took it, and %s. A session gives back what it holds only with a '
            'report of what it raised, and the release cannot be forced. Write the report: rs-track report --headline '
            '<text> --context <text> [--unsure <text>] [--body <file>]. Its major findings become its bullets. Then '
            'run rs-track release again.' % (_findings_words(raised), held_words(s, ctx.session), missing))


def _own_report(store, session_id, scope_id):
    """The report a session wrote in a package (or the project), or None."""
    mine = store.events('recorded', session_id=session_id, scope_id=scope_id, type='report')
    return store.piece(mine[-1]['work_id']) if mine else None


def _report_body(ctx, given):
    """The text of the Markdown file --body names (a relative path is read from the caller's folder)."""
    path, content = _skill_source(ctx, given, "The report's body", '--body')
    try:
        return content.decode('utf-8')
    except UnicodeDecodeError:
        raise Refused("The report's body %s is not UTF-8 text: give the path of a Markdown file, as --body <path>."
                      % path) from None


def _bullet_findings(ctx, a, scope):
    """The findings --add and --drop name, as pieces, checked: each a finding in what the session holds, none given
    to both. Returns (to add, to drop)."""
    s, out = ctx.store, {}
    for option in ('add', 'drop'):
        out[option] = []
        for h in dict.fromkeys(a.get(option, [])):
            f = _piece(ctx, h, 'finding', 'report --%s' % option)
            if f['scope_id'] != scope:
                raise Refused('%s is a finding of %s, and this report is of %s: --%s takes a finding of what the '
                              'session holds.' % (h, _scope_words(s, f['scope_id']), _scope_words(s, scope), option))
            out[option].append(f)
    both = {f['id'] for f in out['add']} & {f['id'] for f in out['drop']}
    if both:
        raise Refused('%s is given to both --add and --drop: give each finding to one of them.'
                      % ', '.join(f['handle'] for f in out['add'] if f['id'] in both))
    return out['add'], out['drop']


def v_report(ctx, a):
    s, sid, scope = ctx.store, ctx.session['id'], ctx.scope
    where = held_words(s, ctx.session)
    _caption_alone(a)
    to_add, to_drop = _bullet_findings(ctx, a, scope)
    given = {f: a[f] for f in REPORT_FIELDS if f in a}
    mine = _own_report(s, sid, scope)
    if mine is None:
        # A first report takes what it leaves out from the current report of what the session holds; never its body.
        found = current_report(s, scope)
        carried = [f for f in REPORT_FIELDS if f not in given and found and f in found[0]['data']]
        data = dict(given, **{f: found[0]['data'][f] for f in carried})
        lacking = [f for f in ('headline', 'context') if not data.get(f, '').strip()]
        if lacking:
            raise Refused('A first report in %s needs %s, and %s: rs-track report --headline <text> --context <text> '
                          '[--unsure <text>] [--body <file>].' % (where, ' and '.join('--%s <text>' % f for f in lacking),
                                                  'there is no current report here to carry it over from' if not found
                                                  else 'the current report here has none to carry over'))
        if 'body' in a:
            data[REPORT_BODY] = _report_body(ctx, a['body'])
        rid, handle = s.record(ctx.me, 'report', 'report', data['headline'].split('\n')[0], state=KEPT,
                               scope_id=scope, data=data)
        done = 'written' + (' (%s carried over from %s)' % (' and '.join(carried), found[0]['handle']) if carried else '')
    else:
        rid, handle = mine['id'], mine['handle']
        if 'body' in a:
            given[REPORT_BODY] = _report_body(ctx, a['body'])
        changed = [f for f, v in given.items() if mine['data'].get(f) != v]
        for f in changed:
            s.edit(ctx.me, rid, f, given[f], verb=AMENDED, note='by rs-track report')
            if f == 'headline':
                rename_with_text(s, ctx.me, mine, given[f], verb=AMENDED, note='by rs-track report')
        done = 'written again (%s)' % ('changed: ' + ' and '.join(changed) if changed else 'no field changed')
    # The bullets: every major finding here that is not withdrawn, after the ones the report has; then the minor
    # findings --add puts in and the bullets --drop takes off (a major finding is never taken off).
    links = [r for r in s.relations(rid) if r['direction'] == 'out' and r['relation'] == 'includes']
    linked = {r['other']['id'] for r in links}
    position = max([r['position'] or 0 for r in links] or [0])
    new = []
    for f in s.search(type='finding', level=MAJOR, scope=scope):
        if f['state'] != FINDING_WITHDRAWN and f['id'] not in linked:
            position += 1
            s.link(ctx.me, rid, 'includes', f['id'], position=position)
            linked.add(f['id'])
            new.append(f['handle'])
    added, already, dropped = [], [], []
    for f in to_add:
        if f['level'] == MAJOR:
            already.append(f['handle'])     # a major finding is a bullet by itself
            continue
        if f['state'] == FINDING_WITHDRAWN:
            raise Refused('%s is withdrawn, so it is not put in the report: rs-track reopen %s --reason <why> puts it '
                          'back first.' % (f['handle'], f['handle']))
        if f['id'] in linked:
            raise Refused('%s is a bullet of %s already.' % (f['handle'], handle))
        position += 1
        s.link(ctx.me, rid, 'includes', f['id'], position=position)
        linked.add(f['id'])
        added.append(f['handle'])
    for f in to_drop:
        if f['id'] not in linked:
            raise Refused('%s is not a bullet of %s, so nothing was taken off: rs-track show %s lists its bullets.'
                          % (f['handle'], handle, handle))
        if f['level'] == MAJOR:
            raise Refused('%s is a major finding, and a report lists every major finding: lower it first with '
                          'rs-track lower %s, then take it off with rs-track report --drop %s.'
                          % (f['handle'], f['handle'], f['handle']))
        s.unlink(ctx.me, rid, 'includes', f['id'])
        linked.discard(f['id'])
        dropped.append(f['handle'])
    figure = show_figure(ctx, rid, handle, a, scope)
    s.add_event(ctx.me, REPORTED, rid)
    # The editor's run for it, started once this transaction is kept (or waiting for the one that runs there).
    start, editing = ctx.service.editor.reported(ctx, rid)
    if start is not None:
        ctx.after.append(start)
    count = len(linked)
    bullets = ('It has no bullets.' if not count else
               'It has %d bullet%s%s.' % (count, '' if count == 1 else 's',
                                          '; new: %s' % ', '.join(new) if new else
                                          '' if added or dropped else '; none is new'))
    chosen = ''.join([
        ' Put in: %s.' % ', '.join(added) if added else '',
        ' Taken off: %s (kept in the report\'s history).' % ', '.join(dropped) if dropped else '',
        ' Major, so a bullet by itself already: %s.' % ', '.join(already) if already else ''])
    return ('%s %s: this session\'s report in %s. %s%s It is now the current report of %s. %s%s'
            % (handle, done, where, bullets, chosen, where, editing, '\n' + figure if figure else '')), handle


def v_plan(ctx, a):
    _need_planner(ctx, 'plan')
    take(ctx.store, ctx.session, ctx.store.project(), PLANNING_KIND, ctx.agent, ctx.no_agent)
    return ('This session plans: it holds the project. Define the task with the user, record the project\'s description '
            'with rs-track project describe, and write the packages and their charters with rs-track package add, '
            'package charter, package done and package close. rs-track start '
            'prints what it works with; rs-track release gives the project back.'), None


def v_take(ctx, a):
    s = ctx.store
    on = planner_on(ctx.service.record)
    if 'package' in a:
        if not on:
            _need_planner(ctx, 'take <package>')
        p = _package(ctx, a['package'])
        if p['state'] != PACKAGE_OPEN:
            raise Refused('Package %s is %s: it is kept as history and is not taken again %s. rs-track package list '
                          'lists the open ones.' % (p['name'], p['state'], _until_reopened(p['name'])))
        take(s, ctx.session, p['id'], SESSION_KIND, ctx.agent, ctx.no_agent)
        return ('This session works in package %s: what it and its helpers record goes into it. Work only inside its '
                'charter, and bring an idea outside it to the user as a suggestion. rs-track start prints what it works '
                'with; rs-track release gives it back.' % p['name']), None
    if on:
        raise Refused('This project works in packages: name the one to take, rs-track take <package> (rs-track package '
                      'list lists them); the planning session takes the project with rs-track plan.')
    take(s, ctx.session, s.project(), SESSION_KIND, ctx.agent, ctx.no_agent)
    return ('This session holds the project: what it and its helpers record goes into it, one session at a time. '
            'rs-track release gives it back.'), None


def v_release(ctx, a):
    if not ctx.session['holds_id']:
        return 'This session holds nothing.', None
    held = ctx.store.piece(ctx.session['holds_id'])
    if held['kind'] == PACKAGE_KIND and held['state'] in (PACKAGE_CLOSED, PACKAGE_DONE):
        # A closed package takes no report, and a done one is history: what it holds is given back without the rule.
        return ('This session gave %s back. The package was %s, so no report was asked.'
                % (give_back(ctx.store, ctx.session), held['state'])), None
    refusal = release_refusal(ctx)
    if refusal:
        raise Refused(refusal)
    return 'This session gave %s back.' % give_back(ctx.store, ctx.session), None


def v_start(ctx, a):
    # The text for what the session holds now: what it holds is decided at its start (or its first call when no
    # start arrived), never here.
    session = ctx.store.worker(ctx.session['id'])
    _line, text = StartText(ctx.service, session, planner_on(ctx.service.record),
                            parse_role(ctx.env.get(ROLE_VARIABLE)), None).make()
    return text, None


def v_switch(ctx, a):
    given = {k: a[k] for k in SESSION_SWITCHES if k in a}
    for k, v in given.items():
        if v not in SESSION_SWITCHES[k]:
            raise Refused('--%s takes %s, not %r.' % (k, ' or '.join(SESSION_SWITCHES[k]), v))
    record, session = ctx.service.record, ctx.store.worker(ctx.session['id'])
    sw = session_switches(record, session)      # a record it cannot read refuses before any write
    if not given:
        return 'This session works with %s.' % switch_words(sw), None
    mine = dict((json.loads(session['data']).get(SESSION_SWITCHES_KEY) or {}), **given)
    session = ctx.store.update_worker(session['id'], data={SESSION_SWITCHES_KEY: mine})
    return ('This session now works with %s. The switch lasts for this session only; new sessions start with the '
            'project\'s settings.' % switch_words(session_switches(record, session))), None


def _draft_file(ctx, path, what, option):
    """The text of a file a verb records (`what`: 'The charter draft'; `option`: the option that names it), read
    from the caller's folder when the path is relative."""
    p = Path(path)
    if not p.is_absolute():
        if not ctx.cwd:
            raise Refused('%s %s is a relative path and this call names no folder to read it from: give its full path, '
                          'as --%s <path>.' % (what, p, option))
        p = Path(ctx.cwd) / p
    try:
        return p, read_regular(p).decode('utf-8')
    except (OSError, ValueError) as e:
        raise Refused('%s %s could not be read (%s): give the path of a text file, as --%s <path>.'
                      % (what, p, e.strerror if isinstance(e, OSError) else e, option)) from None


def _charter_draft(ctx, path):
    """The text of a charter draft file and its checked sections."""
    p, text = _draft_file(ctx, path, 'The charter draft', 'charter')
    try:
        return text, charter_sections(text, 'The charter draft %s' % p)
    except Refused as e:
        raise Refused(e.sentence + ' Fix the draft, then run the same rs-track call again.') from None


def project_description(store):
    """The project's description as recorded (`rs-track project describe`), or '' when it has none."""
    return (store.piece(store.project())['data'].get('charter') or '').strip()


def _refuse_unless_project(ctx, what):
    """The refusal of a verb only the session that holds the project runs (`what`: what it does), for any other
    session: what this session holds, who holds the project, and what to do."""
    s = ctx.store
    if ctx.session['holds_id'] == s.project():
        return
    mine = held_words(s, ctx.session)
    mine = 'holds %s' % mine if mine else 'holds nothing'
    h = holder(s, s.project())
    other = h is not None and h['id'] != ctx.session['id'] and alive(h)
    if planner_on(ctx.service.record):
        raise Refused('Only the session that holds the project %s: in this project, which works in packages, that is '
                      'the planning session. This session %s. %s' % (what, mine, (
                          'The planning session now is %s: bring what you would change to the user, who changes it '
                          'there.' % _session_words(h)) if other else (
                          'When the user asks this session to plan, %srun rs-track plan, then this call again; otherwise '
                          'bring what you would change to the user.' % (
                              'give the package back (rs-track release), ' if ctx.session['holds_id'] else ''))))
    raise Refused('Only the session that holds the project %s, and this session %s. %s' % (what, mine, (
        'Another live session, %s, holds the project: bring what you would change to the user, who changes it there, '
        'or take the project once that session gives it back or ends (rs-track take).' % _session_words(h)) if other
        else 'Take the project with rs-track take, then run this call again.'))


def v_project_describe(ctx, a):
    _refuse_unless_project(ctx, "records the project's description")
    path, text = _draft_file(ctx, a['description'], 'The description file', 'description')
    text = text.strip()
    if not text:
        raise Refused('The description file %s is empty: write in it, in a few sentences, what the project studies, the '
                      'data it works on and what is outside it, then run the same rs-track call again.' % path)
    p = ctx.store.piece(ctx.store.project())
    old = project_description(ctx.store)
    if text == old:
        raise Refused("The description file %s says what the project's description says already; nothing changed. "
                      'Edit the file, then run rs-track project describe --description <path> again.' % path)
    n = ctx.store.edit(ctx.me, p['id'], 'charter', text, verb=CHARTERED,
                       note="the project's description %s" % ('changed' if old else 'recorded'))
    if old:
        return ("The project's description changed (version %d; the earlier one is kept in the project's history, "
                'rs-track show %s).' % (n, p['handle'])), None
    return ("The project's description is recorded (version %d). The Wiki's front page says it about the project; "
            'rs-track project describe --description <path> changes it.' % n), None


def v_package_add(ctx, a):
    _need_planner(ctx, 'package add')
    _require_planning(ctx, 'adds a package')
    name = _valid_name(a['name'])
    if any(p['name'] == name for p in ctx.store.scopes(PACKAGE_KIND)):
        raise Refused('Package %s exists already: rs-track package list lists the packages, and rs-track package '
                      'charter %s --charter <path> changes its charter.' % (name, name))
    text, _ = _charter_draft(ctx, a['charter'])
    _, handle = ctx.store.record(ctx.me, 'scope', PACKAGE_KIND, name, state=PACKAGE_OPEN, scope_id=ctx.store.project(),
                                 data={'charter': text})
    return '%s recorded: package %s, open. A session works in it after rs-track take %s.' % (handle, name, name), handle


def v_package_charter(ctx, a):
    _need_planner(ctx, 'package charter')
    _require_planning(ctx, 'changes a charter')
    p = _package(ctx, a['name'])
    if p['state'] == PACKAGE_CLOSED:
        raise Refused('Package %s is closed: its charter is kept as it was %s. rs-track package add <name> --charter '
                      '<path> adds a new package.' % (p['name'], _until_reopened(p['name'])))
    text, new = _charter_draft(ctx, a['charter'])
    old = charter_sections(p['data'].get('charter', ''), 'The charter of package %s' % p['name']) \
        if p['data'].get('charter') else {}
    changed = [('its title and introduction' if k == '' else k) for k in ('',) + CHARTER_SECTIONS if old.get(k) != new.get(k)]
    if not changed:
        raise Refused('The charter draft %s says what package %s\'s charter says already; nothing changed. Edit the '
                      'draft, then run rs-track package charter %s --charter <path> again.' % (a['charter'], p['name'], p['name']))
    n = ctx.store.edit(ctx.me, p['id'], 'charter', text, verb=CHARTERED, note='changed: %s' % ', '.join(changed))
    return 'The charter of package %s changed (%s; version %d).' % (p['name'], ', '.join(changed), n), None


def v_package_done(ctx, a):
    _need_planner(ctx, 'package done')
    p = _package(ctx, a['name'])
    if ctx.session['holds_id'] != p['id'] and not is_planning(ctx.store, ctx.session):
        raise Refused('Package %s is marked done by the session that holds it or by the planning session, and this '
                      'session is neither. rs-track package list shows who holds it.' % p['name'])
    if p['state'] != PACKAGE_OPEN:
        raise Refused('Package %s is %s already: rs-track package list shows each package\'s state.' % (p['name'], p['state']))
    n = ctx.store.edit(ctx.me, p['id'], 'state', PACKAGE_DONE, verb=MARKED_DONE)
    return ('Package %s is done (version %d): it is kept as history and is not taken again %s.'
            % (p['name'], n, _until_reopened(p['name']))), None


def v_package_close(ctx, a):
    _need_planner(ctx, 'package close')
    _require_planning(ctx, 'closes a package')
    p = _package(ctx, a['name'])
    if p['state'] == PACKAGE_CLOSED:
        raise Refused('Package %s is closed already: rs-track package list shows each package\'s state.' % p['name'])
    h = holder(ctx.store, p['id'])
    if h is not None and alive(h):
        raise Refused('Package %s is held by a live session, %s; it can be closed once that session gives it back '
                      '(rs-track release) or ends.' % (p['name'], _session_words(h)))
    n = ctx.store.edit(ctx.me, p['id'], 'state', PACKAGE_CLOSED, verb=CLOSED)
    return ('Package %s is closed (version %d): it is kept as history and is not taken again %s.'
            % (p['name'], n, _until_reopened(p['name']))), None


def package_rows(store):
    """Each package with its state and its holder: (package row, holder row or None, holder alive)."""
    holders = {h['holds_id']: h for h in store.holders()}
    out = []
    for p in store.scopes(PACKAGE_KIND):
        h = holders.get(p['id'])
        out.append((p, h, h is not None and alive(h)))
    return out


def v_package_list(ctx, a):
    rows = package_rows(ctx.store)
    if a.get('json'):
        ctx.quiet = True
        return json.dumps({'packages': [
            {'name': p['name'], 'state': p['state'],
             'holder': {'session': h['runtime_id'], 'runtime': h['runtime'], 'alive': live} if h else None}
            for p, h, live in rows]}, indent=2, sort_keys=True), None
    if not rows:
        return 'No packages yet: the planning session adds them (rs-track package add).', None
    return '\n'.join('%s %s: %s; %s' % (ctx.store.handle(p['id']), p['name'], p['state'],
                                         'held by %s' % _session_words(h) if live else 'free')
                     for p, h, live in rows), None


# ------------------------------------------------------------------ jobs

def _job(ctx, handle):
    m = JOB_HANDLE.fullmatch(handle)
    for j in ctx.store.jobs() if m else ():
        if j['data']['number'] == int(m.group(1)):
            return j
    raise Refused('There is no job %s: rs-track job list --all lists every job by its handle (j1).' % handle)


def _cmdline(pid):
    try:
        with open('/proc/%d/cmdline' % pid, 'rb') as f:
            return f.read()
    except OSError:
        return None


def job_state(job):
    """A job's state at this moment: done when marked; running while its pid has the command line it was added
    with; otherwise ended when its log is a readable regular file, else gone."""
    d = job['data']
    if job['state'] == DONE:
        return DONE
    cmd = _cmdline(d['pid'])
    if cmd and hashlib.sha256(cmd).hexdigest() == d['cmdline_sha256']:
        return JOB_RUNNING
    return JOB_ENDED if readable_file(d['log']) else JOB_GONE


def readable_file(path):
    """Whether `path` is a regular file this process can open, opened as `read_regular` opens it and read not at all."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        return stat.S_ISREG(os.fstat(fd).st_mode)
    finally:
        os.close(fd)


def job_scope(store, session):
    """Whose jobs a caller sees: the planning session's and the user's, every job (None); a session's or a helper's,
    those of what its session holds (or of its last package when it holds nothing)."""
    if session is None or is_planning(store, session):
        return None
    return session['holds_id'] or session['scope_id']


def job_lines(store, jobs):
    out = []
    for j in jobs:
        d = j['data']
        out.append('j%d %s: %s' % (d['number'], job_state(j), j['name']))
        out.append('  log: %s' % d['log'])
        if d.get('expect_end'):
            out.append('  expected at its end: %s' % d['expect_end'])
        out.append('  pid %d, added by %s at %s' % (d['pid'], actor_words(store, j['parent_id']), j['started_at']))
    return out


def v_job_add(ctx, a):
    name, log = a['name'].strip(), a['log']
    if not name:
        raise Refused('A job needs a name: what the run is, in a few words, as --name <text>.')
    if not log.strip():
        raise Refused('A job needs its log: the file the run writes its output to, as --log <path>.')
    cmd = _cmdline(a['pid'])
    if cmd is None:
        raise Refused('No process %d is running: add a run while it is still going, by the process id of the run '
                      'itself (ps shows it), as rs-track job add --pid <n> --log <path> --name <text>.' % a['pid'])
    if not cmd:
        raise Refused('Process %d has no command line (a kernel thread, or a process that has already ended): give the '
                      'process id of the run itself, as rs-track job add --pid <n>.' % a['pid'])
    path = Path(log)
    if not path.is_absolute():
        if not ctx.cwd:
            raise Refused('The log %s is a relative path and this call names no folder: give its full path, as --log '
                          '<path>.' % path)
        path = Path(ctx.cwd) / path
    data = {'pid': a['pid'], 'cmdline_sha256': hashlib.sha256(cmd).hexdigest(), 'log': str(path)}
    if a.get('expect-end', '').strip():
        data['expect_end'] = a['expect-end']
    ctx.store.define_kind(JOB_KIND, 'worker', JOB_KIND_WORDS)
    j = ctx.store.add_job(ctx.me, ctx.scope, JOB_KIND, name.split('\n')[0], data)
    handle = 'j%d' % j['data']['number']
    return ('%s added: a running job. rs-track job list shows its state; rs-track job done %s marks it handled.'
            % (handle, handle)), handle


def v_job_list(ctx, a):
    jobs = ctx.store.jobs(job_scope(ctx.store, ctx.session))
    shown = jobs if a.get('all') else [j for j in jobs if j['state'] != DONE]
    if not shown:
        return ('No jobs.' if a.get('all') or not jobs
                else 'No jobs that are not done (rs-track job list --all lists them all).'), None
    return '\n'.join(job_lines(ctx.store, shown)), None


def v_job_done(ctx, a):
    j = _job(ctx, a['handle'])
    if j['state'] == DONE:
        raise Refused('%s was marked done at %s already: rs-track job list --all shows it.' % (a['handle'], j['ended_at']))
    ctx.store.update_worker(j['id'], state=DONE, ended=True)
    return '%s marked done; it is no longer listed at a session\'s start.' % a['handle'], None


# ------------------------------------------------------------------ earned skills (their files: skills.py)
#
# The verbs run inside the call's transaction, so the store's lock keeps one skill verb at a time; they write files
# only, never a row.

def _skill_source(ctx, given, what, option):
    """(the path, the bytes) of a file the caller names for a skill (and for a source's file or a report's body), read
    against the caller's folder as a figure is: opened without waiting and read only when it is a regular file."""
    p = Path(given)
    if not p.is_absolute():
        if not ctx.cwd:
            raise Refused('%s %s is a relative path and this call names no folder to read it from: give its full path, '
                          'as %s <path>.' % (what, p, option))
        p = Path(ctx.cwd) / p
    try:
        return p, read_regular(p)
    except (OSError, ValueError) as e:
        raise Refused('%s %s could not be read (%s): give the path of a file, as %s <path>.'
                      % (what, p, e.strerror if isinstance(e, OSError) else e, option)) from None


def v_skill_propose(ctx, a):
    name = skills.skill_name(a['name'])
    path, raw = _skill_source(ctx, a['body'], 'The skill\'s instructions file', '--body')
    try:
        body = raw.decode('utf-8')
    except ValueError:
        raise Refused('The skill\'s instructions file %s is not UTF-8 text: give the path of a text file, as --body '
                      '<path>.' % path) from None
    extras = []
    for given in a.get('file', []):
        skills.check_file_name(given, Path(given).name)
        p, content = _skill_source(ctx, given, 'The skill file', '--file')
        if p.is_symlink():
            raise Refused('%s is a link: a skill\'s other file is a regular file, given by its own path.' % given)
        extras.append((p.name, content))
    return skills.propose(ctx.store.data_dir, name, a.get('description'), body, extras), None


def v_skill_used(ctx, a):
    return skills.used(ctx.store.data_dir, skills.skill_name(a['name']), bool(a.get('ok')), bool(a.get('failed')),
                       a.get('note')), None


def v_skill_promote(ctx, a):
    return skills.promote(ctx.store.data_dir, skills.skill_name(a['name'])), None


def v_skill_retire(ctx, a):
    return skills.retire(ctx.store.data_dir, skills.skill_name(a['name']), a.get('reason')), None


def v_skill_sync(ctx, a):
    return skills.sync(ctx.store.data_dir), None


def v_skill_list(ctx, a):
    return skills.listing(ctx.store.data_dir), None


# ------------------------------------------------------------------ opening a session in the project's terminal

# The project's terminal is the byobu (tmux) session the web UI's terminal tab attaches to. When it is not there, the
# service starts it detached the way that tab would. LOCKSTEP: webui/services.py SERVICES["supervisor"]["command"]
# runs the same `byobu new-session` (this session name, this folder, the greeting then bash); a change to one is a
# change to both.
TERMINAL_SESSION = 'main'
TERMINAL_START = ['byobu', 'new-session', '-d', '-s', TERMINAL_SESSION, '-c', '/workspace', '--',
                  'bash', '-c', 'cat /workspace/.orchestrator/greeting 2>/dev/null; exec bash']
# A target that names that session exactly (tmux matches a bare name as a prefix too: `main` would find `main2`).
TERMINAL_TARGET = '=' + TERMINAL_SESSION
# Seconds one tmux or byobu call may take before the press is answered with a sentence. A tmux command to the local
# server answers in milliseconds; the slowest call is the start of the terminal's session, where byobu runs its own
# set-up scripts first (0.06 s for the whole press measured on the dev box, a first start in a fresh home included),
# so this leaves a container busy with an agent's build a wide margin. At ten times, a terminal that hangs (a stopped
# server) would keep the button's press waiting most of a minute before it says anything; much lower, a loaded
# container's first start could be cut short while it would have worked. No lock of the record is held meanwhile
# (`Ctx.outside`).
TERMINAL_TIMEOUT = 5
# Characters at most in the name of the window a resumed session opens in. A session's name is its whole first
# request, and the window's name shows in byobu's bottom bar beside the other windows and the clock: whole, one name
# filled the bar. 24 characters keep the session recognisable while leaving room for about three such windows on a
# laptop-width bar; a longer name is cut to its first 23 characters and "…".
RESUME_WINDOW_NAME_WIDTH = 24
OPEN_NOT_SESSION = ('%s is %s, not a session: `rs-track open` takes a session, as its runtime names it (the id that '
                    'claude --resume or pi --session takes).')
OPEN_NOT_IN_TERMINAL = ("This session runs, but not in the project's terminal (it was started in the editor's "
                        "terminal, over SSH or in a box), so it cannot be shown there.")
OPEN_SHOWN = "The session is brought to the front in the project's terminal."
OPEN_SHOWN_LATER = ("A later session that continues this one is running: it is brought to the front in the project's "
                    "terminal.")
OPEN_RESUMED = "The session was resumed in a new window of the project's terminal."


def continuation(sessions, row):
    """The newest session that continues `row` (`continues_id` followed forward, the latest started when several
    continue one), or None. `sessions`: every session row."""
    chain, found = [row['id']], None
    while True:
        later = sorted((w for w in sessions if w['continues_id'] == chain[-1] and w['id'] not in chain),
                       key=lambda w: (w['started_at'], w['id']))
        if not later:
            return found
        found = later[-1]
        chain.append(found['id'])


def open_target(sessions, row):
    """What Open session acts on for the session `row`: (the session, whether its agent process runs). The newest
    session that continues it when that one's process runs; else the session itself."""
    later = continuation(sessions, row)
    if later is not None and alive(later):
        return later, True
    return row, alive(row)


def terminal(*args):
    """Run one tmux command (an argument list, never a shell line): (its exit code, its output, its error output),
    or Refused with a sentence when it cannot be run or takes too long."""
    return _run_tmux(['tmux'] + list(args))


def _run_tmux(argv):
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=TERMINAL_TIMEOUT,
                              check=False)
    except FileNotFoundError:
        raise Refused('%s is not installed in this container, so the project\'s terminal cannot be reached.'
                      % argv[0]) from None
    except subprocess.TimeoutExpired:
        raise Refused("The project's terminal did not answer within %d seconds (%s %s), so nothing more was done."
                      % (TERMINAL_TIMEOUT, argv[0], argv[1])) from None
    except OSError as e:
        raise Refused("The project's terminal could not be reached (%s %s: %s)."
                      % (argv[0], argv[1], e.strerror)) from None
    return done.returncode, done.stdout.decode('utf-8', 'replace'), done.stderr.decode('utf-8', 'replace').strip()


def _terminal_ok(*args):
    """Run one tmux command that must succeed: its output, or Refused with tmux's own words."""
    code, out, err = terminal(*args)
    if code != 0:
        raise Refused("The project's terminal refused `tmux %s`%s, so nothing more was done."
                      % (args[0], ' (%s)' % err if err else ''))
    return out


def show_session(pid, later):
    """Bring the byobu window holding process `pid` to the front of the project's terminal: its pane is the one whose
    first process is `pid` or one of its parents. Refused when no pane of the terminal's session holds it."""
    code, out, _ = terminal('list-panes', '-s', '-t', TERMINAL_TARGET, '-F', '#{pane_pid} #{pane_id}')
    panes = {}
    for line in out.splitlines() if code == 0 else ():     # no server or no such session: no pane holds it
        first, _, pane = line.partition(' ')
        if first.isdigit() and pane:
            panes[int(first)] = pane
    p = pid
    while p > 1 and p not in panes:
        p = process_parent(p)
    if p not in panes:
        raise Refused(OPEN_NOT_IN_TERMINAL)
    _terminal_ok('select-window', '-t', panes[p])
    _terminal_ok('select-pane', '-t', panes[p])
    return OPEN_SHOWN_LATER if later else OPEN_SHOWN


def resume_session(folder, name, command):
    """Open a new window of the project's terminal in `folder`, named after `name` (cut to
    RESUME_WINDOW_NAME_WIDTH characters), type `command` into it and bring it to the front; the terminal's session is
    started first when it is not there."""
    if terminal('has-session', '-t', TERMINAL_TARGET)[0] != 0:
        _run_tmux(TERMINAL_START)        # a start that fails (another press started it meanwhile) is judged below
        if terminal('has-session', '-t', TERMINAL_TARGET)[0] != 0:
            raise Refused("The project's terminal (byobu session %s) is not running and could not be started, so the "
                          "session was not resumed." % TERMINAL_SESSION)
    if len(name) > RESUME_WINDOW_NAME_WIDTH:
        name = name[:RESUME_WINDOW_NAME_WIDTH - 1] + '…'
    # tmux expands formats in a window's name and its folder, `#(...)` running a command: every `#` of the two is
    # doubled (`##` is a literal `#`), so the record's texts are taken as they are. The name is cut before, so a cut
    # never splits a `##` pair.
    pane = _terminal_ok('new-window', '-P', '-F', '#{pane_id}', '-t', TERMINAL_TARGET + ':', '-n',
                        name.replace('#', '##'), '-c', folder.replace('#', '##')).strip()
    _terminal_ok('send-keys', '-t', pane, '-l', command)
    _terminal_ok('send-keys', '-t', pane, 'Enter')
    _terminal_ok('select-window', '-t', pane)
    return OPEN_RESUMED


def v_open(ctx, a):
    """Find what to open inside the transaction; act on the terminal once it is kept (`ctx.outside`)."""
    given, s = a['session'], ctx.store
    if JOB_HANDLE.fullmatch(given):
        raise Refused(OPEN_NOT_SESSION % (given, 'a job'))
    if re.fullmatch(r'w[0-9]+', given):
        try:
            piece = s.piece(s.resolve(given))
        except Refused:
            piece = None
        if piece is not None:
            raise Refused(OPEN_NOT_SESSION % (given, 'a %s of the record' % piece['type']))
    workers = s.tracked_workers()
    sessions = [w for w in workers if w['mode'] == 'session']
    row = next((w for w in workers if w['runtime_id'] == given), None)
    if row is None:
        raise Refused('There is no session %s in this record: `rs-track open` takes a session, as its runtime names '
                      'it (the id that claude --resume or pi --session takes).' % given)
    if row['mode'] != 'session':
        raise Refused(OPEN_NOT_SESSION % (given, 'a helper of a session') + ' Open its session instead.')
    target, running = open_target(sessions, row)
    if running:
        pid, later = target['data']['pid'], target['id'] != row['id']
        ctx.outside = lambda: show_session(pid, later)
        return '', None
    command, why = ctx.service._resume(target)
    if command is None:
        raise Refused(why)
    folder, name = target['data']['cwd'], target['name']
    ctx.outside = lambda: resume_session(folder, name, command)
    return '', None


# ------------------------------------------------------------------ the import of a researcher project's research
#
# The verbs; the import itself and its files: `ImportRunner` and the writing functions below the checks.

def v_import_status(ctx, a):
    ctx.quiet = True
    return json.dumps(ctx.service.importer.status() or {}, sort_keys=True), None


def v_import_flags(ctx, a):
    ctx.quiet = True
    return json.dumps(ctx.service.importer.waiting_flags(), indent=1, sort_keys=True, ensure_ascii=False), None


def v_import_brief(ctx, a):
    ctx.quiet = True
    return ctx.service.importer.brief(), None


def v_import_sessions(ctx, a):
    ctx.quiet = True
    return json.dumps(ctx.service.importer.sessions(), indent=1, sort_keys=True, ensure_ascii=False), None


def v_import_report(ctx, a):
    ctx.writes_are_own = True       # what the call records is written by the past sessions' rows, for its caller
    return ctx.service.importer.report(ctx, a['file']), None


def v_import_resolve(ctx, a):
    ctx.writes_are_own = True       # what the decision places is not news to the one who made it
    return ctx.service.importer.resolve(ctx, a), None


NAME = Arg('name', OPTION, 'the short name shown for it (default: the first line of the text)', meta='text')
REASON = Arg('reason', OPTION, 'why', required=True, meta='text')
HANDLE = Arg('handle', WORD, 'the handle of the piece (w12)', required=True)
FIGURE = Arg('figure', OPTION, 'an image file that shows it (a relative path is read from your folder)', meta='path')
CAPTION = Arg('caption', OPTION, "the figure's caption", meta='text')
SKILL_NAME_ARG = Arg('name', WORD, "the skill's name: lowercase letters, digits and single hyphens (earned- is put "
                                   'in front)', required=True)

VERBS = [
    Verb('add finding', [
        Arg('question', OPTION, 'the question it was found for', required=True, meta='handle'),
        FIGURE,
        CAPTION,
        Arg('rerun', OPTION, 'the command that produces the finding again', meta='command'),
        Arg('covers', OPTION, 'what it covers: the data, cases or range it was found on', meta='text'),
        Arg('hedge', OPTION, 'what may limit it', meta='text'),
        NAME,
        Arg('tag', OPTION, 'a tag (created if new); may be given more than once', repeat=True),
        Arg('statement', TEXT, 'what was found', required=True),
    ], ANYONE, v_add_finding, 'Record a finding: minor, under its question, in your package.'),
    Verb('add question', [
        NAME,
        Arg('expect', OPTION, 'what you expect before looking', meta='text'),
        FIGURE,
        CAPTION,
        Arg('text', TEXT, 'the question', required=True),
    ], ANYONE, v_add_question, 'Record a research question.'),
    Verb('add note', [
        Arg('kind', OPTION, 'what kind of note (a new word is added)', meta='word'),
        NAME,
        FIGURE,
        CAPTION,
        Arg('body', TEXT, 'the note', required=True),
    ], ANYONE, v_add_note, 'Record a note of the working record.'),
    Verb('add source', [
        Arg('locator', OPTION, 'where it is (a link, a file, a page)', meta='where'),
        Arg('file', OPTION, "the source's own file (a paper, a table), kept in the record beside its locator (a "
                            'relative path is read from your folder)', meta='path'),
        NAME,
        FIGURE,
        CAPTION,
        Arg('body', TEXT, 'what it is and what it says', required=True),
    ], ANYONE, v_add_source, 'Record a source that findings rest on, with its file if you have it.'),
    Verb('add definition', [
        NAME,
        Arg('body', TEXT, 'the word and what it means here', required=True),
    ], ANYONE, v_add_definition, 'Record what a word means here.'),
    Verb('ask', [
        Arg('option', OPTION, 'an option; give at least two', repeat=True, meta='text'),
        Arg('cost', OPTION, 'what choosing the option before it costs (one for each option)', follows='option', meta='text'),
        Arg('changes', OPTION, 'the handles of what the option before it would change', follows='option', meta='handles'),
        Arg('recommend', OPTION, 'the number of the option you recommend', type=int, meta='n'),
        NAME,
        Arg('ask', TEXT, 'what the user is asked to choose', required=True),
    ], (SESSION,), v_ask, "Ask the user to choose, with each option's cost."),
    Verb('link', [
        Arg('from', WORD, 'the handle the relation starts from', required=True, meta='handle'),
        Arg('relation', TEXT, ' or '.join(LINK_RELATIONS), required=True),
        Arg('to', WORD, 'the handle it points at', required=True, meta='handle'),
    ], ANYONE, v_link, 'Relate two pieces: %s.' % ', '.join(LINK_RELATIONS)),
    Verb('unlink', [
        Arg('from', WORD, 'the handle the relation starts from', required=True, meta='handle'),
        Arg('relation', TEXT, ' or '.join(LINK_RELATIONS), required=True),
        Arg('to', WORD, 'the handle it points at', required=True, meta='handle'),
    ], ANYONE, v_unlink, 'Take off a relation `link` wrote (%s); its history stays.' % ', '.join(LINK_RELATIONS)),
    Verb('tag', [
        HANDLE,
        Arg('tags', WORDS, 'one or more tags (a tag is created if new)', required=True, meta='tag'),
    ], ANYONE, v_tag, 'Tag a piece.'),
    Verb('untag', [
        HANDLE,
        Arg('tags', WORDS, 'one or more tags the piece carries', required=True, meta='tag'),
    ], ANYONE, v_untag, 'Take tags off a piece; its history stays.'),
    Verb('amend', [
        HANDLE,
        REASON,
        Arg('field', OPTION, "the field the text changes (default: the piece's main text; a finding's re-run "
                             'command is rerun)', meta='field'),
        Arg('figure', OPTION, 'a finding, note, question, source or report: show one more figure, an image file (a '
                              'relative path is read from your folder) or the handle of a figure kept in the record',
            meta='path|handle'),
        Arg('caption', OPTION, 'the caption of the image file given with --figure', meta='text'),
        Arg('drop-figure', OPTION, 'a finding, note, question, source or report: take off a figure it shows (it stays '
                                   'in the record)', meta='handle'),
        Arg('question', OPTION, 'a finding: move it under another question of its package', meta='handle'),
        Arg('file', OPTION, "a source: keep this file as its file, in place of the one it kept (which stays in the "
                            'record)', meta='path'),
        Arg('option', OPTION, "a decision: the option to correct; the text is the option's new text", type=int,
            meta='n'),
        Arg('cost', OPTION, "with --option: the option's new cost", meta='text'),
        Arg('text', TEXT, 'the new text (not needed when --figure, --drop-figure, --question, --file or --cost makes '
                          'the change)'),
    ], ANYONE, v_amend, "Correct a piece: its text, its figures, a finding's question, a source's file, a decision's "
                        'option; each change is kept as a version.'),
    Verb('withdraw', [HANDLE, REASON], ANYONE, v_withdraw, 'Withdraw a finding.'),
    Verb('reopen', [
        Arg('handle', WORD, "the handle of the piece (w12), or a package's name", required=True, meta='handle|package'),
        REASON,
    ], ANYONE, v_reopen, 'Put back a withdrawn finding, reopen a closed or dropped question, or reopen a done or closed '
                         'package (a package: the planning session or the user).', holds=False),
    Verb('close', [
        HANDLE,
        REASON,
        Arg('dropped', SWITCH, 'the question is dropped rather than answered'),
    ], ANYONE, v_close, 'Close a question, or drop it.', button=True, button_options=('reason', 'dropped')),
    Verb('raise', [
        HANDLE,
        Arg('rerun', OPTION, 'the command that produces the finding again (needed unless it has one)', meta='command'),
    ], (SESSION, USER), v_raise, 'Make a finding major.', button=True),
    Verb('lower', [HANDLE, Arg('reason', OPTION, 'why', meta='text')], (SESSION, USER), v_lower, 'Make a finding minor.',
         button=True),
    Verb('answer', [
        HANDLE,
        Arg('options', WORDS, 'the number of each option chosen', required=True, type=int, meta='n'),
        Arg('note', OPTION, 'what the user said with the choice', meta='text'),
    ], (SESSION, USER), v_answer, "Record the user's choice on a decision.", button=True),
    Verb('search', [
        Arg('type', OPTION, 'only pieces of this type', meta='type'),
        Arg('kind', OPTION, 'only pieces of this kind', meta='kind'),
        Arg('state', OPTION, 'only pieces in this state', meta='state'),
        Arg('level', OPTION, 'only findings of this level (minor, major)', meta='level'),
        Arg('tag', OPTION, 'only pieces with this tag', meta='tag'),
        Arg('question', OPTION, 'only pieces made for this question', meta='handle'),
        Arg('all', SWITCH, 'every type (without filters: major findings, reports and questions)'),
        Arg('words', WORDS, 'words the name or the text holds, or, for an imported piece, where it came from',
            meta='word'),
    ], ANYONE, v_search, 'Find pieces by words and filters.', holds=False, reads=True),
    Verb('show', [HANDLE], ANYONE, v_show, 'Show a piece with its package, question, relations and history.', holds=False,
         reads=True),
    Verb('restore', [
        HANDLE,
        Arg('version', OPTION, 'the number of the version, as show prints it', required=True, type=int, meta='n'),
    ], ANYONE, v_restore, 'Put an earlier version of a text back.'),
    Verb('news', [], ANYONE, v_news, 'Print only what others changed since your last call.', holds=False,
         reads=True),
    Verb('backup', [], ANYONE, v_backup, 'Write a copy of the record.', holds=False, button=True),
    Verb('restart', [], ANYONE, v_restart, 'Restart the tracking service; the same record is served again.', holds=False),
    Verb('help', [Arg('verb', WORDS, 'a verb', meta='verb')], ANYONE, v_help, 'Show this text, or the words of one verb.',
         holds=False, reads=True),
    Verb('start', [], (SESSION, HELPER), v_start,
         "Print what the session holds and works with, as its start tells it, uncut but for what changed since the report, which has a limit.", holds=False, reads=True),
    Verb('switch', [Arg(name, OPTION, "this session's %s switch: %s" % (name, ' or '.join(values)),
                        meta='|'.join(values)) for name, values in SESSION_SWITCHES.items()],
         (SESSION,), v_switch, "Show this session's switches, or switch one for this session only.", holds=False),
    Verb('plan', [], (SESSION,), v_plan, 'Take the project to plan its packages (the planner on).', holds=False),
    Verb('take', [Arg('package', WORD, 'the package (with the planner off: none, the project is taken)')],
         (SESSION,), v_take, 'Take a package to work in it, or, with the planner off, the project.', holds=False),
    Verb('release', [], (SESSION,), v_release, 'Give back what the session holds (with a report of what it raised).',
         holds=False),
    Verb('report', [
        Arg('headline', OPTION, 'what was found, in one sentence (a first report may leave it out when there is a '
                                'current report to carry it over from)', meta='text'),
        Arg('context', OPTION, 'what was asked and how it was looked at (carried over as the headline is)', meta='text'),
        Arg('unsure', OPTION, 'what is not settled (carried over as the headline is)', meta='text'),
        Arg('body', OPTION, 'a Markdown file with the session\'s full report, kept as the report\'s body (never '
                            'carried over; a relative path is read from your folder; ![caption](w12) places a figure '
                            'of its findings)', meta='path'),
        Arg('add', OPTION, 'a minor finding of what the session holds, put in as a bullet; may be given more than once',
            repeat=True, meta='handle'),
        Arg('drop', OPTION, 'a bullet taken off (kept in the report\'s history); a major finding is lowered first; may '
                            'be given more than once', repeat=True, meta='handle'),
        FIGURE,
        CAPTION,
    ], (SESSION,), v_report, "Write the session's report in what it holds; its major findings become its bullets, "
                             'with the minor ones you add.'),
    Verb('project describe', [
        Arg('description', OPTION, 'a Markdown file with a short description of the project, from what the user said: '
                                   'what it studies, the data it works on and what is outside it, in a few sentences '
                                   '(a relative path is read from your folder)', required=True, meta='path'),
    ], (SESSION,), v_project_describe, "Record what the project is about, or change it; each version is kept, and the "
                                       "Wiki's front page says it (the session that holds the project).", holds=False),
    Verb('package add', [
        Arg('name', WORD, 'the package\'s name: letters, digits, - and _, a letter or digit first', required=True),
        Arg('charter', OPTION, 'the charter draft: ## Questions, ## Data, ## Out of scope', required=True, meta='path'),
    ], (SESSION,), v_package_add, 'Add a package with its charter (the planning session).'),
    Verb('package charter', [
        Arg('name', WORD, 'the package', required=True),
        Arg('charter', OPTION, 'the new charter draft', required=True, meta='path'),
    ], (SESSION,), v_package_charter, "Change a package's charter (the planning session)."),
    Verb('package done', [Arg('name', WORD, 'the package', required=True)], (SESSION,), v_package_done,
         'Mark a package done (its own session or the planning session).'),
    Verb('package close', [Arg('name', WORD, 'the package', required=True)], (SESSION,), v_package_close,
         'Close a package nobody works in (the planning session).'),
    Verb('package list', [Arg('json', SWITCH, 'as JSON')], ANYONE, v_package_list,
         'List the packages with their state and who holds them.', holds=False, reads=True),
    Verb('job add', [
        Arg('pid', OPTION, 'the process id of the run', required=True, type=int, meta='n'),
        Arg('log', OPTION, 'the file the run writes its output to (a relative path is read from your folder)',
            required=True, meta='path'),
        Arg('name', OPTION, 'what the run is, in a few words', required=True, meta='text'),
        Arg('expect-end', OPTION, 'what is expected at its end', meta='text'),
    ], (SESSION, HELPER), v_job_add, 'Add a run left going as a job of your package (j1).'),
    Verb('job list', [Arg('all', SWITCH, 'the jobs marked done too')], ANYONE, v_job_list,
         "List the jobs of your package with their state now.", holds=False, reads=True),
    Verb('job done', [Arg('handle', WORD, 'the job (j1)', required=True)], (SESSION, HELPER), v_job_done,
         'Mark a job handled.'),
    Verb('skill propose', [
        SKILL_NAME_ARG,
        Arg('description', OPTION, 'when an agent should use it, in one line', meta='text'),
        Arg('body', OPTION, "a file holding the skill's instructions (a relative path is read from your folder)",
            required=True, meta='path'),
        Arg('file', OPTION, 'another file the skill uses; may be given more than once', repeat=True, meta='path'),
    ], ANYONE, v_skill_propose, 'Propose an earned skill, or change a candidate; no agent loads it yet.'),
    Verb('skill used', [
        SKILL_NAME_ARG,
        Arg('ok', SWITCH, 'the use went well'),
        Arg('failed', SWITCH, 'the use failed'),
        Arg('note', OPTION, 'what happened', meta='text'),
    ], ANYONE, v_skill_used, 'Log a use of an earned skill.'),
    Verb('skill promote', [SKILL_NAME_ARG], ANYONE, v_skill_promote,
         "Make a candidate active after a use that went well: it is copied into the agents' skill folders."),
    Verb('skill retire', [SKILL_NAME_ARG, Arg('reason', OPTION, 'why', meta='text')], ANYONE, v_skill_retire,
         "Take an active skill back to the candidates, out of the agents' skill folders."),
    Verb('skill sync', [], ANYONE, v_skill_sync, "Copy the active skills into the agents' skill folders.", holds=False),
    Verb('skill list', [], ANYONE, v_skill_list, 'List the earned skills with their uses.', holds=False,
         reads=True),
    Verb('import status', [], ANYONE, v_import_status,
         "Print, as JSON, how the import of a researcher project's research stands ({} when there is none).",
         holds=False, reads=True),
    Verb('import flags', [], (SESSION, USER), v_import_flags,
         "Print, as JSON, the import's flags that wait for a decision, each with its entry's file and topics.",
         holds=False, reads=True),
    Verb('import brief', [], (SESSION, USER), v_import_brief,
         'Print the brief of the session that finishes the import.', holds=False, reads=True),
    Verb('import resolve', [
        Arg('flag', WORD, 'the flag, as rs-track import flags names it (f3)'),
        Arg('question', OPTION, 'an entry with no question: the question it answers', meta='handle'),
        Arg('new-question', OPTION, 'an entry with no question: a new open question, in its package', meta='text'),
        Arg('note', OPTION, 'an evidence file found nowhere: what the finding\'s hedge says of it', meta='text'),
        Arg('map', OPTION, 'a JSON file mapping entries with no question onto new questions, applied whole (a '
                           'relative path is read from your folder); given alone', meta='file'),
    ], (SESSION, USER), v_import_resolve,
         "Record the decision of one of the import's flags, or a whole mapping of entries onto new questions.",
         holds=False),
    Verb('import sessions', [], (SESSION, USER), v_import_sessions,
         "Print, as JSON, the past sessions the import brought, each with what it did and whether it needs a report.",
         holds=False, reads=True),
    Verb('import report', [
        Arg('file', OPTION, 'a JSON file with the report of every past session that needs one (a relative path is read '
                            'from your folder)', required=True, meta='file'),
    ], (SESSION, USER), v_import_report,
         "Record the reports of the past sessions that need one, all of them from one file, each dated at its "
         "session's end.", holds=False),
    Verb('open', [Arg('session', WORD, "the session, as its runtime names it (the id claude --resume or pi --session "
                              'takes)', required=True)],
         (USER,), v_open, "Show a session in the project's terminal: a running one brought to the front, an ended one "
                          'resumed in a new window.', holds=False, button=True),
]


# ------------------------------------------------------------------ the service

# ------------------------------------------------------------------ what a session starts with

START_DECIDED = 'start_decided'     # on a session's row (data): the start's decision was made for it


def parse_role(raw):
    """The role RS_TRACK_ROLE names: None, ('plan', None) or ('work', package)."""
    if not raw:
        return None
    if raw == 'plan':
        return ('plan', None)
    if raw.startswith('work:') and PACKAGE_NAME.fullmatch(raw[len('work:'):]):
        return ('work', raw[len('work:'):])
    raise Refused('%s is set to %r, which is no role a session-role shortcut sets (plan, or work:<package>). Start the '
                  'agent without %s.' % (ROLE_VARIABLE, raw, ROLE_VARIABLE))


def current_report(store, scope_id):
    """The current report of a package or of the project: (the report's piece, the number of its latest `reported`
    event), or None when it has none. It is the report there whose latest `reported` event is the newest; a line
    appended to a report, or any other version of it, is not such an event."""
    reported = store.events(REPORTED, scope_id=scope_id, type='report')
    if not reported:
        return None
    return store.piece(reported[-1]['work_id']), reported[-1]['number']


def counts_words(counts):
    words = []
    for key, what in ((PACKAGE_DONE, 'done'), (PACKAGE_CLOSED, 'closed'), ('held', 'held by another live session')):
        n = counts[key]
        if n:
            words.append('%d package%s %s' % (n, '' if n == 1 else 's', what) if not words else '%d %s' % (n, what))
    return ', '.join(words) if words else 'no packages yet'


class StartText:
    """The text a session is told at its start (and by `rs-track start`), made of parts, and the line the user sees.

    A work session (holding a package, or the project with the planner off): what it holds, the project's
    description, the charter, the current report, the open decisions, the jobs not marked done, what changed since the
    report. The planning session: what it is, the project's description, the project's current report, the packages,
    the open questions and decisions of the whole project, what changed since the project's report. A session that
    holds nothing: what to take, the project's description, and the packages. Every session is told in one line when
    the project has no description yet, and in one line, after the description, when packages have newer reports than
    the project: a session that holds the project to record what is missing, any other to tell the user.
    """

    def __init__(self, service, session, planner, role, note, limit=None):
        self.s, self.session, self.planner, self.role, self.note = service.store, session, planner, role, note
        self.service = service
        self.limit = limit      # the start's text is cut to it: "what changed" is formatted only while it fits

    def make(self):
        s, held = self.s, self.session['holds_id']
        parts = [START_FIRST_LINE, 'Switches: %s; rs-track switch switches one for this session only.'
                 % switch_words(session_switches(self.service.record, self.session))]
        if held is None:
            line, head = self.unheld()
            parts += [head, self.note, self.description(False), self.behind(False)]
            if self.planner:
                parts.append(self.packages())
        elif is_planning(s, self.session):
            line = 'Planning session.'
            report_text, since = self.report(held)
            parts += [self.planning_head(), self.description(True), self.behind(True), report_text, self.packages(),
                      self.open_pieces('question', QUESTION_OPEN, None), self.open_pieces('decision', DECISION_OPEN, None)]
            parts.append(self.changes(None, since, self.room(parts)))
        else:
            piece = s.piece(held)
            what = 'the project' if piece['kind'] == PROJECT_KIND else 'package %s' % piece['name']
            line = 'Work session on %s.' % what
            holds_project = piece['kind'] == PROJECT_KIND
            report_text, since = self.report(held)
            parts += [self.work_head(piece, what), self.note, self.description(holds_project),
                      self.behind(holds_project), self.charter(piece), report_text,
                      self.unreported(held, piece, since), self.open_pieces('decision', DECISION_OPEN, held), self.jobs(held)]
            parts.append(self.changes(held, since, self.room(parts)))
        return line, '\n\n'.join(p for p in parts if p) + '\n'

    def unheld(self):
        """(line, head) for a session that holds nothing."""
        if self.role is not None:
            if self.role[0] == 'plan':
                return ('Planning session: rs-track plan takes the project.',
                        '## This session holds nothing yet\nThis session was started as the planning session: its first '
                        'prompt takes the project (rs-track plan); this start took nothing.')
            name = self.role[1]
            return ('Work session on package %s: rs-track take %s takes it.' % (name, name),
                    '## This session holds nothing yet\nThis session was started as the work session of package %s: its '
                    'first prompt takes it (rs-track take %s); this start took nothing.' % (name, name))
        if not self.planner:
            h = holder(self.s, self.s.project())
            if h is not None and h['id'] != self.session['id'] and alive(h):
                return ('Another live session holds the project; this session records nothing until it is given back.',
                        '## This session holds nothing\nAnother live session, %s, holds the project, and one session at a '
                        'time records into it: this session and its helpers can read (rs-track search, rs-track show) '
                        'but record nothing. Once that session gives the project back (rs-track release) or ends, '
                        'rs-track take takes it.' % _session_words(h))
            return ('This session holds nothing.',
                    '## This session holds nothing\nIt records nothing until it holds the project: rs-track take takes it.')
        free, counts = self.service._free(self.session, None)
        if free:
            names = ', '.join(p['name'] for p in free)
            return ('Work session: %d package%s open and free (%s); the agent will ask which one to take.'
                    % (len(free), ' is' if len(free) == 1 else 's are', names),
                    '## This session holds no package yet\nThis project works in packages, and this session is a work '
                    'session that holds none yet, so it records nothing. Open and free: %s. Ask the user which one to '
                    'take, then run rs-track take <package>. This session plans only when the user asks it to (rs-track '
                    'plan).' % names)
        return ('Nothing to work on: %s.' % counts_words(counts),
                '## This session holds no package yet\nNothing to work on: %s. Tell the user so; planning packages is '
                'theirs to start (rs-track plan in this session when they ask for it).' % counts_words(counts))

    def planning_head(self):
        return ('## This session plans\nThis session is the planning session: it holds the project. Define the task with '
                'the user, record the project\'s description with rs-track project describe, and write the packages and '
                'their charters with rs-track package add, package charter, package done and package close. rs-track '
                'release gives the project back.')

    def work_head(self, piece, what):
        if piece['kind'] == PROJECT_KIND:
            return ('## This session holds the project\nWhat this session and its helpers record goes into the project, '
                    'one session at a time: another session reads but records nothing until this one gives the project '
                    'back (rs-track release) or ends.')
        return ('## This session works in %s\nWhat this session and its helpers record goes into %s. Work only inside '
                'its charter, and bring an idea outside it to the user as a suggestion. rs-track release gives it back.'
                % (what, what))

    def description(self, holds_project):
        """The project's description, for every session; when it has none, one line that says so: a session that holds
        the project is told to record it, any other to tell the user, and who records it."""
        text = project_description(self.s)
        if text:
            return "## The project's description\n%s" % text
        return DESCRIBE_LINE if holds_project else NO_DESCRIPTION_LINE % self.keeper()

    def keeper(self):
        """Who records the project's description and its report, in words."""
        return 'the planning session' if self.planner else 'the session that holds the project'

    def behind(self, holds_project):
        """One line when packages (in any state) have newer reports than the project, or reports while it has none,
        with their names; None when none has. Newer is by the number of the `reported` event, never by its date: an
        imported report carries a past one."""
        own = current_report(self.s, self.s.project())
        since = own[1] if own else 0
        names = []
        for p in self.s.scopes(PACKAGE_KIND):
            found = current_report(self.s, p['id'])
            if found and found[1] > since:
                names.append(p['name'])
        if not names:
            return None
        one = len(names) == 1
        packages = '%d package%s' % (len(names), '' if one else 's')
        if own:
            text = 'The project\'s report (%s) is older than the latest report%s of %s: %s.' % (
                own[0]['handle'], '' if one else 's', packages, ', '.join(names))
        else:
            text = 'The project has no report yet, while %s %s one: %s.' % (
                packages, 'has' if one else 'have', ', '.join(names))
        again = ' again' if own else ''
        if holds_project:
            todo = 'After talking with the user, write it%s with rs-track report.' % again
        else:
            todo = 'Tell the user so: %s writes it%s with them.' % (self.keeper(), again)
        return "## The project's report\n%s %s" % (text, todo)

    def charter(self, piece):
        """A package's charter (the project's description is a part of its own, `description`)."""
        if piece['kind'] == PROJECT_KIND:
            return None
        text = piece['data'].get('charter')
        return '## The charter\n%s' % (text.strip() if text else 'None was written.')

    def report(self, scope_id):
        """(the part on the current report, the event after which "what changed" starts)."""
        found = current_report(self.s, scope_id)
        if found is None:
            return '## The current report\nThere is no report here yet.', 0
        piece, since = found
        d = piece['data']
        lines = ['## The current report',
                 '%s, written by %s. A first rs-track report here carries over each of the headline, the context and '
                 'what is not settled that it leaves out (never the body).'
                 % (piece['handle'], _runtime_words(self.s.worker(piece['made_by']))),
                 'Headline: %s' % d['headline'], 'Context: %s' % d['context'],
                 'Not settled: %s' % (d.get('unsure') or 'nothing written')]
        if d.get(REPORT_BODY):
            lines.append('Body: a written analysis (rs-track show %s prints it).' % piece['handle'])
        lines.append('Bullets:')
        bullets = [r['other'] for r in self.s.relations(piece['id'])
                   if r['direction'] == 'out' and r['relation'] == 'includes']
        for o in bullets:
            f = self.s.piece(o['id'])
            lines.append('- %s "%s": %s, %s, mark %s (%s)' % ((f['handle'], f['name'], f['data'].get('level'), f['state'])
                                                              + finding_mark(self.s, f['id'])))
        if not bullets:
            lines.append('None (no major finding was here when it was written, and none was put in).')
        return '\n'.join(lines), since

    def unreported(self, scope_id, piece, since):
        """The note when the session that held this before this one (and before the rows it continues, which are this
        session's own) raised findings here, since it took it, that are newer than the current report (`since`, its
        latest `reported` event): it ended, or its process ended, without giving it back by rs-track release. A
        report written here since then covers them."""
        mine, _ = continued_chain(self.s, self.session['id'], scope_id)     # this session and the rows it continues
        took = [e for e in self.s.events(TOOK, work_id=scope_id) if e['session_id'] not in mine]
        if not took:
            return None
        raised = self.s.events(RAISED, session_id=took[-1]['session_id'], scope_id=scope_id, type='finding',
                               after=max(took[-1]['number'], since))
        if not raised:
            return None
        what = 'the project' if piece['kind'] == PROJECT_KIND else 'package %s' % piece['name']
        them = 'it' if len(raised) == 1 else 'them'
        return ('## Not in a report\nThe session that held %s before this one, %s, raised %s here and gave %s back '
                'without a report written after %s, so the current report does not cover %s. This session\'s report '
                'does: rs-track report writes it, with the major findings as its bullets.'
                % (what, _runtime_words(self.s.worker(took[-1]['session_id'])), _findings_words(raised),
                   'the project' if piece['kind'] == PROJECT_KIND else 'the package', them, them))

    def packages(self):
        lines = ['## Packages']
        rows = package_rows(self.s)
        if not rows:
            lines.append('None yet: the planning session adds them (rs-track package add).')
        for p, h, live in rows:
            found = current_report(self.s, p['id'])
            lines.append('- %s: %s; %s; its report: %s' % (
                p['name'], p['state'], 'held by %s' % _session_words(h) if live else 'free',
                found[0]['data']['headline'] if found else 'none yet'))
        return '\n'.join(lines)

    def open_pieces(self, type, state, scope_id):
        rows = self.s.search(type=type, state=state, scope=scope_id)
        title = {'question': '## Open questions', 'decision': '## Open decisions'}[type]
        return '\n'.join([title] + ([_summary_line(r) for r in rows] or ['None.']))

    def jobs(self, scope_id):
        jobs = [j for j in self.s.jobs(scope_id) if j['state'] != DONE]
        return '\n'.join(['## Jobs not marked done'] + (job_lines(self.s, jobs) or ['None.']))

    def room(self, parts):
        """The characters left for the last part under the limit, after `parts`; without a limit (`rs-track start`),
        the limit itself for that part alone."""
        if self.limit is None:
            return START_TEXT_LIMIT
        return self.limit - utf16_len('\n\n'.join(p for p in parts if p) + '\n\n' + '\n')

    def changes(self, scope_id, since, room):
        """What others changed after the current report (`since`, its latest `reported` event); this session's own
        events are left out. With no report there is nothing to count from. Within `room`, the events are read and
        formatted, oldest first, only while their lines fit; the rest are counted."""
        if not since:
            return '## What changed\nNo report has been written here yet, so there is nothing to count changes from.'
        head = '## What changed since the report'
        lines, used = [], utf16_len(head)
        events = self.s.changes_one_by_one(since, not_by=self.session['id'], scope=scope_id)
        for e in events:
            if e['field'] in TAIL_QUIET_FIELDS:
                continue
            line = _change_line(self.s, e)
            if used + 1 + utf16_len(line) > room:
                break
            lines.append(line)
            used += 1 + utf16_len(line)
        else:
            return '\n'.join([head] + (lines or ['Nothing.']))
        events.close()
        more = self.s.count_changes(since, not_by=self.session['id'], scope=scope_id) - len(lines)
        while lines and used + 1 + utf16_len(START_MORE_LINE % more) > room:
            used -= 1 + utf16_len(lines.pop())
            more += 1
        return '\n'.join([head] + lines + [START_MORE_LINE % more])


def _answer(exit, text, handle=None, changes=()):
    return {'exit': exit, 'text': text, 'handle': handle, 'changes': list(changes)}


def actor_words(store, worker_id, ids=True):
    """Who did something, in words that tell a reader who that was: the user; a session by its kind and what it works
    on, with its runtime and id (without them when not `ids`); a helper by its session; a check's run by its name."""
    w = store.worker(worker_id)
    if w['mode'] == 'researcher':
        return 'the user'
    if w['mode'] == 'subagent':
        return 'a helper of %s' % actor_words(store, w['parent_id'], ids)
    if w['mode'] != 'session':
        return w['name']
    if w['kind'] == PLANNING_KIND:
        who = 'the planning session'
    else:
        p = store.piece(w['holds_id'] or w['scope_id'])
        who = 'the work session on %s' % ('the project' if p['kind'] == PROJECT_KIND else 'package %s' % p['name'])
    return '%s (%s)' % (who, _runtime_words(w)) if ids else who


# The fields a check's outcome sets whose new value its `checked` line carries, so that a session reading only the
# lines (`rs-track news`) learns what the checks concluded: the finding's mark and its reason, the check's outcome. A
# check's text and state are left out (the text is long; `rs-track show` has it).
CHECKED_VALUE_FIELDS = ('mark', 'mark_reason', 'outcome')


def _change_line(store, e):
    if e['field'] == PAGE:
        # One line per page: who wrote it, from which report, and whether it was kept although it failed the check;
        # never its text (rs-track show prints it).
        return '  %s %s "%s": its page was %s by %s%s%s' % (
            e['handle'], e['type'], e['name'], 'written' if e['verb'] == EDITED else e['verb'],
            actor_words(store, e['actor_id']),
            ' from report %s' % e['other_handle'] if e['other_handle'] else '',
            ' (kept although the check found what it lacks: rs-track show %s lists it)' % e['handle']
            if e['note'] else '')
    if e['verb'] == KEPT_VERB and e['field'] == KEPT_OVER:
        return '  %s %s "%s": kept as it reads, over the referee\'s objection, by %s' % (
            e['handle'], e['type'], e['name'], actor_words(store, e['actor_id']))
    line = '  %s %s "%s": %s' % (e['handle'] or '-', e['type'] or '', e['name'] or '', e['verb'])
    if e['verb'] in LINK_VERBS:
        line += ' %s' % _link_words(e)
    elif e['field']:
        line += ' ' + e['field']
        if e['verb'] == CHECKED and e['field'] in CHECKED_VALUE_FIELDS and e['after'] is not None:
            value = checks.single_line(str(e['after']))
            line += ': ' + ('"%s"' % value if e['field'] == 'mark_reason' else value)
        elif e['verb'] == ANSWERED and e['field'] == 'chosen' and e['after']:
            line += ': "%s"' % chosen_words(store.piece(e['work_id'])['data']['options'], e['after'])
    return line + ' by %s' % actor_words(store, e['actor_id'])


# The mark that ends an answer's line cut at the length of a mark's line of reason (`checks.MARK_REASON_MAX_CHARS`):
# an option's text is the session's own one or two sentences, so the same bound keeps the line short in `rs-track
# news` and leaves what was chosen readable.
CHOSEN_CUT = ' [cut; rs-track show on the decision gives its options whole]'


def chosen_words(options, chosen):
    """What an answer chose, on one line: the text of each chosen option (numbered from 1), cut to the length of a
    mark's line of reason."""
    text = checks.single_line('; '.join(options[n - 1]['text'] for n in chosen if 1 <= n <= len(options)))
    if len(text) <= checks.MARK_REASON_MAX_CHARS:
        return text
    return text[:checks.MARK_REASON_MAX_CHARS - len(CHOSEN_CUT)].rstrip() + CHOSEN_CUT


FAILED_TEXT = ('The tracking service hit an error of its own, and nothing of this call was kept. '
               'Its log has the details; the same call can be tried again.')


def process_start(pid):
    """The start time of a process (field 22 of /proc/<pid>/stat, as text), or None when it is gone or a zombie.

    A pid with the same start time is the same process; a reused pid has another start time.
    """
    try:
        with open('/proc/%d/stat' % pid, 'rb') as f:
            raw = f.read().decode('ascii', 'replace')
    except OSError:
        return None
    fields = raw[raw.rfind(')') + 2:].split()      # the fields after the command name: state, ppid, ...
    if len(fields) < 20 or fields[0] == 'Z':
        return None
    return fields[19]


class Saver:
    """Saves runtimes' files into the record, one at a time, on a thread of its own.

    An event queues a file and is answered at once; the file is saved afterwards. Reading it, leaving out what its
    runtime leaves out and packing it run outside the store's lock; only the insert of the packed record takes it,
    so no call and no event waits for a large file.
    """

    def __init__(self, store):
        self.store = store
        self._queue = queue.Queue()
        # A daemon thread, so that a service that fails before `stop` still ends; `stop` waits for it otherwise.
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def put(self, worker_id, runtime, path):
        self._queue.put((worker_id, runtime, path))

    def _run(self):
        while True:
            item = self._queue.get()
            if item is None:
                return
            self._save(*item)

    def _save(self, worker_id, runtime, path):
        try:
            packed, size = READERS[runtime].save(path)
        except FileNotFoundError:
            print('tracking service: %s is gone, so the record of worker %s was not saved.' % (path, worker_id),
                  file=sys.stderr, flush=True)
            return
        except Unreadable as e:
            print('tracking service: the record of worker %s was not saved: %s' % (worker_id, e.sentence),
                  file=sys.stderr, flush=True)
            return
        except Exception:
            # One file that fails must not end the saving of the others.
            traceback.print_exc()
            return
        try:
            self.store.save_message(worker_id, packed, size)
        except Exception:
            traceback.print_exc()

    def stop(self):
        """Finish the save in progress and save nothing more.

        A save that has begun is finished, because its file is read and packed already in part and the insert is
        one short transaction. Saves still queued are dropped: their rows are `done` with no record saved after
        their end, which is what the start-up look saves at the service's next start.
        """
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        self._queue.put(None)
        self._thread.join()


# ------------------------------------------------------------------ waking a session

# A session's wake file: `wake/<runtime>-<the runtime's session id>` under the data folder. The service writes the
# number of the latest event into it when something is recorded that the session waits for (a check of a finding it
# raised ended); the session's runtime watches the file and wakes the session when it names news. Claude Code's hooks
# (rs-track-wake) and the pi extension (rs-track.ts) work the name out themselves, so these mirror theirs.
WAKE_DIR = 'wake'
# The characters a session id may have to name a file: anything else gets no file and is never woken.
WAKE_ID_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-')


def wake_name(runtime, runtime_id):
    """The wake file's name of a session, or None when its id is not safe as a file name."""
    if not (isinstance(runtime_id, str) and runtime_id and set(runtime_id) <= WAKE_ID_CHARS):
        return None
    return '%s-%s' % (runtime, runtime_id)


class Wakes:
    """The sessions' wake files. A file names news while it holds a number; with no news there is no file.

    News is written whole, through a temporary name and a rename (Claude Code's watch runs its hook once for a file
    renamed onto the watched path, measured), and only a newer number replaces an older one. A session's call that
    moves its "what others changed" mark clears the file, only when the number in it is not newer than the latest
    event that call showed. Writing and clearing take this lock, which is never held together with the store's: both
    run after the transaction they depend on has ended, so an outcome recorded while a call runs is either seen by
    that call or still named in the file afterwards. A file that cannot be written or removed wakes nobody: the
    session is told at its next call.
    """

    def __init__(self, data_dir):
        self.folder = Path(data_dir) / WAKE_DIR
        # Made when the service starts, before any session: Claude Code's watch of a file whose folder does not
        # exist when the session starts never runs its hook, not even once the folder and the file appear
        # (measured). The hooks themselves create nothing.
        self.folder.mkdir(exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, row):
        name = wake_name(row['runtime'], row['runtime_id'])
        return None if name is None else self.folder / name

    @staticmethod
    def _number(path):
        try:
            text = path.read_text().strip()
        except (OSError, UnicodeDecodeError):
            return None
        return int(text) if text.isascii() and text.isdigit() else None

    def write(self, row, number):
        path = self._path(row)
        if path is None:
            return
        with self._lock:
            try:
                have = self._number(path)
                if have is not None and have >= number:
                    return
                tmp = self.folder / ('.%s.tmp' % path.name)
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
                with open(fd, 'w') as f:
                    f.write('%d\n' % number)
                os.replace(tmp, path)
            except OSError as e:
                print('The wake file %s was not written (%s): the session is told at its next call.'
                      % (path, e.strerror), file=sys.stderr)

    def clear(self, row, seen):
        path = self._path(row)
        if path is None:
            return
        with self._lock:
            have = self._number(path)
            if have is None or have > seen:
                return
            try:
                path.unlink()
            except OSError as e:
                print('The wake file %s was not cleared (%s): the session may be woken once more.'
                      % (path, e.strerror), file=sys.stderr)


def failure_words(e):
    """An unexpected failure of the service's own, named on one line: its kind and its message."""
    return checks.single_line('%s: %s' % (type(e).__name__, e)) if str(e) else type(e).__name__


class Checker:
    """Starts the checks of raised findings, waits for each and records its outcome (checks.py has the list, how each
    is started and read, and the mark's rule).

    A raise records each check's row, its link and its run's row in its own transaction (`raised`) and hands the
    starts to this thread once that transaction is kept, so the call is answered at once and the checks start after
    it, in the order of the raises. Each check runs as a child that leads its own session and process group; a daemon
    thread per check waits for it, so ending the service never waits for a check. Its result is read outside the
    store's lock and written in one transaction (`_record`); a result for a check that is no longer running
    (superseded, or the service is ending) is dropped. The store's lock is never held while a check runs, while its
    result is read, or while a process is ended.

    A referee's objection gets a second reading (checks.py), recorded in the transaction of the objection and started
    after it as a check is, and waited for and recorded the same way; a narrower claim it confirms replaces the
    finding's statement in the transaction of its outcome, and the finding's checks are recorded again then, marked as
    following the replaced text (their runs' `replaced`), so that a referee's objection to it gets no second reading.
    A second reading that disagrees, and a referee's objection to a replaced text, are a decision for the user instead
    (`_decide`), recorded in the transaction of that outcome.
    """

    def __init__(self, service):
        self.service, self.store = service, service.store
        self.folder = Path(self.store.data_dir) / checks.CHECKS_DIR
        self._guard = threading.Lock()      # held while a transaction of the checks runs; `stop` takes it
        self.ending = False                 # set by `stop`: nothing more is written or started
        self._queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ---------------------------------------------------------- inside a raise's transaction

    def raised(self, ctx, finding_id):
        """Record the checks of a raise, inside its transaction (`record_checks`, by the caller, its runs launched by
        the caller), under the runtime of the session that raises, else of the session that recorded the finding: what
        a reading run uses while no agent is chosen for the referee (checks.run_agent, at each run's start). Returns
        what starts them once the transaction is kept."""
        s = self.store
        if ctx.session is not None:
            runtime = ctx.session['runtime']
        else:
            maker = s.worker(s.piece(finding_id)['made_by'])
            if maker['mode'] == 'subagent':
                maker = s.worker(maker['parent_id'])
            runtime = maker['runtime'] if maker['mode'] == 'session' else None
        return self.record_checks(ctx.me, ctx.me, finding_id, runtime)

    def record_checks(self, actor_id, launcher_id, finding_id, runtime, replaced=False):
        """Record a finding's checks, inside the caller's transaction, by `actor_id`: the checks of the finding still
        running (a second reading too) become "no result" (superseded) and their runs `done`; each check of the list
        gets its row (running), its `checks` link and its run's worker row (mode job, launched by `launcher_id`, under
        `runtime`). `replaced`: the checks follow a text the service replaced, which their runs' rows say (`replaced`),
        so that a referee's objection then gets no second reading. Returns what starts them once the transaction is
        kept: the ended runs ended by their groups, then each check started."""
        s = self.store
        ended = []
        for c in finding_checks(s, finding_id):
            if c['state'] == checks.RUNNING:
                s.edit(actor_id, c['id'], 'body', SUPERSEDED, verb=CHECKED)
                s.edit(actor_id, c['id'], 'state', checks.NO_RESULT, verb=CHECKED)
                for run in s.runs(checks.RUN_KINDS, state=RUNNING):
                    if run['data'].get('check') == c['id']:
                        s.update_worker(run['id'], state=DONE, ended=True)
                        ended.append(run['id'])
        p = s.piece(finding_id)
        figures = figure_files(s, finding_id)
        attached = attached_files(s, finding_id)
        sources = source_files(s, finding_id)
        text = finding_text(s, p, [name for _, name in figures], {sid: name for _, name, sid in sources},
                            {fid: name for _, name, fid in attached})
        jobs = []
        for entry in checks.CHECKS:
            s.define_kind(entry.runner, 'worker', entry.runner_words)
            cid, _ = s.record(actor_id, 'check', entry.kind, '%s of "%s"' % (entry.kind, p['name']),
                              state=checks.RUNNING, scope_id=p['scope_id'])
            s.link(actor_id, cid, 'checks', finding_id)
            data = {'check': cid, 'finding': finding_id, 'kind': entry.kind, 'runtime': runtime,
                    'folder': str(self.folder / cid)}
            if replaced:
                data['replaced'] = True
            rid = s.add_run(launcher_id, p['scope_id'], entry.runner, entry.runner_name, data)
            jobs.append(dict(data, run=rid, rerun=p['data']['rerun'], text=text,
                             files=figures + [(digest, name) for digest, name, _ in attached + sources]))
        return lambda: self._queue.put((ended, jobs))

    # ---------------------------------------------------------- the starting thread

    def _run(self):
        while True:
            item = self._queue.get()
            if item is None:
                return
            ended, jobs = item
            try:
                for rid in ended:
                    row = self._write(lambda: json.loads(self.store.worker(rid)['data']))
                    if row is not None:
                        checks.end_run(row.get('pid'), row.get('pid_start'), row.get('check'))
                for job in jobs:
                    self._start(job)
            except Exception:
                # One raise whose checks fail to start must not stop the starting of the others.
                traceback.print_exc()

    def _write(self, fn):
        """`fn()` in one transaction of the store, or None (and nothing) once the service is ending."""
        with self._guard:
            if self.ending:
                return None
            with self.store.transaction():
                return fn()

    def _job(self, job):
        return dict(job, record=self.service.record, workspace=self.service.workspace)

    def _left(self, run):
        """The job of a run a previous service left, from its row, with the `agent` it was started on (in `runtime` of
        the data alone, for a run an earlier version started)."""
        return self._job(dict(run['data'], run=run['id'], agent=run['runtime'] or run['data'].get('runtime')))

    def _start(self, job):
        """Start one check. A failure of the service's own while it starts (not the check's: its command that cannot
        be started is "no result" as well, with its own reason) ends the run if it was started and makes the check
        "no result" naming the failure, so that it never stays running."""
        job = self._job(job)
        started = []            # the run's Popen, once it is started
        try:
            self._begin(job, started)
        except Exception as e:
            traceback.print_exc()
            if started:
                self._end_own(started[0])
            self._record(job, checks.NoResult('the tracking service failed while starting it (%s)' % failure_words(e)))

    @staticmethod
    def _end_own(proc):
        """End a run this service started and has not waited for, by its group: the group's number is the run's pid,
        which no other process can have while the Popen is not waited for."""
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()

    def _begin(self, job, started):
        if not self._write(lambda: self.store.piece(job['check'])['state'] == checks.RUNNING):
            return
        entry, folder = checks.ENTRIES[job['kind']], Path(job['folder'])
        given_folder = folder / checks.GIVEN_DIR    # apart from the run's output, which its task never names
        if job['kind'] == checks.SECOND_KIND:
            # What the referee was given, as its own folder holds it, and the referee's whole answer.
            try:
                given = checks.referee_given(job['objected'])
            except checks.NoResult as e:
                return self._record(job, e)
            given.append((checks.OBJECTION_FILE, job['objection'].encode()))
        else:
            given = [(checks.FINDING_FILE, job['text'].encode())]
        try:
            self.folder.mkdir(exist_ok=True)
            folder.mkdir()
            given_folder.mkdir()
            for name, content in given:
                self._new_file(given_folder / name, content)
            if entry.task:
                task = Path(__file__).with_name(entry.task).read_text().replace('{folder}', str(given_folder))
                self._new_file(given_folder / entry.task, task.encode())
            for digest, name in job.get('files', ()):     # the figures, the attached files, the sources' files
                found = self._write(lambda: self.store.figure(digest))
                if found is not None:
                    packing, content, _media = found
                    self._new_file(given_folder / name, zlib.decompress(content) if packing == 'zlib' else content)
        except OSError as e:
            return self._record(job, checks.NoResult('its folder %s could not be written (%s)' % (folder, e.strerror)))
        try:
            argv, merge, agent = entry.start(job)
        except checks.NoResult as e:
            return self._record(job, e)
        try:
            proc = checks.spawn(argv, folder, job['workspace'], checks.check_env(os.environ, job['check']), merge)
        except OSError as e:
            return self._record(job, checks.NoResult('%s could not be started: %s' % (argv[0], e.strerror)))
        started.append(proc)
        begun, job = process_start(proc.pid), dict(job, agent=agent)

        def keep():
            self.store.update_worker(job['run'], runtime=agent, data={'pid': proc.pid, 'pid_start': begun})
            return self.store.piece(job['check'])['state'] == checks.RUNNING
        kept = self._write(keep)
        if kept is None:
            # The service is ending: no pid was recorded, so the next start could not find this run. End it here.
            return self._end_own(proc)
        if kept is False:
            checks.end_run(proc.pid, begun, job['check'])       # the finding was raised again while it started
        threading.Thread(target=self._wait, args=(proc, job), daemon=True).start()

    @staticmethod
    def _new_file(path, content):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        with open(fd, 'wb') as f:
            f.write(content)

    def _wait(self, proc, job):
        proc.wait()
        self._result(job)

    def _result(self, job):
        """Read a run's result from its folder (outside the store's lock) and record it. A failure of the service's
        own while it reads makes the check "no result" naming the failure, so that it never stays running."""
        status = None
        try:
            status = checks.read_exit(job['folder'])
            if status is None:
                raise checks.NoResult('it ended without an exit status: its process group was ended')
            result = checks.ENTRIES[job['kind']].read(job, status)
        except checks.NoResult as e:
            result = e
        except Exception as e:
            traceback.print_exc()
            result = checks.NoResult('the tracking service failed while reading its result (%s)' % failure_words(e))
        self._record(job, result, status)

    def _record(self, job, result, status=None):
        """The outcome of a check or of a second reading, in one transaction: its outcome, text and state (`done`, or
        `no result`), the run's row `done` with its exit status, what follows from it (a referee's objection: its
        second reading, `_second`; a second reading: the claim it confirmed applied, `_apply`; a disputed objection: a
        decision for the user, `_decide`), and the finding's mark, each written by the run's own worker row. What
        follows is started once the transaction is kept, then the session that raised the finding is told (and the
        session a decision is for, when it is a later one that continues it). A check that is no longer running is
        left as it is."""
        s = self.store

        def write():
            if s.piece(job['check'])['state'] != checks.RUNNING:
                return None
            run = s.worker(job['run'])
            if isinstance(result, checks.NoResult):
                s.edit(run['id'], job['check'], 'body', result.reason, verb=CHECKED)
                s.edit(run['id'], job['check'], 'state', checks.NO_RESULT, verb=CHECKED)
            else:
                outcome, text = result
                s.edit(run['id'], job['check'], 'outcome', outcome, verb=CHECKED)
                s.edit(run['id'], job['check'], 'body', text, verb=CHECKED)
                s.edit(run['id'], job['check'], 'state', checks.DONE, verb=CHECKED)
            s.update_worker(run['id'], state=DONE, ended=True, data={'status': status} if status is not None else None)
            follows = (self._apply(job, run, result) if job['kind'] == checks.SECOND_KIND
                       else self._second(job, run, result))
            decided = self._decide(job, run, result)
            update_mark(s, run['id'], job['finding'])
            raiser = s.worker(run['parent_id'])
            if raiser['mode'] == 'subagent':
                raiser = s.worker(raiser['parent_id'])     # a helper's raise: its session waits for it
            return raiser, s.latest_event(), follows, decided
        told = self._write(write)
        if told is not None:
            raiser, event_number, follows, decided = told
            if follows is not None:
                follows()
            self.service.check_ended(raiser, event_number)
            if decided is not None and decided['id'] != raiser['id']:
                self.service.wake(decided, event_number)    # the decision is for a session that continues it

    def _second(self, job, run, result):
        """Inside `_record`'s transaction, after a check's outcome: when it is a referee's objection to a finding still
        major and not withdrawn, and the check does not follow a text the service replaced, record its second reading
        (its row, running, and its `checks` link, by the worker row that launched the referee's run, as a raise records
        a check's; its run's worker row, launched by that same row, its data naming the referee's check it `reads` and
        that check's `verdict`).
        Returns what starts it once the transaction is kept, or None."""
        s = self.store
        if (isinstance(result, checks.NoResult) or job['kind'] != checks.REFEREE_KIND
                or result[0] not in checks.BY_KIND[checks.REFEREE_KIND].objections or job.get('replaced')):
            return None
        p = s.piece(job['finding'])
        if not objection_open(p):
            return None
        s.define_kind(checks.SECOND_RUNNER, 'worker', checks.SECOND_WORDS)
        sid, _ = s.record(run['parent_id'], 'check', checks.SECOND_KIND, '%s of "%s"' % (checks.SECOND_KIND, p['name']),
                          state=checks.RUNNING, scope_id=p['scope_id'])
        s.link(run['parent_id'], sid, 'checks', p['id'])
        data = {'check': sid, 'finding': p['id'], 'kind': checks.SECOND_KIND, 'runtime': job['runtime'],
                'folder': str(self.folder / sid), 'reads': job['check'], 'verdict': result[0]}
        rid = s.add_run(run['parent_id'], p['scope_id'], checks.SECOND_RUNNER, checks.SECOND_NAME, data)
        second = dict(data, run=rid, objected=job['folder'], objection=result[1])
        return lambda: self._queue.put(([], [second]))

    def _apply(self, job, run, result):
        """Inside `_record`'s transaction, after a second reading's outcome: the claim it confirmed replaces the
        finding's statement when the referee's verdict was overreaches, the second reading agrees (the referee's
        narrower claim) or rewords it (its own claim), the finding is still major and not withdrawn, it was not amended
        since the referee's result, and the referee's check is still the one its objection rests on. The statement is
        amended by the second reader's run, as `amend` does, and with it the name of a finding that was named by its
        statement, with a dated line in every report that includes the finding; then the finding's checks are recorded again as a raise records them, by and launched by the worker row
        that launched the referee's run, marked as following a replaced text. Returns what starts them once the transaction is kept, or None (nothing
        replaced: the finding stays objected)."""
        s = self.store
        if isinstance(result, checks.NoResult) or result[0] not in ('agrees', 'reworded'):
            return None
        referee = s.piece(job['reads'])
        if referee['data'].get('outcome') != 'overreaches':
            return None
        p = s.piece(job['finding'])
        if objection_gone(s, p, job['reads']) is not None:
            return None
        if result[0] == 'agrees':
            claim, note = checks.parse_verdict(referee['data'].get('body', '')).get('narrower'), REPLACED_AGREES
        else:
            claim, note = checks.parse_review(result[1], 'overreaches').get('claim'), REPLACED_REWORDED
        if not claim:
            return None
        return self.replace_statement(run['id'], p, claim, note, run['parent_id'], job['runtime'])

    def replace_statement(self, actor_id, p, claim, note, launcher_id, runtime):
        """Replace the finding `p`'s statement with `claim`, inside the caller's transaction: amended by `actor_id`
        with `note`, as `amend` does, and with it the name of a finding that was named by its statement, with a dated
        line in every report that includes the finding; then the finding's checks are recorded again as a raise records
        them, by and launched by `launcher_id`, under `runtime`, marked as following a replaced text. Returns what
        starts them once the transaction is kept."""
        s = self.store
        s.edit(actor_id, p['id'], 'statement', claim, verb=AMENDED, note=note)
        rename_with_text(s, actor_id, p, claim, verb=AMENDED, note=note)
        report_lines(s, actor_id, p['id'], 'had its statement amended')
        return self.record_checks(launcher_id, launcher_id, p['id'], runtime, replaced=True)

    def _decide(self, job, run, result):
        """Inside `_record`'s transaction, after a check's outcome: a decision for the user on a disputed objection
        (`objection_decision`), recorded by the run, when a second reading disagrees with the referee's objection it
        read, or when a referee's check that follows a text the service replaced objects to it; only while that
        objection is the finding's (`objection_gone`) and while no such decision is open for the finding. Returns the
        session the decision is for, or None."""
        s = self.store
        if isinstance(result, checks.NoResult):
            return None
        if job['kind'] == checks.SECOND_KIND and result[0] == 'disagrees':
            about, review = job['reads'], checks.parse_review(result[1], job['verdict'])
        elif (job['kind'] == checks.REFEREE_KIND and job.get('replaced')
              and result[0] in checks.BY_KIND[checks.REFEREE_KIND].objections):
            about, review = job['check'], None
        else:
            return None
        p = s.piece(job['finding'])
        if objection_gone(s, p, about) is not None or objection_decision_open(s, p['id']):
            return None
        return objection_decision(s, run['id'], run['parent_id'], p, s.piece(about), review)

    # ---------------------------------------------------------- the service's start and end

    def look(self):
        """The runs a previous service left running, at the start, before any call: a run whose group still lives
        (`checks.run_identity`) is ended and is "no result" (restarted); a run whose group is gone and whose exit
        status is in its folder finished while no service ran, and its result is read and recorded as usual; any
        other is "no result". A process that cannot be told to be the run's is never ended. Each finding's mark is
        worked out again with its check's outcome."""
        for run in self._write(lambda: self.store.runs(checks.RUN_KINDS, state=RUNNING)) or []:
            d, job = run['data'], self._left(run)
            pid, start = d.get('pid'), d.get('pid_start')
            if isinstance(pid, int) and start is not None and checks.run_identity(pid, start, d['check']) == 'ours':
                checks.end_run(pid, start, d['check'])
                self._record(job, checks.NoResult(RESTARTED))
            elif checks.read_exit(d['folder']) is not None:
                self._result(job)
            else:
                self._record(job, checks.NoResult(RESTARTED))

    def stop(self):
        """Write and start nothing more. A check that runs keeps running; the next service's start looks at it."""
        with self._guard:
            self.ending = True
        self._queue.put(None)
        self._thread.join()


# ------------------------------------------------------------------ the editor
#
# After a session records its report with `rs-track report`, the editor writes two pages from it for the user: the
# report's own page and the page of the package (or the project) the session worked in, amended (checks.py has its
# command line, the reading of its answer and the check of its pages). Its run is a worker row of mode job and kind
# `editor`, launched by the session that reported, in that package: it is recorded in the report's transaction and
# started once that transaction is kept, as a check's run is. One editor runs at a time in a package (both amend
# the same page): a report recorded while the package's editor runs gets a run row in the state `waiting`, started
# when that one ends; a report recorded again while its own run still waits adds none (the waiting run reads the
# report as it is when it starts). Reports recorded at an import get no editor. Its row's data says which report it
# is for (`report`), its package (`scope`), the runtime of the session that reported (`runtime`: what it runs on while
# no agent is chosen for the editor, checks.run_agent), its folder, which run of it this is (`attempt`: 1, or 2
# when its first pages failed the check and it was asked again), and once it ended its `outcome`
# (EDITOR_KEPT, EDITOR_KEPT_LACKING, or checks.NO_RESULT) with the `reason` of a run with no result, or what the kept
# pages still lack (`problems`: {report, scope}). A run may also flag what it found missing, unclear or contradictory:
# each flag is a note of kind checks.FLAG_KIND by the run, joined to the report by "led to" (the report's Discussion),
# and the session that reported is told and woken; its notes in reply, joined to the report the same way, and the
# report's page as it stood are given to the report's next run, with those of the earlier reports of the sessions the
# reporting session continues (`earlier_reports`).

PAGE = 'page'                       # a report's and a scope's field: the editor's page (Markdown), with its versions
PAGE_PROBLEMS = 'page_problems'     # beside it: what the page lacks when it was kept although it failed the check
EDITED = 'edited'                   # the verb of a page's version the editor wrote
# An editor run's outcomes: its pages kept as they passed the check; kept with what the second answer still lacks
# (PAGE_PROBLEMS); or no result, with its reason, and nothing kept.
EDITOR_KEPT, EDITOR_KEPT_LACKING = 'kept', 'kept with problems'
# The fields whose version is told on the line of the version it goes with (a page's), never on its own line in what
# others changed: a page's problems are written just before its page, in the same transaction.
TAIL_QUIET_FIELDS = (PAGE_PROBLEMS,)
# The project's standing writing style, as RS's harness writes it for Claude Code and for pi alike, under the home of
# the agents' user (container/harness/install.sh: `~/.claude/rules/rs-style.md`, absent for the style none). The file
# opens with the harness's three paragraphs (its title line, what it sets, how the user switches it), each followed
# by one empty line, then the style's own text: the editor gets the style's own text.
STYLE_RULE = ('.claude', 'rules', 'rs-style.md')
STYLE_RULE_TITLE = '# Writing style:'
STYLE_RULE_HEAD_PARAGRAPHS = 3


def _date(stamp):
    return (stamp or '')[:10]


def _scope_kind(p):
    return 'project' if p['kind'] == PROJECT_KIND else 'package'


def _figure_lines(store, p, files, listed, whose=''):
    """The lines of the files piece `p` shows: a figure with its file in the editor's folder (added to `files`), and
    `whose` before the file when given; any other file as attached, with no file in the folder."""
    out = []
    for r in store.relations(p['id']):
        if r['direction'] == 'out' and r['relation'] == FIGURE_RELATION:
            f = store.piece(r['other']['id'])
            listed.add(f['handle'])
            words = f['data'].get('caption') or f['name']
            if not is_figure(f):
                out.append('- Attached file %s, not a figure: %s' % (f['handle'], words))
                continue
            name = checks.FIGURE_FILE % (f['handle'], Path(f['data'].get('path', '')).suffix)
            if f['blob_hash'] and (f['blob_hash'], name) not in files:
                files.append((f['blob_hash'], name))
            out.append('- Figure %s (%sits file %s): %s' % (f['handle'], whose + '; ' if whose else '', name, words))
    return out


def _link_lines(store, p):
    """The lines of the links `link` writes from piece `p` (rests on, contradicts, led to)."""
    out = []
    for r in store.relations(p['id']):
        if r['direction'] == 'out' and r['relation'] in LINK_RELATIONS:
            o = r['other']
            out.append('- %s: %s (%s)' % (r['relation'][0].upper() + r['relation'][1:], o['handle'], o['name']))
    return out


def _standing(store, f):
    """A finding's standing in words, for the editor: withdrawn with its reason, minor, or its mark with its reason."""
    if f['state'] == FINDING_WITHDRAWN:
        why = [e['note'] for e in store.events(WITHDRAWN, work_id=f['id']) if e['note']]
        return 'withdrawn' + (': %s' % why[-1] if why else '')
    if f['data'].get('level') != MAJOR:
        return 'minor: not raised, so not checked'
    mark, reason = finding_mark(store, f['id'])
    if mark == checks.OBJECTED:
        return 'objected: %s' % reason
    if mark == checks.KEPT_OVER_OBJECTION:
        return 'kept over objection: %s' % reason
    if mark == checks.NOT_CHECKED:
        return 'not checked (%s)' % reason
    return mark


def _piece_words(store, p):
    """What a piece is, in a few words, for the editor's list of pieces that lie elsewhere."""
    if p['type'] == 'finding':
        return '%s finding, in %s' % (p['data'].get('level'), _scope_words(store, p['scope_id']))
    if p['type'] == 'scope':
        return p['kind']
    if p['type'] == 'file' and p['kind'] == 'figure' and not is_figure(p):
        what = 'file, not a figure'
    elif p['type'] in ('reference', 'file', 'note'):
        what = p['kind']
    else:
        what = p['type']
    return '%s, in %s' % (what, _scope_words(store, p['scope_id'])) if p['scope_id'] else what


def _quoted(text):
    """A charter (Markdown with sections of its own) as a quote inside the editor's list of pieces."""
    return '\n'.join('> ' + x for x in text.strip().split('\n'))


def _sessions_of(store, scope_id):
    """The sessions that took a package or the project, in the order they first took it."""
    seen = []
    for e in store.events(TOOK, work_id=scope_id):
        if e['session_id'] and e['session_id'] not in seen:
            seen.append(e['session_id'])
    return [store.worker(sid) for sid in seen]


def _span(w):
    return _date(w['started_at']) + (' to %s' % _date(w['ended_at']) if w['ended_at'] else '')


def _number(handle):
    return int(handle[1:])


def earlier_reports(store, report_id):
    """The reports the sessions that the report's session continues wrote before in the same package (or the project):
    a session continued under a new id (closed and opened again) writes a report of its own, and those reports are
    this one's earlier versions for the editor. Each as (id, handle), oldest first; none for a session that continues
    no other."""
    recorded = store.events('recorded', work_id=report_id)
    sid = recorded[0]['session_id'] if recorded else None
    scope = store.piece(report_id)['scope_id']
    found, seen = {}, set()
    while sid is not None and sid not in seen:
        seen.add(sid)
        w = store.worker(sid)
        sid = w['continues_id'] if w else None
        if sid is not None:
            for e in store.events('recorded', session_id=sid, scope_id=scope, type='report'):
                found[e['work_id']] = e['handle']
    found.pop(report_id, None)
    return sorted(found.items(), key=lambda x: _number(x[1]))


def discussion_notes(store, report_id):
    """The notes on a report's Discussion: those joined with it by "led to" either way (the editor's flags, and the
    notes in reply), in the order they were recorded."""
    found = {r['other']['id']: r['other'] for r in store.relations(report_id)
             if r['relation'] == 'led to' and r['other']['type'] == 'note'}
    return sorted(found.values(), key=lambda o: _number(o['handle']))


def discussion_text(store, report_id):
    """discussion.md: the Discussion so far of the report and of its session's earlier reports (`earlier_reports`),
    each note with what it is, which report it is on, who wrote it and when, and its text, in the order they were
    recorded; or None when the editor flagged nothing on any of them yet."""
    talk = [(o, h, rid == report_id) for rid, h in earlier_reports(store, report_id) + [(report_id, store.handle(report_id))]
            for o in discussion_notes(store, rid)]
    if not any(o['kind'] == checks.FLAG_KIND for o, _, _ in talk):
        return None
    lines = ["# The Discussion of this report so far", '',
             "What earlier runs of the editor flagged on this report, and on the earlier reports of the same session "
             "in this %s, and the notes written in reply, in the order they were recorded. A reply names the flag it "
             "answers by its handle." % _scope_kind(store.piece(store.piece(report_id)['scope_id']))]
    for o, h, this in sorted(talk, key=lambda x: _number(x[0]['handle'])):
        n = store.piece(o['id'])
        what = 'the editor\'s flag' if o['kind'] == checks.FLAG_KIND else 'a note of kind %s' % o['kind']
        on = 'this report, %s' % h if this else 'the earlier report %s' % h
        lines += ['', '## %s: %s on %s, by %s, %s' % (o['handle'], what, on, actor_words(store, n['made_by'], ids=False),
                                                     _date(n['made_at'])), '',
                  _quoted(n['data'].get('body') or n['name'])]
    return '\n'.join(lines) + '\n'


def report_page_text(store, report_id):
    """report-page.md: the report's own page, or, when it has none yet, the page of the newest of its session's earlier
    reports that has one (`earlier_reports`); None when there is none."""
    page = store.piece(report_id)['data'].get(PAGE)
    for rid, _ in reversed(earlier_reports(store, report_id) if not page else []):
        page = store.piece(rid)['data'].get(PAGE)
        if page:
            break
    return page or None


def editor_inputs(store, report_id, scope_id):
    """What the editor of a report is given, read inside the caller's transaction: {scope_kind, report (the text of
    report.md), pieces (pieces.md), page (page.md, or None), report_page (report-page.md: the report's own page as it
    stands, else its session's earlier report's, or None), discussion (discussion.md, or None), files [(hash, name)],
    the figures' files}.

    pieces.md: the project (its name and charter); the package with its state, its sessions so far and its charter
    (for the project's own report, the project so, with its packages); its questions with their state; its findings
    (statement, question, standing with the reason of an objection, who and when, what it covers, what may limit it,
    figures with their captions, the other files attached to it, what it rests on); the figures the report shows
    itself; its decisions with their options, costs and the recommended one; its notes; sources and definitions; its
    reports; its sessions and their helpers; and every other piece the report (or the page as it stands) names by
    handle."""
    s = store
    rp, scope = s.piece(report_id), s.piece(scope_id)
    kind = _scope_kind(scope)
    d = rp['data']
    bullets = [r['other'] for r in s.relations(report_id) if r['direction'] == 'out' and r['relation'] == 'includes']
    report = ['# The report', '',
              'Headline: %s' % d.get('headline', ''), '',
              'Context: %s' % d.get('context', ''), '',
              'What is not settled: %s' % (d.get('unsure') or 'nothing written'), '',
              '## The full report', '',
              (d.get(REPORT_BODY) or 'The session wrote no full report: only the headline, the context and what is '
                                     'not settled above.').strip(), '',
              "## The report's bullets", '',
              'The findings the report\'s page must mark:']
    report += ['- %s (%s finding) %s' % (b['handle'], b['level'], b['name']) for b in bullets] or ['None.']
    files, listed = [], {rp['handle'], scope['handle']}
    where = 'the project' if kind == 'project' else 'the package'
    sessions = _sessions_of(s, scope_id)
    so_far = '%d session%s so far%s' % (len(sessions), '' if len(sessions) == 1 else 's', ': ' + ', '.join(
        '%s %s' % (w['kind'], _span(w)) for w in sessions) if sessions else '')
    lines = ["# The pieces of the record this report names, and the rest of its %s" % kind, '',
             'Each piece has a handle (w<number>). Use the handle to link to a piece or to mark a sentence with a '
             'finding; never show a handle to the reader.', '',
             '## The project', '']
    project = scope if kind == 'project' else s.piece(s.project())
    if kind == 'project':
        lines.append('%s **%s** (state: %s; %s).' % (scope['handle'], scope['name'], scope['state'], so_far))
    else:
        lines.append('%s **%s**.' % (project['handle'], project['name']))
    lines += ['', 'Its charter:\n\n%s' % _quoted(project['data']['charter']) if project['data'].get('charter')
              else 'It has no charter in the record.']
    if kind == 'package':
        lines += ['', '## The package', '',
                  '%s **%s** (state: %s; %s).' % (scope['handle'], scope['name'], scope['state'], so_far), '',
                  'Its charter:\n\n%s' % _quoted(scope['data']['charter']) if scope['data'].get('charter')
                  else 'It has no charter in the record.']
    else:
        packages = s.search(type='scope', kind='package')
        if packages:
            lines += ['', '## Packages of the project', '']
            for k in packages:
                listed.add(k['handle'])
                charter = s.piece(k['id'])['data'].get('charter') or ''
                try:
                    asks = charter_sections(charter, 'the charter')['Questions'] if charter else ''
                except Refused:
                    asks = charter.strip()
                lines.append('- %s (%s) **%s**%s' % (k['handle'], k['state'], k['name'],
                                                    '. Its questions: %s' % ' '.join(asks.split()) if asks else ''))
    lines += ['', '## Questions of %s' % where, '']
    for q in s.search(type='question', scope=scope_id):
        qd = s.piece(q['id'])
        listed.add(q['handle'])
        lines.append('- %s (%s) %s%s' % (q['handle'], q['state'], qd['data'].get('text', q['name']),
                                         ' Expected before looking: %s' % qd['data']['expect']
                                         if qd['data'].get('expect') else ''))
        lines += ['  ' + x for x in _figure_lines(s, qd, files, listed)]
    if not lines[-1].startswith(('- ', '  - ')):
        lines.append('None.')
    lines += ['', '## Findings of %s' % where]
    findings = s.search(type='finding', scope=scope_id)
    if not findings:
        lines += ['', 'None.']
    for f in findings:
        fd = s.piece(f['id'])
        listed.add(f['handle'])
        q = s.piece(fd['question_id'])
        lines += ['', '### %s — %s finding: %s' % (f['handle'], fd['data'].get('level'), f['name']), '',
                  '- Statement: %s' % fd['data'].get('statement', ''),
                  '- Answers the question: %s (%s)' % (q['handle'], q['data'].get('text', q['name'])),
                  '- Standing: %s' % _standing(s, fd)]
        if any(b['id'] == f['id'] for b in bullets):
            lines.append('- A bullet of this report')
        lines.append('- Recorded by: %s, %s' % (actor_words(s, fd['made_by'], ids=False), _date(fd['made_at'])))
        if fd['data'].get('covers'):
            lines.append('- Covers: %s' % fd['data']['covers'])
        if fd['data'].get('hedge'):
            lines.append('- What may limit it: %s' % fd['data']['hedge'])
        lines += _figure_lines(s, fd, files, listed) + _link_lines(s, fd)
    lines += ['', '## Figures of the report itself', '']
    lines += _figure_lines(s, rp, files, listed, 'a figure of the report %s, not of a finding' % rp['handle']) \
        or ['None.']
    lines += ['', '## Decisions of %s' % where]
    decisions = s.search(type='decision', scope=scope_id)
    if not decisions:
        lines += ['', 'None.']
    for c in decisions:
        cd = s.piece(c['id'])
        listed.add(c['handle'])
        lines += ['', '### %s — decision (%s): %s' % (c['handle'], c['state'], cd['data'].get('ask', c['name'])), '',
                  '- Asked by: %s, %s' % (actor_words(s, cd['made_by'], ids=False), _date(cd['made_at']))]
        rec, chosen = cd['data'].get('recommended'), cd['data'].get('chosen') or []
        for n, o in enumerate(cd['data'].get('options', []), 1):
            tags = [w for w, on in (('recommended', n == rec), ('chosen', n in chosen)) if on]
            lines.append('- Option %d%s: %s Cost: %s' % (n, ' (%s)' % ', '.join(tags) if tags else '', o['text'],
                                                          o['cost']))
        lines += _link_lines(s, cd)
    lines += ['', '## Notes of %s' % where, '']
    for n in s.search(type='note', scope=scope_id):
        nd = s.piece(n['id'])
        listed.add(n['handle'])
        lines.append('- %s (%s, by %s, %s) %s' % (n['handle'], n['kind'], actor_words(s, nd['made_by'], ids=False),
                                                   _date(nd['made_at']), nd['data'].get('body', n['name'])))
        lines += ['  ' + x for x in _figure_lines(s, nd, files, listed)]
    if lines[-1] == '':
        lines.append('None.')
    lines += ['', '## Sources and definitions', '']
    for r in s.search(type='reference', scope=scope_id):
        rd = s.piece(r['id'])
        listed.add(r['handle'])
        body = rd['data'].get('body', '')
        lines.append('- %s (%s) %s%s' % (r['handle'], r['kind'], body if r['name'] == body.split('\n')[0]
                                         else '%s: %s' % (r['name'], body),
                                         ' (%s)' % rd['data']['locator'] if rd['data'].get('locator') else ''))
        lines += ['  ' + x for x in _figure_lines(s, rd, files, listed)]
    if lines[-1] == '':
        lines.append('None.')
    lines += ['', '## Reports of %s' % where, '']
    for r in s.search(type='report', scope=scope_id):
        listed.add(r['handle'])
        if r['id'] == report_id:
            lines.append("- %s (this session's report, %s) %s" % (r['handle'], _date(r['made_at']), r['name']))
            continue
        lines.append('- %s (report of %s) %s' % (r['handle'], _date(r['made_at']), r['name']))
        lines += ['  ' + x for x in _figure_lines(s, s.piece(r['id']), files, listed)]
    lines += ['', '## Sessions and their helpers', '']
    for w in sessions:
        lines.append('- %s "%s", %s, %s' % (w['kind'], w['name'], _span(w), w['state']))
        for h in s.helpers_of(w['id']):
            lines.append('  - %s "%s", %s, %s' % (h['kind'], h['name'], _date(h['started_at']), h['state']))
    if not sessions:
        lines.append('None recorded.')
    page, report_page = scope['data'].get(PAGE), report_page_text(s, report_id)
    texts = [str(d.get(f) or '') for f in REPORT_FIELDS + (REPORT_BODY,)] + [page or '', report_page or '']
    named = checks.PAGE_BARE.findall('\n'.join(texts))
    other = []
    for h in dict.fromkeys(named):
        if h in listed:
            continue
        try:
            o = s.piece(s.resolve(h))
        except Refused:
            continue            # no piece: the check names it if a page uses it
        listed.add(h)
        other.append('- %s (%s) %s' % (h, _piece_words(s, o), o['data'].get('caption') or o['name']))
        if is_figure(o) and o['blob_hash']:
            name = checks.FIGURE_FILE % (h, Path(o['data'].get('path', '')).suffix)
            files.append((o['blob_hash'], name))
            other[-1] += ' (its file %s)' % name
    if other:
        lines += ['', '## Other pieces the report names', ''] + other
    return {'scope_kind': kind, 'report': '\n'.join(report) + '\n', 'pieces': '\n'.join(lines) + '\n',
            'page': page, 'report_page': report_page, 'discussion': discussion_text(s, report_id), 'files': files}


def style_text():
    """The project's standing writing style's own text, or None when it has none (the style none). A file that is
    there and cannot be read is no result for the editor, never a run without the style."""
    path = Path(os.path.expanduser('~')).joinpath(*STYLE_RULE)
    try:
        text = read_regular(path).decode('utf-8')
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise checks.NoResult("the project's writing style %s cannot be read (%s)"
                              % (path, e.strerror if isinstance(e, OSError) else e)) from None
    if text.startswith(STYLE_RULE_TITLE):
        parts = text.split('\n\n', STYLE_RULE_HEAD_PARAGRAPHS)
        text = parts[STYLE_RULE_HEAD_PARAGRAPHS] if len(parts) > STYLE_RULE_HEAD_PARAGRAPHS else ''
    return text if text.strip() else None


def _piece_of(store):
    """For the check of a page, inside the caller's transaction: what a handle names, as `checks.page_problems` takes
    it (None: no piece; else (kind, name), the kind 'figure' for a figure (`is_figure`) some piece shows, words that
    say what it is for any other file, else the piece's type, or kind for a reference or a scope)."""
    def piece_of(h):
        try:
            p = store.piece(store.resolve(h))
        except Refused:
            return None
        if p['type'] == 'file':
            shown = any(r['direction'] == 'in' and r['relation'] == FIGURE_RELATION for r in store.relations(p['id']))
            if p['kind'] == 'figure' and not is_figure(p):
                kind = 'file that is not an image'
            else:
                kind = 'figure' if p['kind'] == 'figure' and shown else '%s file' % p['kind']
            return kind, p['data'].get('caption') or p['name']
        return (p['kind'] if p['type'] in ('scope', 'reference') else p['type']), p['name']
    return piece_of


def _figures_of(store, work_id):
    """The figures piece `work_id` shows, each (handle, caption or name), in link order; the other files it shows
    (`is_figure`) are left out."""
    out = []
    for r in store.relations(work_id):
        if r['direction'] == 'out' and r['relation'] == FIGURE_RELATION:
            f = store.piece(r['other']['id'])
            if is_figure(f):
                out.append((f['handle'], f['data'].get('caption') or f['name']))
    return out


def _needed_figures(store, findings, report_id):
    """The figures a page must place: those of `findings` [(handle, name, id)], then those the report shows itself,
    each (handle, caption, whose), each figure once."""
    out, seen = [], set()
    for h, name, fid in findings:
        for fh, caption in _figures_of(store, fid):
            if fh not in seen:
                seen.add(fh)
                out.append((fh, caption, 'a figure of the finding %s "%s"' % (h, name)))
    for fh, caption in _figures_of(store, report_id):
        if fh not in seen:
            seen.add(fh)
            out.append((fh, caption, 'a figure of the report itself'))
    return out


def check_pages(store, report_id, scope_id, report_page, scope_page):
    """What the report's page and the package's (or project's) page lack, each a list of sentences, by the record as
    it is now (inside the caller's transaction). Whether the project has a description decides the project's page's
    first section (`checks.page_problems`' `described`)."""
    piece_of = _piece_of(store)
    bullets = [(r['other']['handle'], r['other']['name'], r['other']['id']) for r in store.relations(report_id)
               if r['direction'] == 'out' and r['relation'] == 'includes']
    majors = [(f['handle'], f['name'], f['id']) for f in store.search(type='finding', level=MAJOR, scope=scope_id)
              if f['state'] != FINDING_WITHDRAWN]
    questions = [(q['handle'], q['name']) for q in store.search(type='question', scope=scope_id)]
    where = _scope_words(store, scope_id)
    kind = _scope_kind(store.piece(scope_id))
    return (checks.page_problems(report_page, piece_of, 'report', [b[:2] for b in bullets], 'a bullet of the report',
                                 figures=_needed_figures(store, bullets, report_id)),
            checks.page_problems(scope_page, piece_of, kind, [m[:2] for m in majors], 'a major finding of %s' % where,
                                 questions, 'a question of %s' % where, _needed_figures(store, majors, report_id),
                                 described=bool(project_description(store))))


def again_text(folder, scope_kind, report_problems, scope_problems):
    """The second run's task (checks.AGAIN_FILE): its first answer's pages, what each lacks, and to answer again."""
    lines = ['# The pages again', '',
             'Your answer to the task in `%s` is in `%s`. The system checked its two pages before keeping them, and '
             'found what follows. Give the whole answer again, both pages, in the shape that task asks for: keep what '
             'was right, and fix every point below.' % (Path(folder) / checks.EDITOR_TASK,
                                                        Path(folder) / checks.ANSWER_FILE)]
    for title, found in (("The report's page", report_problems), ("The %s's page" % scope_kind, scope_problems)):
        lines += ['', '## ' + title, ''] + (['- %s' % p for p in found] or ['Nothing: it passed.'])
    return '\n'.join(lines) + '\n'


def keep_page(store, actor_id, work_id, text, problems, from_report=None):
    """A new version of a piece's page by the editor's run, inside the caller's transaction: what it lacks first (set,
    or removed when it lacks nothing, written only when it changes), then the page itself, which names the report it
    was written from when that is another piece (a package's or the project's page)."""
    want = list(problems) or None
    if store.piece(work_id)['data'].get(PAGE_PROBLEMS) != want:
        store.edit(actor_id, work_id, PAGE_PROBLEMS, want, verb=EDITED)
    note = 'kept although the check found: %s' % '; '.join(problems) if problems else ''
    return store.edit(actor_id, work_id, PAGE, text, verb=EDITED, note=note, other_id=from_report)


def keep_flags(store, run, job, flags):
    """The editor's flags, inside the caller's transaction: each a note of kind checks.FLAG_KIND by the run's own row,
    in the report's package, joined to the report by "led to" ([(its line, its text)] as `checks.split_flags` gives
    them). Both events are done for the session that reported, or the latest that continues it (`session_chain`), as an
    answer to a decision is: they show in what others changed at its next call, wherever it works then. Returns (that
    session's row, the latest event), for waking it once the transaction is kept."""
    session = store.worker(session_chain(store, run['parent_id'])[-1])
    for title, text in flags:
        nid, _ = store.record(run['id'], 'note', checks.FLAG_KIND, title, state=KEPT, scope_id=job['scope'],
                              data={'body': title + ('\n\n' + text if text else '')}, session_id=session['id'])
        store.link(run['id'], job['report'], 'led to', nid, session_id=session['id'])
    return session, store.latest_event()


def editor_runs(store, report_id=None, scope_id=None):
    """The editor's runs of one report or of one package (or the project), in the order they were added."""
    return [r for r in store.runs((checks.EDITOR_KIND,))
            if (report_id is None or r['data'].get('report') == report_id)
            and (scope_id is None or r['scope_id'] == scope_id)]


def editor_run_words(store, run):
    """An editor's run in words, for `rs-track show`."""
    d = run['data']
    of = 'for report %s' % store.handle(d['report'])
    if run['state'] == WAITING:
        return ("the editor's run %s waits until the run before it in %s has ended"
                % (of, _scope_words(store, run['scope_id'])))
    if run['state'] == RUNNING:
        return "the editor is writing the pages %s (since %s UTC%s)" % (
            of, _minute(d.get('started') or run['started_at']), ', asked again after its first pages failed the check'
            if d.get('attempt') == 2 else '')
    if d.get('outcome') == checks.NO_RESULT:
        return "the editor's run %s ended at %s UTC with no result: %s" % (of, _minute(run['ended_at']),
                                                                            d.get('reason'))
    return "the editor's run %s ended at %s UTC: pages %s" % (of, _minute(run['ended_at']), d.get('outcome'))


def page_lines(store, p):
    """What `rs-track show` says of a report's or a scope's page: its version and the report it was written from,
    and the editor's latest run for it (or why there is none)."""
    if p['type'] not in ('report', 'scope'):
        return []
    written = [e for e in store.history(p['id']) if e['field'] == PAGE]
    if written:
        e = written[-1]
        line = "editor's page: version %d, %s by %s at %s UTC" % (
            e['number'], 'written' if e['verb'] == EDITED else e['verb'], actor_words(store, e['actor_id']),
            _minute(e['at']))
        if e['other_handle']:
            line += ', from report %s' % e['other_handle']
        if p['data'].get(PAGE_PROBLEMS):
            line += '; kept although the check found what page_problems lists'
    else:
        line = "editor's page: none yet"
    runs = editor_runs(store, report_id=p['id']) if p['type'] == 'report' else editor_runs(store, scope_id=p['id'])
    if runs:
        return [line, 'editor: ' + editor_run_words(store, runs[-1])]
    if p['type'] == 'report':
        why = ("no editor's run: a report gets one when a session records it with rs-track report; one recorded "
               "before the editor existed, or at an import, has none")
    else:
        why = "no editor's run: no report has been recorded here with rs-track report since the editor existed"
    return [line, 'editor: ' + why]


class Editor(Checker):
    """Runs the editor after reports, one run at a time in each package (or the project), and keeps its pages.

    Built on the checks' machinery (`Checker`): the same starting thread and queue, the same transactions of its own
    (`_write`), the same wrapper and process group, waiting thread and ending at the service's end. A run's inputs are
    read when it starts, so a run that waited reads the report as it is then. Its answer is read outside the store's
    lock; its pages are checked against the record (`check_pages`) and, when they pass, kept in one transaction by
    the run's own worker row. Pages that fail are given back once: the same folder, its first answer
    (checks.ANSWER_FILE) and what was wrong (checks.AGAIN_FILE), its second run's output in checks.AGAIN_DIR; what the
    second answer still lacks is kept beside its pages. An answer with no two pages, a run that fails, a missing model
    is no result, with its reason, and nothing is kept. A run that ends starts the next one waiting in its package.
    The session is not woken for a page: its next call tells it, in one line per page. What the editor flags on the
    report's Discussion (the answer's optional third part) is kept with the pages, each flag a note joined to the
    report, done for the session that reported, which is woken when there is at least one (`keep_flags`).
    """

    def __init__(self, service):
        super().__init__(service)
        self.folder = Path(self.store.data_dir) / checks.EDITOR_DIR

    # ---------------------------------------------------------- inside a report's transaction

    def reported(self, ctx, report_id):
        """Record the editor's run for a report a session recorded, inside the report's transaction: a new run row,
        running when no run of its package runs or waits, else waiting; none when a run for this report waits
        already. Returns (what starts it once the transaction is kept, or None; the sentence for the session)."""
        s = self.store
        scope = s.piece(report_id)['scope_id']
        where = _scope_words(s, scope)
        busy = [r for r in editor_runs(s, scope_id=scope) if r['state'] != DONE]
        if any(r['state'] == WAITING and r['data'].get('report') == report_id for r in busy):
            return None, ("The editor's run for this report waits already, and writes its pages from the report as it "
                          "is when it starts.")
        rid = s.add_run(ctx.me, scope, checks.EDITOR_KIND, checks.EDITOR_NAME, {})
        data = {'report': report_id, 'scope': scope, 'runtime': ctx.session['runtime'], 'attempt': 1,
                'folder': str(self.folder / rid)}
        s.update_worker(rid, data=data, state=WAITING if busy else None)
        if busy:
            return None, ("The editor writes this report's page and the page of %s from it once the editor's run there "
                          "that is going now has ended; rs-track show %s says how far it is."
                          % (where, s.handle(report_id)))
        job = dict(data, run=rid)
        return ((lambda: self._queue.put(((), [job]))),
                "The editor writes this report's page and the page of %s from it in a few minutes; rs-track show %s "
                "says how far it is." % (where, s.handle(report_id)))

    def _next(self, scope_id):
        """The run that waits longest in a package, made running, as its job; or None. Inside a transaction."""
        waiting = [r for r in editor_runs(self.store, scope_id=scope_id) if r['state'] == WAITING]
        if not waiting:
            return None
        self.store.update_worker(waiting[0]['id'], state=RUNNING)
        return dict(waiting[0]['data'], run=waiting[0]['id'])

    # ---------------------------------------------------------- the starting thread

    @staticmethod
    def _out(job):
        """The folder of the run's output and exit status: its own folder, the second run's inside it."""
        folder = Path(job['folder'])
        return folder / checks.AGAIN_DIR if job.get('attempt') == 2 else folder

    def _begin(self, job, started):
        def read():
            row = self.store.worker(job['run'])
            if row is None or row['state'] != RUNNING:
                return None
            return editor_inputs(self.store, job['report'], job['scope'])
        inputs = self._write(read)
        if inputs is None:
            return
        folder = Path(job['folder'])
        try:
            style = style_text()
        except checks.NoResult as e:
            return self._record(job, e)
        try:
            self.folder.mkdir(exist_ok=True)
            folder.mkdir()
            template = Path(__file__).with_name(checks.EDITOR_TASK).read_text()
            form = Path(__file__).with_name(checks.EDITOR_FORM % inputs['scope_kind']).read_text()
            self._new_file(folder / checks.EDITOR_TASK,
                           checks.editor_task(template, form, folder, inputs['scope_kind']).encode())
            self._new_file(folder / checks.REPORT_FILE, inputs['report'].encode())
            self._new_file(folder / checks.PIECES_FILE, inputs['pieces'].encode())
            if inputs['page']:
                self._new_file(folder / checks.PAGE_FILE, inputs['page'].encode())
            if inputs['report_page']:
                self._new_file(folder / checks.REPORT_PAGE_FILE, inputs['report_page'].encode())
            if inputs['discussion']:
                self._new_file(folder / checks.DISCUSSION_FILE, inputs['discussion'].encode())
            if style is not None:
                self._new_file(folder / checks.STYLE_FILE, style.encode())
            for digest, name in inputs['files']:
                found = self._write(lambda: self.store.figure(digest))
                if found is not None:
                    packing, content, _media = found
                    self._new_file(folder / name, zlib.decompress(content) if packing == 'zlib' else content)
        except OSError as e:
            return self._record(job, checks.NoResult('its folder %s could not be written (%s)' % (folder, e.strerror)))
        self._spawn(job, checks.REFEREE_PROMPT % (folder / checks.EDITOR_TASK), started)

    def _spawn(self, job, prompt, started):
        """Start one run of the editor (its first or its second) with its output in `_out(job)`, keep its process on
        its row, and wait for it in a thread of its own."""
        try:
            agent = checks.run_agent(job, checks.EDITOR_AGENT, "the editor's")
            argv = checks.editor_argv(agent, prompt, job['record'])
        except checks.NoResult as e:
            return self._record(job, e)
        try:
            proc = checks.spawn(argv, self._out(job), job['workspace'], checks.check_env(os.environ, job['run']), False)
        except OSError as e:
            return self._record(job, checks.NoResult('%s could not be started: %s' % (argv[0], e.strerror)))
        started.append(proc)
        begun, job = process_start(proc.pid), dict(job, agent=agent)
        kept = self._write(lambda: self.store.update_worker(
            job['run'], runtime=agent,
            data={'pid': proc.pid, 'pid_start': begun, 'attempt': job['attempt'], 'started': now()}))
        if kept is None:
            return self._end_own(proc)       # the service is ending, and no pid was recorded: end it here
        threading.Thread(target=self._wait, args=(proc, job), daemon=True).start()

    def _result(self, job):
        """Read a run's answer (outside the store's lock), check its pages, and keep them, give them back once, or
        record the run as having no result."""
        status = None
        try:
            status = checks.read_exit(self._out(job))
            if status is None:
                raise checks.NoResult('it ended without an exit status: its process group was ended')
            answer = checks.read_answer(job['agent'], self._out(job), status, "the editor's run")
            kind = self._write(lambda: _scope_kind(self.store.piece(job['scope'])))
            if kind is None:
                return
            report_page, scope_page, lead, discussion = checks.split_pages(answer, kind)
            # The flags are not checked as the pages are: only the Discussion's shape (no text outside a flag).
            flags, stray = checks.split_flags(discussion)
            found = self._write(lambda: check_pages(self.store, job['report'], job['scope'], report_page, scope_page))
            if found is None:
                return
            rp, sp = found
            if lead:
                rp = ['the answer has text before its line %s, which is in neither page' % checks.REPORT_PART] + rp
            if stray:
                rp = rp + ['the answer has text after its line %s and before its first flag (a line "## <the flag>"), '
                           'which is in no flag' % checks.DISCUSSION_PART]
            if (rp or sp) and job.get('attempt', 1) == 1:
                return self._again(job, answer, kind, rp, sp, status)
            result = (report_page, scope_page, rp, sp, flags)
        except checks.NoResult as e:
            result = e
        except Exception as e:
            traceback.print_exc()
            result = checks.NoResult('the tracking service failed while reading its result (%s)' % failure_words(e))
        self._record(job, result, status)

    def _again(self, job, answer, kind, rp, sp, status):
        """Ask the editor once more, in the same folder, with its first answer and what its pages lacked."""
        folder = Path(job['folder'])
        try:
            self._new_file(folder / checks.ANSWER_FILE, answer.encode())
            self._new_file(folder / checks.AGAIN_FILE, again_text(folder, kind, rp, sp).encode())
            (folder / checks.AGAIN_DIR).mkdir()
        except OSError as e:
            return self._record(job, checks.NoResult('its folder %s could not be written for its second run (%s)'
                                                     % (folder, e.strerror)), status)
        if self._write(lambda: self.store.update_worker(job['run'], data={
                'first_status': status, 'first_problems': {'report': rp, 'scope': sp}})) is None:
            return
        job = dict(job, attempt=2)
        started = []
        try:
            self._spawn(job, checks.EDITOR_AGAIN_PROMPT % (folder / checks.EDITOR_TASK, folder / checks.AGAIN_FILE),
                        started)
        except Exception as e:
            traceback.print_exc()
            if started:
                self._end_own(started[0])
            self._record(job, checks.NoResult('the tracking service failed while starting its second run (%s)'
                                              % failure_words(e)))

    def _record(self, job, result, status=None):
        """The end of a run, in one transaction: its pages kept as new versions by the run's own row, and its flags
        recorded (or nothing, for no result), the row `done` with its outcome; then the session that reported is woken
        when there is a flag, and the next run waiting in its package is started."""
        s = self.store

        def write():
            run = s.worker(job['run'])
            if run is None or run['state'] != RUNNING:
                return None
            d = {'status': status} if status is not None else {}
            told = None
            if isinstance(result, checks.NoResult):
                d.update(outcome=checks.NO_RESULT, reason=result.reason)
            else:
                report_page, scope_page, rp, sp, flags = result
                keep_page(s, run['id'], job['report'], report_page, rp)
                keep_page(s, run['id'], job['scope'], scope_page, sp, from_report=job['report'])
                d.update(outcome=EDITOR_KEPT_LACKING if rp or sp else EDITOR_KEPT)
                if rp or sp:
                    d['problems'] = {'report': rp, 'scope': sp}
                if flags:
                    told = keep_flags(s, run, job, flags)
            s.update_worker(run['id'], state=DONE, ended=True, data=d)
            return told, self._next(job['scope'])
        done = self._write(write)
        if done is None:
            return
        told, nxt = done
        if told is not None:
            self.service.wake(*told)
        if nxt is not None:
            self._queue.put(((), [nxt]))

    # ---------------------------------------------------------- the service's start

    def look(self):
        """The runs a previous service left, at the start, before any call: a run whose group still lives is ended
        and has no result (restarted); one that was recorded and never started is started; one whose exit status is
        in its folder is read as usual; any other has no result. Then each package whose editor no longer runs starts
        its run that waits longest."""
        for run in self._write(lambda: self.store.runs((checks.EDITOR_KIND,), state=RUNNING)) or []:
            d, job = run['data'], self._left(run)
            pid, start = d.get('pid'), d.get('pid_start')
            if isinstance(pid, int) and start is not None and checks.run_identity(pid, start, run['id']) == 'ours':
                checks.end_run(pid, start, run['id'])
                self._record(job, checks.NoResult(RESTARTED))
            elif pid is None and not Path(d['folder']).exists():
                self._queue.put(((), [dict(d, run=run['id'])]))
            elif checks.read_exit(self._out(job)) is not None:
                self._result(job)
            else:
                self._record(job, checks.NoResult(RESTARTED))

        def nexts():
            rows = self.store.runs((checks.EDITOR_KIND,))
            busy = {r['scope_id'] for r in rows if r['state'] == RUNNING}
            return [self._next(scope) for scope in dict.fromkeys(r['scope_id'] for r in rows if r['state'] == WAITING)
                    if scope not in busy]
        for job in self._write(nexts) or []:
            self._queue.put(((), [job]))


# ------------------------------------------------------------------ the import of a researcher project's research
#
# A new lab project can start from a stopped researcher project's research. RS's host copies that project's workspace
# into this one, each file at the same place it had there, and writes the import's request, the agent's brief and the
# script that finishes the import into the data folder's import folder; at its start, before it serves, the service
# reads the copy (importer.py) and records everything it can place in one transaction, each piece with its own dates,
# by one hidden worker row (mode job, kind importer). What it cannot place by itself (a finding with no question, an
# evidence file found nowhere) is flagged and held. The past sessions that recorded something have no report of their
# own: each needs one, drafted from its own material and recorded at the import by `rs-track import report`, all of
# them in one call, in the order the sessions ended, so that the newest session's report is the current one of its
# project or package. While flags or reports wait, the script sits at the workspace's top (`finish-import.sh`): the
# user runs it in the project's terminal, once signed in, and it starts the project's agent with the brief, which
# decides each flag with `rs-track import resolve` and then writes the reports (a session's or the user's verbs); the
# held entry is written once its flags are decided. When nothing waits, every file of the import folder is removed by
# name, the folder with it, and the script at the workspace's top when it is still the one the import put there.

IMPORT_DIR = 'import'                   # under the data folder; there only while an import is not finished
IMPORT_REQUEST = 'request.json'         # RS's host: {"source": <project>, "folder": "." (the copy: the workspace)}
IMPORT_BRIEF = 'brief.md'               # RS's host: the agent's instructions (never in the image)
IMPORT_SCRIPT = 'finish-import.sh'      # RS's host: the script, put at the workspace's top while flags wait
IMPORT_FLAGS = 'flags.json'             # what waits for a decision: {"source", "folder", "flags": [...]}
IMPORT_HELD = 'held.json'               # the held entries, the links that wait for them, the ids they need
IMPORT_FAILED = 'failed.json'           # {"reason": <a sentence>}: the import failed, or its script was not put
NO_IMPORT_WAITING = 'No import decision is waiting in this project.'
# RS's host: the chats of the researcher project's old sessions, one tar archive per runtime (chats.py), when it had
# any; removed once the import's transaction is kept, since the record keeps each chat.
IMPORT_CHATS = tuple(chats.ARCHIVES.values())
IMPORT_FILES = (IMPORT_REQUEST, IMPORT_BRIEF, IMPORT_SCRIPT, IMPORT_FLAGS, IMPORT_HELD, IMPORT_FAILED) + IMPORT_CHATS
SCRIPT_MODE = 0o755                     # the script is run by the user in the project's terminal
IMPORTER_KIND = 'importer'
IMPORTER_WORDS = "the import of a researcher project's research"
EVIDENCE_KIND, EVIDENCE_WORDS = 'evidence', 'a file a finding rests on, kept by its path'
IMPORT_DECIDED = 'import decided'       # the event of a decision on a held entry, by the session or the user
AMENDED_THERE = "amended in the researcher's memory"
SESSION_NUMBER = 's%d'                  # an imported session as `rs-track import sessions` numbers it (s3)
ACCEPTED_THERE = "accepted in the researcher's memory"
# The import's states, as the reads' meta.import says them:
IMPORTING = 'importing'     # the request is there and was not imported yet
PENDING = 'pending'         # entries wait for decisions (`left`), or past sessions for their reports (`reports`): the
                            # script at the workspace's top finishes them
FAILED = 'failed'           # the import failed, or its script could not be put in place: `reason` says why


class ImportTrouble(Exception):
    """A file of the import folder that is not as the import writes it: `sentence` says which and why."""

    def __init__(self, sentence):
        super().__init__(sentence)
        self.sentence = sentence


def read_nofollow(path):
    """The bytes of a regular file, opened without following a link and without waiting (a FIFO)."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('it is not a regular file')
        with open(fd, 'rb', closefd=False) as f:
            return f.read()
    finally:
        os.close(fd)


class _Made:
    """The files and folders a step of the import made, to be removed again, each by its name, when the step fails
    (and a log appended to, cut back to its size)."""

    def __init__(self):
        self.files, self.dirs, self.appended = [], [], []

    def mkdir(self, path):
        try:
            os.mkdir(path)
        except FileExistsError:
            if not stat.S_ISDIR(os.lstat(path).st_mode):
                raise
            return
        self.dirs.append(path)

    def new(self, path, content):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        self.files.append(path)
        with open(fd, 'wb') as f:
            f.write(content)

    def append(self, path, content):
        try:
            size = os.lstat(path).st_size
        except FileNotFoundError:
            size = None
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
        if size is None:
            self.files.append(path)
        else:
            self.appended.append((path, size))
        with open(fd, 'wb') as f:
            f.write(content)

    def undo(self):
        for path in reversed(self.files):
            try:
                os.unlink(path)
            except OSError:
                pass
        for path, size in self.appended:
            try:
                os.truncate(path, size)
            except OSError:
                pass
        for path in reversed(self.dirs):
            try:
                os.rmdir(path)
            except OSError:
                pass


CHECK_ENTRY = {'referee': checks.BY_KIND['referee reading'], 'rerun': checks.BY_KIND['re-run']}


def provenance(source, where):
    """The note of an imported piece's `recorded` event: where it came from."""
    return 'imported from %s: %s' % (source, where)


def plan_writers(store, writer, plan, bundle, sessions):
    """The worker row that writes each of a plan's writes, as a list: its record's first, then each dated change's in
    order. The user's acts (`importer.USER_OPS`: an accept's raise, a withdrawal, a question closed or dropped) are
    the user's row; a check's result (`checked`) is None, as its run's own row writes it; every other write is the
    imported session the bundle credits it to (`bundle.session_of`, `sessions` mapping a session's key to its row's
    id), else the import's worker row `writer`."""
    user = store.user()['id']

    def row(op=None):
        if op is not None and op['op'] in importer.USER_OPS:
            return user
        if op is not None and op['op'] == 'checked':
            return None
        key = bundle.session_of(plan, op)
        return writer if key is None else sessions[key]
    return [row()] + [row(op) for op in plan['ops']]


def write_plan(store, writer, plan, ids, source, question_id=None, by=None):
    """Record one plan of the import's bundle (importer.py) and its dated changes, each with its own time, inside the
    caller's transaction: each write by the row `by` names for it (`plan_writers`: the record's first, then each
    change's); with no `by`, every write by the import's worker row `writer`. `ids` maps the bundle's keys to the
    record's ids and gets this plan's. A refusal names the file the plan comes from."""
    s, t = store, plan['type']
    project = s.project()
    scope_id = project if not plan['scope'] else ids['pkg:' + plan['scope']]
    if question_id is None and plan['question']:
        question_id = ids[plan['question']]
    by = by or [writer] * (len(plan['ops']) + 1)
    try:
        with s.imported_at(plan['at']):
            if t == 'note':
                s.define_kind(plan['kind'], 'note')
            wid, _ = s.record(by[0], t, plan['kind'], plan['name'], state=plan['state'], data=plan['data'],
                              scope_id=project if t == 'scope' else scope_id, question_id=question_id,
                              note=provenance(source, plan['where']))
        ids[plan['key']] = wid
        name, runs = plan['name'], {}
        for op, who in zip(plan['ops'], by[1:]):
            with s.imported_at(op['at']):
                name = _write_op(s, who, wid, scope_id, name, op, runs)
    except Refused as e:
        raise Refused('%s: the lab record refused it: %s' % (plan['where'], e.sentence)) from None
    return wid


def _write_op(s, writer, wid, scope_id, name, op, runs):
    """One dated change of a plan; returns the piece's name after it."""
    kind = op['op']
    if kind == 'amend':
        s.edit(writer, wid, op['field'], op['value'], verb=RERUN_GIVEN if op['field'] == 'rerun' else AMENDED,
               note=AMENDED_THERE)
        return op['value'] if op['field'] == 'name' else name
    if kind == 'tag':
        s.tag(writer, wid, op['tag'])
    elif kind == 'major':
        s.edit(writer, wid, 'level', MAJOR, verb=RAISED, note=ACCEPTED_THERE)
    elif kind == 'withdraw':
        s.edit(writer, wid, 'state', FINDING_WITHDRAWN, verb=WITHDRAWN, note=op['reason'])
    elif kind in ('close', 'drop'):
        s.edit(writer, wid, 'state', QUESTION_CLOSED if kind == 'close' else QUESTION_DROPPED, verb=CLOSED,
               note=op['reason'])
    elif kind == 'package-state':
        done = op['state'] == PACKAGE_DONE
        s.edit(writer, wid, 'state', PACKAGE_DONE if done else PACKAGE_CLOSED, verb=MARKED_DONE if done else CLOSED)
    elif kind == 'file':
        data = {'path': op['path']}
        if op['media_type']:
            data['media_type'] = op['media_type']
        try:
            content = read_nofollow(op['path']) if op['image'] else None
            size = os.lstat(op['path']).st_size
        except (OSError, ValueError) as e:
            raise Refused('its evidence %s cannot be read (%s).' % (op['path'], e.strerror if isinstance(e, OSError)
                                                                   else e)) from None
        if op['image']:
            fid, _ = s.add_figure(writer, content, name=op['name'], state=KEPT, scope_id=scope_id, data=data)
        else:
            s.define_kind(EVIDENCE_KIND, 'file', EVIDENCE_WORDS)
            data['size'] = size
            fid, _ = s.record(writer, 'file', EVIDENCE_KIND, op['name'], state=KEPT, scope_id=scope_id, data=data)
        s.link(writer, wid, 'shows', fid)
    elif kind == 'note':
        s.define_kind(op['kind'], 'note')
        nid, _ = s.record(writer, 'note', op['kind'], op['name'], state=KEPT, scope_id=scope_id,
                          data={'body': op['body']})
        s.link(writer, nid, 'led to', wid)
    elif kind == 'check':
        entry = CHECK_ENTRY[op['kind']]
        s.define_kind(entry.runner, 'worker', entry.runner_words)
        cid, _ = s.record(writer, 'check', entry.kind, '%s of "%s"' % (entry.kind, name), state=checks.RUNNING,
                          scope_id=scope_id)
        s.link(writer, cid, 'checks', wid)
        runs[op['ck']] = (cid, s.add_run(writer, scope_id, entry.runner, entry.runner_name,
                                         {'check': cid, 'finding': wid, 'kind': entry.kind}))
    elif kind == 'checked':
        # As the lab's own checks write a result (`Checks._record`): by the run's own row, which ends.
        cid, rid = runs[op['ck']]
        if op['outcome'] is None:
            s.edit(rid, cid, 'body', op['body'], verb=CHECKED)
            s.edit(rid, cid, 'state', checks.NO_RESULT, verb=CHECKED)
        else:
            s.edit(rid, cid, 'outcome', op['outcome'], verb=CHECKED)
            s.edit(rid, cid, 'body', op['body'], verb=CHECKED)
            s.edit(rid, cid, 'state', checks.DONE, verb=CHECKED)
        s.update_worker(rid, state=DONE, ended=True, data={'status': op['status']} if op['status'] is not None else None)
        update_mark(s, rid, wid, report=False)
    else:
        raise ValueError('an import change of kind %r' % kind)
    return name


def write_link(store, writer, link, ids):
    with store.imported_at(link['at']):
        store.link(writer, ids[link['from']], link['relation'], ids[link['to']], position=link['position'])


def _imported_session(store, session, kind, scope_id, source):
    """The row of one of the bundle's sessions, dated at its start: no runtime id, launched by the user, in `scope_id`,
    named as a session is once it takes that (`take`), `data.imported` the project it comes from. A session of a chat
    also has `data.source_id`, the chat's id, and what the chat first asked and last answered."""
    chat, data = session['chat'], {'imported': source}
    if chat is not None:
        data['source_id'] = chat.id
    with store.imported_at(session['start']):
        sid = store.add_session(store.user()['id'], scope_id, kind, store.piece(scope_id)['name'], session['runtime'],
                                data)
        if chat is not None:
            store.update_worker(sid, brief=chat.brief, last_message=chat.last)
    return sid


def _imported_chats(store, sid, session, scope_id, source):
    """A chat's session ended, with its chat kept in the record (`save_message`, as the lab keeps a live one) and
    its helpers under it, inside the caller's transaction: each helper a row of mode `subagent` (its type as its kind,
    defined as the live flow defines it; its brief, its last message, `data.imported`, `data.tool_call`), started and
    ended at its chat's first and last entry, its chat kept at its end. The session's chat is kept at its end."""
    chat = session['chat']
    for h in chat.helpers:
        if h.type:
            store.define_kind(h.type, 'worker', HELPER_TYPE_WORDS)
        data = {'imported': source}
        if h.tool_call is not None:
            data['tool_call'] = h.tool_call
        with store.imported_at(h.start):
            hid = store.add_session(sid, scope_id, h.type or HELPER_KIND, '%s helper %s' % (h.runtime, h.id),
                                    h.runtime, data, mode='subagent')
            store.update_worker(hid, brief=h.brief, last_message=h.last)
        with store.imported_at(h.end):
            store.update_worker(hid, state=DONE, ended=True)
            store.save_message(hid, *h.pack())
    with store.imported_at(session['end']):
        store.save_message(sid, *chat.pack())


def import_bundle(store, b, project_kind):
    """Record everything of a bundle that is not held, inside the caller's transaction: the import's worker row (done
    once it is written); the researcher's sessions, the project's memory's of `project_kind` (a planning session with
    the lab project's planner on, a work session with it off, as `plan` and `take` make them) and a package's as work
    sessions; each plan, each write by the row `plan_writers` names; each link whose two ends are recorded, by the
    import's row. Each session then gets its `took` event on the project or its package, dated at its start (a chat's
    session: one on each memory it worked in, dated at its first anchor there, else one on the project at its start),
    and ends done at its end, holding nothing; a chat's session keeps its chat and gets its helpers
    (`_imported_chats`). A held plan is kept with the rows that are to write it (`by`), worked out once every
    session's row exists. Returns (the import's worker id, the ids by key, the held plans by key, the links
    that wait)."""
    s = store
    have = {p['name'] for p in s.scopes(PACKAGE_KIND)}
    for p in b.plans:
        if p['type'] == 'scope' and p['name'] in have:
            raise Refused('This project has a package %s already, so the package of that name was not imported.'
                          % p['name'])
    s.define_kind(IMPORTER_KIND, 'worker', IMPORTER_WORDS)
    writer = s.add_run(s.user()['id'], s.project(), IMPORTER_KIND, 'import from %s' % b.source,
                       {'source': b.source, 'folder': b.folder})
    sessions = {x['key']: _imported_session(s, x, project_kind, s.project(), b.source)
                for x in b.sessions if not x['scope']}
    ids, held, pending = {}, {}, []
    for p in b.plans:
        if p['flags']:
            held[p['key']] = p
            continue
        write_plan(s, writer, p, ids, b.source, by=plan_writers(s, writer, p, b, sessions))
        if p['type'] == 'scope':
            # A package's work sessions, once the package is recorded.
            sessions.update((x['key'], _imported_session(s, x, SESSION_KIND, ids[p['key']], b.source))
                            for x in b.sessions if x['scope'] and 'pkg:' + x['scope'] == p['key'])
    held = {k: dict(p, by=plan_writers(s, writer, p, b, sessions)) for k, p in held.items()}
    for link in b.links:
        if link['from'] in ids and link['to'] in ids:
            write_link(s, writer, link, ids)
        else:
            pending.append(link)
    for x in b.sessions:
        sid = sessions[x['key']]
        took = sorted((at, scope) for scope, at in x['firsts'].items()) or [(x['start'], x['scope'])]
        for at, scope in took:
            with s.imported_at(at):
                s.add_event(sid, TOOK, s.project() if not scope else ids['pkg:' + scope])
        with s.imported_at(x['end']):
            s.update_worker(sid, state=DONE, ended=True)
        if x['chat'] is not None:
            _imported_chats(s, sid, x, s.project() if not x['scope'] else ids['pkg:' + x['scope']], b.source)
    s.update_worker(writer, state=DONE, ended=True)
    return writer, ids, held, pending


def import_check(root, source):
    """`--import-check`: read and map a researcher workspace, then prove the record takes the result by importing it,
    held entries included (each under a stand-in question), into a throwaway record in a fresh temporary folder, whose
    files are then removed by name. Nothing else is written, nothing is served, nothing is reached on the network.
    Returns {"ok", "errors", "flags", "counts"}."""
    out = {'ok': False, 'errors': [], 'flags': 0, 'counts': {}}
    try:
        b = importer.read_bundle(root, source, '.')
    except importer.Unimportable as e:
        out['errors'] = e.errors
        return out
    out['flags'], out['counts'] = len(b.flags), b.counts
    tmp = tempfile.mkdtemp(prefix='rs-track-import-check-')
    try:
        store = Store(tmp)
        try:
            with store.transaction():
                # With no lab project's record here, the project's sessions are work sessions, as with the planner
                # off: both kinds are seeded words of every record, and nothing of this record is kept or reported.
                writer, ids, held, pending = import_bundle(store, b, SESSION_KIND)
                for plan in held.values():
                    q = None
                    if not plan['question']:
                        scope_id = store.project() if not plan['scope'] else ids['pkg:' + plan['scope']]
                        q, _ = store.record(writer, 'question', 'question', 'a stand-in question of the dry run',
                                            state=QUESTION_OPEN, scope_id=scope_id, data={'text': 'a stand-in'})
                    write_plan(store, writer, plan, ids, b.source, question_id=q, by=plan['by'])
                for link in pending:
                    write_link(store, writer, link, ids)
        except Refused as e:
            out['errors'] = [e.sentence]
        finally:
            store.close()
    finally:
        for name in (DB_NAME, DB_NAME + '-wal', DB_NAME + '-shm', DB_NAME + '-journal'):
            try:
                os.unlink(os.path.join(tmp, name))
            except FileNotFoundError:
                pass
        try:
            os.rmdir(tmp)
        except OSError as e:
            print('The dry run\'s temporary folder %s was not removed (%s).' % (tmp, e.strerror), file=sys.stderr)
    out['ok'] = not out['errors']
    return out


def chats_check(runtime, stream):
    """`--chats-check <runtime>`: read one archive of a researcher project's chats from `stream` (chats.py), as the
    import would, and say whether it can be read: {"ok", "errors", "chats": how many sessions' chats it holds}.
    Nothing is written and nothing is kept."""
    try:
        archive = chats.Archive(stream, runtime, stream=True)
    except chats.ChatsUnreadable as e:
        return {'ok': False, 'errors': e.errors, 'chats': 0}
    return {'ok': True, 'errors': [], 'chats': len(archive.chats)}


class ImportRunner:
    """The import's files: the import at the service's start (`import_request`), the script while decisions wait and
    the removal of the files once none does (`settle`), the import's state for the reads (`status`) and the decisions
    (`resolve`)."""

    def __init__(self, service):
        self.service, self.store = service, service.store
        self.folder = Path(self.store.data_dir) / IMPORT_DIR
        self.script = Path(service.workspace) / IMPORT_SCRIPT
        self._deciding = threading.Lock()   # one decision at a time, from the read of the files to their rewrite

    def path(self, name):
        return self.folder / name

    # ---------------------------------------------------------- its files

    def _json(self, name):
        """The JSON object of one of the import's files, or None when it is not there."""
        try:
            data = json.loads(read_nofollow(self.path(name)))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError) as e:
            raise ImportTrouble('The import\'s file %s cannot be read (%s).'
                                % (self.path(name), e.strerror if isinstance(e, OSError) else e)) from None
        if not isinstance(data, dict):
            raise ImportTrouble('The import\'s file %s is not one the import writes.' % self.path(name))
        return data

    def _write(self, name, data):
        """One of the import's files, written whole: a new name, then a rename over the old one."""
        part = self.path('.%s.part' % name)
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        with open(fd, 'w') as f:
            f.write(json.dumps(data, indent=1, sort_keys=True))
        os.replace(part, self.path(name))

    def _remove(self, name):
        try:
            os.unlink(self.path(name))
        except FileNotFoundError:
            pass

    def _fail(self, reason):
        self._write(IMPORT_FAILED, {'reason': reason})
        return reason

    def _flags(self):
        doc = self._json(IMPORT_FLAGS)
        if doc is not None and not isinstance(doc.get('flags'), list):
            raise ImportTrouble('The import\'s file %s is not one the import writes.' % self.path(IMPORT_FLAGS))
        return doc

    def _waiting(self):
        """How many decisions wait. A flags or held file that cannot be read is never taken for an empty one, and held
        entries that no decision waits for are an error (ImportTrouble), never removed."""
        flags, held = self._flags(), self._json(IMPORT_HELD)
        left = len(flags['flags']) if flags else 0
        if not left and held and held.get('plans'):
            raise ImportTrouble('The import\'s file %s holds entries that no decision waits for, so the import\'s '
                                'folder was left in place.' % self.path(IMPORT_HELD))
        return left

    # ---------------------------------------------------------- the import at the service's start

    def _request(self):
        req = self._json(IMPORT_REQUEST)
        folder = req.get('folder') if isinstance(req, dict) else None
        parts = folder.split('/') if isinstance(folder, str) else []
        if (sorted(req) != ['folder', 'source'] or not isinstance(req['source'], str) or not req['source'].strip()
                or not parts or folder.startswith('/')
                or folder != '.' and any(p in ('', '.', '..') for p in parts)):
            raise ImportTrouble('The import\'s request %s is not one RS writes (the project\'s name, and its copy\'s '
                                'folder under the workspace).' % self.path(IMPORT_REQUEST))
        return req

    def import_request(self):
        """At the service's start, before it serves: the request, when there is one, imported in one transaction (all
        of it or nothing), its flags and held entries written (new files, removed by name again when the transaction is
        not kept), the request removed once it is. A failure keeps the request and writes the sentence why
        (`failed.json`); the next start tries again. Returns that sentence, or None. `settle` follows it."""
        if not os.path.lexists(self.path(IMPORT_REQUEST)):
            return None
        source, archives = None, []
        try:
            req = self._request()
            source = req['source']
            root = Path(self.service.workspace) / req['folder']
            # The chats of the old sessions, when RS's host copied them: read here, kept in the record by the import.
            for runtime, name in chats.ARCHIVES.items():
                archive = chats.open_archive(self.path(name), runtime)
                if archive is not None:
                    archives.append(archive)
            bundle = importer.read_bundle(root, source, req['folder'], chats=[c for a in archives for c in a.chats])
            project_kind = PLANNING_KIND if planner_on(self.service.record) else SESSION_KIND
            made = _Made()
            try:
                with self.store.transaction():
                    _writer, ids, held, pending = import_bundle(self.store, bundle, project_kind)
                    # The user's "what others changed" starts after the import: it is the project's starting record,
                    # not news, and the user's first call would otherwise list every piece of it.
                    self.store.set_seen(self.store.user()['id'], self.store.latest_event())
                    self._copy_skills(bundle, made)
                    # Written with no flag too: the past sessions' reports may wait, and the import's source and
                    # folder are read from here until it is finished.
                    needed = {k for p in held.values() for k in (p['question'], 'pkg:' + p['scope'] if p['scope']
                                                                  else None) if k}
                    needed |= {link[end] for link in pending for end in ('from', 'to')}
                    made.new(self.path(IMPORT_FLAGS), json.dumps(
                        {'source': source, 'folder': req['folder'], 'flags': bundle.flags},
                        indent=1, sort_keys=True).encode())
                    made.new(self.path(IMPORT_HELD), json.dumps(
                        {'source': source, 'writer': _writer, 'plans': held, 'links': pending, 'decisions': {},
                         'ids': {k: v for k, v in ids.items() if k in needed}}, indent=1, sort_keys=True).encode())
            except BaseException:
                made.undo()
                raise
        except (importer.Unimportable, chats.ChatsUnreadable) as e:
            reason = 'The research of %s could not be imported: %s' % (source, ' '.join(e.errors))
        except (Refused, ImportTrouble) as e:
            reason = 'The research of %s could not be imported: %s' % (source or 'the researcher project', e.sentence)
        except Exception as e:
            traceback.print_exc()
            reason = ('The import of the research of %s hit an error of its own (%s), and nothing of it was recorded.'
                      % (source or 'the researcher project', failure_words(e)))
        else:
            self._remove(IMPORT_FAILED)
            self._remove(IMPORT_REQUEST)
            for name in IMPORT_CHATS:
                self._remove(name)          # every chat is in the record now
            return None
        finally:
            for archive in archives:
                archive.close()
        print(reason, file=sys.stderr, flush=True)
        try:
            self._fail(reason)
        except OSError as e:
            print('The import\'s failure was not written (%s).' % e.strerror, file=sys.stderr, flush=True)
        return reason

    def _copy_skills(self, bundle, made):
        """The researcher's earned skills into this project's (skills.py's layout, the same files), and its log's lines
        appended to this project's log, as the lab writes them."""
        if not bundle.skills:
            return
        data = self.store.data_dir
        root = skills.skills_root(data)
        made.mkdir(root)
        for sk in bundle.skills:
            if skills.state_of(data, sk['name']) or os.path.lexists(skills.skill_dir(data, sk['state'], sk['name'])):
                raise Refused('This project has an earned skill %s already, so the researcher\'s skill of that name was '
                              'not imported.' % sk['name'])
            made.mkdir(root / sk['state'])
            target = skills.skill_dir(data, sk['state'], sk['name'])
            made.mkdir(target)
            for name, src in sk['files']:
                try:
                    content = read_nofollow(src)
                except (OSError, ValueError) as e:
                    raise Refused('The skill file %s cannot be read (%s).' % (src, e.strerror if isinstance(e, OSError)
                                                                             else e)) from None
                made.new(target / name, content)
        if bundle.skill_log:
            made.append(root / skills.LOG_NAME, ''.join(importer.skill_log_line(*l) for l in bundle.skill_log).encode())

    # ---------------------------------------------------------- the script, and the end

    def settle(self):
        """At the service's start (after `import_request`), after each decision and after the reports: while decisions
        or reports wait, the script is at the workspace's top; once neither does, the import's files are removed
        (`cleanup`). Returns the sentence why it could not do so, or None. Nothing is done while the request is there
        (the import did not run yet)."""
        if not os.path.lexists(self.folder) or os.path.lexists(self.path(IMPORT_REQUEST)):
            return None
        try:
            left = self._waiting()
        except ImportTrouble as e:
            return e.sentence
        reports = self._reports_left()
        return self._install(left, reports) if left or reports else self.cleanup()

    @staticmethod
    def _waits_words(left, reports):
        """What of the import waits, in words: "1 decision and 9 reports wait" (only the part that waits)."""
        parts = ['%d decision%s' % (left, '' if left == 1 else 's')] if left else []
        parts += ['%d report%s' % (reports, '' if reports == 1 else 's')] if reports else []
        return '%s %s' % (' and '.join(parts), 'waits' if left + reports == 1 else 'wait')

    def _install(self, left, reports):
        """Put the import folder's script at the workspace's top: written whole under a fresh name, then linked to its
        own name, which fails rather than replaces anything there. Something already there that is not the same bytes
        is never replaced: the sentence why goes into `failed.json`, and the flags wait."""
        try:
            content = read_nofollow(self.path(IMPORT_SCRIPT))
        except (OSError, ValueError) as e:
            return self._fail('The import\'s script %s cannot be read (%s), so it was not put at %s; %s.'
                              % (self.path(IMPORT_SCRIPT), e.strerror if isinstance(e, OSError) else e, self.script,
                                 self._waits_words(left, reports)))
        if self._ours(content) is None:
            fd, tmp = tempfile.mkstemp(prefix='.%s.' % IMPORT_SCRIPT, dir=str(self.script.parent))
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(content)
                    os.fchmod(f.fileno(), SCRIPT_MODE)
                os.link(tmp, self.script)
            except FileExistsError:
                pass            # something arrived there meanwhile: judged below, never replaced
            finally:
                os.unlink(tmp)
        if self._ours(content):
            self._remove(IMPORT_FAILED)
            return None
        return self._fail('%s is there already and is not the import\'s script, so it was not replaced: once it is moved '
                          'away, the project\'s next start puts the script there. Of the import, %s.'
                          % (self.script, self._waits_words(left, reports)))

    def _ours(self, content):
        """Whether the workspace's script is the import's (a regular file with these bytes): None when nothing is
        there, False when something else is."""
        try:
            return read_nofollow(self.script) == content
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return False        # a link, a folder, a file that cannot be read: not the import's

    def _leftovers(self, names):
        """The names in the import folder the import never writes."""
        return sorted(n for n in names if n not in IMPORT_FILES)

    def _left_behind(self, names):
        left = self._leftovers(names)
        if left:
            return ('The import\'s folder %s holds %s, which the import did not write, so it was left in place: once it '
                    'is moved out of that folder, the project\'s next start removes the import\'s folder.'
                    % (self.folder, ', '.join(left)))
        return 'The import\'s own files in %s could not be removed (%s).' % (self.folder, ', '.join(sorted(names)))

    def cleanup(self):
        """Once nothing waits: the import's files removed, each by its name, then its folder; then the script at the
        workspace's top, only when it is still the import's own (the same bytes as the import folder's copy, compared
        before that copy goes). Returns None when the folder is gone, else the sentence why it stays."""
        try:
            names = set(os.listdir(self.folder))
        except FileNotFoundError:
            return None
        try:
            if self._waiting() or self._reports_left():
                return None
        except ImportTrouble as e:
            return e.sentence
        if self._leftovers(names):
            return self._left_behind(names)
        try:
            ours = self._ours(read_nofollow(self.path(IMPORT_SCRIPT)))
        except (OSError, ValueError):
            ours = False
        for n in IMPORT_FILES:
            self._remove(n)
        try:
            os.rmdir(self.folder)
        except OSError:
            return self._left_behind(set(os.listdir(self.folder)))
        if ours:
            try:
                os.unlink(self.script)
            except FileNotFoundError:
                pass
        return None

    # ---------------------------------------------------------- its state

    def status(self):
        """The import's state for the reads (meta.import) and `rs-track import status`: None when there is no import
        folder; else {"state": importing | pending | failed, "reason": a sentence (failed) or None, "left": the
        decisions that wait, "reports": the past sessions that wait for their report (`_reports_left`), "source": the
        researcher project's name}."""
        try:
            st = os.lstat(self.folder)
        except FileNotFoundError:
            return None
        out = {'state': FAILED, 'reason': None, 'left': 0, 'reports': 0, 'source': None}
        try:
            if not stat.S_ISDIR(st.st_mode):
                raise ImportTrouble('%s is not a folder, so the import cannot use it.' % self.folder)
            names = set(os.listdir(self.folder))
            req = self._json(IMPORT_REQUEST) if IMPORT_REQUEST in names else None
            flags = self._flags()
            out['source'] = (req or flags or {}).get('source')
            out['left'] = self._waiting()
            out['reports'] = self._reports_left()
            failed = self._json(IMPORT_FAILED)
            if failed is not None:
                out['reason'] = str(failed.get('reason') or 'The import failed and did not say why.')
            elif req is not None:
                out['state'] = IMPORTING
            elif out['left'] or out['reports']:
                out['state'] = PENDING
            else:
                out['reason'] = self._left_behind(names)
        except ImportTrouble as e:
            out['reason'] = e.sentence
        except OSError as e:
            out['reason'] = 'The import\'s folder %s cannot be read (%s).' % (self.folder, e.strerror)
        return out

    # ---------------------------------------------------------- what waits, for the finishing session

    def _unfinished(self):
        """The flags file and how many reports wait, while the import is not finished (a flag or a report waits);
        refused when no import waits."""
        doc = self._flags()
        if not doc:
            raise Refused(NO_IMPORT_WAITING)
        reports = self._reports_left()
        if not doc['flags'] and not reports:
            raise Refused(NO_IMPORT_WAITING)
        return doc, reports

    def waiting_flags(self):
        """`rs-track import flags`: the flags that wait, as the flags file lists them (each with its entry's topics and
        its file under the workspace); none while only reports wait. Refused when no import waits."""
        return self._unfinished()[0]['flags']

    def brief(self):
        """`rs-track import brief`: the text of the import's brief. Refused when no import waits."""
        self._unfinished()
        try:
            return read_nofollow(self.path(IMPORT_BRIEF)).decode('utf-8')
        except (OSError, ValueError) as e:
            raise Refused('The import\'s brief %s cannot be read (%s).'
                          % (self.path(IMPORT_BRIEF), e.strerror if isinstance(e, OSError) else e)) from None

    # ---------------------------------------------------------- the past sessions and their reports

    def _imported(self):
        """Every imported session (mode session, `data.imported`), numbered s1, s2, ... in the order they started (ties
        by id): [(its number, its row)]."""
        rows = [w for w in self.store.tracked_workers()
                if w['mode'] == 'session' and w['data'].get('imported') is not None]
        rows.sort(key=lambda w: (w['started_at'], w['id']))
        return [(SESSION_NUMBER % n, w) for n, w in enumerate(rows, 1)]

    def _needs_report(self, row):
        """(whether an imported session needs a report, its own report or None): it needs one when it recorded at least
        one piece (the actor of a `recorded` event) and has no report of its own in its row's scope."""
        mine = _own_report(self.store, row['id'], row['scope_id'])
        recorded = any(e['actor_id'] == row['id'] for e in self.store.events('recorded', session_id=row['id']))
        return recorded and mine is None, mine

    def _reports_left(self):
        """How many imported sessions still need a report."""
        return sum(1 for _n, w in self._imported() if self._needs_report(w)[0])

    def sessions(self):
        """`rs-track import sessions`: every imported session, as the agent that drafts the reports reads it: its
        number, kind, package, dates, runtime, chat, whether it was rebuilt from the journal, what it was first asked
        and last answered, its helpers, the memories it wrote in (each with its journal's folder and the first and last
        date of what it wrote there), what it recorded, whether it needs a report and its report. Refused when no
        import waits."""
        doc, _reports = self._unfinished()
        s, project = self.store, self.store.project()
        root = os.path.normpath(os.path.join(self.service.workspace, doc.get('folder') or '.'))
        scopes, out = {}, []

        def scope_of(work_id):
            """The memory a piece is in: its scope (a package's own piece is the project's); None for a piece of no
            scope (a tag)."""
            if work_id not in scopes:
                scopes[work_id] = s.piece(work_id)['scope_id']
            return scopes[work_id]
        for number, w in self._imported():
            package = None if w['scope_id'] == project else s.piece(w['scope_id'])['name']
            wrote = {}
            for e in s.acts(w['id']):
                if e['verb'] in (TOOK, REPORTED) or e['type'] == 'report' or e['work_id'] is None:
                    continue
                where = scope_of(e['work_id'])
                if where is None:
                    continue
                first, last = wrote.get(where, (e['at'], e['at']))
                wrote[where] = (min(first, e['at']), max(last, e['at']))
            memories = []
            for where, (first, last) in sorted(wrote.items(), key=lambda x: x[1]):
                name = None if where == project else s.piece(where)['name']
                folder = os.path.join(root, *((importer.PACKAGES, name) if name else ()), importer.MEMORY,
                                      importer.JOURNAL)
                memories.append({'package': name, 'journal': folder, 'first': first, 'last': last})
            pieces, findings = {}, []
            for e in s.events('recorded', session_id=w['id']):
                if e['actor_id'] == w['id']:
                    pieces[e['type']] = pieces.get(e['type'], 0) + 1
                    if e['type'] == 'finding':
                        findings.append(e['handle'])
            needs, mine = self._needs_report(w)
            out.append({
                'session': number, 'kind': w['kind'], 'package': package, 'start': w['started_at'],
                'end': w['ended_at'], 'runtime': w['runtime'], 'chat': w['data'].get('source_id'),
                'rebuilt': w['data'].get('source_id') is None, 'asked': w['brief'] or None,
                'answered': w['last_message'] or None,
                'helpers': [{'type': h['kind'], 'task': h['brief'] or None, 'answer': h['last_message'] or None}
                            for h in s.helpers_of(w['id'])],
                'wrote': memories, 'recorded': {'pieces': pieces, 'findings': findings},
                'needs_report': needs, 'report': mine['handle'] if mine else None})
        return out

    def report(self, ctx, given):
        """`rs-track import report --file <file>`: the reports of every past session that needs one, from one file,
        all of it checked before anything is recorded (any problem refuses the whole call with a sentence per problem),
        refused while a flag waits (a report's bullets are the findings of its session, and held ones are not placed
        yet). Then, in the call's one transaction and in the order the sessions ended (ties: start, then id), so that
        the newest session's report is the current one of its scope, each session's report is recorded by its row and
        dated at its end, in its row's scope: the piece, its bullets (the findings there that were major and not
        withdrawn at its end, by the dates of their events, ordered as `v_report` orders them), its `reported` event;
        then an `import decided` event on it by the caller, now. Once the record is kept, `settle` removes the import's
        files when nothing waits any more."""
        s = ctx.store
        doc, _held = self._deciding_files(ctx)
        sessions = self._imported()
        needing = {n: w for n, w in sessions if self._needs_report(w)[0]}
        if not needing and not doc['flags']:
            raise Refused(NO_IMPORT_WAITING)
        if doc['flags']:
            n = len(doc['flags'])
            raise Refused('%d decision%s of the import still wait%s, so no report was recorded: a past session\'s '
                          'report has its findings as its bullets, and the held ones are not placed yet. Decide those '
                          'first (rs-track import flags lists them), then run rs-track import report again.'
                          % (n, '' if n == 1 else 's', 's' if n == 1 else ''))
        path, m = self._caller_json(ctx, given, 'The reports file', '--file <file>')
        if not isinstance(m, dict) or sorted(m) != ['reports', 'source'] or not isinstance(m['reports'], list):
            raise Refused('The reports file %s is not one --file takes: a JSON object with "source" and "reports", each '
                          'report an object with "session", "headline", "context" and "unsure".' % path)
        known = dict(sessions)
        problems, seen, reports = [], {}, {}
        if m['source'] != doc['source']:
            problems.append('Its source is %s, and the import that waits is of %s.'
                            % (json.dumps(m['source']), doc['source']))
        for n, r in enumerate(m['reports'], 1):
            if (not isinstance(r, dict) or not {'session', 'headline', 'context'} <= set(r)
                    or not set(r) <= {'session', 'headline', 'context', 'unsure'}):
                problems.append('Its report %d is not an object with "session", "headline", "context" and "unsure" '
                                '(which may be empty).' % n)
                continue
            sid = r['session']
            if not isinstance(sid, str) or sid not in known:
                problems.append('Its report %d names the session %s, which is no past session of the import: rs-track '
                                'import sessions lists them.' % (n, json.dumps(sid)))
            elif sid not in needing:
                problems.append('Its report %d is of %s, which needs no report: %s.'
                                % (n, sid, 'it has its report already' if self._needs_report(known[sid])[1]
                                   else 'it recorded nothing'))
            elif sid in seen:
                problems.append('The session %s is in it twice (reports %d and %d).' % (sid, seen[sid], n))
            else:
                seen[sid] = n
                reports[sid] = r
            for field in ('headline', 'context'):
                if not isinstance(r[field], str) or not r[field].strip():
                    problems.append('Its report %d has no %s.' % (n, field))
            if not isinstance(r.get('unsure', ''), str):
                problems.append('Its report %d has an "unsure" that is not text.' % n)
        missing = [sid for sid in needing if sid not in seen]
        if missing:
            problems.append('It has no report of %s, which need%s one: every past session that needs a report is in '
                            'the file, since they are recorded together.'
                            % (', '.join(missing), 's' if len(missing) == 1 else ''))
        if problems:
            raise Refused('The reports file %s was not applied, and nothing was recorded: %s' % (path, ' '.join(problems)))
        order = sorted(needing.items(), key=lambda x: (x[1]['ended_at'], x[1]['started_at'], x[1]['id']))
        source = doc['source']
        for sid, w in order:
            r = reports[sid]
            data = {'headline': r['headline'], 'context': r['context']}
            if r.get('unsure', '').strip():
                data['unsure'] = r['unsure']
            scope, end = w['scope_id'], w['ended_at']
            note = 'written at the import of %s from the session\'s %s' % (
                source, 'journal, entries and chat' if w['data'].get('source_id') else 'journal and entries')
            with s.imported_at(end):
                rid, _handle = s.record(w['id'], 'report', 'report', data['headline'].strip().split('\n')[0], state=KEPT,
                                        scope_id=scope, data=data, note=note)
                position = 0
                for f in s.search(type='finding', scope=scope):
                    if self._major_at(f['id'], end):
                        position += 1
                        s.link(w['id'], rid, 'includes', f['id'], position=position)
                s.add_event(w['id'], REPORTED, rid)
            s.add_event(ctx.me, IMPORT_DECIDED, rid, note='the report of a past session, written at the import')
        ctx.after.append(self.settle)        # once the record is kept
        return ('The reports of %d past session%s are recorded, each dated at its session\'s end.'
                % (len(order), '' if len(order) == 1 else 's'))

    def _major_at(self, finding_id, at):
        """Whether a finding was major and not withdrawn at the time `at`, by the dates of the events that changed its
        level and its state."""
        level, state = None, None
        for e in self.store.history(finding_id):
            if e['at'] > at:
                continue
            if e['field'] == 'level':
                level = e['after']
            elif e['field'] == 'state':
                state = e['after']
        return level == MAJOR and state != FINDING_WITHDRAWN

    # ---------------------------------------------------------- a decision

    def _deciding_files(self, ctx):
        """Take the decisions' lock until the call ends, then read the flags and held files."""
        self._deciding.acquire()
        ctx.release.append(self._deciding.release)
        doc, held = self._flags(), self._json(IMPORT_HELD)
        if doc is None or held is None:
            raise Refused(NO_IMPORT_WAITING)
        return doc, held

    def resolve(self, ctx, a):
        """`rs-track import resolve`: one flag's decision, or a whole mapping (`--map`, `resolve_map`), by a session or
        the user. What it records (the held entry, once its last flag is decided, with its own dates, each write by the
        row the import saved with it; the decision itself, an event by the caller, now) is written in the call's
        transaction; the flags and held files are rewritten only once that transaction is kept, so a decision whose
        record fails stays on the list. Decisions are made one at a time, from the read of the files to their rewrite,
        so that none reads them before the one before it rewrote them. A file that could not be rewritten after the
        record was kept leaves the flag on the list: deciding it again finds its entry recorded. Once the files are
        rewritten, `settle` removes the import's files when nothing waits any more."""
        given = [o for o in ('question', 'new-question', 'note') if o in a]
        if 'map' in a:
            if 'flag' in a or given:
                raise Refused('--map takes the whole mapping by itself: give it without a flag and without --question, '
                              '--new-question or --note.')
            return self.resolve_map(ctx, a['map'])
        if 'flag' not in a:
            raise Refused('rs-track import resolve takes a flag (f3) with its decision, or --map <file> with a whole '
                          'mapping.')
        s = ctx.store
        doc, held = self._deciding_files(ctx)
        flag = next((f for f in doc['flags'] if f.get('flag') == a['flag']), None)
        if flag is None:
            raise Refused('There is no flag %s waiting: rs-track import flags lists those that wait.' % a['flag'])
        if flag['kind'] == importer.FLAG_NO_QUESTION and (len(given) != 1 or given[0] == 'note'):
            raise Refused('Flag %s is an entry with no question: decide it with --question <the handle of a question> '
                          'or --new-question <its text>, one of the two.' % a['flag'])
        if flag['kind'] == importer.FLAG_MISSING_EVIDENCE and given != ['note']:
            raise Refused('Flag %s is an evidence file found nowhere: decide it with --note <what the finding\'s hedge '
                          'is to say of it>.' % a['flag'])
        key = flag['key']
        if key not in held['plans']:
            # The entry was recorded and the held file rewritten, and the flags file was not: only the flag is left.
            doc['flags'] = [f for f in doc['flags'] if f is not flag]
            ctx.after.append(lambda: self._save(held, doc) and self.settle())
            return 'Flag %s: its entry was recorded already.' % a['flag']
        d = held['decisions'].setdefault(key, {})
        if 'question' in a:
            q = s.piece(s.resolve(a['question']))
            if q['type'] != 'question':
                raise Refused('%s is a %s, not a question: --question takes the handle of a question (rs-track search '
                              '--type question lists them).' % (a['question'], q['type']))
            d['question'] = q['id']
            words = 'its question is "%s"' % q['name']
        elif 'new-question' in a:
            if not a['new-question'].strip():
                raise Refused('--new-question takes the text of the question.')
            d['new_question'] = a['new-question']
            words = 'its question is a new one'
        else:
            if not a['note'].strip():
                raise Refused('--note takes what the finding\'s hedge is to say of the missing evidence.')
            d.setdefault('notes', []).append({'evidence': flag['evidence'], 'note': checks.single_line(a['note'])})
            words = 'its hedge says what became of the evidence'
        doc['flags'] = [f for f in doc['flags'] if f is not flag]
        line = 'Flag %s decided: %s.' % (a['flag'], words)
        if not any(f['key'] == key for f in doc['flags']):
            line += ' ' + self._place(ctx, held, key)[1]
        held['decisions'] = {k: v for k, v in held['decisions'].items() if k in held['plans']}
        ctx.after.append(lambda: self._save(held, doc) and self.settle())     # once the record is kept
        left = len(doc['flags'])
        return line + ' %d decision%s still to make.' % (left, '' if left == 1 else 's')

    @staticmethod
    def _caller_json(ctx, given, what, option):
        """The JSON of a file a caller names (`what`, given with `option`): read without following a link, a regular
        file; a relative path is read from the caller's folder. Returns (its path, its JSON)."""
        p = Path(given)
        if not p.is_absolute():
            if not ctx.cwd:
                raise Refused('%s %s is a relative path and this call names no folder to read it from: give its full '
                              'path, as %s.' % (what, p, option))
            p = Path(ctx.cwd) / p
        try:
            raw = read_nofollow(p)
        except (OSError, ValueError) as e:
            raise Refused('%s %s could not be read (%s): give the path of a regular file, as %s.'
                          % (what, p, e.strerror if isinstance(e, OSError) else e, option)) from None
        try:
            return p, json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError, RecursionError) as e:
            raise Refused('%s %s is not JSON text (%s).' % (what, p, e)) from None

    def _mapping(self, ctx, given):
        """The mapping file `--map` names, as JSON (`_caller_json`)."""
        p, m = self._caller_json(ctx, given, 'The mapping file', '--map <file>')
        if not isinstance(m, dict) or sorted(m) != ['questions', 'source'] or not isinstance(m['questions'], list):
            raise Refused('The mapping file %s is not a mapping as --map takes one: a JSON object with "source" and '
                          '"questions", each question an object with "package", "question", "entries" and "files".' % p)
        return p, m

    def resolve_map(self, ctx, given):
        """`rs-track import resolve --map <file>`: a whole mapping of entries with no question onto questions made for
        them, all of it checked before anything is recorded, then applied in the call's one transaction. Each question
        is made dated (`_new_question`), then each of its entries is decided as --question decides one: placed when
        that was its last flag, else waiting for its other flag. Any problem refuses the whole call with a sentence
        per problem."""
        path, m = self._mapping(ctx, given)
        s = ctx.store
        doc, held = self._deciding_files(ctx)
        waiting = {f['file']: f for f in doc['flags'] if f['kind'] == importer.FLAG_NO_QUESTION}
        packages = {p['name'] for p in s.scopes(PACKAGE_KIND)}
        problems, seen = [], {}
        if m['source'] != doc['source']:
            problems.append('Its source is %s, and the import that waits is of %s.'
                            % (json.dumps(m['source']), doc['source']))
        for n, q in enumerate(m['questions'], 1):
            if (not isinstance(q, dict) or sorted(q) != ['entries', 'files', 'package', 'question']
                    or not isinstance(q['entries'], list) or not isinstance(q['files'], list)
                    or not all(isinstance(f, str) for f in q['files'])):
                problems.append('Its question %d is not an object with "package", "question", "entries" and "files" '
                                '(a list of file paths).' % n)
                continue
            pkg = q['package']
            if not isinstance(q['question'], str) or not q['question'].strip():
                problems.append('Its question %d has no text.' % n)
            if pkg is not None and (not isinstance(pkg, str) or pkg not in packages):
                problems.append('Its question %d is in the package %s, which this record does not have.'
                                % (n, json.dumps(pkg)))
            if len(q['entries']) != len(q['files']):
                problems.append('Its question %d lists %d entries and %d files: each entry has its file.'
                                % (n, len(q['entries']), len(q['files'])))
            if not q['files']:
                problems.append('Its question %d has no entry.' % n)
            for f in q['files']:
                if f in seen:
                    problems.append('The file %s is in it twice (questions %d and %d).' % (f, seen[f], n))
                    continue
                seen[f] = n
                flag = waiting.get(f)
                if flag is None:
                    problems.append('The file %s is not the file of an entry that waits for its question: rs-track '
                                    'import flags lists those that wait.' % f)
                elif flag['package'] != pkg:
                    problems.append('The entry of %s is %s, and its question %d is %s.'
                                    % (f, 'in package %s' % flag['package'] if flag['package'] else "the project's", n,
                                       'in package %s' % pkg if pkg else "the project's"))
        if problems:
            raise Refused('The mapping %s was not applied, and nothing was recorded: %s' % (path, ' '.join(problems)))
        made = placed = 0
        for q in m['questions']:
            flags = [waiting[f] for f in q['files']]
            plans = [held['plans'][f['key']] for f in flags if f['key'] in held['plans']]
            if not plans:
                continue        # every entry of it was recorded already: only its flags are left
            qid = self._new_question(s, held, q['question'], q['package'] or '', plans)
            made += 1
            for flag in flags:
                key = flag['key']
                doc['flags'] = [f for f in doc['flags'] if f is not flag]
                if key not in held['plans']:
                    continue
                held['decisions'].setdefault(key, {})['question'] = qid
                if not any(f['key'] == key for f in doc['flags']):
                    placed += self._place(ctx, held, key)[0]
        held['decisions'] = {k: v for k, v in held['decisions'].items() if k in held['plans']}
        ctx.after.append(lambda: self._save(held, doc) and self.settle())     # once the record is kept
        left = len(doc['flags'])
        return ('The mapping is applied: %d question%s made, %d entr%s placed; %d decision%s still to make.'
                % (made, '' if made == 1 else 's', placed, 'y' if placed == 1 else 'ies', left, '' if left == 1 else 's'))

    def _save(self, held, doc):
        """The held file, then the flags file, after a decision's record was kept. A failure is told in the log: the
        flag stays on the list, and deciding it again finds its entry recorded."""
        try:
            self._write(IMPORT_HELD, held)
            self._write(IMPORT_FLAGS, doc)
            return True
        except OSError as e:
            print('The import\'s files were not rewritten after a decision (%s): its flag stays on the list.'
                  % e.strerror, file=sys.stderr, flush=True)
            return False

    @staticmethod
    def _new_question(s, held, text, scope, plans):
        """A question made at the finish, recorded with a date of the research, not now: in a package, at the date of
        that package's piece and by the row that recorded it; in the project, at the earliest first date of `plans`
        (the held entries put under it) and by the row that writes that entry's record. Returns its id."""
        if scope:
            scope_id = held['ids']['pkg:' + scope]
            pkg = s.piece(scope_id)
            at, actor = pkg['made_at'], pkg['made_by']
        else:
            scope_id = s.project()
            first = min(plans, key=lambda p: p['at'])
            at, actor = first['at'], first['by'][0]
        with s.imported_at(at):
            qid, _ = s.record(actor, 'question', 'question', text.split('\n')[0], state=QUESTION_OPEN,
                              scope_id=scope_id, data={'text': text})
        return qid

    def _place(self, ctx, held, key):
        """Record a held entry whose flags are all decided, each write by the row the import saved with it, then the
        links that waited for it. Returns (whether it was recorded now, the sentence that says so)."""
        s, plan, d = ctx.store, held['plans'].pop(key), held['decisions'].pop(key, {})
        writer, ids, source = held['writer'], held['ids'], held['source']
        note = provenance(source, plan['where'])
        if any(e['note'] == note and e['actor_id'] == plan['by'][0] for e in s.events('recorded', type=plan['type'])):
            return False, 'It was recorded already.'
        qid = d.get('question')
        if 'new_question' in d:
            qid = self._new_question(s, held, d['new_question'], plan['scope'], [plan])
        wid = write_plan(s, writer, plan, ids, source, question_id=qid, by=plan['by'])
        if qid is not None:
            s.add_event(ctx.me, IMPORT_DECIDED, wid, note='its question was decided at the import: "%s"'
                        % s.piece(qid)['name'])
        for n in d.get('notes', []):
            hedge = s.piece(wid)['data'].get('hedge')
            s.edit(ctx.me, wid, 'hedge', '%s %s' % (hedge, n['note']) if hedge else n['note'], verb=AMENDED,
                   note='decided at the import: its evidence %s was found nowhere' % n['evidence'])
        waiting = []
        for link in held['links']:
            if link['from'] in ids and link['to'] in ids:
                write_link(s, writer, link, ids)
            else:
                waiting.append(link)
        held['links'] = waiting
        return True, 'It is recorded now as %s.' % s.handle(wid)


# ------------------------------------------------------------------ a browser's request

# Whose request is whose, and what a browser may send: `Service.post`. The headers it reads and its refusals:
ORIGIN_HEADER = 'Origin'
FETCH_SITE_HEADER = 'Sec-Fetch-Site'
SAME_ORIGIN = 'same-origin'
JSON_MEDIA_TYPE = 'application/json'
CHUNKED = 'chunked'
CHUNK_SIZE = re.compile(rb'[0-9A-Fa-f]+')      # a chunk's size: hexadecimal digits, nothing else
BODY_UNREADABLE = ('The body of this request could not be read (a transfer coding other than chunked, a chunk size '
                   'that is not a number, or a body cut short), so nothing was run.')
BROWSER_EVENT = ("An event of a session or helper comes only from inside the project's container, and this one came "
                 'from a browser, so it was not recorded: sessions started in the project\'s terminal send their own.')
BROWSER_NOT_SAME_ORIGIN = ('This request came from a browser without its word that it comes from the Research tab\'s own '
                           'page (%s: %s), so nothing was run. Either it did not come from the Research tab\'s page, '
                           'or the page was not opened over https (a browser says where a request comes from only '
                           "there): open the Research tab over https and press the button again, or give the command "
                           "in the project's terminal." % (FETCH_SITE_HEADER, SAME_ORIGIN))
BROWSER_NOT_JSON = ('This request came from a browser without the type the Research tab\'s buttons send (Content-Type: '
                    "%s), so nothing was run: press the button in the Research tab, or give the command in the "
                    "project's terminal." % JSON_MEDIA_TYPE)
BROWSER_BODY = ('This request came from a browser with more than the words of a verb (a browser may not name a '
                'session, a folder or a process), so nothing was run: press the button in the Research tab, or give '
                "the command in the project's terminal.")
BROWSER_NO_BUTTON = ("These words name no verb a button of the Research tab sends, so a browser may not send them and "
                     "nothing was run: give the command in the project's terminal.")
BROWSER_VERB = ("`rs-track %s` is not sent by any button of the Research tab, so a browser may not send it and nothing "
                "was run: give it in the project's terminal.")
BROWSER_FORM = ("`rs-track %s` was sent from a browser with %s, which its button in the Research tab never sends, so "
                "nothing was run: give it that way in the project's terminal.")


def from_container(address):
    """Whether a request's peer address is the container's own (a loopback address, also as IPv4 in IPv6)."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    mapped = getattr(ip, 'ipv4_mapped', None)
    return ip.is_loopback or (mapped is not None and mapped.is_loopback)


def read_body(rfile, headers):
    """A request's body as HTTP/1.1 frames it, as bytes; None when it cannot be read. With `Transfer-Encoding: chunked`
    (in any case; it wins over a Content-Length, as HTTP/1.1 has it) the chunks are read up to the last one, of size 0
    (a chunk's extensions ignored), then the trailers up to their empty line, read and ignored; another transfer
    coding, a chunk size that is not hexadecimal digits, a chunk not ended by its line end or a body cut short is None.
    The web UI's forward passes a body on that way, without its length. Else the body is read by its Content-Length
    (none: an empty body; a length that is not a number: an empty body, which gets the wrong-shape answer). Every
    connection is closed after its answer (the handler speaks HTTP/1.0), so no unread byte is left for another request."""
    codings = headers.get_all('Transfer-Encoding')
    if codings:
        if ','.join(codings).strip().lower() != CHUNKED:
            return None
        chunks = []
        while True:
            line = rfile.readline()
            size = line.split(b';', 1)[0].strip()
            if not line.endswith(b'\n') or not CHUNK_SIZE.fullmatch(size) or int(size, 16) > sys.maxsize:
                return None
            size = int(size, 16)
            if size == 0:
                break
            chunks.append(rfile.read(size))
            if len(chunks[-1]) != size or rfile.readline() not in (b'\r\n', b'\n'):
                return None
        while True:
            line = rfile.readline()
            if not line.endswith(b'\n'):
                return None
            if line in (b'\r\n', b'\n'):
                return b''.join(chunks)
    try:
        length = int(headers.get('Content-Length') or 0)
    except ValueError:
        length = None
    if length is not None and not 0 <= length <= sys.maxsize:
        length = None       # a length no read can take is treated as one that is not a number
    return rfile.read(length) if length is not None else b''


def browser_form(verb, args):
    """Refuse a browser's call of a button's verb in a form its button never sends: an option or switch the button
    does not give, or other than one value in a place that takes several."""
    for a in verb.args:
        if a.kind in (OPTION, SWITCH) and a.name in args and a.name not in verb.button_options:
            raise Refused(BROWSER_FORM % (verb.name, '--' + a.name))
        if a.kind == WORDS and len(args.get(a.name, ())) != 1:
            raise Refused(BROWSER_FORM % (verb.name, 'other than one <%s>' % a.meta))


class Service:
    """Serves calls: works out who is calling, parses the words, runs the verb in one transaction, adds the tail.

    Serves events too: a runtime's hook says a session or helper started, a turn started or ended, a session or
    helper ended; the service keeps its row's state, last message and brief, and saves its file when it ended.
    """

    def __init__(self, store, restart, record, workspace=WORKSPACE):
        self.store = store
        self.restart = restart      # ends the service as SIGTERM does (`rs-track restart`)
        self.record = record        # the project's record: whether the project works in packages
        self.workspace = workspace  # the workspace's top folder: where a check runs
        self.saver = Saver(store)
        self.wakes = Wakes(store.data_dir)
        self.checker = Checker(self)
        self.editor = Editor(self)
        self.importer = ImportRunner(self)

    def check_ended(self, raiser, event_number):
        """A check of a finding ended and its outcome is recorded, up to event `event_number`. The session that raised
        the finding (`raiser`: its worker row; the session of a helper that raised it; or the user's row) sees it in
        "what others changed" at its next call (`rs-track news` prints only that), and is woken if it sits idle. A
        finding the user raised wakes nobody. Called with no transaction and no lock held."""
        if raiser['mode'] == 'session':
            self.wake(raiser, event_number)

    def wake(self, session, event_number):
        """Wake a session for what was recorded up to event `event_number`: its wake file names that event. `session`
        is the session's worker row. Called with no transaction and no lock held."""
        self.wakes.write(session, event_number)

    def _session(self, runtime, runtime_id):
        s = self.store
        w, _ = s.worker_for(runtime, runtime_id, mode='session', kind=SESSION_KIND, name='%s session %s' % (runtime, runtime_id),
                            parent_id=s.user()['id'], scope_id=s.project())
        return w

    def _launcher(self, runtime, session, mark):
        """The row of the session a helper belongs to, and the helper's type when its mark says it: the session its
        runtime names, or the one the mark of `rs-role` does (LAUNCHED_FOR)."""
        kind = None
        if mark:
            runtime, session, kind = mark.split(':')
        return self._session(runtime, session), kind

    def caller(self, env):
        """The caller's worker row, added at its first call. No session id in `env` is the user."""
        env = env or {}
        mark = env.get(LAUNCHED_FOR)
        if mark:
            env.pop(CLAUDE_AGENT_PID, None)     # it names rs-role's own session's process
        claude, pi = env.get(CLAUDE_SESSION), env.get(PI_SESSION)
        if claude and pi:
            raise Refused('This call carries the session ids of both Claude Code and pi, so the tracking service cannot '
                          'tell which runtime is calling. Run rs-track from the shell of the session itself.')
        if not claude and not pi:
            return self.store.user()
        # What pi's files say is read before the transaction, so that no call waits for a file. A foreground pi
        # helper's command carries no marker: its own file's shape and first line name the session it belongs to.
        # Any value marks a background helper, as for the pi extension and rs-memory (pi-subagents sets '1').
        reader, background = READERS['pi'], bool(env.get(PI_CHILD))
        parent_file = parent_id = helper_data = kind = None
        if pi and not background and env.get(PI_FILE):
            parent_file = self._pi_read(reader.parent_of, env[PI_FILE])
            if parent_file:
                row = self.store.find_session_by_file('pi', parent_file)
                parent_id = row['runtime_id'] if row else self._pi_read(reader.session_id, parent_file)
        if pi and (background or parent_file) and env.get(PI_FILE) and self.store.find_worker('pi', pi) is None:
            # A helper seen for the first time: its type and the call that started it, read as the look reads them.
            meta = self._pi_read(reader.helper_meta, env[PI_FILE]) or {}
            helper_data = {'type': meta.get('type'), 'data': {'started': now(), 'file': env[PI_FILE],
                                                               'tool_call': meta.get('tool_call')}}
        with self.store.transaction():
            if claude:
                runtime, (session, kind), helper = 'claude', self._launcher('claude', claude, mark), env.get(CLAUDE_HELPER)
            elif background:
                parent = env.get(PI_PARENT)
                if not parent:
                    raise Refused('This call says it comes from a pi helper but names no session it belongs to, so the '
                                  'tracking service cannot record it. Run rs-track from the helper pi started.')
                runtime, (session, kind), helper = 'pi', self._launcher('pi', parent, mark), pi
            elif parent_file:
                runtime, session, helper = 'pi', self._session('pi', parent_id), pi
                if not row:
                    # Found by the id in the session's own file: its row keeps the file from now on.
                    self.store.update_worker(session['id'], data={'file': parent_file})
            else:
                runtime, session, helper = 'pi', self._session('pi', pi), None
            if not helper:
                return session
            w, added = self.store.worker_for(runtime, helper, mode='subagent', kind=HELPER_KIND,
                                             name='%s helper %s' % (runtime, helper), parent_id=session['id'],
                                             scope_id=session['scope_id'])
            if added and helper_data:
                w = self.store.update_worker(w['id'], kind=self._kind(kind or helper_data['type']),
                                             data={k: v for k, v in helper_data['data'].items() if v is not None})
            return w

    def _pi_read(self, read, path):
        """What `read` gives for a file a pi call names; a file that is not there or not readable refuses the call."""
        try:
            return read(path)
        except FileNotFoundError:
            raise Refused('This call names the pi session file %s, which is not there, so the tracking service cannot '
                          'tell whose call it is. Run rs-track from the pi session or helper itself.' % path) from None
        except Unreadable as e:
            raise Refused('The tracking service cannot tell whose call this is: %s' % e.sentence) from None

    # -------------------------------------------------------------- what a session holds

    def _agent(self, session, worker, env, pid):
        """The session's agent process, read before the call's transaction: (pid, start time) or None, the sentence
        why it cannot be told, and whether it was found from the call (to be kept on the session's row). The row's,
        kept at the session's start, comes first; a row without one has it found from the call (a pi helper's call
        cannot tell its session's process, so only the session's own calls are used under pi)."""
        d = json.loads(session['data']) if isinstance(session['data'], str) else session['data']
        if isinstance(d.get('pid'), int):
            if d.get('pid_start') is not None and process_start(d['pid']) == d['pid_start']:
                return (d['pid'], d['pid_start']), None, False
            return None, ('The agent process this session\'s start recorded (process %d) is not running, so this '
                          'session cannot hold anything. Start the session again: its start records its process.'
                          % d['pid']), False
        try:
            if session['runtime'] == 'pi' and worker['id'] != session['id']:
                raise Refused('This pi session\'s agent process is not known yet, and a helper\'s call cannot tell it: '
                              'the session itself runs the call (rs-track start, from its own shell tool).')
            return agent_from_call(session['runtime'], env or {}, pid, session['runtime_id']), None, True
        except Refused as e:
            return None, e.sentence, False

    def _inherit(self, session, agent):
        """The same agent process under a new session id keeps what it held: when this session holds nothing and
        another session row with the same live process holds something, the hold moves here (cleared on the old row
        first), with a `took` event, and this row names the earlier one as the session it continues."""
        s = self.store
        if session['holds_id'] or agent is None or agent[1] is None:
            return session
        for h in s.holders():
            if h['id'] != session['id'] and h['mode'] == 'session' and same_agent(h, agent):
                held = h['holds_id']
                s.set_hold(h['id'], None)
                row = s.set_hold(session['id'], held, kind=h['kind'], name=h['name'], continues_id=h['id'])
                s.add_event(session['id'], TOOK, held)
                return row
        return session

    def _arrive(self, session, agent, found):
        """A session's (or its helper's) call, inside the call's transaction, before the verb: the agent process found
        from the call is kept on the row, and an earlier session of the same process hands its hold on. Returns the
        session's row."""
        s = self.store
        if found:
            s.update_worker(session['id'], data={'pid': agent[0], 'pid_start': agent[1]})
        session = self._inherit(s.worker(session['id']), agent)
        return session

    def start(self, session, agent, no_agent, role):
        """What a session starts with: decides what it holds, then makes its text. Returns (the line for the user,
        the whole text). Inside the caller's transaction.

        What this agent process already holds, it keeps. A start that names a role takes nothing. Otherwise, with
        the planner on, the only free open package is taken (several are listed, none is "nothing to work on"),
        and the project never; with the planner off, the project is taken when no other live session holds it.
        """
        s = self.store
        role = parse_role(role)
        planner = planner_on(self.record)
        session = self._inherit(s.worker(session['id']), agent)
        note = None
        if not session['holds_id'] and role is None:
            if planner:
                free, _counts = self._free(session, agent)
                if len(free) == 1:
                    try:
                        session = take(s, session, free[0]['id'], SESSION_KIND, agent, no_agent)
                    except Refused as e:
                        note = 'This session\'s start tried to take package %s and could not: %s' % (free[0]['name'], e.sentence)
            else:
                h = holder(s, s.project())
                if h is None or h['id'] == session['id'] or not alive(h) or same_agent(h, agent):
                    try:
                        session = take(s, session, s.project(), SESSION_KIND, agent, no_agent)
                    except Refused as e:
                        note = 'This session\'s start tried to take the project and could not: %s' % e.sentence
        s.update_worker(session['id'], data={START_DECIDED: True})
        return StartText(self, s.worker(session['id']), planner, role, note, START_TEXT_LIMIT).make()

    def _free(self, session, agent):
        """The open packages no other live session holds, and how many of the others are done, closed or held."""
        free, counts = [], {PACKAGE_DONE: 0, PACKAGE_CLOSED: 0, 'held': 0}
        for p, h, live in package_rows(self.store):
            if p['state'] != PACKAGE_OPEN:
                counts[p['state']] += 1
            elif h is not None and live and h['id'] != session['id'] and not same_agent(h, agent):
                counts['held'] += 1
            else:
                free.append(p)
        return free, counts

    def _check_hold(self, ctx):
        """The refusal of a recording or changing verb for a session that holds nothing (and for its helpers), and
        for one whose package is closed. The user is never refused here."""
        if ctx.session is None:
            return
        who = 'This session' if ctx.role == SESSION else 'This helper\'s session'
        if ctx.scope is None:
            raise Refused('%s holds nothing, so it records nothing, and neither do its helpers: %s%s'
                          % (who, self._what_to_take(ctx.session, ctx.agent),
                             '' if ctx.role == SESSION else ' ' + INSTEAD[HELPER]))
        p = self.store.piece(ctx.scope)
        if p['kind'] == PACKAGE_KIND and p['state'] == PACKAGE_CLOSED:
            raise Refused('Package %s is closed: it takes no more records %s. %s' % (
                p['name'], _until_reopened(p['name']),
                'Give it back with rs-track release, and ask the user what to take next.'
                if ctx.role == SESSION else INSTEAD[HELPER]))

    def _what_to_take(self, session, agent):
        if planner_on(self.record):
            return ('take a package to work in, rs-track take <package> (rs-track package list lists them), or the '
                    'project to plan, rs-track plan.')
        h = holder(self.store, self.store.project())
        if h is not None and h['id'] != session['id'] and alive(h) and not same_agent(h, agent):
            return ('another live session, %s, holds the project, and one session at a time records into it. Once '
                    'that session gives it back (rs-track release) or ends, rs-track take takes it.' % _session_words(h))
        return 'rs-track take takes the project (one session at a time holds it).'

    def _tail_scope(self, ctx):
        """Where "what others changed" looks: the planning session sees the whole project, packages included; a
        session or helper what its session holds (or its last package); the user the project."""
        if ctx.session is None:
            return ctx.store.project()
        session = ctx.store.worker(ctx.session['id'])
        if is_planning(ctx.store, session):
            return None
        return session['holds_id'] or session['scope_id']

    def call(self, words, cwd=None, env=None, pid=None, browser=False):
        """One call: returns the answer as a dict (exit, text, handle, changes). `pid` is the command's process.
        `browser`: the call is a button's in the Research tab: the user's, served only for a button's verb in its
        button's form, and quiet (see `post`)."""
        ctx = None
        try:
            # A call from a check is the user's, and reads only: whatever session variables it carries (a re-run that
            # starts an agent), it is told before any row is looked up or added.
            marked = bool((env or {}).get(checks.CHECK_MARKER))
            worker = self.store.user() if marked else self.caller(env)
            verb = find_verb(words) if words else find_verb(['help'])
            if browser and (verb is None or not verb.button):
                raise Refused(BROWSER_NO_BUTTON if verb is None else BROWSER_VERB % verb.name)
            if verb is None:
                raise WrongWords('There is no verb "%s".' % ' '.join(words[:2]))
            args = parse(verb, words[len(verb.name.split()):] if words else [])
            if browser:
                browser_form(verb, args)
            role = ROLE_OF_MODE[worker['mode']]
            if marked and not verb.reads:
                raise Refused('This call comes from a check of a finding (%s is set), and a check records nothing: '
                              '`rs-track %s` records or changes the record, so it was not served. A check may read '
                              'it (rs-track search, rs-track show).' % (checks.CHECK_MARKER, verb.name))
            if role not in verb.who:
                raise Refused('`rs-track %s` may be run by %s; this call comes from %s. %s'
                              % (verb.name, _who_words(verb.who), ROLE_WORDS[role], INSTEAD[role]))
            session = None if role == USER else worker if role == SESSION else self.store.worker(worker['parent_id'])
            agent, no_agent, found = self._agent(session, worker, env, pid) if session else (None, None, False)
            with self.store.transaction():
                if session:
                    session = self._arrive(session, agent, found)
                    if not json.loads(session['data']).get(START_DECIDED):
                        self.start(session, agent, no_agent, (env or {}).get(ROLE_VARIABLE))
                ctx = Ctx(self.store, self.store.worker(worker['id']), cwd, self.restart, service=self, agent=agent,
                          no_agent=no_agent, env=env)
                if verb.holds:
                    self._check_hold(ctx)
                # A check's call reads for the check: it moves nobody's "what others changed" mark. A button's call
                # is the user's but not their terminal's: the page shows what changed itself, so the mark the user's
                # terminal calls share stays where it was and the answer has no tail.
                ctx.quiet = marked or browser
                seen = self.store.worker(ctx.me)['seen_event']
                before = self.store.latest_event()
                text, handle = verb.fn(ctx, args)
                # A session also sees what was done for it wherever it is (a check of a finding it raised in a
                # package it has given back since: the check's run is a child of the session).
                changes = [] if ctx.quiet else self.store.changes_since(
                    seen, not_by=ctx.me, scope=self._tail_scope(ctx), session=ctx.me if role == SESSION else None)
                if ctx.writes_are_own:
                    # Nobody else writes while the call holds the record, so every event after `before` is the call's.
                    changes = [e for e in changes if e['number'] <= before]
                shown = self.store.latest_event()
                if not ctx.quiet:
                    self.store.set_seen(ctx.me, shown)
                lines = [_change_line(self.store, e) for e in changes if e['field'] not in TAIL_QUIET_FIELDS]
            for then in ctx.after:
                then()
            if ctx.outside is not None:
                text = ctx.outside()
            if role == SESSION and not ctx.quiet:
                # The session's mark moved up to `shown`: its wake file names no news up to there (after the
                # transaction and the call's deferred work, under the wake files' own lock).
                self.wakes.clear(worker, shown)
            if verb.fn is v_news and marked:
                text = 'A call from a check of a finding is not told what others changed.'
            elif verb.fn is v_news:
                text = ('What others changed since your last call:\n' + '\n'.join(lines) if lines
                        else 'Nothing was changed by others since your last call.')
            elif lines:
                text += '\n\nWhat others changed since your last call:\n' + '\n'.join(lines)
            return _answer(EXIT_DONE, text, handle, changes)
        except WrongWords as e:
            if e.verb is not None:
                text = '%s\nUsage: %s\nrs-track help %s explains each word.' % (e.sentence, usage(e.verb), e.verb.name)
            else:
                text = '%s\n\n%s' % (e.sentence, full_help())
            return _answer(EXIT_WRONG_WORDS, text)
        except Refused as e:
            return _answer(EXIT_REFUSED, e.sentence)
        except Exception:
            traceback.print_exc()
            return _answer(EXIT_FAILED, FAILED_TEXT)
        finally:
            for then in ctx.release if ctx is not None else ():
                then()

    def call_body(self, body):
        """One request body of `POST /call`, as bytes: the answer as a dict."""
        try:
            req = json.loads(body)
        except (ValueError, RecursionError):        # not JSON, or JSON nested deeper than the parser goes
            req = None
        ok = (isinstance(req, dict) and isinstance(req.get('words'), list) and all(isinstance(w, str) for w in req['words'])
              and isinstance(req.get('cwd'), (str, type(None))) and isinstance(req.get('pid'), (int, type(None)))
              and isinstance(req.get('env'), (dict, type(None)))
              and all(isinstance(k, str) and isinstance(v, str) for k, v in (req.get('env') or {}).items()))
        if not ok:
            return _answer(EXIT_WRONG_WORDS, 'The request is not one the tracking service reads: it takes JSON with "words" '
                                             '(a list of texts) and, optionally, "cwd" (a text), "pid" (a number) and '
                                             '"env" (texts by name). Use rs-track.')
        return self.call(req['words'], req.get('cwd'), req.get('env'), req.get('pid'))

    def post(self, path, peer, headers, body):
        """One `POST` to `path` (/call or /event) from `peer` (its address), with its `headers` and its `body` read
        already (bytes; None when it could not be read, see `read_body`): the answer as a dict. A body that could not
        be read is refused, whoever sent it.

        Whose request it is. The container's own (the command, the hooks, a check's run: Python programs that send
        neither header below) only when its peer is a loopback address AND it carries neither an Origin nor a
        Sec-Fetch-Site header (any value, empty included): served as before, a call or an event. Any other is a
        browser's, whatever its peer: through the web UI's forward of the Research tab (another peer), or relayed by
        the project's editor, which passes a page's request on to this port from loopback with the page's headers.

        What a browser may send. The forward and the editor check only the sign-in cookie, which the browser also
        sends with a request a page on another port of the same host makes, so: an event is refused; a call is served,
        as a button's (the user's, quiet), only when the browser says it comes from the Research tab's own page
        (Sec-Fetch-Site: same-origin), declares JSON (Content-Type: the media type, whatever its parameters) and sends
        a verb's words alone (no session, folder or process), and only for a verb and form a button of the tab sends.
        A page of another origin can send neither of the first two: a JSON body makes the browser ask first, without
        the cookie, and the forward refuses that. Nothing of a refused request is run."""
        if body is None:
            return _answer(EXIT_REFUSED, BODY_UNREADABLE)
        if from_container(peer) and headers.get(ORIGIN_HEADER) is None and headers.get(FETCH_SITE_HEADER) is None:
            return (self.call_body if path == CALL_PATH else self.event_body)(body)
        if path == EVENT_PATH:
            return _answer(EXIT_REFUSED, BROWSER_EVENT)
        if headers.get(FETCH_SITE_HEADER) != SAME_ORIGIN:
            return _answer(EXIT_REFUSED, BROWSER_NOT_SAME_ORIGIN)
        if (headers.get('Content-Type') or '').split(';')[0].strip().lower() != JSON_MEDIA_TYPE:
            return _answer(EXIT_REFUSED, BROWSER_NOT_JSON)
        try:
            req = json.loads(body)
        except (ValueError, RecursionError):
            req = None
        if not (isinstance(req, dict) and set(req) == {'words'} and isinstance(req['words'], list)
                and all(isinstance(w, str) for w in req['words'])):
            return _answer(EXIT_REFUSED, BROWSER_BODY)
        return self.call(req['words'], browser=True)

    # -------------------------------------------------------------- events

    def event_body(self, body):
        """One request body of `POST /event`, as bytes: the answer as a dict (exit, text)."""
        try:
            ev = json.loads(body)
        except (ValueError, RecursionError):
            ev = None
        ok = (isinstance(ev, dict) and ev.get('runtime') in READERS and ev.get('event') in EVENTS
              and isinstance(ev.get('session'), str) and ev['session']
              and set(ev) <= {'runtime', 'event'} | set(EVENT_FIELDS)
              and all(type(ev[k]) is t for k, t in EVENT_FIELDS.items() if k in ev)
              and (ev['event'] not in HELPER_EVENTS or (isinstance(ev.get('agent'), str) and ev['agent'])))
        if not ok:
            return {'exit': EXIT_REFUSED,
                    'text': 'The event is not one the tracking service reads: it takes JSON with "runtime" (%s), "event" '
                            '(%s), "session" (a text) and, as the runtime can give them, %s; a helper\'s events name '
                            'the helper in "agent". Use rs-track-hook.'
                            % (', '.join(READERS), ', '.join(EVENTS), ', '.join('"%s"' % k for k in EVENT_FIELDS if k != 'session'))}
        return self.event(ev)

    def event(self, ev):
        """One event, checked already: the answer as a dict (exit, text). A session's start answers with the text the
        session starts with (cut to the limit) and the line for the user (`line`)."""
        handle = {SESSION_START: self._session_start, TURN_START: self._turn_start, TURN_END: self._turn_end,
                  SESSION_END: self._session_end, HELPER_START: self._helper_start, HELPER_END: self._helper_end,
                  HELPER_HOLD: self._helper_hold}
        try:
            out = handle[ev['event']](READERS[ev['runtime']], ev)
            if isinstance(out, tuple):
                line, text = out
                return {'exit': EXIT_DONE, 'text': cut_start_text(text), 'line': line}
            if isinstance(out, dict):       # a helper's end: whether it is held back (`hold`), with the reminder
                return dict({'exit': EXIT_DONE}, **out)
            return {'exit': EXIT_DONE, 'text': out}
        except Unreadable as e:
            return {'exit': EXIT_REFUSED, 'text': 'The %s event was not kept: %s' % (ev['event'], e.sentence)}
        except Refused as e:
            return {'exit': EXIT_REFUSED, 'text': e.sentence}
        except Exception:
            traceback.print_exc()
            return {'exit': EXIT_FAILED, 'text': FAILED_TEXT}

    def _read(self, read, path):
        """What `read` gives for a runtime's file, or None when there is no file (a session that never wrote one)."""
        if not path:
            return None
        try:
            return read(path)
        except FileNotFoundError:
            return None

    def _helper(self, ev, session):
        """The helper's row under its session (added when missing), inside the caller's transaction."""
        w, _ = self.store.worker_for(ev['runtime'], ev['agent'], mode='subagent', kind=HELPER_KIND,
                                     name='%s helper %s' % (ev['runtime'], ev['agent']), parent_id=session['id'],
                                     scope_id=session['scope_id'])
        return w

    def _kind(self, kind):
        """A helper's type as a kind of worker (added to the vocabulary the first time it is seen), or None."""
        if kind:
            self.store.define_kind(kind, 'worker', HELPER_TYPE_WORDS)
        return kind or None

    def _session_start(self, reader, ev):
        data = {'started': now()}
        for k in ('file', 'cwd', 'pid'):
            if k in ev:
                data[k] = ev[k]
        # A start that names no process clears the one an earlier start kept (None removes a field in the merge):
        # that process is not this start's, and the session's calls then find its process themselves.
        data['pid_start'] = process_start(ev['pid']) if 'pid' in ev else None
        data.setdefault('pid', None)
        with self.store.transaction():
            w = self._session(ev['runtime'], ev['session'])
            # A session that starts again (a resume) is running again, with its new process.
            w = self.store.update_worker(w['id'], state=RUNNING, ended=False, data=data)
        # The start's decision and text, in a transaction of their own: a start whose record cannot be read is
        # refused, and the session's row keeps its start all the same.
        agent, no_agent, _ = self._agent(w, w, None, None) if isinstance(json.loads(w['data']).get('pid'), int) else (
            None, 'The start of this session named no agent process, so this session cannot hold anything yet: '
                  'rs-track take (or rs-track plan) from the session\'s shell takes it.', False)
        with self.store.transaction():
            return self.start(w, agent, no_agent, ev.get('role'))

    def _turn_start(self, reader, ev):
        with self.store.transaction():
            w = self._session(ev['runtime'], ev['session'])
            self.store.update_worker(w['id'], state=None if w['ended_at'] else RUNNING,
                                     data={'file': ev['file']} if 'file' in ev else None)
        return 'turn started'

    def _session_file(self, ev, row):
        return ev.get('file') or (row and row['data'].get('file'))

    def _turn_end(self, reader, ev):
        row = self.store.find_worker(ev['runtime'], ev['session'])
        path = self._session_file(ev, row)
        # The files are read before the transaction: no call waits for them.
        last = self._read(reader.last_message, path)
        brief = self._read(reader.brief, path) if not (row and row['brief']) else None
        children = self._children(reader, ev, path, ending=False)
        with self.store.transaction():
            w = self._session(ev['runtime'], ev['session'])
            # A turn's moment that arrives after the session's end (pi posts the turn's end without waiting, and
            # the session's end right after it) leaves the session `done`: only a new start moves it again.
            self.store.update_worker(w['id'], state=None if w['ended_at'] else WAITING, last_message=last, brief=brief,
                                     data={'file': path} if path else None)
            ended, _ = self._keep_children(ev['runtime'], w, children)
        for wid, file in ended:
            self.saver.put(wid, ev['runtime'], file)
        return 'turn ended'

    def _session_end(self, reader, ev):
        if ev.get('for'):
            return self._launch_end(reader, ev)
        row = self.store.find_worker(ev['runtime'], ev['session'])
        path = self._session_file(ev, row)
        last = self._read(reader.last_message, path)
        children = self._children(reader, ev, path, ending=True)
        with self.store.transaction():
            w = self._session(ev['runtime'], ev['session'])
            # An ended session cannot be held back: what it held is given back, without the release's check.
            give_back(self.store, w)
            self.store.update_worker(w['id'], state=DONE, ended=True, last_message=last,
                                     data={'file': path} if path else None)
            ended, looked = self._keep_children(ev['runtime'], w, children)
            # A helper held back whose block never reached the runtime (the hook's deadline passed) ended then
            # without another end: it ends with its session, and its file is saved below.
            for h in self.store.helpers_of(w['id']):
                if h['state'] != DONE and h['data'].get(HELD):
                    self.store.update_worker(h['id'], state=DONE, ended=True)
            helpers = self.store.helpers_of(w['id'])
        if path and os.path.lexists(path):
            self.saver.put(w['id'], ev['runtime'], path)
        for wid, file in ended:
            self.saver.put(wid, ev['runtime'], file)
        for h in helpers:
            hfile = h['data'].get('file')
            saved = self.store.last_saved(h['id'])
            # A helper the look found is saved by the look, once, when it ends.
            if h['id'] not in looked and hfile and os.path.lexists(hfile) \
                    and (saved is None or saved < h['data'].get('started', h['started_at'])):
                self.saver.put(h['id'], h['runtime'], hfile)
        return 'session ended'

    def _launch_end(self, reader, ev):
        """The pi session of `rs-role` ended: the helper it launched, found in its files as any pi helper is, ends with
        it, under the session the mark names."""
        children = self._children(reader, ev, ev.get('file'), ending=True)
        with self.store.transaction():
            session, kind = self._launcher(None, None, ev['for'])
            ended, _ = self._keep_children(ev['runtime'], session, [dict(c, type=kind) for c in children])
        for wid, file in ended:
            self.saver.put(wid, ev['runtime'], file)
        return 'helper ended'

    def _children(self, reader, ev, path, ending):
        """The look at a session's helpers that its runtime's files show (a runtime whose helpers say nothing
        themselves), read before the transaction: each found helper with what is to be kept on its row.

        A helper that has ended, and at the session's end every helper, ends now when its row is not `done` yet:
        its last message is read from its own file. What it was asked is read while its row has none.
        """
        out = []
        for c in self._read(reader.children, path) or []:
            row = self.store.find_worker(ev['runtime'], c['id'])
            c = dict(c, ends=(c['ended'] or ending) and not (row and row['state'] == DONE))
            c['last'] = self._read(reader.last_message, c['file']) if c['ends'] else None
            c['brief'] = self._read(reader.brief, c['file']) if not (row and row['brief']) else None
            out.append(c)
        return out

    def _keep_children(self, runtime, session, children):
        """The rows of the helpers `_children` found, inside the caller's transaction: each added when missing,
        under its session, with its type as its kind; those that end now are `done`. Returns (worker id, file) of
        each that ended, for saving once the transaction is over, and the ids of every helper row looked at."""
        ended, looked = [], set()
        for c in children:
            w, added = self.store.worker_for(runtime, c['id'], mode='subagent', kind=HELPER_KIND,
                                             name='%s helper %s' % (runtime, c['id']), parent_id=session['id'],
                                             scope_id=session['scope_id'])
            data = {'file': c['file'], 'tool_call': c['tool_call'], 'started': now() if added else None}
            fields = {'kind': self._kind(c['type']), 'brief': c['brief'],
                      'data': {k: v for k, v in data.items() if v is not None}}
            # Looked at again inside the transaction: a turn's end and the session's end may look at once, and
            # only the first ends the helper and saves its file.
            if c['ends'] and w['state'] != DONE:
                fields.update(state=DONE, ended=True, last_message=c['last'])
                ended.append((w['id'], c['file']))
            self.store.update_worker(w['id'], **fields)
            looked.add(w['id'])
        return ended, looked

    def _helper_file(self, reader, ev, row, session_row):
        session_file = self._session_file(ev, session_row)
        return (ev.get('agent_file') or (row and row['data'].get('file'))
                or (reader.helper_file(session_file, ev['agent']) if session_file else None))

    def _helper_start(self, reader, ev):
        session_row = self.store.find_worker(ev['runtime'], ev['session'])
        path = self._helper_file(reader, ev, None, session_row)
        # The .meta.json may not be there yet at the start, or not be complete JSON yet (the runtime is writing it);
        # either way it is read again at the end.
        try:
            meta = self._read(reader.helper_meta, path) or {}
        except Incomplete:
            meta = {}
        data = {'started': now(), 'file': path, 'tool_call': meta.get('tool_call')}
        with self.store.transaction():
            session, _ = self._launcher(ev['runtime'], ev['session'], ev.get('for'))
            w = self._helper(ev, session)
            if w['ended_at']:
                # A helper's start that arrives after its end (each hook posts from its own process) leaves it
                # `done`, as `_turn_start` leaves an ended session.
                return 'helper started'
            self.store.update_worker(w['id'], state=RUNNING, ended=False,
                                     kind=self._kind(ev.get('agent_type') or meta.get('type')),
                                     data={k: v for k, v in data.items() if v is not None})
        return 'helper started'

    def _helper_end(self, reader, ev):
        session_row = self.store.find_worker(ev['runtime'], ev['session'])
        row = self.store.find_worker(ev['runtime'], ev['agent'])
        path = self._helper_file(reader, ev, row, session_row)
        last = ev['last_message'] if 'last_message' in ev else self._read(reader.last_message, path)
        brief = self._read(reader.brief, path) if not (row and row['brief']) else None
        meta = self._read(reader.helper_meta, path) or {}
        data = {'file': path, 'tool_call': meta.get('tool_call')}
        with self.store.transaction():
            session, _ = self._launcher(ev['runtime'], ev['session'], ev.get('for'))
            w = self._helper(ev, session)
            kind = self._kind(ev.get('agent_type') or meta.get('type'))
            if not ev.get('stop_hook_active') and self._to_hold(w, kind):
                # Held back: not done, its file not saved; its next end does both.
                data[HELD] = True
                # Its last message is kept already: an analyst whose block never reached its runtime ends for
                # real without another event, and its row is closed with its session.
                self.store.update_worker(w['id'], last_message=last, brief=brief, kind=kind,
                                         data={k: v for k, v in data.items() if v is not None})
                return {'text': HOLD_REMINDER if session['holds_id'] else HOLD_REMINDER_UNHELD, 'hold': True}
            self.store.update_worker(w['id'], state=DONE, ended=True, last_message=last, brief=brief, kind=kind,
                                     data={k: v for k, v in data.items() if v is not None})
        if path and os.path.lexists(path):
            self.saver.put(w['id'], ev['runtime'], path)
        return 'helper ended'

    def _to_hold(self, row, kind=None):
        """Whether a helper that ends now is held back: it is an analyst (`kind`, else its row's), it was not held
        before, and it recorded nothing (no event names it as actor). Inside the caller's transaction."""
        d = row['data'] if isinstance(row['data'], dict) else json.loads(row['data'])
        return ((kind or row['kind']) == ANALYST_KIND and not d.get(HELD)
                and not self.store.acted(row['id']))

    def _helper_hold(self, reader, ev):
        """A pi helper about to end asks whether it is held back. `session` and `file` are the helper's own; its
        row is found or added as a pi helper's call finds it (`caller`): by its file's shape and the session file
        that file names. It is not ended here: the look at its session's files ends it, as for every pi helper."""
        path = ev.get('file')
        if ev['runtime'] != READERS['pi'].name or not path:
            raise Refused('The %s event is a pi helper\'s and names its own file (--file <path>); nothing was kept.'
                          % HELPER_HOLD)
        parent_file = self._pi_read(reader.parent_of, path)
        if not parent_file:
            raise Refused('%s does not have the shape of a pi helper\'s file, so the tracking service cannot tell whose '
                          'helper it is; nothing was kept.' % path)
        row = self.store.find_session_by_file('pi', parent_file)
        parent_id = row['runtime_id'] if row else self._pi_read(reader.session_id, parent_file)
        meta = self._pi_read(reader.helper_meta, path) or {}
        with self.store.transaction():
            session, kind = self._launcher('pi', parent_id, ev.get('for'))
            if not row and not ev.get('for'):
                self.store.update_worker(session['id'], data={'file': parent_file})
            w, added = self.store.worker_for('pi', ev['session'], mode='subagent', kind=HELPER_KIND,
                                             name='pi helper %s' % ev['session'], parent_id=session['id'],
                                             scope_id=session['scope_id'])
            if added:
                data = {'started': now(), 'file': path, 'tool_call': meta.get('tool_call')}
                w = self.store.update_worker(w['id'], kind=self._kind(kind or meta.get('type')),
                                             data={k: v for k, v in data.items() if v is not None})
            if not self._to_hold(w):
                return {'text': 'not held', 'hold': False}
            self.store.update_worker(w['id'], data={HELD: True})
        return {'text': HOLD_REMINDER if session['holds_id'] else HOLD_REMINDER_UNHELD, 'hold': True}

    # -------------------------------------------------------------- the page's reads
    #
    # Each read takes its rows and its point inside one transaction, so that no change falls between the rows and
    # the point; what is built from them is built after the transaction, so the store's lock is held only for the
    # reading. A read moves nobody's "what others changed" mark. Each returns what the handler sends.

    def read_record(self):
        """`api/record`: every row of the seven tables (no bytes of figures or session records), `meta`, the point.
        Each session's row also says whether it can be opened in the project's terminal (`_openable`)."""
        s = self.store
        with s.transaction():
            tables = {t: s.table(t) for t in s.TABLES}
            meta = self._meta(make_point(s.latest_event(), s.latest_message()))
        out = {t: for_page(rows) for t, rows in tables.items()}
        self._openable(out['worker'])
        out['meta'] = meta
        return out

    def read_changes(self, since):
        """`api/changes?since=<point>`: what changed after a point, in the rows `read_record` gives.

        The events after it (every one), the current row of each piece they name and the links they made, the
        figures' entries of those pieces, the session records saved after it, every worker and vocabulary row
        (both change without an event, and are few; each session's row marked by `_openable`), `meta` and the new
        point.
        """
        m = POINT.fullmatch(since or '')
        s = self.store
        with s.transaction():
            latest_event, latest_message = s.latest_event(), s.latest_message()
            if not m or int(m.group(1)) > latest_event or int(m.group(2)) > latest_message:
                held = 'the point the last api/record or api/changes answer held'
                raise ReadRefused(400, 'since=%s is not a point this tracking service gave: ask with %s.' % (since, held)
                                  if since is not None else 'api/changes takes one since=<point>: %s.' % held)
            event_number, message_id = int(m.group(1)), int(m.group(2))
            tables = {'vocabulary': s.table('vocabulary'), 'work': s.work_touched_after(event_number),
                      'link': s.links_made_after(event_number), 'blob': s.blobs_touched_after(event_number),
                      'worker': s.table('worker'), 'message': s.messages_after(message_id),
                      'event': s.events_after(event_number)}
            meta = self._meta(make_point(latest_event, latest_message))
        out = {t: for_page(rows) for t, rows in tables.items()}
        self._openable(out['worker'])
        out['meta'] = meta
        return out

    def _openable(self, workers):
        """Mark each session among `workers` (rows as the page reads them; every session row is among them) with
        whether its Open session button can act (`can_open`) and, when not, the sentence why (`no_open`, else None).
        A session whose agent process runs (or whose newest continuation's does) can always be opened: whether it
        runs in the project's terminal is found at the press. Any other can when it can be resumed, else `no_open` is
        `_resume`'s sentence. Read after the transaction: it looks at processes and files, not at the record."""
        sessions = [w for w in workers if w['mode'] == 'session']
        for w in sessions:
            target, running = open_target(sessions, w)
            why = None if running else self._resume(target)[1]
            w['can_open'], w['no_open'] = why is None, why

    def _meta(self, point):
        """The user's worker id, the project's id, the service's time now and the point (inside the read); the read
        interface's version (`api`) and whether the project runs (`live`)."""
        # live: always true here, since this service runs only while its project does; only the read-only reader that
        # answers for a stopped project says false (the page then hides every button that would change the record).
        meta = {'researcher_id': self.store.user()['id'], 'project_id': self.store.project(), 'now': now(),
                'point': point, 'api': READ_API_VERSION, 'live': True}
        state = self._import_state()
        if state is not None:
            meta['import'] = state      # only while an import is not finished
        return meta

    def _import_state(self):
        return self.importer.status()

    def read_figure(self, digest):
        """`api/figure/<hash>`: (media type, the figure's bytes)."""
        found = self.store.figure(digest) if FIGURE_HASH.fullmatch(digest) else None
        if found is None:
            raise ReadRefused(404, 'There is no figure %r in this record.' % digest)
        packing, content, media = found
        if packing == 'zlib':
            content = zlib.decompress(content)
        elif packing != 'none':
            raise ValueError('a figure packed as %r' % packing)
        return (media if isinstance(media, str) and MEDIA_TYPE.fullmatch(media) else 'application/octet-stream'), content

    def read_session(self, worker_id):
        """`api/session/<worker id>`: one session's or helper's record, parsed for showing by its runtime's reader.

        The answer: the worker's row; the command that resumes it (`resume`), or, for a session that cannot be
        resumed, the sentence why (`no_resume`; a helper has neither); a session's row marked by `_openable`; the
        entries in order; and, when the record cannot be read, the sentence why (`unread`). It is read from the
        runtime's own file while the worker is not `done` or its latest record was not saved after its end, from that
        saved record otherwise; a session the import recorded from a chat, and its helpers, are read from the chat the
        import kept; any other session the import recorded has no record, and `unread` says it was imported. The
        row, its helpers and the saved record's bytes are read in one transaction; unpacking and parsing come after it.
        """
        s = self.store
        with s.transaction():
            w = s.worker(worker_id)
            if w is None or w['mode'] not in ('session', 'subagent'):
                raise ReadRefused(404, 'There is no session or helper %r in this record.' % worker_id)
            helpers = s.helpers_of(worker_id) if w['mode'] == 'session' else []
            sessions = [r for r in s.table('worker') if r['mode'] == 'session' and r['id'] != worker_id]
            saved = s.last_saved(worker_id)
            from_file = w['state'] != DONE or saved is None or saved < (w['ended_at'] or '')
            record = None if from_file else s.latest_record(worker_id)
        w = for_page([w])[0]
        if w['data'].get('imported') is not None and record is None:
            resume, no_resume = self._resume(w)
            self._openable(for_page(sessions) + [w])
            return {'worker': w, 'resume': resume, 'no_resume': no_resume, 'entries': [],
                    'unread': IMPORTED_SESSION % w['data']['imported']}
        reader, path = READERS[w['runtime']], w['data'].get('file')
        places = [{'worker': h['id'], 'name': h['name'], 'tool_call': h['data'].get('tool_call')} for h in helpers]
        answer = {'worker': w, 'resume': None, 'no_resume': None, 'entries': [], 'unread': None}
        if w['mode'] == 'session':
            answer['resume'], answer['no_resume'] = self._resume(w)
            self._openable(for_page(sessions) + [w])
        if record is not None:
            packing, content = record
            if packing == 'zlib':
                content = zlib.decompress(content)
            elif packing != 'none':
                raise ValueError('a session record packed as %r' % packing)
            answer['entries'] = reader.entries(io.BytesIO(content), places)
        else:
            answer['entries'], answer['unread'] = self._from_file(reader, path, places)
        return answer

    def _from_file(self, reader, path, places):
        """(the entries, the sentence why there are none or None) of a record that was not saved after its end, read
        from the runtime's own file."""
        if not path:
            return [], 'The runtime has not named a file for this record yet, and none was saved.'
        try:
            with open_regular(path) as f:
                return reader.entries(f, places), None
        except FileNotFoundError:
            return [], ('The runtime\'s file of this record (%s) is not there, and no record of it was saved after its '
                        'end.' % path)
        except Unreadable as e:
            return [], e.sentence

    def _resume(self, w):
        """(the command that resumes a session, None) or (None, the sentence why there is none)."""
        if w['data'].get('imported') is not None:
            return None, (IMPORTED_CHAT if w['data'].get('source_id') is not None else IMPORTED_SESSION) \
                % w['data']['imported']
        path, folder = w['data'].get('file'), w['data'].get('cwd')
        if not path or not os.path.lexists(path):
            return None, NO_RESUME_FILE
        if not folder:
            return None, NO_RESUME_FOLDER
        return RESUME[w['runtime']] % (shlex.quote(folder), shlex.quote(w['runtime_id'])), None

    # -------------------------------------------------------------- the look at the service's start

    def look(self):
        """Bring the rows of sessions and helpers up to date with what happened while the service was not running.

        A session whose recorded process still runs (the same pid with the same start time) is left as it is, and
        so are its helpers. Every other session or helper that is not `done` is marked `done`: it ended without
        saying so. Then every `done` row whose file is there and whose latest record was not saved after its end
        (none was, or a save was dropped when the service ended) has its file queued for saving.
        """
        s = self.store
        alive = set()
        for w in s.tracked_workers():          # sessions first
            if w['state'] != DONE:
                if w['mode'] == 'session':
                    pid, started = w['data'].get('pid'), w['data'].get('pid_start')
                    if isinstance(pid, int) and started is not None and process_start(pid) == started:
                        alive.add(w['id'])
                        continue
                elif w['parent_id'] in alive:
                    continue
                w = s.update_worker(w['id'], state=DONE, ended=True)
                w['data'] = json.loads(w['data'])
            path, saved = w['data'].get('file'), s.last_saved(w['id'])
            if path and os.path.lexists(path) and (saved is None or saved < (w['ended_at'] or '')):
                self.saver.put(w['id'], w['runtime'], path)
        self.checker.look()
        self.editor.look()


# ------------------------------------------------------------------ the read-only reader of a stopped project's record
#
# A stopped project's record is read by a reader of its own (`--reader`): the same image as the shared viewer, with
# no network, started by RS's host for that project. The host walks to the project's record without following a
# link and streams its two files into the reader (`--reader-load`); the reader keeps them in its own memory-backed
# folder and serves the page's reads of that copy through a socket file in its own folder of a volume, which only
# the web UI mounts whole. It reads the record and nothing else: no session's file, no check's folder, no process.

READER_STOPPED = 'This project is stopped: start it to act on its record.'
READER_NOT_SAVED = "This session's chat is not in the record while the project is stopped."
READER_NO_OPEN = 'This project is stopped: start it to open or resume this session.'
READER_LOADING = 'The record is being read; ask again in a moment.'
READER_INCOMING = 'incoming'        # the copy's folder while its files arrive and are checked
READER_RECORD = 'record'            # the same folder once the copy is complete and was read
READER_REFUSED = 'refused'          # the sentence why the copy is not read, when it is not
RECORD_FILES = ('track.sqlite', 'track.sqlite-wal')     # the copy: the record and its write-ahead log, when it had one
READER_LOAD_TROUBLE = 'The copy of the record did not arrive as RS sends it, so it was not kept.'
READER_LOAD_FAILED = 'The reader hit an error of its own while it read the copy of the record, so it was not kept.'
# The reader's socket answers anyone who can reach its file. Only two can: the reader, whose folder of the volume
# it is, and the web UI, which mounts the whole volume read-only and runs as the operator's uid, a uid the reader
# cannot know. So the socket is open to every uid (a socket file's write bit is what connecting needs), and what
# keeps others out is that no other container mounts the volume.
READER_SOCKET_MODE = 0o666


class ReaderService(Service):
    """The read code of `Service` over a copy of a stopped project's record (`store.ReadCopy`), without its side
    effects: no saver, checker or wake folder, no look at the start; no session can be opened or resumed; a chat only
    from the records saved in the record; `live` false; every call answered "stopped" (`Handler.do_POST`)."""

    def __init__(self, store):
        self.store = store

    def _openable(self, workers):
        for w in workers:
            if w['mode'] == 'session':
                w['can_open'], w['no_open'] = False, READER_NO_OPEN

    def _resume(self, w):
        return None, READER_NO_OPEN

    def _from_file(self, reader, path, places):
        return [], READER_NOT_SAVED       # the runtime's file is never opened: its name is the record's, not RS's

    def _meta(self, point):
        return dict(super()._meta(point), live=False)

    def _import_state(self):
        return None         # a stopped project's copy holds no import folder


def _write_new(path, text):
    """`text` into a new file at `path`, whole: written under a temporary name and renamed."""
    part = path.with_name('.' + path.name + '.part')
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with open(fd, 'w') as f:
        f.write(text)
    os.rename(part, path)


def reader_load(folder, limit, stream):
    """`--reader-load`: read the record's copy from `stream` (a tar stream, as RS's host sends it) into `folder`,
    the reader's memory-backed folder: the two files of `RECORD_FILES` (the first one required), regular files only,
    together at most `limit` bytes, and nothing else. The files go into `incoming/`, are read as a record there and,
    when that read succeeds, the folder is renamed `record/`; when the record is refused, the sentence why goes into
    `refused` and is printed. Returns the exit code: EXIT_DONE, EXIT_REFUSED (the record refused: the reader answers
    that sentence) or EXIT_FAILED (the stream was not RS's, a load ran here already, or the check of the copy failed with an error of
    its own: nothing kept, no `refused` file)."""
    folder = Path(folder)
    incoming = folder / READER_INCOMING
    try:
        os.mkdir(incoming, 0o700)
    except FileExistsError:
        print('A copy of the record was loaded into this reader already.', file=sys.stderr)
        return EXIT_FAILED
    seen, total = [], 0
    try:
        with tarfile.open(fileobj=stream, mode='r|') as tf:
            for m in tf:
                total += m.size
                if m.name not in RECORD_FILES or m.name in seen or not m.isreg() or total > limit:
                    print(READER_LOAD_TROUBLE, file=sys.stderr)
                    return EXIT_FAILED
                seen.append(m.name)
                fd = os.open(incoming / m.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with open(fd, 'wb') as out:
                    shutil.copyfileobj(tf.extractfile(m), out)
    except (tarfile.TarError, OSError):
        print(READER_LOAD_TROUBLE, file=sys.stderr)
        return EXIT_FAILED
    if RECORD_FILES[0] not in seen:
        print(READER_LOAD_TROUBLE, file=sys.stderr)
        return EXIT_FAILED
    try:
        ReadCopy(incoming).close()
    except Refused as e:
        _write_new(folder / READER_REFUSED, e.sentence)
        print(e.sentence)
        return EXIT_REFUSED
    except Exception:
        # Not a refusal of the record: nothing is kept and no `refused` file is written, so the reader's state stays
        # "loading" and RS's host ends it. The traceback is for whoever runs this by hand: RS's host never relays it.
        traceback.print_exc()
        print(READER_LOAD_FAILED, file=sys.stderr)
        return EXIT_FAILED
    os.rename(incoming, folder / READER_RECORD)
    return EXIT_DONE


def reader_state(folder):
    """`--reader-state`: what the reader's copy is, as one JSON line: {"state": "loaded"}, {"state": "refused",
    "sentence": ...} or {"state": "loading"} (no copy yet, or one that did not arrive whole)."""
    folder = Path(folder)
    if (folder / READER_RECORD).is_dir():
        return {'state': 'loaded'}
    try:
        return {'state': 'refused', 'sentence': (folder / READER_REFUSED).read_text()}
    except FileNotFoundError:
        return {'state': 'loading'}


# What the service is started as (`main`): the project's own service, the shared viewer of the page's files, or the
# read-only reader of a stopped project's record.
SERVICE, PAGES, READER = 'service', 'pages', 'reader'
PAGES_NO_READ = ("The Research page's files are served here; its record is read from the project's own tracking "
                 'service.')


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.server.mode == PAGES or self.path not in (CALL_PATH, EVENT_PATH):
            return self._not_found()
        body = read_body(self.rfile, self.headers)      # before anything is decided or run
        if not self.server.begin_call():
            self.send_response(503)         # the service is ending: the call is not served
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        try:
            # An event counts as a call in progress: the service's end waits for its answer too. A reader serves no
            # call and no event, whoever sends it: its answer has the service's shape, so the page and the command
            # show its sentence as they show a refusal.
            if self.server.mode == READER:
                answer = _answer(EXIT_REFUSED, READER_STOPPED)
            else:
                answer = self.server.service.post(self.path, self.client_address[0], self.headers, body)
            out = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        finally:
            self.server.end_call()

    def _not_found(self):
        self.send_response(404)
        self.send_header('Content-Length', '0')
        self.end_headers()

    do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_found

    def do_GET(self):
        """The page's files and its reads. The path, without its query, is compared with the names the service
        knows; nothing of it is ever joined to a folder."""
        path, _, query = self.path.partition('?')
        if path.startswith(API_PREFIX):
            if self.server.mode == PAGES:
                return self._json(404, {'error': PAGES_NO_READ})
            return self._read(path[len(API_PREFIX):], query)
        f = self.server.web.get(INDEX if path == '/' else path[1:]) if path.startswith('/') else None
        try:
            body = f.read_bytes() if f is not None else None
        except OSError:
            body = None     # a file of the page removed, or made unreadable, after the start
        if body is None:
            return self._json(404, {'error': 'There is nothing at this address on the tracking service.'})
        self._send(200, body, WEB_TYPES[f.suffix], 'no-cache')

    def _read(self, address, query):
        try:
            service = self.server.reading()
        except ReadRefused as e:
            return self._json(e.status, {'error': e.sentence})
        if address == 'record':
            serve = service.read_record
        elif address == 'changes':
            since = urllib.parse.parse_qs(query, keep_blank_values=True).get('since', [])
            serve = lambda: service.read_changes(since[0] if len(since) == 1 else None)  # noqa: E731
        elif address.startswith('figure/'):
            serve = lambda: service.read_figure(address[len('figure/'):])  # noqa: E731
        elif address.startswith('session/'):
            serve = lambda: service.read_session(urllib.parse.unquote(address[len('session/'):]))  # noqa: E731
        else:
            return self._json(404, {'error': 'The tracking service has no read at this address.'})
        if not self.server.begin_call():
            # The service is ending: the read is not served (the same count as a call's).
            return self._json(503, {'error': 'The tracking service is ending; ask again in a moment.'})
        try:
            try:
                answer = serve()
            except ReadRefused as e:
                return self._json(e.status, {'error': e.sentence})
            except Exception:
                traceback.print_exc()
                return self._json(500, {'error': 'The tracking service hit an error of its own while reading the record.'})
            # Built and written here, after the read's transaction ended: no call waits while it is encoded or sent.
            if isinstance(answer, tuple):           # a figure: its media type and its bytes
                media, content = answer
                # A figure is a file an agent supplied: it is shown, never run.
                self._send(200, content, media, 'no-store', (('Content-Security-Policy', 'sandbox'),))
            else:
                self._json(200, answer)
        finally:
            self.server.end_call()

    def _json(self, status, obj):
        self._send(status, json.dumps(obj, separators=(',', ':')).encode(), 'application/json', 'no-store')

    def _send(self, status, body, media, cache, extra=()):
        """One answer of a GET: the page's files are sent `no-cache`, the reads `no-store`; never a CORS header."""
        self.send_response(status)
        self.send_header('Content-Type', media)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_request(self, code='-', size='-'):
        pass        # one line per call would bury the errors in the log

    def address_string(self):
        return self.client_address[0] if self.client_address else 'the socket'   # a socket file's peer has no address


class _Server(ThreadingHTTPServer):
    # A connection that is open and silent must not hold up the end, so the handler threads are not waited for;
    # `finish_calls` waits for the calls in progress instead.
    daemon_threads = True
    # How many connections may wait to be accepted. The standard library's default (5) resets callers that
    # arrive together (agents and their helpers calling at once); the system's own maximum bounds it instead.
    request_queue_size = socket.SOMAXCONN

    def __init__(self, *args, mode=SERVICE, copy=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._calls = threading.Condition()
        self._in_progress = 0           # calls whose body was read and whose answer is not written yet
        self._ending = False
        self.mode = mode
        # the page's files, read once: {name: path}; a reader serves none (the viewer does)
        self.web = {} if mode == READER else web_files()
        self.service = None             # the project's service (set by `main`), or a reader's once its copy is read
        self._copy = copy               # a reader's memory-backed folder (`reader_load` fills it)
        self._refused = None            # a reader's sentence why its copy is not read
        self._loading = threading.Lock()

    def reading(self):
        """The service that answers a read. A reader's is made at the first read after its copy is complete, from the
        copy (`ReadCopy`); until then the read is answered "being read" (503), and a copy that is refused is answered
        with the sentence why (422), at every read."""
        if self.service is not None or self.mode != READER:
            return self.service
        with self._loading:
            if self.service is None and self._refused is None:
                state = reader_state(self._copy)
                if state['state'] == 'loading':
                    raise ReadRefused(503, READER_LOADING)
                if state['state'] == 'refused':
                    self._refused = state['sentence']
                else:
                    try:
                        self.service = ReaderService(ReadCopy(Path(self._copy) / READER_RECORD))
                    except Refused as e:
                        self._refused = e.sentence
            if self._refused is not None:
                raise ReadRefused(422, self._refused)
            return self.service

    def begin_call(self):
        """Count a call whose body was read as in progress; False when the end has begun (it is not served)."""
        with self._calls:
            if self._ending:
                return False
            self._in_progress += 1
            return True

    def end_call(self):
        """The call's answer is written."""
        with self._calls:
            self._in_progress -= 1
            self._calls.notify_all()

    def finish_calls(self):
        """Serve no further call, and wait until every call in progress has written its answer."""
        with self._calls:
            self._ending = True
            self._calls.wait_for(lambda: self._in_progress == 0)


class _SocketServer(_Server):
    """The reader's server: the same, on a socket file (it has no network)."""
    address_family = socket.AF_UNIX

    def server_bind(self):
        # The file a reader that ended before left behind is its own: removed by its name, then bound again.
        try:
            os.unlink(self.server_address)
        except FileNotFoundError:
            pass
        self.socket.bind(self.server_address)
        os.chmod(self.server_address, READER_SOCKET_MODE)
        self.server_name, self.server_port = 'reader', 0


def _serve(server, stop):
    """Serve until SIGTERM (or `stop` set); then answer the calls in progress and close."""
    signal.signal(signal.SIGTERM, lambda signum, frame: stop.set())
    serving = threading.Thread(target=server.serve_forever)
    serving.start()
    where = server.server_address
    print('%s listening on %s' % ({SERVICE: 'tracking service', PAGES: "the Research page's files",
                                   READER: 'record reader'}[server.mode],
                                  where if isinstance(where, str) else '%s:%d' % where[:2]), flush=True)
    stop.wait()
    server.shutdown()           # no new connections
    serving.join()
    server.finish_calls()       # waits for the calls in progress; a call that arrives later is answered 503
    server.server_close()


def main(argv=None):
    p = argparse.ArgumentParser(description='The research tracking service.')
    p.add_argument('--data-dir', default=DATA_DIR, help='the folder of the database (default: %(default)s); a '
                                                       "reader's: the memory-backed folder its copy is loaded into")
    p.add_argument('--host', default=HOST, help='the address to listen on (default: %(default)s)')
    p.add_argument('--port', type=int, default=PORT, help='the port to listen on; 0 picks a free one (default: %(default)s)')
    p.add_argument('--record', default=RECORD, help="the project's record, read for its planner switch at each call "
                                                    'that depends on it (default: %(default)s)')
    p.add_argument('--workspace', default=WORKSPACE, help="the workspace's top folder, where a finding's checks run "
                                                          '(default: %(default)s)')
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--pages', action='store_true', help="serve only the Research page's files, for every project "
                                                           '(the shared viewer): no record, no read, no call')
    mode.add_argument('--reader', action='store_true', help="serve the reads of a stopped project's record from the "
                                                            'copy loaded into --data-dir, on the socket file --socket; '
                                                            'no page file, no call')
    mode.add_argument('--reader-load', action='store_true', help="load the record's copy, a tar stream on standard "
                                                                 'input, into a reader\'s --data-dir (at most '
                                                                 '--max-bytes), and check it')
    mode.add_argument('--reader-state', action='store_true', help="print what a reader's copy in --data-dir is")
    mode.add_argument('--import-check', metavar='ROOT', help="read a researcher project's workspace at ROOT as the import "
                                                             'reads it, and import it into a throwaway record, as a '
                                                             'dry run: one JSON line says whether it can be imported')
    mode.add_argument('--chats-check', choices=tuple(chats.ARCHIVES), help="read an archive of a researcher project's "
                                                                          'chats of this runtime on standard input, as '
                                                                          'the import reads it: one JSON line says '
                                                                          'whether it can be read and how many chats '
                                                                          'it holds')
    p.add_argument('--source-name', help="the researcher project's name, for --import-check (default: ROOT's name)")
    p.add_argument('--socket', help='the socket file a reader listens on')
    p.add_argument('--max-bytes', type=int, help="the most bytes a reader's copy may hold, its two files together")
    a = p.parse_args(argv)
    # Absolute once, before any path is derived from it: a check's run starts in another folder.
    a.data_dir = os.path.abspath(a.data_dir)
    if a.reader_load:
        if a.max_bytes is None:
            p.error('--reader-load takes --max-bytes')
        return reader_load(a.data_dir, a.max_bytes, sys.stdin.buffer)
    if a.reader_state:
        print(json.dumps(reader_state(a.data_dir)))
        return EXIT_DONE
    if a.import_check:
        root = os.path.abspath(a.import_check)
        out = import_check(root, a.source_name or os.path.basename(root))
        print(json.dumps(out, sort_keys=True))
        return EXIT_DONE if out['ok'] else EXIT_REFUSED
    if a.chats_check:
        out = chats_check(a.chats_check, sys.stdin.buffer)
        print(json.dumps(out, sort_keys=True))
        return EXIT_DONE if out['ok'] else EXIT_REFUSED
    if a.pages:
        _serve(_Server((a.host, a.port), _Handler, mode=PAGES), threading.Event())
        return EXIT_DONE
    if a.reader:
        if not a.socket:
            p.error('--reader takes --socket')
        server = _SocketServer(a.socket, _Handler, mode=READER, copy=a.data_dir)
        try:
            _serve(server, threading.Event())
        finally:
            if server.service is not None:
                server.service.store.close()
        return EXIT_DONE
    try:
        store = Store(a.data_dir)
    except Refused as e:
        print(e.sentence, file=sys.stderr)
        return EXIT_REFUSED
    try:
        server = _Server((a.host, a.port), _Handler)
        stop = threading.Event()
        server.service = Service(store, restart=stop.set, record=a.record, workspace=a.workspace)
        server.service.importer.import_request()    # before the first call: an import RS's host asked for,
        server.service.importer.settle()            # then its script while decisions wait, or its files removed
        server.service.look()       # before the first call: what ended while the service was not running
        _serve(server, stop)
        server.service.saver.stop()     # finishes the save in progress; the look saves the others at the next start
        server.service.checker.stop()   # records nothing more; a running check keeps running, the next start looks
        server.service.editor.stop()    # the same for the editor's runs
    finally:
        store.close()
    return EXIT_DONE

if __name__ == '__main__':
    sys.exit(main())
