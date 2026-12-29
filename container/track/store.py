"""The research tracking database: the only code that opens its file.

One `Store` holds one SQLite connection in exclusive locking mode, so while it is open no other program can read
or write the file. Every call runs under one lock and inside one transaction (`Store.transaction`). The work half
of the record (vocabulary, work, link, blob) never points at a worker or an event; who did what is the event table.

Values handed in and out are plain Python: ids are text, `data` is a dict. A refusal, whether the store's own rule
or the database's, is raised as `Refused` with a sentence; SQLite's own text is never passed on.
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DATA_DIR = '/workspace/.rs/track'      # where a project's record lives (survives a container recreate)
DB_NAME = 'track.sqlite'
BACKUP_DIR = 'backups'                 # under the data folder
LAYOUT_VERSION = 1                     # PRAGMA user_version of a file this store reads and writes
SCHEMA = Path(__file__).with_name('schema.sql')
PROJECT_NAME = 'the project'           # the one scope row of kind `project`, created with the database
USER_NAME = 'the user'                 # the one worker of mode `researcher`, created with the database

_HANDLE = re.compile(r'w([0-9]+)')
# A time as the store writes it (`_now`): the only shape `imported_at` takes.
_TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z')
_JSON_TYPES = {'text': str, 'integer': int, 'array': list, 'object': dict}


class Refused(Exception):
    """A write or a lookup the record does not allow. `sentence` says what was wrong, in plain words."""

    def __init__(self, sentence):
        super().__init__(sentence)
        self.sentence = sentence


# What the database's own refusals mean, keyed by the trigger's message, the CHECK's name or the unique columns.
_DB_REFUSALS = {
    'question_id must name a question': 'The question named is not a question: a piece of work can only be made for a piece of work of type question.',
    'link: an end is not a piece of work': 'A link joins two pieces of work, and one of the two named is not a piece of work in this record.',
    'link: not a relation': 'That word is not a relation; the relations are the vocabulary rows of type relation.',
    'link: the relation cannot join these two types': 'That relation cannot join these two types of work; the vocabulary row of the relation says what it may join.',
    'event rows are never changed': 'The history of the record is never changed.',
    'event rows are never deleted': 'The history of the record is never deleted.',
    'message rows are never changed': 'A saved session record is never changed.',
    'message rows are never deleted': 'A saved session record is never deleted.',
    'FOREIGN KEY constraint failed': 'It names something that is not in the record (a piece of work, a word or a worker that does not exist).',
    'CHECK constraint failed: work_type': 'A piece of work cannot be of type relation, worker or type.',
    'CHECK constraint failed: work_name': 'A piece of work needs a name.',
    'CHECK constraint failed: work_data_json': 'The data of a piece of work must be valid JSON.',
    'CHECK constraint failed: parent_only_on_scope': 'Only a package can be part of another package.',
    'CHECK constraint failed: in_a_package': 'Everything but a tag and the project sits in a package: name the package it belongs to.',
    'CHECK constraint failed: finding_has_question': 'A finding names the question it was made for.',
    'CHECK constraint failed: link_relation_type': 'A link takes its relation from the relation rows of the vocabulary.',
    'CHECK constraint failed: worker_mode': 'A worker is the researcher, a session, a subagent or a job.',
    'CHECK constraint failed: worker_kind_type': 'A worker takes its kind from the worker rows of the vocabulary.',
    'CHECK constraint failed: worker_name': 'A worker needs a name.',
    'CHECK constraint failed: worker_data_json': 'The data of a worker must be valid JSON.',
    'CHECK constraint failed: launched': 'Every worker but the researcher was launched by another worker, and the researcher by none.',
    'CHECK constraint failed: relation_reads_back': 'A relation, and only a relation, says how it reads back from the other end.',
    'CHECK constraint failed: type_has_fields': 'A type of work, and only a type, lists its fields.',
    'CHECK constraint failed: fields_are_json': 'The fields of a type of work must be valid JSON.',
    'UNIQUE constraint failed: work.name': 'A tag of that name exists already: use that tag.',
    'UNIQUE constraint failed: worker.holds_id': 'That package is held by another worker already; a package has one holder at a time.',
    'UNIQUE constraint failed: link.from_id, link.to_id, link.relation': 'These two pieces of work are joined by that relation already.',
    'UNIQUE constraint failed: worker.runtime, worker.runtime_id': 'A worker with that runtime id is in the record already.',
    'UNIQUE constraint failed: vocabulary.word, vocabulary.type': 'That word is in the vocabulary already, under that type.',
}


def _db_refusal(exc):
    """The sentence for a refusal the database raised, or None when it is not one this schema makes."""
    return _DB_REFUSALS.get(str(exc))


def new_id():
    """A UUID version 7 as text: 48 bits of Unix time in milliseconds, then random bits (RFC 9562)."""
    ms = time.time_ns() // 1_000_000
    n = (ms & ((1 << 48) - 1)) << 80
    n |= 0x7 << 76 | secrets.randbits(12) << 64
    n |= 0b10 << 62 | secrets.randbits(62)
    h = '%032x' % n
    return '%s-%s-%s-%s-%s' % (h[:8], h[8:12], h[12:16], h[16:20], h[20:])


def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def now():
    """The time as the store writes it (UTC, to the microsecond); such texts sort in time order."""
    return _now()


class Store:
    """The tracking database in `data_dir` (created when missing), held open and locked until `close()`."""

    _at = None      # the time the writes take while `imported_at` holds one; None: the time now

    def __init__(self, data_dir=DATA_DIR):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / DB_NAME
        self._lock = threading.Lock()
        self._owner = None              # the thread whose transaction is open
        self.data_dir.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists()
        con = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        try:
            con.execute('PRAGMA locking_mode=EXCLUSIVE')
            if existed:
                # Take the lock without changing the file, then read its layout version.
                con.execute('BEGIN EXCLUSIVE')
                found = con.execute('PRAGMA user_version').fetchone()[0]
                empty = found == 0 and con.execute('SELECT count(*) FROM sqlite_master').fetchone()[0] == 0
                con.execute('ROLLBACK')
                if empty:
                    # A file with nothing in it: a creation that was cut short before its one transaction
                    # was kept. It is created now.
                    existed = False
                elif found != LAYOUT_VERSION:
                    raise Refused('The tracking database %s has layout version %d; this service reads layout version %d. '
                                  'The file was left as it was.' % (self.path, found, LAYOUT_VERSION))
            con.execute('PRAGMA journal_mode=WAL')
            con.execute('PRAGMA foreign_keys=ON')
        except sqlite3.DatabaseError as e:
            con.close()
            if e.sqlite_errorcode == sqlite3.SQLITE_NOTADB:
                found = 'is not a database of the tracking service'
            elif e.sqlite_errorname.startswith(('SQLITE_BUSY', 'SQLITE_LOCKED')):
                found = 'is held open by another program; end that program first'
            else:
                raise
            raise Refused('The tracking database %s %s. The file was left as it was.' % (self.path, found)) from None
        except BaseException:
            con.close()
            raise
        self._con = con
        if not existed:
            self._create()
        else:
            self._bring_words()
        self._types = {w: json.loads(f) for w, f in con.execute("SELECT word, fields FROM vocabulary WHERE type = 'type'")}
        self._user = con.execute("SELECT id FROM worker WHERE mode = 'researcher'").fetchone()[0]
        self._project = con.execute("SELECT id FROM work WHERE type = 'scope' AND kind = 'project'").fetchone()[0]

    def _create(self):
        con = self._con
        try:
            con.executescript('BEGIN;\n' + SCHEMA.read_text())
            user = new_id()
            con.execute("INSERT INTO worker(id, mode, kind, name, state, started_at) VALUES (?, 'researcher', 'researcher', ?, 'running', ?)",
                        (user, USER_NAME, _now()))
            project = new_id()
            con.execute("INSERT INTO work(id, type, kind, name, state, made_at) VALUES (?, 'scope', 'project', ?, 'open', ?)",
                        (project, PROJECT_NAME, _now()))
            self._event(user, 'recorded', project)
            con.execute('UPDATE worker SET scope_id = ? WHERE id = ?', (project, user))
            con.execute('PRAGMA user_version = %d' % LAYOUT_VERSION)
            con.execute('COMMIT')
        except BaseException:
            # SQLite may have rolled back by itself; a second ROLLBACK would raise and hide the first error.
            if con.in_transaction:
                con.execute('ROLLBACK')
            con.close()             # the lock goes with it
            raise

    def _bring_words(self):
        """Bring the record's seeded words to schema.sql's seed, in one transaction: a seeded row the record lacks is
        added, and one whose fields, ends, reading back or description differ is changed to the seed's. No row is
        deleted: the kinds a project added stay. Nothing is written when the record has the seed already."""
        seed = _seed()
        have = {(r[0], r[1]): r for r in self._con.execute('SELECT %s FROM vocabulary' % ', '.join(VOCABULARY_COLUMNS))}
        missing = [r for key, r in seed.items() if key not in have]
        differ = [r for key, r in seed.items() if key in have and have[key] != r]
        if not missing and not differ:
            return
        try:
            with self.transaction():
                for r in missing:
                    self._con.execute('INSERT INTO vocabulary(%s) VALUES (%s)'
                                      % (', '.join(VOCABULARY_COLUMNS), ', '.join('?' * len(r))), r)
                for r in differ:
                    self._con.execute('UPDATE vocabulary SET %s WHERE word = ? AND type = ?'
                                      % ', '.join('%s = ?' % c for c in VOCABULARY_COLUMNS[2:]), r[2:] + r[:2])
        except BaseException:
            self._con.close()       # the lock goes with it
            raise

    def _stamp(self):
        """The time a write takes: now, or the time `imported_at` holds."""
        return self._at or _now()

    @contextmanager
    def imported_at(self, at):
        """The import's dated writes: every write made inside, by this thread inside its own transaction, takes the time
        `at` (a time as the store writes it) instead of now: the piece's, the link's, the worker row's and each event's.
        Each write still goes through the same checks of its type's fields, and the database's constraints and
        triggers apply as to every write. Only the import of another project's research uses it, to keep each piece's
        own dates."""
        if self._owner != threading.get_ident():
            raise RuntimeError('imported_at is used inside a transaction of the caller')
        if not isinstance(at, str) or not _TIME.fullmatch(at):
            raise Refused('%r is not a time as the record writes one (2026-01-31T12:00:00.000000Z).' % (at,))
        before, self._at = self._at, at
        try:
            yield
        finally:
            self._at = before

    def close(self):
        """Close the file; the lock goes with it."""
        with self._lock:
            self._con.close()

    @contextmanager
    def transaction(self):
        """Everything written inside is one transaction: all of it is kept, or none of it.

        Every method of the store runs inside one; a verb that makes several calls wraps them in its own, and the
        calls join it. A refusal or any other exception rolls the whole transaction back. A refusal of the
        database's is raised as `Refused`.
        """
        if self._owner == threading.get_ident():
            try:
                yield
            except sqlite3.IntegrityError as e:
                sentence = _db_refusal(e)
                if sentence is None:
                    raise
                raise Refused(sentence) from e
            return
        with self._lock:
            self._owner = threading.get_ident()
            try:
                self._con.execute('BEGIN')
                try:
                    yield
                    self._con.execute('COMMIT')     # a COMMIT that fails (a full disk) is rolled back too
                except BaseException as e:
                    # SQLite may have rolled back by itself; a second ROLLBACK would raise and hide the first error.
                    if self._con.in_transaction:
                        self._con.execute('ROLLBACK')
                    if isinstance(e, sqlite3.IntegrityError) and _db_refusal(e) is not None:
                        raise Refused(_db_refusal(e)) from e
                    raise
            finally:
                self._owner = None

    # ------------------------------------------------------------------ the words

    def type_row(self, type):
        """The fields of a type of work: {"main": <main text field or None>, "fields": {<field>: <spec>}}."""
        if type not in self._types:
            raise Refused('%r is not a type of work; the types are: %s.' % (type, ', '.join(sorted(self._types))))
        return self._types[type]

    def define_kind(self, word, type, description=''):
        """Add a kind of work under a type of work, or a kind of worker (type 'worker'). Returns False when it exists."""
        if type != 'worker':
            self.type_row(type)
        with self.transaction():
            if self._con.execute('SELECT 1 FROM vocabulary WHERE word = ? AND type = ?', (word, type)).fetchone():
                return False
            self._con.execute('INSERT INTO vocabulary(word, type, description) VALUES (?, ?, ?)', (word, type, description))
            return True

    def _check_kind(self, type, kind):
        if self._con.execute('SELECT 1 FROM vocabulary WHERE word = ? AND type = ?', (kind, type)).fetchone():
            return
        under = [t for (t,) in self._con.execute('SELECT type FROM vocabulary WHERE word = ? ORDER BY type', (kind,))]
        if not under:
            raise Refused('%r is not a kind of %s: no such word is defined.' % (kind, type))
        raise Refused('%r is not a kind of %s: it is defined under %s.' % (kind, type, ', '.join(under)))

    def _check_data(self, type, state, data):
        spec = self.type_row(type)['fields']
        for field, value in data.items():
            if field not in spec:
                raise Refused('A %s has no field %r; its fields are: %s.' % (type, field, ', '.join(sorted(spec)) or 'none'))
            f = spec[field]
            want = _JSON_TYPES[f['json']]
            if not isinstance(value, want) or (want is int and isinstance(value, bool)):
                raise Refused('The field %r of a %s must be of JSON type %s.' % (field, type, f['json']))
            if 'values' in f and value not in f['values']:
                raise Refused('The field %r of a %s must be one of: %s.' % (field, type, ', '.join(map(str, f['values']))))
        for field, f in spec.items():
            if f.get('required') and field not in data and state not in f.get('optional_in', ()):
                raise Refused('A %s in the state %r must have its field %r.' % (type, state, field))

    # ------------------------------------------------------------------ writing

    def _session_of(self, worker_id):
        w = worker_id
        while w is not None:
            mode, parent = self._con.execute('SELECT mode, parent_id FROM worker WHERE id = ?', (w,)).fetchone()
            if mode == 'session':
                return w
            if mode == 'researcher':
                return None
            w = parent
        return None

    def _event(self, actor_id, verb, work_id, *, other_id=None, field=None, before=None, after=None, note='',
               session_id=None):
        # The event's session: the actor's own, or `session_id`, the session the change was done for.
        cur = self._con.execute(
            'INSERT INTO event(at, actor_id, session_id, verb, work_id, other_id, field, before, after, note) VALUES (?,?,?,?,?,?,?,?,?,?)',
            (self._stamp(), actor_id, self._session_of(actor_id) if session_id is None else session_id, verb, work_id,
             other_id, field, before, after, note))
        return cur.lastrowid

    def _insert_work(self, actor_id, type, kind, name, state, data, scope_id, parent_id, question_id, blob_hash, note,
                     session_id=None):
        data = dict(data or {})
        self.type_row(type)
        self._check_kind(type, kind)
        self._check_data(type, state, data)
        wid = new_id()
        self._con.execute(
            'INSERT INTO work(id, type, kind, name, state, parent_id, scope_id, question_id, made_at, blob_hash, data) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            (wid, type, kind, name, state, parent_id, scope_id, question_id, self._stamp(), blob_hash, json.dumps(data)))
        n = self._event(actor_id, 'recorded', wid, note=note, session_id=session_id)
        return wid, 'w%d' % n

    def record(self, actor_id, type, kind, name, *, state, data=None, scope_id=None, parent_id=None, question_id=None, note='',
               session_id=None):
        """Record a piece of work, checked against its type's row, with its `recorded` event. Returns (id, handle).
        `session_id`: the session it is recorded for, when it is not the actor's own (as `edit` takes it)."""
        with self.transaction():
            return self._insert_work(actor_id, type, kind, name, state, data, scope_id, parent_id, question_id, None, note,
                                     session_id)

    def add_figure(self, actor_id, content, *, name, state, scope_id, data=None, note='', kind='figure'):
        """Store a file's bytes (once per content, zlib-packed) and record its `file` row of kind `kind` (a figure, or
        a source's file: `document`).

        `data` may carry path, media_type and caption; the store sets size. Returns (id, handle).
        """
        digest = hashlib.sha256(content).hexdigest()
        data = dict(data or {}, size=len(content))
        with self.transaction():
            self._con.execute("INSERT INTO blob(hash, size, packing, bytes) VALUES (?, ?, 'zlib', ?) ON CONFLICT(hash) DO NOTHING",
                              (digest, len(content), zlib.compress(content)))
            return self._insert_work(actor_id, 'file', kind, name, state, data, scope_id, None, None, digest, note)

    def _encode(self, type, field, value):
        if value is None:
            return None
        if field in ('name', 'state', 'question') or self._types[type]['fields'].get(field, {}).get('json') == 'text':
            return value
        return json.dumps(value)

    def _decode(self, type, field, text):
        if text is None or type is None or field in ('name', 'state', 'question'):
            return text
        f = self._types.get(type, {}).get('fields', {}).get(field)
        if f is None or f['json'] == 'text':
            return text
        return json.loads(text)

    def edit(self, actor_id, work_id, field, value, *, verb, note='', other_id=None, session_id=None):
        """Set one field of a piece and write its version (field, before, after, who, when; `note` is the reason).

        `field` is 'name', 'state', 'question' (the question the piece was made for: `value` is the question's id,
        which the database checks names a question) or a field of the type's data; a data field set to None is
        removed. The piece as it ends up is checked against its type's row. `verb` names the change (amended, raised,
        withdrawn, ...).
        `session_id`: the session the change is done for, when it is not the actor's own (an answer to the session
        that asked): the event names it as its session, so the change shows in that session's "what others changed".
        Returns the version's number (its event number).
        """
        with self.transaction():
            row = self._con.execute('SELECT type, name, state, data, question_id FROM work WHERE id = ?',
                                    (work_id,)).fetchone()
            if row is None:
                raise Refused('There is no piece of work %r in the record.' % work_id)
            type, name, state, data = row[0], row[1], row[2], json.loads(row[3])
            if field == 'question':
                before = row[4]
                self._con.execute('UPDATE work SET question_id = ? WHERE id = ?', (value, work_id))
            elif field == 'name':
                before = name
                self._con.execute('UPDATE work SET name = ? WHERE id = ?', (value, work_id))
            elif field == 'state':
                before = state
                self._check_data(type, value, data)
                self._con.execute('UPDATE work SET state = ? WHERE id = ?', (value, work_id))
            else:
                before = data.get(field)
                if value is None:
                    data.pop(field, None)
                else:
                    data[field] = value
                self._check_data(type, state, data)
                self._con.execute('UPDATE work SET data = ? WHERE id = ?', (json.dumps(data), work_id))
            return self._event(actor_id, verb, work_id, other_id=other_id, field=field,
                               before=self._encode(type, field, before), after=self._encode(type, field, value), note=note,
                               session_id=session_id)

    def link(self, actor_id, from_id, relation, to_id, *, position=None, note='', verb='linked', session_id=None):
        """Join two pieces of work by a relation, with its event (the far end as `other`; `session_id` as `edit` takes
        it). Returns the link's id."""
        with self.transaction():
            lid = new_id()
            self._con.execute('INSERT INTO link(id, from_id, to_id, relation, position, note, made_at) VALUES (?,?,?,?,?,?,?)',
                              (lid, from_id, to_id, relation, position, note, self._stamp()))
            self._event(actor_id, verb, from_id, other_id=to_id, field=relation, note=note, session_id=session_id)
            return lid

    def tag(self, actor_id, work_id, tag_name):
        """Tag a piece of work; the tag is recorded first when no tag has that name. Returns the tag's id."""
        with self.transaction():
            row = self._con.execute("SELECT id FROM work WHERE type = 'tag' AND name = ?", (tag_name,)).fetchone()
            tag_id = row[0] if row else self._insert_work(actor_id, 'tag', 'tag', tag_name, 'in use', None, None, None, None, None, '')[0]
            self.link(actor_id, work_id, 'tagged', tag_id, verb='tagged')
            return tag_id

    def unlink(self, actor_id, from_id, relation, to_id, note='', *, verb='unlinked'):
        """Take off the link that joins two pieces of work by a relation, with its event (verb `unlinked`, the far end
        as `other`, the relation as its field): the link's row goes, its history stays. Returns the event's number."""
        with self.transaction():
            cur = self._con.execute('DELETE FROM link WHERE from_id = ? AND to_id = ? AND relation = ?',
                                    (from_id, to_id, relation))
            if cur.rowcount == 0:
                raise Refused('These two pieces of work are not joined by %r, so there is no such link to take off.'
                              % relation)
            return self._event(actor_id, verb, from_id, other_id=to_id, field=relation, note=note)

    def untag(self, actor_id, work_id, tag_name):
        """Take a tag off a piece of work, with its event (verb `untagged`); the tag itself stays in the record.
        Returns the event's number."""
        with self.transaction():
            row = self._con.execute("SELECT id FROM work WHERE type = 'tag' AND name = ?", (tag_name,)).fetchone()
            if row is None or not self._con.execute(
                    "SELECT 1 FROM link WHERE from_id = ? AND to_id = ? AND relation = 'tagged'", (work_id, row[0])).fetchone():
                raise Refused('That piece of work does not carry the tag %r, so there is no such tag to take off.' % tag_name)
            return self.unlink(actor_id, work_id, 'tagged', row[0], verb='untagged')

    # ------------------------------------------------------------------ workers

    def user(self):
        """The user's worker row (mode `researcher`), created with the database."""
        return self.worker(self._user)

    def project(self):
        """The id of the project's scope row, created with the database."""
        return self._project

    def worker(self, worker_id):
        """A worker's row as a dict, or None."""
        with self.transaction():
            cur = self._con.execute('SELECT * FROM worker WHERE id = ?', (worker_id,))
            row = cur.fetchone()
            return None if row is None else dict(zip([d[0] for d in cur.description], row))

    def worker_for(self, runtime, runtime_id, *, mode, kind, name, parent_id, scope_id):
        """The worker of this runtime and runtime id; added when missing, with `seen_event` at the latest event.

        Returns (row as a dict, True when it was added).
        """
        with self.transaction():
            row = self._con.execute('SELECT id FROM worker WHERE runtime = ? AND runtime_id = ?', (runtime, runtime_id)).fetchone()
            if row:
                return self.worker(row[0]), False
            wid = new_id()
            self._con.execute(
                'INSERT INTO worker(id, mode, kind, name, state, parent_id, scope_id, runtime, runtime_id, started_at, seen_event) '
                "VALUES (?,?,?,?,'running',?,?,?,?,?,?)",
                (wid, mode, kind, name, parent_id, scope_id, runtime, runtime_id, self._stamp(), self.latest_event()))
            return self.worker(wid), True

    def update_worker(self, worker_id, *, state=None, last_message=None, brief=None, ended=None, kind=None,
                      runtime=None, data=None):
        """Change a worker's row. Only what is given changes.

        `ended`: True sets `ended_at` to now, False clears it. `kind` must be a kind of worker in the vocabulary.
        `data`: fields merged into the row's `data` (a field given as None is removed). Returns the row as a dict.
        """
        with self.transaction():
            row = self._con.execute('SELECT data FROM worker WHERE id = ?', (worker_id,)).fetchone()
            if row is None:
                raise Refused('There is no worker %r in the record.' % worker_id)
            sets, params = [], []
            for column, value in (('state', state), ('last_message', last_message), ('brief', brief), ('kind', kind),
                                  ('runtime', runtime)):
                if value is not None:
                    sets.append('%s = ?' % column)
                    params.append(value)
            if ended is not None:
                sets.append('ended_at = ?')
                params.append(self._stamp() if ended else None)
            if data:
                merged = json.loads(row[0])
                for k, v in data.items():
                    if v is None:
                        merged.pop(k, None)
                    else:
                        merged[k] = v
                sets.append('data = ?')
                params.append(json.dumps(merged))
            if sets:
                self._con.execute('UPDATE worker SET %s WHERE id = ?' % ', '.join(sets), params + [worker_id])
            return self.worker(worker_id)

    def find_worker(self, runtime, runtime_id):
        """The worker of this runtime and runtime id as a dict with `data` as a dict, or None (nothing is added)."""
        with self.transaction():
            row = self._con.execute('SELECT id FROM worker WHERE runtime = ? AND runtime_id = ?', (runtime, runtime_id)).fetchone()
            w = row and self.worker(row[0])
        if w:
            w['data'] = json.loads(w['data'])
        return w

    def set_hold(self, worker_id, holds_id, *, kind=None, name=None, continues_id=None):
        """Set what a session holds (`holds_id` None: nothing). A hold also makes it the session's package
        (`scope_id`); giving it back leaves `scope_id` as it was. `kind`, `name` and `continues_id` change only
        when given. The database keeps one holder per piece: a hold that moves is cleared on its old row first."""
        with self.transaction():
            sets, params = ['holds_id = ?'], [holds_id]
            if holds_id is not None:
                sets.append('scope_id = ?')
                params.append(holds_id)
            for column, value in (('kind', kind), ('name', name), ('continues_id', continues_id)):
                if value is not None:
                    sets.append('%s = ?' % column)
                    params.append(value)
            self._con.execute('UPDATE worker SET %s WHERE id = ?' % ', '.join(sets), params + [worker_id])
            return self.worker(worker_id)

    def holders(self):
        """Every worker row that holds something, each as a dict with `data` as a dict."""
        rows = self._rows('SELECT * FROM worker WHERE holds_id IS NOT NULL ORDER BY started_at')
        for r in rows:
            r['data'] = json.loads(r['data'])
        return rows

    def add_event(self, actor_id, verb, work_id, note=''):
        """An event of its own on a piece (a take: `took`), with no field changed. Returns its number."""
        with self.transaction():
            return self._event(actor_id, verb, work_id, note=note)

    def acted(self, worker_id):
        """Whether any event names this worker as its actor (it recorded or changed something)."""
        with self.transaction():
            return self._con.execute('SELECT 1 FROM event WHERE actor_id = ? LIMIT 1', (worker_id,)).fetchone() is not None

    def scopes(self, kind):
        """The scope rows of a kind (`package`), in the order they were recorded, each with `data` as a dict."""
        rows = self._rows("SELECT * FROM work WHERE type = 'scope' AND kind = ? ORDER BY rowid", (kind,))
        for r in rows:
            r['data'] = json.loads(r['data'])
        return rows

    def add_job(self, parent_id, scope_id, kind, name, data):
        """Add a job's worker row (mode `job`, running) launched by `parent_id`, in the package `scope_id`; its
        `data` gets `number`, the next job number of the project, given here under the store's lock. Returns the row
        as `find_worker` gives it."""
        with self.transaction():
            n = self._con.execute("SELECT coalesce(max(json_extract(data, '$.number')), 0) + 1 FROM worker "
                                  "WHERE mode = 'job'").fetchone()[0]
            wid = new_id()
            self._con.execute("INSERT INTO worker(id, mode, kind, name, state, parent_id, scope_id, started_at, data) "
                              "VALUES (?, 'job', ?, ?, 'running', ?, ?, ?, ?)",
                              (wid, kind, name, parent_id, scope_id, self._stamp(), json.dumps(dict(data, number=n))))
            w = self.worker(wid)
        w['data'] = json.loads(w['data'])
        return w

    def jobs(self, scope_id=None):
        """The job rows (of one package when `scope_id` is given), by number, each with `data` as a dict. Only rows of
        kind `job`: a check's run is a worker of mode `job` too, and no job verb knows it."""
        sql, params = "SELECT * FROM worker WHERE mode = 'job' AND kind = 'job'", ()
        if scope_id is not None:
            sql, params = sql + ' AND scope_id = ?', (scope_id,)
        rows = self._rows(sql + " ORDER BY json_extract(data, '$.number')", params)
        for r in rows:
            r['data'] = json.loads(r['data'])
        return rows

    def add_run(self, parent_id, scope_id, kind, name, data):
        """Add the worker row of a check's run (mode `job`, running, of `kind`) launched by `parent_id`, in the
        package `scope_id`. Returns its id."""
        with self.transaction():
            wid = new_id()
            self._con.execute("INSERT INTO worker(id, mode, kind, name, state, parent_id, scope_id, started_at, data) "
                              "VALUES (?, 'job', ?, ?, 'running', ?, ?, ?, ?)",
                              (wid, kind, name, parent_id, scope_id, self._stamp(), json.dumps(data)))
            return wid

    def add_session(self, parent_id, scope_id, kind, name, runtime, data, mode='session'):
        """Add the worker row of a session no runtime id names (mode `session`, running, of `kind`, `runtime` None
        when unknown) launched by `parent_id`, in `scope_id`: a session of another project's research, which the
        import records; with `mode` 'subagent', one of its helpers. Returns its id."""
        with self.transaction():
            wid = new_id()
            self._con.execute("INSERT INTO worker(id, mode, kind, name, state, parent_id, scope_id, runtime, "
                              "started_at, data) VALUES (?, ?, ?, ?, 'running', ?, ?, ?, ?, ?)",
                              (wid, mode, kind, name, parent_id, scope_id, runtime, self._stamp(), json.dumps(data)))
            return wid

    def runs(self, kinds, state=None, check=None):
        """The worker rows of mode `job` of the given kinds (in `state`, when given; the run of one check, when
        `check` names it), in the order they were added, each with `data` as a dict."""
        sql = "SELECT * FROM worker WHERE mode = 'job' AND kind IN (%s)" % ', '.join('?' * len(kinds))
        params = list(kinds)
        if state is not None:
            sql, params = sql + ' AND state = ?', params + [state]
        if check is not None:
            sql, params = sql + " AND json_extract(data, '$.check') = ?", params + [check]
        rows = self._rows(sql + ' ORDER BY rowid', params)
        for r in rows:
            r['data'] = json.loads(r['data'])
        return rows

    def find_session_by_file(self, runtime, path):
        """The session of this runtime whose row keeps `path` as its file (the latest such), as `find_worker` gives
        it, or None."""
        with self.transaction():
            row = self._con.execute("SELECT id FROM worker WHERE runtime = ? AND mode = 'session' "
                                    "AND json_extract(data, '$.file') = ? ORDER BY started_at DESC LIMIT 1",
                                    (runtime, path)).fetchone()
            w = row and self.worker(row[0])
        if w:
            w['data'] = json.loads(w['data'])
        return w

    def tracked_workers(self):
        """Every session and helper row, sessions first, each as a dict with `data` as a dict."""
        with self.transaction():
            cur = self._con.execute("SELECT * FROM worker WHERE mode IN ('session', 'subagent') "
                                    "ORDER BY mode = 'subagent', started_at")
            keys = [d[0] for d in cur.description]
            rows = [dict(zip(keys, r)) for r in cur.fetchall()]
        for r in rows:
            r['data'] = json.loads(r['data'])
        return rows

    def helpers_of(self, session_id):
        """The helper rows launched by a session, each as a dict with `data` as a dict."""
        with self.transaction():
            cur = self._con.execute("SELECT * FROM worker WHERE parent_id = ? AND mode = 'subagent' ORDER BY started_at",
                                    (session_id,))
            keys = [d[0] for d in cur.description]
            rows = [dict(zip(keys, r)) for r in cur.fetchall()]
        for r in rows:
            r['data'] = json.loads(r['data'])
        return rows

    def save_message(self, worker_id, packed, size):
        """Keep a session's or helper's record: `packed` is the record packed with zlib, `size` its size before
        packing. A worker may have several; the latest is the one shown. Returns the row's id."""
        with self.transaction():
            cur = self._con.execute("INSERT INTO message(worker_id, saved_at, packing, size, bytes) VALUES (?, ?, 'zlib', ?, ?)",
                                    (worker_id, self._stamp(), size, packed))
            return cur.lastrowid

    def last_saved(self, worker_id):
        """When the worker's latest record was saved, or None when none was."""
        with self.transaction():
            return self._con.execute('SELECT max(saved_at) FROM message WHERE worker_id = ?', (worker_id,)).fetchone()[0]

    def latest_event(self):
        """The number of the latest event (0 when there is none)."""
        with self.transaction():
            return self._con.execute('SELECT coalesce(max(id), 0) FROM event').fetchone()[0]

    def set_seen(self, worker_id, event_number):
        """Move a worker's `seen_event`: what it is told it missed starts after this event."""
        with self.transaction():
            self._con.execute('UPDATE worker SET seen_event = ? WHERE id = ?', (event_number, worker_id))

    # ------------------------------------------------------------------ reading

    def resolve(self, handle):
        """The work id of a handle (`w<n>`: n is the number of the piece's `recorded` event)."""
        m = _HANDLE.fullmatch(handle or '')
        with self.transaction():
            row = m and self._con.execute("SELECT work_id FROM event WHERE id = ? AND verb = 'recorded'", (int(m.group(1)),)).fetchone()
        if not row:
            raise Refused('%r is not the handle of a piece of work in this record; a handle looks like w12.' % handle)
        return row[0]

    def handle(self, work_id):
        """The handle of a piece of work."""
        with self.transaction():
            row = self._con.execute("SELECT id FROM event WHERE work_id = ? AND verb = 'recorded'", (work_id,)).fetchone()
        if not row:
            raise Refused('There is no piece of work %r in the record.' % work_id)
        return 'w%d' % row[0]

    _SUMMARY = ("SELECT w.id, 'w' || r.id, w.type, w.kind, w.name, w.state, json_extract(w.data, '$.level'), "
                "w.scope_id, s.name, w.question_id, q.name, 'w' || qr.id, w.made_at FROM work w "
                "JOIN event r ON r.work_id = w.id AND r.verb = 'recorded' "
                "LEFT JOIN work s ON s.id = w.scope_id LEFT JOIN work q ON q.id = w.question_id "
                "LEFT JOIN event qr ON qr.work_id = q.id AND qr.verb = 'recorded' ")
    _SUMMARY_KEYS = ('id', 'handle', 'type', 'kind', 'name', 'state', 'level',
                     'scope_id', 'scope_name', 'question_id', 'question_name', 'question_handle', 'made_at')

    def piece(self, work_id):
        """One piece: its columns, `data` as a dict, its handle, its package's and question's names, who recorded it."""
        with self.transaction():
            row = self._con.execute(self._SUMMARY + 'WHERE w.id = ?', (work_id,)).fetchone()
            if row is None:
                raise Refused('There is no piece of work %r in the record.' % work_id)
            p = dict(zip(self._SUMMARY_KEYS, row))
            p['parent_id'], p['blob_hash'], data = self._con.execute(
                'SELECT parent_id, blob_hash, data FROM work WHERE id = ?', (work_id,)).fetchone()
            p['data'] = json.loads(data)
            p['made_by'], p['made_by_name'] = self._con.execute(
                "SELECT e.actor_id, k.name FROM event e JOIN worker k ON k.id = e.actor_id WHERE e.work_id = ? AND e.verb = 'recorded'",
                (work_id,)).fetchone()
            return p

    def relations(self, work_id):
        """The piece's links in both directions, each as a dict.

        `direction` is 'out' (this piece is the link's start) or 'in'; `reads` is the relation for 'out' and its
        reading back for 'in'; `other` is the summary of the piece at the other end. Ordered by direction,
        relation, position, then when made.
        """
        out = []
        with self.transaction():
            for direction, mine, theirs in (('out', 'from_id', 'to_id'), ('in', 'to_id', 'from_id')):
                rows = self._con.execute(
                    'SELECT l.id, l.relation, v.reads_back, l.%s, l.position, l.note, l.made_at FROM link l '
                    "JOIN vocabulary v ON v.word = l.relation AND v.type = 'relation' WHERE l.%s = ? "
                    'ORDER BY l.relation, l.position, l.made_at' % (theirs, mine), (work_id,)).fetchall()
                for lid, relation, reads_back, other, position, note, made_at in rows:
                    o = dict(zip(self._SUMMARY_KEYS, self._con.execute(self._SUMMARY + 'WHERE w.id = ?', (other,)).fetchone()))
                    out.append({'link_id': lid, 'direction': direction, 'relation': relation,
                                'reads': relation if direction == 'out' else reads_back,
                                'position': position, 'note': note, 'made_at': made_at, 'other': o})
        return out

    _EVENT = ("SELECT e.id, e.at, e.actor_id, a.name, e.session_id, e.verb, e.work_id, 'w' || r.id, w.type, w.name, "
              "e.other_id, 'w' || ro.id, o.name, e.field, e.before, e.after, e.note FROM event e "
              "JOIN worker a ON a.id = e.actor_id "
              "LEFT JOIN work w ON w.id = e.work_id LEFT JOIN event r ON r.work_id = e.work_id AND r.verb = 'recorded' "
              "LEFT JOIN work o ON o.id = e.other_id LEFT JOIN event ro ON ro.work_id = e.other_id AND ro.verb = 'recorded' ")
    _EVENT_KEYS = ('number', 'at', 'actor_id', 'actor_name', 'session_id', 'verb', 'work_id', 'handle', 'type', 'name',
                   'other_id', 'other_handle', 'other_name', 'field', 'before', 'after', 'note')

    def _events(self, where, params):
        out = []
        with self.transaction():
            for row in self._con.execute(self._EVENT + where + ' ORDER BY e.id', params):
                e = dict(zip(self._EVENT_KEYS, row))
                e['before'] = self._decode(e['type'], e['field'], e['before'])
                e['after'] = self._decode(e['type'], e['field'], e['after'])
                out.append(e)
        return out

    def history(self, work_id):
        """Every event on the piece, in order: each version with its number, field, before, after, who, when, note.

        `before` and `after` are the field's values (None = the field was absent).
        """
        return self._events('WHERE e.work_id = ?', (work_id,))

    def changes_since(self, event_number, not_by=None, scope=None, session=None):
        """The events after `event_number`, in order, as `history` gives them.

        `not_by`: leave out the events this worker did. `scope`: only events on work in that package (or on the
        package itself), and, with `session`, the events done for that session (whose session it is) wherever they are.
        """
        return self._events(*self._changes_where(event_number, not_by, scope, session))

    def _changes_where(self, event_number, not_by, scope, session=None):
        where, params = 'WHERE e.id > ?', [event_number]
        if not_by is not None:
            where += ' AND e.actor_id <> ?'
            params.append(not_by)
        # The unary + keeps the work table's indexes out of the scope's test: with them, SQLite drives the query from
        # every piece of the package and reads each one's events, which grows with the record (25 ms a call at 50,000
        # events, measured); without them it reads only the events after `event_number`, by their number.
        if scope is not None and session is not None:
            where += ' AND (+w.scope_id = ? OR +w.id = ? OR e.session_id = ?)'
            params += [scope, scope, session]
        elif scope is not None:
            where += ' AND (+w.scope_id = ? OR +w.id = ?)'
            params += [scope, scope]
        return where, params

    def changes_one_by_one(self, event_number, not_by=None, scope=None):
        """The events `changes_since` gives, read from the database one at a time as the caller takes them: a caller
        that stops early reads no further. Read inside the caller's own transaction (it holds the store's lock)."""
        if self._owner != threading.get_ident():
            raise RuntimeError('changes_one_by_one is read inside a transaction of the caller')
        where, params = self._changes_where(event_number, not_by, scope)
        for row in self._con.execute(self._EVENT + where + ' ORDER BY e.id', params):
            e = dict(zip(self._EVENT_KEYS, row))
            e['before'] = self._decode(e['type'], e['field'], e['before'])
            e['after'] = self._decode(e['type'], e['field'], e['after'])
            yield e

    def count_changes(self, event_number, not_by=None, scope=None):
        """How many events `changes_since` gives, counted by the database."""
        where, params = self._changes_where(event_number, not_by, scope)
        with self.transaction():
            return self._con.execute('SELECT count(*) FROM event e JOIN worker a ON a.id = e.actor_id '
                                     'LEFT JOIN work w ON w.id = e.work_id ' + where, params).fetchone()[0]

    def events(self, verb, *, session_id=None, work_id=None, scope_id=None, type=None, after=0):
        """The events of one verb after event number `after`, in order, as `history` gives them; only those of a
        session (`session_id`), on one piece (`work_id`), or on pieces of a type (`type`) in a package or the project
        (`scope_id`), as given."""
        where, params = 'WHERE e.verb = ? AND e.id > ?', [verb, after]
        for column, value in (('e.session_id', session_id), ('e.work_id', work_id), ('w.scope_id', scope_id),
                              ('w.type', type)):
            if value is not None:
                where += ' AND %s = ?' % column
                params.append(value)
        return self._events(where, params)

    def acts(self, worker_id):
        """Every event this worker is the actor of, in order, as `history` gives them."""
        return self._events('WHERE e.actor_id = ?', (worker_id,))

    def search(self, words=(), *, type=None, kind=None, state=None, level=None, tag=None, question=None, scope=None):
        """Pieces whose name or text, or the note of their `recorded` event (where an imported piece came from),
        holds every one of `words` (case-insensitive), narrowed by the filters given.

        `tag` is a tag's name; `question` and `scope` are work ids. Each result is a summary with its package and
        question; in the order they were recorded.
        """
        where, params = [], []
        for word in words:
            pattern = '%' + word.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            where.append("(w.name LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM json_tree(w.data) j "
                         "WHERE j.type = 'text' AND j.value LIKE ? ESCAPE '\\') OR EXISTS (SELECT 1 FROM event e "
                         "WHERE e.work_id = w.id AND e.verb = 'recorded' AND e.note LIKE ? ESCAPE '\\'))")
            params += [pattern, pattern, pattern]
        for column, value in (('w.type', type), ('w.kind', kind), ('w.state', state), ("json_extract(w.data, '$.level')", level),
                              ('w.question_id', question), ('w.scope_id', scope)):
            if value is not None:
                where.append('%s = ?' % column)
                params.append(value)
        if level is not None:
            where.append("w.type = 'finding'")      # only findings have a level; it lets the index work_level apply
        if tag is not None:
            where.append("EXISTS (SELECT 1 FROM link t JOIN work g ON g.id = t.to_id AND g.type = 'tag' "
                         "WHERE t.from_id = w.id AND t.relation = 'tagged' AND g.name = ?)")
            params.append(tag)
        sql = self._SUMMARY + ('WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY r.id'
        with self.transaction():
            return [dict(zip(self._SUMMARY_KEYS, row)) for row in self._con.execute(sql, params)]

    # ------------------------------------------------------------------ reading for the page
    #
    # Rows as the tables hold them: dicts keyed by the tables' own columns, `data` left as the JSON text it is. The
    # bytes of a figure (`blob`) and of a saved session record (`message`) are never part of these rows. A caller
    # that needs its rows and the point they were read at to agree wraps the calls in one `transaction()`.

    TABLES = ('vocabulary', 'work', 'link', 'blob', 'worker', 'message', 'event')
    # The columns read of each table: every column, but the bytes of the two that keep bytes.
    _COLUMNS = {'blob': 'hash, size, packing', 'message': 'id, worker_id, saved_at, packing, size'}

    def _rows(self, sql, params=()):
        with self.transaction():
            cur = self._con.execute(sql, params)
            keys = [d[0] for d in cur.description]
            return [dict(zip(keys, r)) for r in cur.fetchall()]

    def table(self, name):
        """Every row of one of the seven tables (`TABLES`), without the bytes of `blob` and `message`."""
        if name not in self.TABLES:
            raise ValueError('%r is not a table of the record' % name)
        # In the order the rows were written, so that they come in the same order every time.
        return self._rows('SELECT %s FROM %s ORDER BY rowid' % (self._COLUMNS.get(name, '*'), name))

    def latest_message(self):
        """The id of the latest saved session record (0 when none was saved)."""
        with self.transaction():
            return self._con.execute('SELECT coalesce(max(id), 0) FROM message').fetchone()[0]

    def events_after(self, event_number):
        """The event rows after `event_number`, in order: every one, whoever did it, on whatever it was."""
        return self._rows('SELECT * FROM event WHERE id > ? ORDER BY id', (event_number,))

    def work_touched_after(self, event_number):
        """The current row of every piece of work an event after `event_number` names (as its piece or the other)."""
        return self._rows('SELECT * FROM work WHERE id IN (SELECT work_id FROM event WHERE id > ? '
                          'UNION SELECT other_id FROM event WHERE id > ?) ORDER BY rowid', (event_number, event_number))

    def links_made_after(self, event_number):
        """The link rows the events after `event_number` made (a link's event names its two ends and its relation)."""
        return self._rows('SELECT DISTINCT l.* FROM link l JOIN event e ON e.work_id = l.from_id AND e.other_id = l.to_id '
                          'AND e.field = l.relation WHERE e.id > ? ORDER BY l.rowid', (event_number,))

    def blobs_touched_after(self, event_number):
        """The entries (hash, size, packing; no bytes) of the figures of the pieces an event after `event_number`
        names: a figure's bytes are kept together with the piece that shows them, in the same call."""
        return self._rows('SELECT DISTINCT b.hash, b.size, b.packing FROM blob b JOIN work w ON w.blob_hash = b.hash '
                          'WHERE w.id IN (SELECT work_id FROM event WHERE id > ? UNION SELECT other_id FROM event WHERE id > ?) '
                          'ORDER BY b.rowid', (event_number, event_number))

    def messages_after(self, message_id):
        """The entries (no bytes) of the session records saved after the one numbered `message_id`, in order."""
        return self._rows('SELECT %s FROM message WHERE id > ? ORDER BY id' % self._COLUMNS['message'], (message_id,))

    def latest_record(self, worker_id):
        """The worker's latest saved record as kept (packed) with its packing: (packing, bytes), or None when none
        was saved. Unpacking is the caller's, outside the lock."""
        with self.transaction():
            row = self._con.execute('SELECT packing, bytes FROM message WHERE worker_id = ? ORDER BY id DESC LIMIT 1',
                                    (worker_id,)).fetchone()
            return None if row is None else (row[0], row[1])

    def figure(self, digest):
        """A figure's bytes as kept (packed) with their packing and the media type its piece names: (packing, bytes,
        media type or None), or None when no figure has that hash. Unpacking is the caller's, outside the lock."""
        with self.transaction():
            row = self._con.execute('SELECT packing, bytes FROM blob WHERE hash = ?', (digest,)).fetchone()
            if row is None:
                return None
            media = self._con.execute("SELECT json_extract(data, '$.media_type') FROM work WHERE blob_hash = ? "
                                      'ORDER BY rowid LIMIT 1', (digest,)).fetchone()
            return row[0], row[1], media[0] if media else None

    # ------------------------------------------------------------------ backup

    def backup(self):
        """Write a consistent copy to backups/track-<UTC time>.sqlite through SQLite's backup API; returns its path.

        Refuses to overwrite a file that is there already.
        """
        folder = self.data_dir / BACKUP_DIR
        folder.mkdir(exist_ok=True)
        target = folder / ('track-%s.sqlite' % datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ'))
        try:
            os.close(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
        except FileExistsError:
            raise Refused('A backup %s is there already; it was not overwritten.' % target) from None
        with self.transaction():
            dest = sqlite3.connect(target)
            try:
                self._con.backup(dest)
            finally:
                dest.close()
        return str(target)


# ---------------------------------------------------------------------- a stopped project's record, read from a copy

# What a reader of a copy answers instead of the record (no path: the sentence reaches the browser).
COPY_NOT_A_RECORD = "This project's record is not a database of the tracking service, so it is not read."
COPY_DAMAGED = "This project's record is damaged (SQLite's check of its pages failed), so it is not read."
COPY_EMPTY = "This project's record is empty: nothing was recorded in it before the project stopped."
COPY_NEWER = 'This record was written by a newer lab image: run Rebuild all, under Host → Software, to read it.'
COPY_UNKNOWN = ("This record's tables are not those of the layout the Research page reads (layout %d), so it is not "
                'read.' % LAYOUT_VERSION)


def layout_objects(con):
    """The objects a file's schema names: {(type, name, table)}, read from sqlite_master alone (nothing of them runs)."""
    return set(con.execute('SELECT type, name, tbl_name FROM sqlite_master').fetchall())


def layout_shape(con, objects):
    """What `objects` (a file's own, already found equal to the layout's) hold, without the text that made them:
    {(type, name, table): the columns of a table or an index as the pragmas list them}. Two files of one layout have
    the same shape whatever the comments in that text (a comment of schema.sql changed after records were made with
    it, so the text alone cannot tell a layout). Only the layout's own objects are ever handed here: a pragma over an
    object the layout lacks (a virtual table) could run its module."""
    shape = {}
    for type, name, table in objects:
        if type == 'table':
            cols = con.execute('SELECT * FROM pragma_table_xinfo(?)', (name,)).fetchall()
        elif type == 'index':
            cols = con.execute('SELECT * FROM pragma_index_xinfo(?)', (name,)).fetchall()
        else:
            cols = None     # a trigger or a view: its presence and its name are its shape
        shape[(type, name, table)] = cols
    return shape


# The columns of a vocabulary row, the key (word, type) first.
VOCABULARY_COLUMNS = ('word', 'type', 'from_type', 'to_type', 'reads_back', 'fields', 'description')


def _seed():
    """The vocabulary rows schema.sql seeds, made from it in memory: {(word, type): the row's columns}."""
    con = sqlite3.connect(':memory:')
    try:
        con.executescript(SCHEMA.read_text())
        return {(r[0], r[1]): r for r in con.execute('SELECT %s FROM vocabulary' % ', '.join(VOCABULARY_COLUMNS))}
    finally:
        con.close()


def _layout():
    """(the objects, the shape) of a record of this store's layout, made from schema.sql in memory."""
    con = sqlite3.connect(':memory:')
    try:
        con.executescript(SCHEMA.read_text())
        objects = layout_objects(con)
        return objects, layout_shape(con, objects)
    finally:
        con.close()


class ReadCopy(Store):
    """A copy of a stopped project's record (`track.sqlite`, and `track.sqlite-wal` when there was one, in `data_dir`),
    opened read-only for the read-only reader. The copy came from a project's folder, so it may hold anything the
    project's agents wrote: it is opened with SQLite's settings for a file that cannot be trusted (defensive on, no
    function the schema names, no view and no trigger runs, every cell's size checked, no memory mapping, temporary
    data in memory), its pages are checked first, and it is read only when its layout version is this store's and its
    tables, indexes, triggers and views are exactly those that version's schema makes. Otherwise `Refused`, with one
    of the sentences above. SQLite writes only its own shared-memory file beside the copy (a read of a file that has a
    write-ahead log needs one); the copy itself is never written. Every read of `Store` works on it; nothing writes."""

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / DB_NAME
        self._lock = threading.Lock()
        self._owner = None
        if not self.path.is_file():
            raise Refused(COPY_NOT_A_RECORD)
        con = sqlite3.connect('file:%s?mode=ro' % urllib.parse.quote(str(self.path)), uri=True,
                              isolation_level=None, check_same_thread=False)
        try:
            con.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
            con.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
            con.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW, False)
            con.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
            con.execute('PRAGMA cell_size_check=ON')
            con.execute('PRAGMA mmap_size=0')
            con.execute('PRAGMA temp_store=MEMORY')     # the reader's root is read-only: no temporary file anywhere
            try:
                checked = [r[0] for r in con.execute('PRAGMA quick_check').fetchall()]
                found = con.execute('PRAGMA user_version').fetchone()[0]
                objects = con.execute('SELECT count(*) FROM sqlite_master').fetchone()[0]
            except sqlite3.DatabaseError as e:
                raise Refused(COPY_NOT_A_RECORD if e.sqlite_errorcode == sqlite3.SQLITE_NOTADB else COPY_DAMAGED) from None
            if checked != ['ok']:
                raise Refused(COPY_DAMAGED)
            if found == 0 and objects == 0:
                raise Refused(COPY_EMPTY)
            if found > LAYOUT_VERSION:
                raise Refused(COPY_NEWER)
            try:
                if found != LAYOUT_VERSION:
                    raise Refused(COPY_UNKNOWN)
                objects, shape = _layout()
                # The names first: only when they are exactly the layout's are their columns read.
                if layout_objects(con) != objects or layout_shape(con, objects) != shape:
                    raise Refused(COPY_UNKNOWN)
                types = {w: json.loads(f) for w, f in con.execute("SELECT word, fields FROM vocabulary WHERE type = 'type'")}
                user = con.execute("SELECT id FROM worker WHERE mode = 'researcher'").fetchall()
                project = con.execute("SELECT id FROM work WHERE type = 'scope' AND kind = 'project'").fetchall()
            except (sqlite3.DatabaseError, ValueError, TypeError, RecursionError):
                # TypeError: a type's `fields` that is not text (a number) cannot be parsed as JSON
                raise Refused(COPY_UNKNOWN) from None
            if len(user) != 1 or len(project) != 1:
                raise Refused(COPY_UNKNOWN)
        except BaseException:
            con.close()
            raise
        self._con, self._types, self._user, self._project = con, types, user[0][0], project[0][0]
