"""A researcher project's research, read for the import into this lab project's record: the parser and the mapping.

A researcher project keeps its research as files its memory tool writes (container/researcher/rs-memory): the
memory folder `memory/` (its front page, its journal, its claims F, Q, R and D in staged/, record/ and struck/, the
checks of its findings, its earned skills), the logbook `logbook/`, and with the planner on the work packages
`packages/<name>/` (each with its charter, its status file and a memory and a logbook of its own). This file reads
them strictly, as that tool writes them: any file it cannot read the way the tool writes it is an error that names the
file, never skipped; a link, or a file that is neither a regular file nor a folder, in any folder it reads is an error
too (the import follows no link). The folders it does not import (old front pages, runs, sessions, jobs, the
generated pages) are not read.

What it reads is mapped onto the lab record's own types as a bundle of plans (`Bundle`): one plan per piece to record
(its type, kind, name, data, date and the dated changes that follow, oldest first), the links between pieces, the
flags, the earned skills to copy and what each kind counts, and the researcher's sessions, with the session each dated
write is credited to (`Bundle.session_of`). The sessions come from the chats of the old sessions when the import has
them (chats.py: an entry is the chat's whose command wrote it), and from each memory's dated entries for what no chat
holds (`Mapper.sessions`). Nothing here touches the
record: the service writes the plans (service.py, `write_plan`), each change with the date the researcher's files
give it. An entry the mapping cannot place by itself is flagged and held: a finding or a fact with no question (the
lab's every finding answers one), an evidence file found nowhere. Every sentence here names a file by its path under
the folder read, in plain words, because it reaches the browser.

Python standard library only.
"""
import json
import mimetypes
import os
import re
import stat
from datetime import datetime
from pathlib import Path

import checks
from chats import whole_seconds

# ------------------------------------------------------------------ the researcher's files (rs-memory's names)

MEMORY, LOGBOOK, PACKAGES, RESULTS, EVIDENCE = 'memory', 'logbook', 'packages', 'results', 'evidence'
FRONT, JOURNAL, CHECKS, SKILLS, SKILLS_LOG = 'front.md', 'journal', 'checks', 'skills', 'skills.log'
CLAIM_DIRS = ('staged', 'record', 'struck')
CHARTER_FILE, PACKAGE_STATUS = 'charter.md', 'package.json'
SKILL_STATES, SKILL_MD = ('candidates', 'active'), 'SKILL.md'
# The workspace a researcher project's memory tool ran in: an evidence path it recorded under it is found at the same
# place under the folder read (the lab project's workspace, where the import put the researcher project's files).
SOURCE_WORKSPACE = '/workspace'

CLAIM_FILE = re.compile(r'([FQRD]-[1-9][0-9]*)\.md\Z')
JOURNAL_FILE = re.compile(r'(J-[1-9][0-9]*)\.md\Z')
CHECK_NUMBER = re.compile(r'[1-9][0-9]*\Z')
LOGBOOK_FILE = re.compile(r'([0-9]{4}-[0-9]{2}-[0-9]{2})-[a-z0-9]+(-[a-z0-9]+)*\.md\Z')
PACKAGE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]*\Z')
SKILL_NAME = re.compile(r'earned-[a-z0-9]+(-[a-z0-9]+)*\Z')
SKILL_NAME_MAX = 64
SKILL_FILE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*\Z')
SKILL_HEAD = re.compile(r'---\nname: (.*)\ndescription: (.*)\n---\n\n')
SKILL_EVENTS = ('proposed', 'used-ok', 'used-failed', 'promoted', 'retired')
SKILL_JOURNAL_ID = re.compile(r'J-[1-9][0-9]*\Z')
STAMP = '%Y-%m-%dT%H:%M:%SZ'            # the researcher's times (UTC, to the second)
LAB_STAMP = '%Y-%m-%dT%H:%M:%S.%fZ'     # the record's (store.py)
SHA = re.compile(r'[0-9a-f]{64}\Z')

SEPARATOR = ' — '                   # between an entry's id and its headline on its first line
KINDS = {'F': 'finding', 'Q': 'question', 'R': 'retraction', 'D': 'fact'}
RELATIONS = ('supersedes', 'contradicts', 'withdraws', 'depends-on', 'answers')
# The fields of a claim as it is staged (in rs-memory's order), and those its accept adds.
STAGED_FIELDS = ('kind', 'title', 'scope', 'hedge', 'staged', 'session', 'amended', 'evidence', 'rerun', 'no-rerun',
                 'checks') + RELATIONS + ('topic',)
ACCEPT_FIELDS = ('accepted', 'referee', 'rerun-check', 'unchecked', 'objection')
REPEATED = frozenset(('evidence', 'topic', 'referee', 'objection', 'compare') + RELATIONS)
NO_HEDGE = '(none stated)'
EARLIER = '## Earlier version, amended '
INDENT = '    '

NOTE_KINDS = ('did', 'dead-end', 'decision', 'surprise', 'correction')
JOURNAL_KINDS = NOTE_KINDS + ('checkpoint', 'accept', 'strike', 'logbook', 'skill', 'consolidation', 'session-end',
                              'charter', 'package')
JOURNAL_FIELDS = ('kind', 'session', 'time')
SESSION_END = 'session-end'         # the journal entry rs-memory writes at a session's end when the memory changed
# The ids rs-memory prints when it writes (a note: "J-31 journalled (did).", a claim: "F-1 staged. ...", an accept:
# "Accepted into the record: F-1 D-2 (J-40)."): an id as a whole word of a call's output.
WRITTEN_ID = r'(?<![A-Za-z0-9-])%s(?![0-9])'
# The memory tool's commands that start a check of a claim, and wait until it ends: `rs-memory rerun <id>`,
# `rs-memory referee <id>`, `rs-memory check <id> ...`.
CHECK_COMMAND = re.compile(r'(?<![\w./-])rs-memory\s+(?:rerun|referee|check)(?![\w-])')
# The runtimes a session's label names: rs-memory's label is "<agent> <pi's session id>", the id empty for Claude Code,
# the agent "unknown" when it could not tell.
RUNTIMES = ('claude', 'pi')
LOGBOOK_FIELDS = ('entry', 'covers')
FRONT_PAGE_DONE = re.compile(r'consolidated through J-[1-9][0-9]* into front page ([0-9]+)\Z')

CHECK_FIELDS = ('kind', 'started', 'command', 'claim-sha256', 'evidence', 'agent', 'model-flags', 'accepted-sha256',
                'rerun-check')
VERDICT_FIELDS = ('kind', 'verdict', 'narrower', 'failed', 'agent', 'asked', 'model', 'cost-usd', 'usage', 'started',
                  'ended', 'claim-sha256', 'evidence', 'accepted-sha256', 'rerun-check', 'snapshot', 'output', 'log')
RERUN_FIELDS = ('kind', 'command', 'exit', 'started', 'ended', 'out', 'log', 'claim-sha256', 'evidence', 'compare')
CHECK_RECORDS = {'referee': ('verdict.md', 'referee', VERDICT_FIELDS), 'rerun': ('rerun.md', 're-run', RERUN_FIELDS)}
VERDICTS = ('supported', 'overreaches', 'unsupported')
NO_VERDICT = 'none'
NARROWER_MARK = 'Narrower claim:'
RERUN_LOG = 'rerun.log'        # a re-run's log in its check's folder: its command's output

FRONT_TITLE = '# Front page'
FRONT_MARK = re.compile(r'<!-- rs-memory page=([0-9]+) next=([0-9]+) -->\Z')
FRONT_PARTS = {'Line of inquiry': 'L', 'Beliefs': 'B', 'In flight': 'I', 'Open threads': 'T'}
FACTS_HEADING = 'What we know about the data'      # a view of the record, written at every write of the page
COMPANION_HEADING = 'Standing preferences'
FRONT_ITEM = re.compile(r'- \[([LBIT]-[1-9][0-9]*)\] (.*)\Z')

CHARTER_MARK = '<!-- rs-memory: a work package\'s charter, changed only by rs-memory package charter -->'
CHARTER_SECTIONS = ('Questions', 'Data', 'Out of scope')
PACKAGE_KEYS = ('name', 'state', 'created', 'changed', 'holder')
PACKAGE_STATES = ('open', 'done', 'closed')

LOGBOOK_SECTIONS = ('The question', 'Results', 'Open threads', 'Where to pick up')
LOGBOOK_DATE = re.compile(r'\*\*Date:\*\* ([0-9]{4}-[0-9]{2}-[0-9]{2}) · \*\*Journal:\*\* .+\Z')
FENCE = re.compile(r' {0,3}(`{3,}|~{3,})')
CODE_SPAN = re.compile(r'(`+).*?\1')
LINK_TARGET = re.compile(r'!?\[[^\]]*\]\(\s*<?([^)\s>]*)')
LINKED_ENTRY = re.compile(r'(?:\A|/)(?:results/([FD]-[1-9][0-9]*)/|staging/([FD]-[1-9][0-9]*)\.md\Z)')

# ------------------------------------------------------------------ the words of the lab record the mapping uses

FACT_TAG = 'fact about the data'
NOTE_BELIEF, NOTE_IN_FLIGHT, NOTE_NO_RERUN, NOTE_RETRACTION = 'belief', 'in flight', 'no re-run', 'retraction'
NOTE_LINE_OF_INQUIRY, NOTE_OPEN_THREAD = 'line of inquiry', 'open thread'
# The kind of note each part of the front page becomes, by its items' letter (FRONT_PARTS).
FRONT_NOTE_KINDS = {'L': NOTE_LINE_OF_INQUIRY, 'B': NOTE_BELIEF, 'I': NOTE_IN_FLIGHT, 'T': NOTE_OPEN_THREAD}
FLAG_NO_QUESTION, FLAG_MISSING_EVIDENCE = 'no-question', 'missing-evidence'
# The journal entries the session that works a memory writes itself: these alone (with its claims as they were staged)
# open and extend a session's stretch. The others are housekeeping: a consolidation (a run in the background), a
# charter or package entry (the planning session's, in a package's journal) and a logbook entry (written by the
# session, often after its end mark) never open one.
OWN_KINDS = NOTE_KINDS + ('checkpoint', 'accept', 'strike', 'skill')
LOGBOOK_KIND = 'logbook'
# The changes that were the user's acts: an accept raises a finding, a strike (or an accepted retraction, or an
# accepted entry that supersedes it) withdraws one, and the same accepts and strikes close or drop a question. The
# researcher's agent runs accept and strike only on the user's word.
USER_OPS = ('major', 'withdraw', 'close', 'drop')


class Unimportable(Exception):
    """The folder cannot be imported: `errors`, each a sentence naming a file and what is wrong with it."""

    def __init__(self, errors):
        errors = list(dict.fromkeys(errors))
        super().__init__(' '.join(errors))
        self.errors = errors


def lab_time(stamp):
    """A researcher's time as the record writes its times, or None when it is not one."""
    try:
        return datetime.strptime(stamp, STAMP).strftime(LAB_STAMP)
    except (TypeError, ValueError):
        return None


def single_line(text):
    return ' '.join(str(text).split())


def _quote(text):
    return '“%s”' % single_line(text)

# ------------------------------------------------------------------ reading


class Entry:
    """An entry or a claim as its file has it: the headline of its first line, its fields (each a list of values, in
    order) and its body."""

    def __init__(self, headline, fields, body):
        self.headline, self.fields, self.body = headline, fields, body

    def one(self, key, default=None):
        v = self.fields.get(key)
        return v[0] if v else default


class Reader:
    """Reads one researcher workspace (`root`) strictly; collects every error it finds as a sentence."""

    def __init__(self, root):
        self.root = Path(root)
        self.errors = []

    def err(self, path, what):
        rel = self.rel(path)
        self.errors.append('%s: %s' % (rel, what) if rel else what)

    def rel(self, path):
        try:
            return Path(path).relative_to(self.root).as_posix() if Path(path) != self.root else ''
        except ValueError:
            return str(path)

    def kind(self, path):
        """'file', 'dir', None (nothing there); a link or another kind of file is an error, and gives 'bad'."""
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return None
        except OSError as e:
            self.err(path, 'it cannot be read (%s).' % e.strerror)
            return 'bad'
        if stat.S_ISLNK(st.st_mode):
            self.err(path, 'it is a link, and the import follows no link.')
            return 'bad'
        if stat.S_ISDIR(st.st_mode):
            return 'dir'
        if stat.S_ISREG(st.st_mode):
            return 'file'
        self.err(path, 'it is neither a regular file nor a folder.')
        return 'bad'

    def listing(self, folder):
        """{name: 'file' | 'dir'} of a folder the import reads; every entry that is a link or another kind of file is
        an error (and left out)."""
        try:
            names = sorted(os.listdir(folder))
        except OSError as e:
            self.err(folder, 'the folder cannot be read (%s).' % e.strerror)
            return {}
        out = {}
        for n in names:
            k = self.kind(Path(folder) / n)
            if k in ('file', 'dir'):
                out[n] = k
        return out

    def text(self, path):
        """The text of a regular file, or None (with the error) when it cannot be read as UTF-8 text."""
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as e:
            self.err(path, 'it cannot be opened (%s).' % e.strerror)
            return None
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                self.err(path, 'it is not a regular file.')
                return None
            with open(fd, 'rb', closefd=False) as f:
                raw = f.read()
        except OSError as e:
            self.err(path, 'it cannot be read (%s).' % e.strerror)
            return None
        finally:
            os.close(fd)
        try:
            return raw.decode('utf-8')
        except UnicodeDecodeError:
            self.err(path, 'it is not UTF-8 text.')
            return None

    def entry(self, path, text, ident, allowed, where=None):
        """An entry's first line, fields and body, read as rs-memory's reader reads them (`parse_entry`), but strictly:
        a first line `# <ident> — <headline>`, then `name: value` lines of the allowed names (a name given once
        unless it repeats), then a blank line and the body. None (with the error) when it is off that grammar."""
        where = where or ''
        lines = text.split('\n')
        head = lines[0][2:] if lines[0].startswith('# ') else None
        got, sep, headline = (head or '').partition(SEPARATOR)
        if head is None or not sep or got.strip() != ident:
            self.err(path, '%sits first line is not “# %s — <headline>”.' % (where, ident))
            return None
        fields, i = {}, 1
        while i < len(lines) and lines[i].strip():
            k, sep, v = lines[i].partition(': ')
            if not sep or not k or k != k.strip():
                self.err(path, '%sits line %d is not a field (a name, a colon and a space, then the value).'
                         % (where, i + 1))
                return None
            if k not in allowed:
                self.err(path, '%sit has a field “%s”, which the researcher\'s memory does not write there.'
                         % (where, k))
                return None
            if k in fields and k not in REPEATED:
                self.err(path, '%sit has the field “%s” more than once.' % (where, k))
                return None
            fields.setdefault(k, []).append(v)
            i += 1
        return Entry(headline.strip(), fields, '\n'.join(lines[i + 1:]).strip())

    def stamp(self, path, entry, key, required=True, where=''):
        v = entry.one(key)
        if v is None:
            if required:
                self.err(path, '%sit has no “%s” field.' % (where, key))
            return None
        t = lab_time(v)
        if t is None:
            self.err(path, '%sits “%s” field is not a time as the researcher\'s memory writes it '
                           '(2026-01-31T12:00:00Z).' % (where, key))
        return t


class Claim:
    """A claim: its id, where it is (staged, record, struck), its file, its versions (oldest first: (date, Entry)),
    and the current version as `entry`."""

    def __init__(self, ident, status, path, entry, versions):
        self.id, self.status, self.path, self.entry, self.versions = ident, status, path, entry, versions
        self.prefix = ident[0]

    def relations(self, rel):
        return self.entry.fields.get(rel, [])


class Memory:
    """One memory folder: the project's (`package` None) or a package's, with what the import reads of it."""

    def __init__(self, package, folder):
        self.package = package            # None: the project's
        self.folder = folder              # the researcher's folder of this memory: the workspace or packages/<name>
        self.claims = {}                  # id -> Claim
        self.journal = {}                 # number -> (Entry, path)
        self.front = None                 # {'page': n, 'items': [(id, text)], 'path': path}
        self.checks = {}                  # claim id -> [check]
        self.skills = []                  # [(state, name, [(file name, path)])]
        self.skill_log = []               # [(time, event, name, detail)]
        self.logbook = []                 # [(path, title, date, sections, linked ids)]
        self.charter = None
        self.status = None


def _evidence(value):
    """(path, sha256) of an evidence field, or None when it is not `<absolute path> sha256=<hex>`."""
    path, sep, digest = value.rpartition(' sha256=')
    if not sep or not path.startswith('/') or not SHA.match(digest):
        return None
    return path, digest


def read_claim(r, path, ident, status):
    text = r.text(path)
    if text is None:
        return None
    allowed = STAGED_FIELDS + (ACCEPT_FIELDS if status == 'record' else ())
    e = r.entry(path, text, ident, allowed)
    if e is None:
        return None
    ok = check_claim_fields(r, path, ident, e, status, '')
    # The body: the earlier versions, oldest first (each "## Earlier version, amended <time>", a blank line, then
    # the old header indented by four spaces), then, on an entry accepted over an objection, the objection's text.
    blocks = e.body.split('\n\n') if e.body else []
    versions, i = [], 0
    while i < len(blocks) and blocks[i].startswith(EARLIER):
        stamp = lab_time(blocks[i][len(EARLIER):])
        old = blocks[i + 1] if i + 1 < len(blocks) else ''
        if '\n' in blocks[i] or stamp is None or not old or not all(l.startswith(INDENT) for l in old.split('\n')):
            r.err(path, 'its earlier version %d is not as the researcher\'s memory keeps one (a line “%s<time>”, '
                        'a blank line, then the old header indented by four spaces).' % (len(versions) + 1, EARLIER))
            return None
        where = 'its earlier version %d: ' % (len(versions) + 1)
        old_entry = r.entry(path, '\n'.join(l[len(INDENT):] for l in old.split('\n')), ident, STAGED_FIELDS, where)
        if old_entry is None or not check_claim_fields(r, path, ident, old_entry, 'staged', where):
            return None
        versions.append((stamp, old_entry))
        i += 2
    rest = '\n\n'.join(blocks[i:]).strip()
    if rest and not e.fields.get('objection'):
        r.err(path, 'it has text after its fields that is neither an earlier version nor a referee\'s objection.')
        return None
    if not ok:
        return None
    return Claim(ident, status, path, e, versions)


def check_claim_fields(r, path, ident, e, status, where):
    prefix, n = ident[0], len(r.errors)
    if e.one('kind') != KINDS[prefix]:
        r.err(path, '%sits kind is %s, and an entry %s is a %s.' % (where, _quote(e.one('kind') or 'missing'), ident,
                                                                    KINDS[prefix]))
    if not e.headline:
        r.err(path, '%sits first line has no statement.' % where)
    if 'title' in e.fields and not single_line(e.one('title')):
        r.err(path, '%sits title is empty.' % where)
    if prefix != 'R' and 'scope' not in e.fields:
        r.err(path, '%sit has no “scope” field.' % where)
    r.stamp(path, e, 'staged', where=where)
    if 'amended' in e.fields:
        r.stamp(path, e, 'amended', where=where)
    if status == 'record':
        r.stamp(path, e, 'accepted', where=where)
    for v in e.fields.get('evidence', []):
        if _evidence(v) is None:
            r.err(path, '%sits evidence %s is not “<the file\'s full path> sha256=<its hash>”.' % (where, _quote(v)))
    if prefix != 'F' and ('rerun' in e.fields or 'no-rerun' in e.fields):
        r.err(path, '%sonly a finding has a re-run command, and %s is a %s.' % (where, ident, KINDS[prefix]))
    if 'rerun' in e.fields and 'no-rerun' in e.fields:
        r.err(path, '%sit has both a re-run command and a reason it has none.' % where)
    if e.fields.get('checks', ['off']) != ['off']:
        r.err(path, '%sits “checks” field says %s; the researcher\'s memory writes only “off” there.'
              % (where, _quote(e.one('checks'))))
    if prefix != 'R' and e.fields.get('withdraws'):
        r.err(path, '%sonly a retraction withdraws, and %s is a %s.' % (where, ident, KINDS[prefix]))
    if prefix == 'R' and not e.fields.get('withdraws'):
        r.err(path, '%sa retraction names what it withdraws, and this one names nothing.' % where)
    return len(r.errors) == n


def read_journal(r, mem, folder):
    root = folder / JOURNAL
    k = r.kind(root)
    if k is None or k == 'bad':
        return
    if k != 'dir':
        return r.err(root, 'it is not a folder.')
    for month, mk in r.listing(root).items():
        if mk != 'dir':
            continue
        for name, fk in r.listing(root / month).items():
            m = JOURNAL_FILE.match(name)
            if not m or fk != 'file':
                if m:
                    r.err(root / month / name, 'it is not a regular file.')
                continue
            path = root / month / name
            text = r.text(path)
            if text is None:
                continue
            kind_line = re.search(r'^kind: (.*)$', text, re.M)
            extra = LOGBOOK_FIELDS if kind_line and kind_line.group(1) == 'logbook' else ()
            e = r.entry(path, text, m.group(1), JOURNAL_FIELDS + extra)
            if e is None:
                continue
            if e.one('kind') not in JOURNAL_KINDS:
                r.err(path, 'its kind %s is not a kind of the researcher\'s journal.' % _quote(e.one('kind') or 'missing'))
                continue
            if r.stamp(path, e, 'time') is None:
                continue
            number = int(m.group(1)[2:])
            if number in mem.journal:
                r.err(path, 'its id %s is the id of another journal entry too (%s).'
                      % (m.group(1), r.rel(mem.journal[number][1])))
                continue
            mem.journal[number] = (e, path)


def read_front(r, mem, folder):
    path = folder / FRONT
    k = r.kind(path)
    if k is None or k == 'bad':
        return
    if k != 'file':
        return r.err(path, 'it is not a regular file.')
    text = r.text(path)
    if text is None:
        return
    lines = text.split('\n')
    page, items, part, seen = None, [], None, {}
    for n, line in enumerate(lines, 1):
        if line.startswith('## '):
            heading = line[3:].strip()
            if heading == COMPANION_HEADING:
                raise Unimportable(['%s: it is a companion project\'s front page, and a companion project cannot be '
                                    'imported.' % r.rel(path)])
            if heading not in FRONT_PARTS and heading != FACTS_HEADING:
                return r.err(path, 'its line %d is a part the front page does not have (%s).' % (n, _quote(heading)))
            part = heading
            continue
        if part is None:
            m = FRONT_MARK.match(line)
            if m and page is None:
                page = int(m.group(1))
            elif line.strip() and not (n == 1 and line == FRONT_TITLE):
                return r.err(path, 'its line %d is not one of the front page\'s (its title, its number, a part).' % n)
            continue
        if part == FACTS_HEADING or not line.strip():
            continue        # the facts are a view of the record, imported from the record itself
        m = FRONT_ITEM.match(line)
        if not m or m.group(1)[0] != FRONT_PARTS[part] or not m.group(2).strip():
            return r.err(path, 'its line %d is not an item of %s (“- [%s-<n>] <text>”).'
                         % (n, _quote(part), FRONT_PARTS[part]))
        if m.group(1) in seen:
            return r.err(path, 'its item %s is on it twice (lines %d and %d).' % (m.group(1), seen[m.group(1)], n))
        seen[m.group(1)] = n
        items.append((m.group(1), m.group(2).strip()))
    if page is None:
        return r.err(path, 'it has no line with its number (“<!-- rs-memory page=<n> next=<n> -->”).')
    mem.front = {'page': page, 'items': items, 'path': path}


def read_checks(r, mem, folder):
    root = folder / CHECKS
    k = r.kind(root)
    if k is None or k == 'bad':
        return
    if k != 'dir':
        return r.err(root, 'it is not a folder.')
    for ident, ik in r.listing(root).items():
        if ik != 'dir':
            continue
        if not CLAIM_FILE.match(ident + '.md') or ident not in mem.claims:
            r.err(root / ident, 'it holds the checks of %s, and the memory has no entry %s.' % (ident, ident))
            continue
        if not ident.startswith('F-'):
            r.err(root / ident, 'it holds checks of %s, and only a finding has checks.' % ident)
            continue
        for n, nk in sorted(r.listing(root / ident).items(), key=lambda x: int(x[0]) if x[0].isdigit() else 0):
            if nk != 'dir' or not CHECK_NUMBER.match(n):
                continue
            c = read_check(r, root / ident / n, ident, n)
            if c is not None:
                mem.checks.setdefault(ident, []).append(c)


def read_check(r, folder, ident, n):
    """One check: {'kind': 'referee'|'rerun', 'started', 'ended', 'outcome', 'body', 'status'}; `outcome` None is a
    check with no result."""
    files = r.listing(folder)
    path = folder / 'check.md'
    if files.get('check.md') != 'file':
        r.err(folder, 'a check\'s folder holds its check.md, and this one does not.')
        return None
    text = r.text(path)
    info = text is not None and r.entry(path, text, '%s check %s' % (ident, n), CHECK_FIELDS)
    if not info:
        return None
    kind = info.one('kind')
    if kind not in CHECK_RECORDS or info.headline != kind:
        r.err(path, 'its kind %s is not a check the researcher\'s memory runs (rerun, referee).'
              % _quote(kind or 'missing'))
        return None
    started = r.stamp(path, info, 'started')
    if started is None:
        return None
    name, word, allowed = CHECK_RECORDS[kind]
    if name not in files:
        return {'kind': kind, 'started': started, 'ended': started, 'outcome': None, 'status': None,
                'body': 'It ended without a record in the researcher\'s memory.'}
    rpath = folder / name
    text = r.text(rpath)
    rec = text is not None and r.entry(rpath, text, '%s %s %s' % (ident, word, n), allowed)
    if not rec:
        return None
    if rec.one('kind') != kind:
        r.err(rpath, 'its kind %s is not %s.' % (_quote(rec.one('kind') or 'missing'), kind))
        return None
    ended = r.stamp(rpath, rec, 'ended')
    if ended is None:
        return None
    if kind == 'referee':
        verdict = rec.one('verdict')
        if verdict not in VERDICTS + (NO_VERDICT,) or rec.headline != (verdict if verdict in VERDICTS else 'no verdict'):
            r.err(rpath, 'its verdict %s is not one the researcher\'s referee gives (%s, or none).'
                  % (_quote(verdict or 'missing'), ', '.join(VERDICTS)))
            return None
        if verdict == NO_VERDICT:
            body = ('The referee gave no verdict: %s' % (rec.one('failed') or 'no reason was recorded')) + (
                '\n\n' + rec.body if rec.body else '')
            return {'kind': kind, 'started': started, 'ended': ended, 'outcome': None, 'status': None, 'body': body}
        narrower = rec.one('narrower') or ''
        if verdict == 'overreaches' and not narrower:
            r.err(rpath, 'its verdict is overreaches and it names no narrower claim.')
            return None
        findings = rec.body
        if findings.startswith(NARROWER_MARK):
            findings = findings.partition('\n\n')[2]
        # The text as a lab referee answers (checks.py parse_verdict reads it): the findings, the narrower claim,
        # then the verdict as the last line.
        body = '%s\n\n%sVERDICT: %s' % (findings.strip(), '%s %s\n\n' % (NARROWER_MARK, narrower) if narrower else '',
                                       verdict)
        return {'kind': kind, 'started': started, 'ended': ended, 'outcome': verdict, 'status': 0, 'body': body}
    code = rec.one('exit') or ''
    status = int(code) if code.isdigit() else None
    if rec.headline != 'exit %s' % code:
        r.err(rpath, 'its first line does not name its exit status.')
        return None
    lines = ['command: %s' % (rec.one('command') or ''), 'exit: %s' % code] + [
        'evidence %s' % c for c in rec.fields.get('compare', [])]
    tail = ''
    if files.get(RERUN_LOG) == 'file':
        log = r.text(folder / RERUN_LOG)
        if log is None:
            return None
        tail = log.encode('utf-8')[-checks.RERUN_TAIL_BYTES:].decode('utf-8', 'replace')
    body = '\n'.join(lines) + ('\n\n' + tail.strip() if tail.strip() else '')
    if status is None:
        return {'kind': kind, 'started': started, 'ended': ended, 'outcome': None, 'status': None,
                'body': 'Its command could not be started: %s' % code}
    return {'kind': kind, 'started': started, 'ended': ended, 'outcome': 'ran' if status == 0 else 'failed',
            'status': status, 'body': body}


def read_skills(r, mem, folder):
    root = folder / SKILLS
    k = r.kind(root)
    names = {}
    if k == 'dir':
        listing = r.listing(root)
        for state in SKILL_STATES:
            if state not in listing:
                continue
            if listing[state] != 'dir':
                r.err(root / state, 'it is not a folder.')
                continue
            for name, nk in r.listing(root / state).items():
                d = root / state / name
                if nk != 'dir' or not SKILL_NAME.match(name) or len(name) > SKILL_NAME_MAX:
                    r.err(d, 'it is not an earned skill\'s folder (a folder named earned-<name>).')
                    continue
                if name in names:
                    r.err(d, 'the skill %s is both a candidate and active.' % name)
                    continue
                names[name] = (state, d)
    elif k == 'file':
        r.err(root, 'it is not a folder.')
    log_path = folder / SKILLS_LOG
    lk = r.kind(log_path)
    listed = {}
    if lk == 'file':
        text = r.text(log_path)
        for n, line in enumerate((text or '').splitlines(), 1):
            if not line.strip():
                continue
            # rs-memory's line: "<time> <event> <name> <detail> <journal id>", the detail possibly empty.
            parts = line.split(' ', 3)
            rest, _sep, journal_id = (parts[3] if len(parts) == 4 else '').rpartition(' ')
            t, event, name = (parts + ['', '', ''])[:3]
            if len(parts) != 4 or not SKILL_JOURNAL_ID.match(journal_id) or lab_time(t) is None \
                    or event not in SKILL_EVENTS:
                r.err(log_path, 'its line %d is not a skill event as the researcher\'s memory logs one.' % n)
                continue
            if name not in names:
                r.err(log_path, 'its line %d names the skill %s, which is not in %s.' % (n, name, r.rel(root)))
                continue
            detail = rest.strip()
            if event == 'proposed':
                if not detail.startswith('files='):
                    r.err(log_path, 'its line %d proposes %s without its list of files.' % (n, name))
                    continue
                listed[name] = [f for f in detail[len('files='):].split(',') if f]
            mem.skill_log.append((lab_time(t), event, name, detail))
    elif lk == 'dir':
        r.err(log_path, 'it is not a regular file.')
    for name, (state, d) in sorted(names.items()):
        files = r.listing(d)
        want = listed.get(name)
        if want is None:
            r.err(d, 'its log %s never proposed it, so its files are not known.' % r.rel(log_path))
            continue
        if SKILL_MD not in want or any(not SKILL_FILE.match(f) for f in want):
            r.err(d, 'its log lists files a skill does not hold (%s).' % ', '.join(want))
            continue
        extra = sorted(f for f in files if f not in want)
        missing = [f for f in want if files.get(f) != 'file']
        if extra or missing:
            r.err(d, 'it does not hold exactly the files its log lists%s%s.'
                  % ('; it lacks %s' % ', '.join(missing) if missing else '',
                     '; it holds %s too' % ', '.join(extra) if extra else ''))
            continue
        text = r.text(d / SKILL_MD)
        m = SKILL_HEAD.match(text or '')
        description = None
        if m:
            try:
                description = json.loads(m.group(2))
            except ValueError:
                description = None
        if text is not None and (not m or m.group(1) != name or not isinstance(description, str)
                                 or not text.endswith('\n')):
            r.err(d / SKILL_MD, 'it does not start as an earned skill\'s instructions do (its name and its '
                                'description between two “---” lines).')
            continue
        mem.skills.append((state, name, [(f, d / f) for f in want]))


def charter_sections_ok(text):
    """Whether a charter has the sections a charter has, each once and none empty (rs-memory's charter_sections)."""
    parts, cur = {'': []}, ''
    for line in text.split('\n'):
        if line.startswith('## '):
            cur = line[3:].strip()
            if cur not in CHARTER_SECTIONS or cur in parts:
                return False
            parts[cur] = []
            continue
        parts[cur].append(line)
    return all(h in parts and '\n'.join(parts[h]).strip() for h in CHARTER_SECTIONS)


def read_logbook(r, mem, folder):
    root = folder / LOGBOOK
    k = r.kind(root)
    if k is None or k == 'bad':
        return
    if k != 'dir':
        return r.err(root, 'it is not a folder.')
    for name, fk in r.listing(root).items():
        if not LOGBOOK_FILE.match(name):
            continue
        path = root / name
        if fk != 'file':
            r.err(path, 'it is not a regular file.')
            continue
        text = r.text(path)
        if text is None:
            continue
        lines = text.split('\n')
        title = lines[0][2:].strip() if lines[0].startswith('# ') else ''
        m = LOGBOOK_DATE.match(lines[2]) if len(lines) > 3 else None
        if not title or lines[1] != '' or not m or lines[3] != '':
            r.err(path, 'it does not start as a logbook entry does (its title, a blank line, its date line, a blank '
                        'line).')
            continue
        # The sections as rs-memory's `parse_draft` finds them: headings outside fenced code; and the links, outside
        # fenced code and code spans, that point at an entry's page.
        body, heads, fence, linked = lines[4:], [], None, []
        for j, line in enumerate(body):
            f = FENCE.match(line)
            if fence is not None:
                if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence):
                    fence = None
                continue
            if f:
                fence = f.group(1)
                continue
            if line.startswith('## '):
                heads.append((line[3:].strip(), j))
            for target in LINK_TARGET.findall(CODE_SPAN.sub('', line)):
                lm = LINKED_ENTRY.search(target)
                if lm and (lm.group(1) or lm.group(2)) not in linked:
                    linked.append(lm.group(1) or lm.group(2))
        ends = [j for _h, j in heads[1:]] + [len(body)]
        sections = {h: '\n'.join(body[j + 1:end]).strip() for (h, j), end in zip(heads, ends)}
        if [h for h, _j in heads] != list(LOGBOOK_SECTIONS) or not all(sections.values()):
            r.err(path, 'its sections are not a logbook entry\'s (%s, in this order, none empty).'
                  % ', '.join('“## %s”' % s for s in LOGBOOK_SECTIONS))
            continue
        mem.logbook.append((path, title, m.group(1), sections, linked))


def read_memory(r, package, folder):
    """One memory folder and what lies beside it (its logbook, its results' frozen evidence)."""
    mem = Memory(package, folder)
    mdir = folder / MEMORY
    listing = r.listing(mdir)
    read_front(r, mem, mdir)
    for status in CLAIM_DIRS:
        if status not in listing:
            continue
        if listing[status] != 'dir':
            r.err(mdir / status, 'it is not a folder.')
            continue
        for name, fk in r.listing(mdir / status).items():
            m = CLAIM_FILE.match(name)
            if not m:
                continue
            if fk != 'file':
                r.err(mdir / status / name, 'it is not a regular file.')
                continue
            c = read_claim(r, mdir / status / name, m.group(1), status)
            if c is None:
                continue
            if c.id in mem.claims:
                r.err(c.path, 'its id %s is the id of another entry too (%s).' % (c.id, r.rel(mem.claims[c.id].path)))
                continue
            mem.claims[c.id] = c
    read_journal(r, mem, mdir)
    read_checks(r, mem, mdir)
    read_skills(r, mem, mdir)
    read_logbook(r, mem, folder)
    return mem


def read_package(r, folder):
    name = folder.name
    files = r.listing(folder)
    if not PACKAGE_NAME.match(name):
        r.err(folder, 'its name is not a work package\'s (letters, digits, - and _, a letter or digit first).')
        return None
    for want, k in ((CHARTER_FILE, 'file'), (PACKAGE_STATUS, 'file'), (MEMORY, 'dir')):
        if files.get(want) != k:
            r.err(folder, 'a work package holds its %s, and this folder does not.' % want)
            return None
    n = len(r.errors)
    status_text = r.text(folder / PACKAGE_STATUS)
    try:
        status = json.loads(status_text) if status_text is not None else None
    except (ValueError, RecursionError):
        status = None
    if status_text is not None and (not isinstance(status, dict) or sorted(status) != sorted(PACKAGE_KEYS)
                                    or status['name'] != name or status['state'] not in PACKAGE_STATES
                                    or lab_time(status['created']) is None or lab_time(status['changed']) is None):
        r.err(folder / PACKAGE_STATUS, 'it is not a work package\'s status as the researcher\'s memory writes it.')
    charter = r.text(folder / CHARTER_FILE)
    if charter is not None:
        first, _sep, rest = charter.partition('\n')
        if first != CHARTER_MARK or not charter_sections_ok(rest.strip()):
            r.err(folder / CHARTER_FILE, 'it is not a charter as the researcher\'s memory writes one (its first line '
                                         'the memory tool\'s mark, then the sections %s).'
                  % ', '.join('“## %s”' % s for s in CHARTER_SECTIONS))
        charter = rest.strip()
    if len(r.errors) != n:
        return None
    mem = read_memory(r, name, folder)
    mem.charter, mem.status = charter, status
    return mem


def read_workspace(root):
    """Every memory of a researcher workspace: (the project's, the packages'). Raises Unimportable with every error."""
    r = Reader(root)
    root = r.root
    if r.kind(root) != 'dir' or r.kind(root / MEMORY) != 'dir':
        raise Unimportable(r.errors + ['%s is not a researcher project\'s workspace: it holds no memory folder '
                                       '(memory/).' % root.name])
    listing = r.listing(root / MEMORY)
    if FRONT not in listing and not any(d in listing for d in CLAIM_DIRS):
        raise Unimportable(r.errors + ['memory: it is not a researcher\'s memory (it holds neither a front page nor '
                                       'a folder of claims).'])
    top = read_memory(r, None, root)
    packages = []
    k = r.kind(root / PACKAGES)
    if k == 'dir':
        for name, pk in r.listing(root / PACKAGES).items():
            if pk == 'dir':
                mem = read_package(r, root / PACKAGES / name)
                if mem is not None:
                    packages.append(mem)
    elif k == 'file':
        r.err(root / PACKAGES, 'it is not a folder.')
    if r.errors:
        raise Unimportable(r.errors)
    return r, top, packages

# ------------------------------------------------------------------ the mapping


def standing(rec):
    """The standing of every accepted entry, from the relations alone (rs-memory's `standing`)."""
    st, withdrawn, superseded, answered = {}, set(), set(), set()
    for c in rec.values():
        if c.prefix == 'R':
            withdrawn.update(c.relations('withdraws'))
    for c in rec.values():
        if c.id not in withdrawn:
            superseded.update(c.relations('supersedes'))
    for c in rec.values():
        if c.id not in withdrawn and c.id not in superseded:
            answered.update(c.relations('answers'))
    for i, c in rec.items():
        if c.prefix == 'R':
            st[i] = 'retraction'
        elif i in withdrawn:
            st[i] = 'withdrawn'
        elif i in superseded:
            st[i] = 'superseded'
        elif c.prefix == 'Q':
            st[i] = 'answered' if i in answered else 'open'
        else:
            st[i] = 'current'
    live = {i for i, s in st.items() if s == 'current'}
    for c in rec.values():
        for b in c.relations('contradicts'):
            if c.id in live and b in live:
                st[c.id] = st[b] = 'contested'
    return st


class Bundle:
    """What the import records: `sessions` (the researcher's sessions as its memories show them), `plans` in the order
    they are written (packages, questions, findings, notes, reports), `links` (written once both ends are), `flags`,
    `skills` and `skill_log` (the files to copy and the log's lines), `counts`. A plan: {key, scope (the package's
    name, '' for the project), type, kind, name, state, data, at, question (a plan's key or None), where (the file,
    for the record's history), ops (dated, oldest first), flags (ids)}; a plan whose record, or a check op whose start,
    a chat's command wrote carries that chat's session as `anchor`. A session: {key, scope (where it worked: the
    package's name, '' for the project's), runtime ('claude', 'pi' or None), start, end, spans ({memory's scope:
    (start, end)}: where its writes lie in each memory it wrote in), chat (the chats.Chat it comes from, or None),
    firsts ({memory's scope: its first anchor there}, a chat's), rebuilt (True: cut from a memory's journal)}."""

    def __init__(self, source, folder):
        self.source, self.folder = source, folder
        self.sessions, self.plans, self.links, self.flags = [], [], [], []
        self.skills, self.skill_log = [], []
        self.counts = {}

    def count(self, what, n=1):
        self.counts[what] = self.counts.get(what, 0) + n

    def session_of(self, plan, op=None):
        """The key of the session that made a plan's record (`op` None) or one of its dated changes: the chat's session
        when a chat's command wrote it (its `anchor`); else the session whose span in the plan's memory (its start to
        its end, both included) holds the write's date; when none does, the session whose span in that memory ended
        latest before it; None when there is none (the import's own row writes it). A package's scope is the project's
        memory's (its plan's scope is ''), so the planning session that holds its creation records it."""
        w = op or plan
        if w.get('anchor'):
            return w['anchor']
        at = w['at']
        mine = [(s['key'],) + s['spans'][plan['scope']] for s in self.sessions if plan['scope'] in s['spans']]
        held = next((k for k, start, end in mine if start <= at <= end), None)
        if held is not None:
            return held
        before = [(end, k) for k, _start, end in mine if end < at]
        return max(before, key=lambda x: x[0])[1] if before else None


class Mapper:
    """Maps the memories read onto the lab record's types (the table of the import's design)."""

    def __init__(self, reader, top, packages, source, folder, source_workspace=SOURCE_WORKSPACE, chats=()):
        self.r, self.root = reader, reader.root
        self.memories = [top] + packages
        self.b = Bundle(source, folder)
        self.source_workspace = os.path.normpath(source_workspace)
        self.chats = list(chats)
        self.errors = []

    def err(self, path, what):
        self.errors.append('%s: %s' % (self.r.rel(path), what))

    def run(self):
        scopes, questions, findings, notes, reports = [], [], [], [], []
        for mem in self.memories:
            if mem.package is not None:
                scopes.append(self.package(mem))
            self.memory(mem, questions, findings, notes, reports)
        if self.errors:
            raise Unimportable(self.errors)
        bykey = {}
        for group in (scopes, questions, findings, notes, reports):
            group.sort(key=lambda p: p['at'])
            for p in group:
                bykey[p['key']] = p
                self.b.plans.append(p)
        for link in self.b.links:
            for end in ('from', 'to'):
                if link[end] not in bykey:
                    self.errors.append(link['why'])
                    break
        if self.errors:
            raise Unimportable(list(dict.fromkeys(self.errors)))
        seen, links = set(), []
        for link in sorted(self.b.links, key=lambda l: l['at']):
            k = (link['from'], link['relation'], link['to'])
            if k not in seen:
                seen.add(k)
                links.append({x: link[x] for x in ('from', 'relation', 'to', 'at', 'position')})
        self.b.links = links
        self.b.count('links', len(links))
        spans = self.chat_sessions()
        for mem in self.memories:
            self.sessions(mem, spans.get(mem.package or '', []))
        self.skills()
        return self.b

    @staticmethod
    def key(mem, ident):
        return '%s/%s' % (mem.package or '', ident)

    def where(self, path, item=None):
        return self.r.rel(path) + (' %s' % item if item else '')

    def workspace_path(self, path):
        """A file of the folder read as a path under the lab project's workspace (the import's folder is under it)."""
        return os.path.normpath(os.path.join(self.b.folder, self.r.rel(path)))

    def plan(self, mem, key, type, kind, name, state, data, at, where, ops=(), question=None):
        return {'key': key, 'scope': mem.package or '', 'type': type, 'kind': kind, 'name': single_line(name) or name,
                'state': state, 'data': data, 'at': at, 'question': question, 'where': where, 'ops': list(ops),
                'flags': []}

    def link(self, src, relation, dst, at, why, position=None):
        self.b.links.append({'from': src, 'relation': relation, 'to': dst, 'at': at, 'position': position, 'why': why})

    # -------------------------------------------------------------- the sessions

    def sessions(self, mem, chat_spans=()):
        """The sessions a memory's journal shows, as stretches of the entries its own session wrote (OWN_KINDS, and its
        claims as they were staged), each carrying the session label rs-memory wrote on it; the entries that lie in a
        chat's span in this memory (`chat_spans`: (start, end) each, `chat_sessions`) are that chat's, and left out. In
        time order (the times are to the second: within one, the claims first, then the journal's entries in the order
        the journal numbers them), a stretch opens at an own entry, ends at a session-end entry, or before an own entry
        whose label is not the stretch's (another pi session id, another agent); the last one ends at its last own
        entry. A logbook entry after a stretch's end mark and before the next own entry moves that stretch's end to its
        time. Consolidation, charter and package entries are left out. A stretch is a session from its first entry's
        date to its end's, of the runtime its label names, marked as rebuilt from the journal; a memory with no own
        entry has none."""
        entries = [(lab_time(e.one('time')), 1, n, e.one('kind'), e.one('session', ''))
                   for n, (e, _path) in sorted(mem.journal.items())]
        for c in mem.claims.values():
            at, first = self.versions(c)[0]
            entries.append((at, 0, 0, None, first.one('session', '')))
        entries = [x for x in entries if not any(start <= x[0] <= end for start, end in chat_spans)]
        entries.sort(key=lambda x: x[:3])
        stretches, cur, marked = [], None, None
        for at, _order, _n, kind, label in entries:
            if kind is None or kind in OWN_KINDS:
                marked = None
                if cur is not None and label != cur['label']:
                    stretches.append(cur)
                    cur = None
                if cur is None:
                    cur = {'label': label, 'start': at}
                cur['end'] = at
            elif kind == SESSION_END:
                marked = cur
                if cur is not None:
                    cur['end'] = at
                    stretches.append(cur)
                    cur = None
            elif kind == LOGBOOK_KIND and marked is not None:
                marked['end'] = at
        if cur is not None:
            stretches.append(cur)
        scope = mem.package or ''
        for st in stretches:
            agent = st['label'].split(' ', 1)[0]
            self.b.sessions.append({'key': 'session:%d' % (len(self.b.sessions) + 1), 'scope': scope,
                                    'runtime': agent if agent in RUNTIMES else None, 'start': st['start'],
                                    'end': st['end'], 'spans': {scope: (st['start'], st['end'])}, 'chat': None,
                                    'firsts': {}, 'rebuilt': True})

    # -------------------------------------------------------------- the sessions the chats show

    def chat_sessions(self):
        """The sessions of the chats (chats.Chat, read from the archives), each first in the bundle's sessions, and
        the anchors of the entries and checks their commands wrote. An entry is anchored to the chat whose command
        wrote it:

        - Claude Code: a journal entry or a staged claim of a memory, of id X and written at time T, is the chat's
          whose memory tool call's window (from the call to its result, widened to whole seconds) holds T and whose
          result names X as a whole word, when exactly one chat has such a call (a call of one of its helpers is the
          chat's); a check, the chat's whose call that starts a check (`CHECK_COMMAND`) names its claim's id and holds
          the check's start in its window.
        - pi: an entry whose session label carries a session id is the chat's of that id (a helper's id: its
          session's chat).

        In each memory, a chat's span runs from its first anchor there to its last. A chat that has an anchor or a
        first request is a session: from its first entry to its last, of its chat's runtime. Where it worked is told by
        the anchors of what a session writes itself (OWN_KINDS, its claims and its checks; a charter or package entry
        is the planning session's, written in a package's journal): it took each memory it has such anchors in at its
        first one there (`firsts`). It worked in the project when it has any anchor in the project's memory (with
        packages, only a session that took the project writes there), else in the memory of its earliest own anchor
        (with none, the project). A package's session is made only once its package's piece is written, and every
        package piece and its dated changes belong to the project's memory: a session with an anchor there may be
        credited with them, and is a project session, whose row is made before any plan is written; a package's
        session has no span in the project's memory, so it is credited only with what its packages' memories hold,
        written after every package piece. A chat with neither an anchor nor a first request is no session (a
        sign-in).
        Each anchored plan, and each anchored check op, gets its chat's session as `anchor`. Returns {memory's scope:
        [the chats' spans there]}, for the journal's own sessions (`sessions`)."""
        if not self.chats:
            return {}
        pi_ids = {}
        for i, chat in enumerate(self.chats):
            if chat.runtime == 'pi':
                for c in [chat] + chat.helpers:
                    pi_ids[c.id] = i
        calls = []          # (window start, window end, chat index, call), every call with a result
        for i, chat in enumerate(self.chats):
            for c in [chat] + chat.helpers:
                for call in c.calls:
                    if call.result_at is not None:
                        lo, hi = whole_seconds(call.at, call.result_at)
                        calls.append((lo, hi, i, call))

        def by_label(label):
            agent, _sep, sid = label.partition(' ')
            return pi_ids.get(sid.strip()) if agent == 'pi' and sid.strip() else None

        def by_call(ident, at, check=False):
            word = re.compile(WRITTEN_ID % re.escape(ident))
            found = {i for lo, hi, i, call in calls if lo <= at <= hi and (
                CHECK_COMMAND.search(call.command) and word.search(call.command) if check
                else word.search(call.result or ''))}
            return found.pop() if len(found) == 1 else None

        anchors, marks, worked = {}, {}, {}     # (scope, ident[, n]) -> chat index; chat index -> {scope: [times]}
        for mem in self.memories:
            scope = mem.package or ''
            written = [('J-%d' % n, lab_time(e.one('time')), e.one('session', ''), e.one('kind') in OWN_KINDS)
                       for n, (e, _p) in mem.journal.items()]
            for c in mem.claims.values():
                at, first = self.versions(c)[0]
                written.append((c.id, at, first.one('session', ''), True))
            for ident, at, label, own in written:
                i = by_label(label) if label.startswith('pi ') else by_call(ident, at)
                if i is not None:
                    anchors[(scope, ident)] = i
                    marks.setdefault(i, {}).setdefault(scope, []).append(at)
                    if own:
                        worked.setdefault(i, {}).setdefault(scope, []).append(at)
            for ident, cks in mem.checks.items():
                for n, ck in enumerate(cks):
                    i = by_call(ident, ck['started'], check=True)
                    if i is not None:
                        anchors[(scope, ident, n)] = i
                        marks.setdefault(i, {}).setdefault(scope, []).append(ck['started'])
                        worked.setdefault(i, {}).setdefault(scope, []).append(ck['started'])
        keys, spans = {}, {}
        for i, chat in enumerate(self.chats):
            mine = marks.get(i, {})
            if not mine and not chat.brief:
                continue
            firsts = {scope: min(ts) for scope, ts in worked.get(i, {}).items()}
            own = {scope: (min(ts), max(ts)) for scope, ts in mine.items()}
            home = '' if '' in mine else min(((at, scope) for scope, at in firsts.items()), default=(None, ''))[1]
            keys[i] = 'session:%d' % (len(self.b.sessions) + 1)
            self.b.sessions.append({'key': keys[i], 'scope': home, 'runtime': chat.runtime,
                                    'start': chat.start, 'end': chat.end, 'spans': own, 'chat': chat,
                                    'firsts': firsts, 'rebuilt': False})
            for scope, span in own.items():
                spans.setdefault(scope, []).append(span)
        for p in self.b.plans:
            ident = p['key'].split('/', 1)[1] if '/' in p['key'] else None
            i = anchors.get((p['scope'], ident))
            if i is not None:
                p['anchor'] = keys[i]
            for op in p['ops']:
                if op['op'] == 'check':
                    i = anchors.get((p['scope'], ident, op['ck']))
                    if i is not None:
                        op['anchor'] = keys[i]
        return spans

    # -------------------------------------------------------------- a package

    def package(self, mem):
        s = mem.status
        ops = []
        if s['state'] != 'open':
            ops.append({'op': 'package-state', 'state': s['state'], 'at': lab_time(s['changed'])})
        self.b.count('packages')
        p = self.plan(mem, 'pkg:' + mem.package, 'scope', 'package', mem.package, 'open', {'charter': mem.charter},
                      lab_time(s['created']), self.where(mem.folder / CHARTER_FILE), ops)
        p['scope'] = ''
        return p

    # -------------------------------------------------------------- one memory

    def memory(self, mem, questions, findings, notes, reports):
        journal = [mem.journal[n] for n in sorted(mem.journal)]
        strikes = {}
        for e, path in journal:
            if e.one('kind') == 'strike':
                words = e.headline.split()
                if not words or words[0] != 'struck':
                    self.err(path, 'it is a strike that does not name what was struck (“struck <id> ...”).')
                    continue
                for ident in words[1:]:
                    strikes.setdefault(ident, (lab_time(e.one('time')), e.body or 'struck, with no reason given'))
        rec = {i: c for i, c in mem.claims.items() if c.status == 'record'}
        st = standing(rec)
        for c in mem.claims.values():
            for rel in RELATIONS:
                for target in c.relations(rel):
                    if target not in mem.claims:
                        self.err(c.path, 'its relation %s names %s, which is no entry of this memory.' % (rel, target))
            if c.status == 'struck' and c.id not in strikes:
                self.err(c.path, 'it was struck, and no journal entry of kind strike names it.')
        if self.errors:
            return
        for c in sorted(mem.claims.values(), key=lambda c: (c.prefix, int(c.id[2:]))):
            if c.prefix in 'FD':
                findings.append(self.finding(mem, c, rec, st, strikes))
            elif c.prefix == 'Q':
                questions.append(self.question(mem, c, rec, st, strikes))
            elif c.status != 'record':
                notes.append(self.retraction(mem, c, strikes))
            self.relations(mem, c)
        if mem.front is not None:
            self.front(mem, journal, notes)
        for e, path in journal:
            if e.one('kind') in NOTE_KINDS:
                data = {'body': e.body} if e.body else {}
                notes.append(self.plan(mem, self.key(mem, path.stem), 'note', e.one('kind'), e.headline
                                       or e.one('kind'), 'kept', data, lab_time(e.one('time')), self.where(path)))
                self.b.count('notes')
        for path, title, date, sections, linked in mem.logbook:
            reports.append(self.report(mem, path, title, date, sections, linked, journal))

    # -------------------------------------------------------------- the versions of a claim

    @staticmethod
    def versions(c):
        """[(date, Entry)] oldest first: the first version dated by its staging, each later one by the amendment that
        made it (the time its earlier version's section names)."""
        if not c.versions:
            return [(lab_time(c.entry.one('staged')), c.entry)]
        out = [(lab_time(c.versions[0][1].one('staged')), c.versions[0][1])]
        for k in range(1, len(c.versions)):
            out.append((c.versions[k - 1][0], c.versions[k][1]))
        out.append((c.versions[-1][0], c.entry))
        return out

    def first_listing(self, c, rel, target):
        """The date of the first version of `c` that names `target` by `rel`."""
        for at, e in self.versions(c):
            if target in e.fields.get(rel, []):
                return at
        return self.versions(c)[-1][0]

    # -------------------------------------------------------------- findings and facts

    @staticmethod
    def finding_data(e):
        d = {'statement': e.headline, 'level': 'minor', 'covers': e.one('scope', '')}
        hedge = e.one('hedge', '')
        if single_line(hedge) and hedge != NO_HEDGE:
            d['hedge'] = hedge
        if e.one('rerun'):
            d['rerun'] = e.one('rerun')
        if not single_line(d['covers']):
            del d['covers']
        return d

    def finding(self, mem, c, rec, st, strikes):
        vs = self.versions(c)
        first_at, first = vs[0]
        data = self.finding_data(first)
        ops = []
        prev = dict(data, name=single_line(first.one('title') or first.headline))
        for at, e in vs[1:]:
            now = dict(self.finding_data(e), name=single_line(e.one('title') or e.headline))
            for field in ('name', 'statement', 'covers', 'hedge', 'rerun'):
                if prev.get(field) != now.get(field):
                    ops.append({'op': 'amend', 'field': field, 'value': now.get(field), 'at': at})
            prev = now
            self.b.count('versions')
        cur_at = vs[-1][0]
        for t in c.relations('topic'):
            if single_line(t):
                ops.append({'op': 'tag', 'tag': single_line(t), 'at': first_at})
        if c.prefix == 'D':
            ops.append({'op': 'tag', 'tag': FACT_TAG, 'at': first_at})
        flags = []
        for path, _digest, name in self.evidence(c):
            found = self.find_evidence(mem, c, path, name)
            if found is None:
                continue
            if found is False:
                flags.append({'kind': FLAG_MISSING_EVIDENCE, 'evidence': path})
                continue
            media = mimetypes.guess_type(found.name)[0]
            ops.append({'op': 'file', 'path': str(found), 'name': found.name,
                        'image': bool(media and media.startswith('image/')), 'media_type': media, 'at': cur_at})
            self.b.count('files')
        reason = c.entry.one('no-rerun')
        if reason:
            ops.append({'op': 'note', 'kind': NOTE_NO_RERUN, 'name': reason, 'body': reason, 'at': cur_at})
            self.b.count('notes')
        for ck in mem.checks.get(c.id, []):
            n = len([o for o in ops if o['op'] == 'check'])
            ops.append({'op': 'check', 'ck': n, 'kind': ck['kind'], 'at': ck['started']})
            ops.append({'op': 'checked', 'ck': n, 'outcome': ck['outcome'], 'body': ck['body'], 'status': ck['status'],
                        'at': ck['ended']})
            self.b.count('checks')
        if c.status == 'record':
            ops.append({'op': 'major', 'at': lab_time(c.entry.one('accepted'))})
        withdrawn = self.withdrawal(mem, c, rec, st, strikes)
        if withdrawn:
            ops.append(dict(withdrawn, op='withdraw'))
        ops.sort(key=lambda o: o['at'])
        answers = c.relations('answers')
        question = None
        if answers:
            target = mem.claims[answers[0]]
            if target.prefix != 'Q':
                self.err(c.path, 'it answers %s, which is not a question.' % target.id)
            question = self.key(mem, target.id)
        else:
            flags.insert(0, {'kind': FLAG_NO_QUESTION})
        self.b.count('facts' if c.prefix == 'D' else 'findings')
        p = self.plan(mem, self.key(mem, c.id), 'finding', 'finding', first.one('title') or first.headline, 'kept',
                      data, first_at, self.where(c.path), ops, question)
        for f in flags:
            f.update(key=p['key'], entry=c.id, package=mem.package, file=self.workspace_path(c.path),
                     name=single_line(c.entry.one('title') or c.entry.headline), statement=c.entry.headline,
                     scope=c.entry.one('scope', ''), hedge=self.finding_data(c.entry).get('hedge', ''),
                     topics=[single_line(t) for t in c.relations('topic') if single_line(t)])
            f['flag'] = 'f%d' % (len(self.b.flags) + 1)
            self.b.flags.append(f)
            p['flags'].append(f['flag'])
        return p

    def evidence(self, c):
        """(path, sha256, the name of its frozen copy) per evidence file of the current version (rs-memory's
        evidence_names: base names, numbered when two share one)."""
        ev = [_evidence(v) for v in c.entry.fields.get('evidence', [])]
        bases = [Path(p).name for p, _d in ev]
        clash = len(set(bases)) != len(bases)
        return [(p, d, '%d-%s' % (i, b) if clash else b) for i, ((p, d), b) in enumerate(zip(ev, bases), 1)]

    def find_evidence(self, mem, c, path, name):
        """Where an evidence file is found: its frozen copy beside its result page, else its own path moved under the
        folder read, else its own path as it is. A Path; False when it is nowhere; None after an error (a link)."""
        candidates = [mem.folder / RESULTS / c.id / EVIDENCE / name]
        norm = os.path.normpath(path)
        if norm.startswith(self.source_workspace + '/'):
            candidates.append(self.root / os.path.relpath(norm, self.source_workspace))
        candidates.append(Path(norm))
        for cand in candidates:
            try:
                s = os.lstat(cand)
            except OSError:
                continue
            if stat.S_ISREG(s.st_mode):
                return Path(cand)
            self.err(c.path, 'its evidence %s is at %s, and that is %s.'
                     % (_quote(path), cand, 'a link, which the import does not follow' if stat.S_ISLNK(s.st_mode)
                        else 'not a regular file'))
            return None
        return False

    def withdrawal(self, mem, c, rec, st, strikes):
        """{'reason', 'at'} when the entry ends withdrawn (struck, withdrawn by a retraction, superseded); else None."""
        if c.status == 'struck':
            at, reason = strikes[c.id]
            return {'reason': reason, 'at': at}
        if c.status != 'record' or st.get(c.id) not in ('withdrawn', 'superseded'):
            return None
        rel = 'withdraws' if st[c.id] == 'withdrawn' else 'supersedes'
        by = sorted(((lab_time(o.entry.one('accepted')), o) for o in rec.values()
                     if c.id in o.relations(rel) and (rel == 'withdraws' and o.prefix == 'R' or
                                                      rel == 'supersedes' and st.get(o.id) not in ('withdrawn',))),
                    key=lambda x: x[0])
        at, other = by[0]
        if rel == 'withdraws':
            return {'reason': other.entry.headline, 'at': at}
        return {'reason': 'superseded by %s' % _quote(other.entry.one('title') or other.entry.headline), 'at': at}

    # -------------------------------------------------------------- questions

    @staticmethod
    def question_data(e):
        text = e.headline
        scope = single_line(e.one('scope', ''))
        hedge = e.one('hedge', '')
        if scope:
            text += '\n\nScope: %s' % scope
        if single_line(hedge) and hedge != NO_HEDGE:
            text += '\nHedge: %s' % hedge
        return {'text': text}

    def question(self, mem, c, rec, st, strikes):
        vs = self.versions(c)
        first_at, first = vs[0]
        ops, prev = [], dict(self.question_data(first), name=single_line(first.one('title') or first.headline))
        for at, e in vs[1:]:
            now = dict(self.question_data(e), name=single_line(e.one('title') or e.headline))
            for field in ('name', 'text'):
                if prev[field] != now[field]:
                    ops.append({'op': 'amend', 'field': field, 'value': now[field], 'at': at})
            prev = now
            self.b.count('versions')
        for t in c.relations('topic'):
            if single_line(t):
                ops.append({'op': 'tag', 'tag': single_line(t), 'at': first_at})
        end = self.withdrawal(mem, c, rec, st, strikes)
        if end:
            ops.append(dict(end, op='drop'))
        elif st.get(c.id) == 'answered':
            by = sorted(((lab_time(o.entry.one('accepted')), o) for o in rec.values()
                         if c.id in o.relations('answers') and st.get(o.id) not in ('withdrawn', 'superseded')),
                        key=lambda x: x[0])
            at, other = by[0]
            ops.append({'op': 'close', 'reason': 'answered by %s' % _quote(other.entry.one('title') or
                                                                          other.entry.headline), 'at': at})
        ops.sort(key=lambda o: o['at'])
        self.b.count('questions')
        return self.plan(mem, self.key(mem, c.id), 'question', 'question', first.one('title') or first.headline,
                         'open', self.question_data(first), first_at, self.where(c.path), ops)

    # -------------------------------------------------------------- retractions not accepted

    def retraction(self, mem, c, strikes):
        body = c.entry.headline
        if c.status == 'struck':
            body += '\n\nStruck: %s' % strikes[c.id][1]
        self.b.count('notes')
        return self.plan(mem, self.key(mem, c.id), 'note', NOTE_RETRACTION, c.entry.one('title') or c.entry.headline,
                         'kept', {'body': body}, self.versions(c)[0][0], self.where(c.path))

    # -------------------------------------------------------------- relations

    def relations(self, mem, c):
        """The links an entry's current relations make: contradicts, rests on (depends-on), led to (answers, from the
        entry to the question; supersedes, from the newer entry to the older)."""
        mine = self.key(mem, c.id)
        has_piece = c.prefix != 'R' or c.status != 'record'
        for rel in ('contradicts', 'depends-on', 'answers', 'supersedes'):
            for target in c.relations(rel):
                t = mem.claims[target]
                at = self.first_listing(c, rel, target)
                if not has_piece:
                    self.err(c.path, 'it is an accepted retraction, which the lab record keeps only as the reason of '
                                     'what it withdrew, and it %s %s.' % (rel, target))
                    continue
                why = '%s: its relation %s names %s, an accepted retraction, which the lab record keeps only as the ' \
                      'reason of what it withdrew.' % (self.r.rel(c.path), rel, target)
                if rel == 'contradicts':
                    if c.prefix not in 'FD' or t.prefix not in 'FD':
                        self.err(c.path, 'it contradicts %s, and only findings and facts contradict each other in the '
                                         'lab record.' % target)
                        continue
                    self.link(mine, 'contradicts', self.key(mem, target), at, why)
                elif rel == 'depends-on':
                    if c.prefix not in 'FD':
                        self.err(c.path, 'it depends on %s, and only a finding or a fact rests on something in the lab '
                                         'record.' % target)
                        continue
                    self.link(mine, 'rests on', self.key(mem, target), at, why)
                elif rel == 'answers':
                    if t.prefix != 'Q' or c.prefix == 'R':
                        self.err(c.path, 'it answers %s, and only a finding, a fact or a question answers a question.'
                                 % target)
                        continue
                    self.link(mine, 'led to', self.key(mem, target), at, why)
                else:
                    self.link(mine, 'led to', self.key(mem, target), at, why)

    # -------------------------------------------------------------- the front page

    def front(self, mem, journal, notes):
        """The front page's items, each a note of its part's kind (FRONT_NOTE_KINDS), dated at the consolidation that
        wrote this page, else at the journal's latest entry."""
        f = mem.front
        if not f['items']:
            return
        at = None
        for e, _path in journal:
            m = FRONT_PAGE_DONE.match(e.headline) if e.one('kind') == 'consolidation' else None
            if m and int(m.group(1)) == f['page']:
                at = lab_time(e.one('time'))
        if at is None and journal:
            at = max(lab_time(e.one('time')) for e, _p in journal)
        if at is None:
            self.err(f['path'], 'it has items, and the journal has no entry to date them by.')
            return
        for ident, text in f['items']:
            key, where = self.key(mem, ident), self.where(f['path'], ident)
            notes.append(self.plan(mem, key, 'note', FRONT_NOTE_KINDS[ident[0]], text, 'kept', {'body': text}, at,
                                   where))
            self.b.count('notes')

    # -------------------------------------------------------------- the logbook

    def report(self, mem, path, title, date, sections, linked, journal):
        at = None
        rel = path.relative_to(mem.folder).as_posix()
        for e, _p in journal:
            if e.one('kind') == 'logbook' and e.one('entry') == rel:
                at = lab_time(e.one('time'))
        at = at or lab_time(date + 'T00:00:00Z')
        s = sections
        # Each part under its section's name, as a paragraph of its own (the page shows a report's text as plain text).
        data = {'headline': title,
                'context': 'The question:\n\n%s\n\nResults:\n\n%s' % (s['The question'], s['Results']),
                'unsure': 'Open threads:\n\n%s\n\nWhere to pick up:\n\n%s' % (s['Open threads'],
                                                                                s['Where to pick up'])}
        key = self.key(mem, 'logbook/' + path.name)
        position = 0
        for ident in linked:
            c = mem.claims.get(ident)
            if c is not None and c.status == 'record':     # an accepted finding or fact: a major one
                position += 1
                self.link(key, 'includes', self.key(mem, ident), at, '', position)
        self.b.count('reports')
        return self.plan(mem, key, 'report', 'report', title, 'kept', data, at, self.where(path),
                         [{'op': 'reported', 'at': at}])

    # -------------------------------------------------------------- earned skills

    def skills(self):
        seen = {}
        for mem in self.memories:
            for state, name, files in mem.skills:
                if name in seen:
                    self.errors.append('%s: the skill %s is in %s too; the lab project keeps one skill of each name.'
                                       % (self.r.rel(files[0][1].parent), name, self.r.rel(seen[name])))
                    continue
                seen[name] = files[0][1].parent
                self.b.skills.append({'state': state, 'name': name, 'files': [(f, str(p)) for f, p in files]})
                self.b.count('skills')
            self.b.skill_log += mem.skill_log
        if self.errors:
            raise Unimportable(self.errors)
        self.b.skill_log.sort(key=lambda l: l[0])


def read_bundle(root, source, folder, source_workspace=SOURCE_WORKSPACE, chats=()):
    """The import's bundle of a researcher workspace at `root`, or Unimportable with every error found. `chats`: the
    chats of the old sessions (chats.Chat each), when the import has them."""
    r, top, packages = read_workspace(root)
    return Mapper(r, top, packages, source, folder, source_workspace, chats).run()


def skill_log_line(t, event, name, detail):
    """A line of the researcher's skills log as the lab's skills log writes one (skills.py `_log`)."""
    return ('%s %s %s %s' % (t, event, name, single_line(detail))).rstrip() + '\n'
