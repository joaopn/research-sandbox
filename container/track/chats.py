"""The chats of a researcher project's old sessions, read out of the archives RS's host copied into the import folder.

RS's host copies, from the stopped researcher project's container, the folder of each runtime that holds its chats,
each as one tar archive exactly as `docker cp <container>:<folder> -` writes it (`ARCHIVES`):

- Claude Code's: the folder `projects` of the agent's home `~/.claude/`. A session's chat is `projects/<project
  folder>/<session id>.jsonl`; a helper's is `projects/<project folder>/<session id>/subagents/agent-<agent id>.jsonl`,
  with `agent-<agent id>.meta.json` beside it (its type and the id of the tool call that started it). Every other
  member (the memory folder Claude Code keeps per project, tool results, ...) is no chat and is not read.
- pi's: the folder `sessions` of pi's agent folder `~/.local/share/pi-agent/agent/`. A session's chat is
  `sessions/<project folder>/<start time>_<session id>.jsonl`, whose first line is its header (with its id); a helper's
  is `sessions/<project folder>/<the session's file without its ending>/<run id>/run-<n>/session.jsonl`, with a header
  of its own; the session's chat holds the tool call that started each run (`runtimes.PiReader`). Every other member
  (pi-subagents' `subagent-artifacts`, ...) is no chat and is not read.

An archive is read member by member through the tar file object, and nothing of it is ever written to disk: only a
regular member is read, and a member of any other kind (a folder, a link, a device) is passed over, never followed.
Every chat is read by its runtime's own reader in `runtimes.py`, by the same rules the lab uses for a live session:
the lines that reader skips (a line not written whole, a line that is not a JSON object, and for Claude Code the
entries its rule leaves out) are skipped; what was first asked and the last answer are found by its rules; the bytes
to keep are packed by its `pack`, exactly as it saves a live session's file. A chat's start and end are its earliest
and its latest dated entry.

A chat file that holds lines and yet no dated entry, a pi chat with no header naming its id, and an archive that is
not a tar archive are errors (`ChatsUnreadable`), each a sentence that names the file by its place in the researcher
project's agent home, in plain words (it reaches the browser). An empty chat file is no chat.

Python standard library only.
"""
import os
import re
import stat
import tarfile
from datetime import datetime, timedelta, timezone

from runtimes import READERS, Unreadable, _entry, block_text, whole_lines

# The archive of each runtime's chats in the import folder, and where its top folder lies in the researcher
# project's agent home (for the sentences).
ARCHIVES = {'claude': 'chats-claude.tar', 'pi': 'chats-pi.tar'}
HOMES = {'claude': '~/.claude/', 'pi': '~/.local/share/pi-agent/agent/'}
RUNTIME_WORDS = {'claude': 'Claude Code', 'pi': 'pi'}
TOPS = {'claude': 'projects', 'pi': 'sessions'}
CHAT_ENDING, META_ENDING, HELPER_PREFIX = '.jsonl', '.meta.json', 'agent-'
CLAUDE_HELPERS = 'subagents'
PI_CHILD_FILE, PI_RUN_PREFIX = 'session.jsonl', 'run-'

# The record's times (store.py), and the times the runtimes write (ISO, UTC, with milliseconds and a Z).
RECORD_STAMP = '%Y-%m-%dT%H:%M:%S.%fZ'
# The shell tool of Claude Code (its name in a `tool_use` block; its input's `command` is the command line), and the
# researcher's memory tool, named as a word of that command.
SHELL_TOOL = 'Bash'
MEMORY_TOOL = re.compile(r'(?<![\w./-])rs-memory(?![\w-])')


class ChatsUnreadable(Exception):
    """An archive of chats that cannot be read: `errors`, each a sentence naming a file and what is wrong with it."""

    def __init__(self, errors):
        errors = list(dict.fromkeys(errors))
        super().__init__(' '.join(errors))
        self.errors = errors


def record_time(value):
    """A runtime's time (`2026-12-08T13:55:42.860Z`) as the record writes its times, or None when it is not one."""
    if not isinstance(value, str) or not value.endswith('Z'):
        return None
    try:
        t = datetime.fromisoformat(value[:-1] + '+00:00')
    except ValueError:
        return None
    return t.astimezone(timezone.utc).strftime(RECORD_STAMP)


def whole_seconds(start, end):
    """A window (two record times) widened to whole seconds: its start down, its end up."""
    lo = datetime.strptime(start, RECORD_STAMP).replace(microsecond=0)
    t = datetime.strptime(end, RECORD_STAMP)
    hi = t.replace(microsecond=0) + (timedelta(seconds=1) if t.microsecond else timedelta())
    return lo.strftime(RECORD_STAMP), hi.strftime(RECORD_STAMP)


class Call:
    """A shell tool call of a Claude Code chat whose command names the memory tool: its command, its time, and its
    result's time and text (None while the chat holds no result for it)."""

    def __init__(self, ident, command, at):
        self.id, self.command, self.at = ident, command, at
        self.result_at = self.result = None


class Chat:
    """One chat file as read: its runtime, its id (a Claude Code session's: the file's stem; a helper's: its agent id;
    pi: its header's id), where it lies in the agent home (`where`), its start and end, what was first asked (`brief`),
    its last answer (`last`), its memory tool calls (`calls`, Claude Code), and for a session its helpers (`helpers`,
    Chat each, with `type` and `tool_call`). `pack()` gives the bytes to keep, as its runtime's reader keeps a live
    session's file: (packed bytes, size before packing)."""

    def __init__(self, archive, member, runtime, where):
        self.archive, self.member, self.runtime, self.where = archive, member, runtime, where
        self.id = self.start = self.end = self.brief = self.last = None
        self.calls, self.helpers = [], []
        self.type = self.tool_call = None

    def pack(self):
        return self.archive.pack(self)


def _scan(runtime, f, where, chat):
    """Read one chat member from its open file into `chat`; returns the lines its session's children are read from
    (pi), or None when the file holds no line at all (an empty chat file: no chat). Raises ChatsUnreadable."""
    reader = READERS[runtime]
    any_line, first, kept_launches = False, True, []
    chat.id = None
    calls = {}
    for raw in f:
        if first and runtime == 'pi':
            first = False
            try:
                header = reader.header_of(raw, where)
            except Unreadable:
                header = None
            chat.id = header[reader.HEADER_ID] if header is not None else None
        if raw.strip():
            any_line = True
        for line in whole_lines([raw]):
            if runtime == 'claude':
                line = reader.kept(line)
                if line is None:
                    continue
            elif reader.launch_line(line):
                kept_launches.append(line)
            d = _entry(line)
            if d is None:
                continue
            at = record_time(d.get('timestamp'))
            if at is not None:
                chat.start = at if chat.start is None or at < chat.start else chat.start
                chat.end = at if chat.end is None or at > chat.end else chat.end
            asked = reader.asked(d)
            if asked is not None and chat.brief is None:
                chat.brief = asked
            said = reader.said(d)
            if said is not None:
                chat.last = said
            if runtime == 'claude' and at is not None:
                _calls(reader, d, at, calls, chat)
    if not any_line:
        return None
    if runtime == 'pi' and chat.id is None:
        raise ChatsUnreadable(['%s does not start with the header of a pi session naming its id, which pi writes first '
                               'in every chat, so it cannot be read as a chat.' % where])
    if chat.start is None:
        raise ChatsUnreadable(['%s holds lines and yet no dated entry, which every %s chat has, so it cannot be read '
                               'as a chat.' % (where, RUNTIME_WORDS[runtime])])
    return kept_launches


def _calls(reader, d, at, calls, chat):
    """The memory tool calls an entry starts (an assistant's shell tool call naming the memory tool) or answers (a
    user entry's tool result for one of them), into `calls` (by id) and `chat.calls` (in order)."""
    m = d.get('message')
    content = m.get('content') if isinstance(m, dict) else None
    if not isinstance(content, list):
        return
    for b in content:
        if not isinstance(b, dict):
            continue
        if d.get('type') == reader.ASSISTANT and b.get('type') == reader.TOOL_USE and b.get('name') == SHELL_TOOL:
            command = b.get('input', {}).get('command') if isinstance(b.get('input'), dict) else None
            if isinstance(command, str) and isinstance(b.get('id'), str) and MEMORY_TOOL.search(command) \
                    and b['id'] not in calls:
                calls[b['id']] = Call(b['id'], command, at)
                chat.calls.append(calls[b['id']])
        elif d.get('type') == reader.USER and b.get('type') == reader.TOOL_RESULT:
            call = calls.get(b.get('tool_use_id'))
            if call is not None and call.result_at is None:
                call.result_at, call.result = at, block_text(b.get('content'))


def _parts(name):
    """A member's name as its parts; None when a part is empty, `.` or `..` (no chat has such a name)."""
    parts = name.split('/')
    if parts and parts[-1] == '':
        parts.pop()
    if not parts or any(p in ('', '.', '..') for p in parts):
        return None
    return parts


class Archive:
    """One runtime's archive of chats, read (`chats`: the sessions' chats in the order they started, each with its
    helpers). Read from a file (`open_archive`), its chats can be packed afterwards; read as a stream (`stream`),
    they are read once and cannot be packed."""

    def __init__(self, fileobj, runtime, stream=False):
        self.runtime, self.stream = runtime, stream
        self.home = HOMES[runtime]
        self._file = fileobj
        self.chats = []
        try:
            self._tar = tarfile.open(fileobj=fileobj, mode='r|' if stream else 'r:')
            self._read()
        except (tarfile.TarError, EOFError, OSError) as e:
            raise ChatsUnreadable(['The archive of the researcher project\'s %s chats (%s) cannot be read as a tar '
                                   'archive (%s), so none of its chats was read.'
                                   % (RUNTIME_WORDS[runtime], ARCHIVES[runtime], e)]) from None

    def where(self, name):
        return self.home + name

    def _read(self):
        sessions, helpers, metas, seen, errors = {}, {}, {}, set(), []
        for m in self._tar:
            parts = _parts(m.name)
            if not m.isreg() or parts is None or parts[0] != TOPS[self.runtime]:
                continue
            key = self._kind(parts)
            if key is None:
                continue
            where = self.where('/'.join(parts))
            if where in seen:
                errors.append('%s is in the archive of the researcher project\'s chats twice, so which of the two is '
                              'its chat cannot be told.' % where)
                continue
            seen.add(where)
            f = self._tar.extractfile(m)
            try:
                if key[0] == 'meta':
                    metas[key[1]] = (f.read(), where)
                    continue
                chat = Chat(self, m, self.runtime, where)
                try:
                    launches = _scan(self.runtime, f, where, chat)
                except ChatsUnreadable as e:
                    errors.extend(e.errors)
                    continue
            finally:
                f.close()
            if launches is None:
                continue        # an empty chat file: no chat
            if key[0] == 'session':
                if self.runtime == 'claude':
                    chat.id = parts[2][:-len(CHAT_ENDING)]
                sessions[key[1]] = (chat, launches)
            else:
                if self.runtime == 'claude':
                    chat.id = parts[4][len(HELPER_PREFIX):-len(CHAT_ENDING)]
                helpers.setdefault(key[1][:2], []).append((key[1], chat))
        reader = READERS[self.runtime]
        for owner, found in helpers.items():
            if owner not in sessions:
                continue        # a helper whose session's chat is not in the archive belongs to no session here
            chat, launches = sessions[owner]
            for key, h in found:
                if self.runtime == 'claude':
                    meta = metas.get(key)
                    if meta is not None:
                        try:
                            got = reader.meta_of(*meta)
                        except Unreadable as e:
                            errors.append('%s cannot be read as a helper\'s description: %s' % (meta[1], e.sentence))
                            continue
                        h.type, h.tool_call = got['type'], got['tool_call']
                else:
                    h.tool_call, h.type = reader.started_by(reader.launches(launches), key[2])
                chat.helpers.append(h)
        if errors:
            raise ChatsUnreadable(errors)
        for chat, _ in sessions.values():
            chat.helpers.sort(key=lambda h: (h.start, h.id))
        self.chats = sorted((c for c, _ in sessions.values()), key=lambda c: (c.start, c.id))

    def _kind(self, parts):
        """What a member is, by its place: ('session', key), ('helper', key) or ('meta', key), else None. A helper's
        key starts with its session's key (the project folder and the session's file name without its ending); then a
        Claude Code helper's id, or a pi helper's run and its `run-<n>`."""
        if self.runtime == 'claude':
            if len(parts) == 3 and parts[2].endswith(CHAT_ENDING) and len(parts[2]) > len(CHAT_ENDING):
                return 'session', (parts[1], parts[2][:-len(CHAT_ENDING)])
            if len(parts) == 5 and parts[3] == CLAUDE_HELPERS and parts[4].startswith(HELPER_PREFIX):
                name = parts[4][len(HELPER_PREFIX):]
                for ending, kind in ((META_ENDING, 'meta'), (CHAT_ENDING, 'helper')):
                    if name.endswith(ending) and len(name) > len(ending):
                        return kind, (parts[1], parts[2], name[:-len(ending)])
            return None
        if len(parts) == 3 and parts[2].endswith(CHAT_ENDING) and len(parts[2]) > len(CHAT_ENDING):
            return 'session', (parts[1], parts[2][:-len(CHAT_ENDING)])
        if len(parts) == 6 and parts[5] == PI_CHILD_FILE and parts[4].startswith(PI_RUN_PREFIX):
            return 'helper', (parts[1], parts[2], parts[3], parts[4])
        return None

    def pack(self, chat):
        """The bytes to keep of a chat read from a file, packed by its runtime's reader."""
        if self.stream:
            raise RuntimeError('a chat read from a stream cannot be read again to be packed')
        f = self._tar.extractfile(chat.member)
        try:
            return READERS[self.runtime].pack(f)
        finally:
            f.close()

    def close(self):
        self._file.close()


def open_archive(path, runtime):
    """The archive of a runtime's chats at `path`, read; None when there is none. It is opened without following a
    link and without waiting, and only when it is a regular file. The caller closes it once its chats are kept."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ChatsUnreadable(['The archive of the researcher project\'s %s chats (%s) cannot be opened (%s): the '
                               'import reads only a regular file there, never through a link.'
                               % (RUNTIME_WORDS[runtime], ARCHIVES[runtime], e.strerror)]) from None
    f = os.fdopen(fd, 'rb')
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ChatsUnreadable(['The archive of the researcher project\'s %s chats (%s) is not a regular file.'
                                   % (RUNTIME_WORDS[runtime], ARCHIVES[runtime])])
        return Archive(f, runtime)
    except BaseException:
        f.close()
        raise
