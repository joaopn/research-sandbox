"""What the tracking service reads from an agent runtime's own files: one reader per runtime, one shape for all.

A runtime (Claude Code, pi) writes each session's chat, and each helper's, to a file of its own, one JSON entry per
line. The service never reads those files itself: it asks the runtime's reader in `READERS`, so no path shape or
entry kind of a runtime appears anywhere else. Every reader answers the same questions (the methods of `Reader`):

- `helper_file(session_file, helper)`: where a helper's file lies, from its session's file and its id;
- `last_message(path)`: the text of the last thing the agent said in a file, read from the file's end;
- `brief(path)`: what the file's first user entry asked;
- `helper_meta(helper_file)`: the helper's type and the id of the tool call that started it, or None when the
  runtime has not written them yet;
- `save(path)`: the file as it is kept in the record, with what the runtime's rule leaves out left out, packed
  with zlib: (packed bytes, size before packing).

Each of these reads its file through rules that take an open file or one entry, so that bytes that do not come from a
path (a chat read out of an archive, `chats.py`) are read by the same rules: `said(entry)` and `asked(entry)` (what an
entry said as the agent, what it asked as the user, the rules of `last_message` and `brief`), `meta_of(raw, where)`
(the rule of `helper_meta`) and `pack(f)` (the rule of `save`).

Two more questions come from pi, whose helpers tell the service nothing themselves (its readers' answers for Claude
Code are empty, since Claude Code's hooks name every helper):

- `children(session_file)`: the helpers a session's files show, each with its own id, file, type, the tool call
  that started it and whether it has ended;
- `parent_of(path)`: the session file a helper's file names as its parent, or None when the file is not a
  helper's; and `session_id(path)`, a session's id from its own file.

And one for the Research page, which shows a session's or a helper's whole record:

- `entries(lines, helpers)`: a file's lines (the runtime's own file while it is written, or a saved record) as
  the entries the page shows, in order (`ENTRY_KINDS`, below).

A file is opened without following a link, without waiting (a FIFO would hold the caller), and read only when it
is a regular file (`open_regular`). Python standard library only.
"""
import glob
import json
import os
import stat
import zlib

# How much of a file is read at a time when it is read from its end. The last thing an agent said is usually in
# the last few entries, a few kilobytes, so one read mostly finds it; an entry longer than this is joined from
# several reads. At half the value a long last entry costs a few more reads; at ten times the value every look at
# a file's end reads (and splits) far more than it uses. It is a read size, not a limit: the whole file is read if
# the answer lies at its start.
READ_CHUNK = 1 << 16


class Unreadable(Exception):
    """A runtime's file that is there but cannot be read as one. `sentence` says what was found."""

    def __init__(self, sentence):
        super().__init__(sentence)
        self.sentence = sentence


class Incomplete(Unreadable):
    """A runtime's file that is there but not complete JSON yet (the runtime may still be writing it)."""


def open_regular(path):
    """The file at `path`, opened for reading in binary: never through a link, never waiting, only a regular file.

    Raises FileNotFoundError when there is nothing at `path`, `Unreadable` for anything else that is wrong.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise
    except OSError as e:
        if os.path.islink(path):
            raise Unreadable('%s is a link; the tracking service reads only the file itself.' % path) from None
        raise Unreadable('%s could not be opened (%s).' % (path, e.strerror)) from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Unreadable('%s is not a regular file.' % path)
        return os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise


def lines_from_end(f):
    """The lines of an open binary file, last first, without their line ends; read in chunks from the end."""
    pos = os.fstat(f.fileno()).st_size
    tail = b''
    while pos > 0:
        n = min(READ_CHUNK, pos)
        pos -= n
        f.seek(pos)
        parts = (f.read(n) + tail).split(b'\n')
        tail = parts[0]
        for line in reversed(parts[1:]):
            if line:
                yield line
    if tail:
        yield tail


def _entry(line):
    """One line as a JSON object, or None when it is not one (a line being written, a blank line)."""
    try:
        d = json.loads(line)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def compact(entry):
    """An entry written again: compact separators, non-ASCII kept as it is (the runtimes write their files so)."""
    # A lone surrogate (a `\ud800` escape in the file) has no UTF-8 form: it is written back as that escape, so one
    # character never stops a whole record from being saved.
    return json.dumps(entry, ensure_ascii=False, separators=(',', ':')).encode('utf-8', 'backslashreplace')


# ------------------------------------------------------------------ a record parsed for showing
#
# What the page shows of a record: a list of entries in the file's order, each a dict with `kind` and its fields:
#   user     {text}                        what the user said (in a helper's record: what its session asked)
#   agent    {text}                        what the agent said
#   call     {tool, input, short}          a tool call: the tool's name, its input as given, a one-line form
#   result   {text, failed}                what a tool returned, as text, and whether it failed
#   think    {text}                        the agent's thinking ('' when the runtime kept none of its words)
#   runtime  {what, text}                  any other entry: the runtime's word for its kind, and its text
#   helper   {worker, name, placed}        a helper started here (its worker id and name); `placed` is False for
#                                          a helper whose starting call this record does not hold (shown at the end)
# Each runtime's reader turns its own entries into these; nothing outside this module knows their shapes.
ENTRY_KINDS = ('user', 'agent', 'call', 'result', 'think', 'runtime', 'helper')

# The fields of a tool's input that say in one line what a call does, in the order they are looked for: a shell
# command, the file it reads or writes, what it searches for, where it goes, what a helper is to do. The names
# are the ones Claude Code's and pi's own tools give their inputs. An input with none of them is shown by its first
# text field, or as JSON.
SHORT_FIELDS = ('command', 'file_path', 'path', 'pattern', 'url', 'query', 'description', 'agent', 'task', 'prompt')
IMAGE_TEXT = '[an image]'       # what an image in a message or a tool's result shows as: the page shows text only


def whole_lines(lines):
    """The lines of a file that are written whole, without their line ends. A last line without its newline is
    still being written: it is not an entry yet, and is skipped."""
    for line in lines:
        if line.endswith(b'\n'):
            yield line[:-1]


def _text(s):
    return s.decode('utf-8', 'replace') if isinstance(s, bytes) else s


def short_form(input):
    """A tool call's input in one line: the first line of its first field in `SHORT_FIELDS`, else of its first
    text field, else the input as JSON."""
    if isinstance(input, dict):
        for k in SHORT_FIELDS:
            if isinstance(input.get(k), str) and input[k].strip():
                return input[k].strip().split('\n', 1)[0]
        for v in input.values():
            if isinstance(v, str) and v.strip():
                return v.strip().split('\n', 1)[0]
    return _text(compact(input))


def block_text(content):
    """A message's or a tool result's content as text. Both runtimes write it as a text or a list of blocks, a
    text block being {"type": "text", "text": ...}: the texts, an image as `IMAGE_TEXT`, any other block by its type."""
    if isinstance(content, str):
        return content
    parts = []
    for b in content if isinstance(content, list) else ():
        if not isinstance(b, dict):
            continue
        if b.get('type') == 'text' and isinstance(b.get('text'), str):
            parts.append(b['text'])
        elif b.get('type') == 'image':
            parts.append(IMAGE_TEXT)
        else:
            parts.append('[%s]' % b.get('type'))
    return '\n'.join(parts)


def runtime_entry(what, text):
    return {'kind': 'runtime', 'what': what, 'text': text if isinstance(text, str) else _text(compact(text))}


def place_helpers(entries, helpers):
    """`entries` with a `helper` entry after the call that started each helper (a call entry carries the call's id
    in `call_id` until here). `helpers`: the session's helpers in the order they started, each {'worker', 'name',
    'tool_call'}. A helper whose call is not among the entries comes at the end, marked as not placed."""
    waiting = {}
    for h in helpers:
        waiting.setdefault(h.get('tool_call'), []).append(h)
    out = []
    for e in entries:
        call = e.pop('call_id', None)
        out.append(e)
        if e['kind'] == 'call' and call is not None and call in waiting:
            out.extend({'kind': 'helper', 'worker': h['worker'], 'name': h['name'], 'placed': True}
                       for h in waiting.pop(call))
    left = {id(h) for hs in waiting.values() for h in hs}
    out.extend({'kind': 'helper', 'worker': h['worker'], 'name': h['name'], 'placed': False}
               for h in helpers if id(h) in left)
    return out


class Reader:
    """The questions the service asks a runtime's files; each runtime's reader answers all of them."""

    name = None

    def helper_file(self, session_file, helper):
        raise NotImplementedError

    def last_message(self, path):
        raise NotImplementedError

    def brief(self, path):
        raise NotImplementedError

    def helper_meta(self, helper_file):
        raise NotImplementedError

    def save(self, path):
        raise NotImplementedError

    def children(self, session_file):
        """The helpers found in a session's files: a list of {'id', 'file', 'type', 'tool_call', 'ended'}."""
        return []

    def parent_of(self, path):
        """The session file that the helper's file at `path` names as its parent; None when it is not a helper's."""
        return None

    def session_id(self, path):
        raise NotImplementedError

    def entries(self, lines, helpers):
        """A file's lines (bytes, with their line ends: an open file, or a saved record's lines) as the entries the
        page shows, in order, with each of `helpers` placed at its call (see `place_helpers`)."""
        raise NotImplementedError


class ClaudeReader(Reader):
    """Claude Code's files (read on Claude Code 2.1.339).

    A session's file is `~/.claude/projects/<folder>/<session id>.jsonl`; its helpers' files lie in the folder of
    the same name without the ending, as `subagents/agent-<agent id>.jsonl`, each with `agent-<agent id>.meta.json`
    beside it (the helper's type and the id of the tool call that started it). Entries carry a `type`; `user` and
    `assistant` entries carry a `message` whose `content` is a text or a list of blocks.
    """

    name = 'claude'

    SUBAGENTS = 'subagents'
    HELPER_FILE = 'agent-%s.jsonl'
    META_ENDING = '.meta.json'
    META_TYPE = 'agentType'                 # the helper's type, in its .meta.json
    META_TOOL_CALL = 'toolUseId'            # the id of the Agent tool call that started it, in its .meta.json

    # What is left out when a file is saved. The rule names what is dropped, so a kind a later version adds is kept.
    # Whole entries of these types: copies of what was sent to the model at each request, and their bookkeeping.
    LEFT_OUT_ENTRIES = ('api-request-blob', 'api-request', 'api-request-shape', 'data-flow-records')
    # Whole `attachment` entries whose attachment is of these types: instruction files, rule files, skill lists,
    # the environment, and the listings and deltas of tools, agents and MCP instructions, attached to turns again
    # and again. Every other attachment is kept (`queued_command`, what the user typed while the agent worked, and
    # `file`, a file the user attached, among them).
    ATTACHMENT = 'attachment'
    LEFT_OUT_ATTACHMENTS = ('nested_memory', 'instructions', 'prompt_snapshot', 'skill_listing', 'environment',
                            'deferred_tools_record', 'deferred_tools_delta', 'agent_listing_delta',
                            'mcp_instructions_delta')
    # Fields of a kept entry: a second, structured copy of what a tool returned, and the tool inputs as sent.
    LEFT_OUT_FIELDS = ('toolUseResult', 'wireToolInputs')
    # The signature of a thinking block.
    THINKING, SIGNATURE = 'thinking', 'signature'
    # The bytes of an image block (`{"type": "image", "source": {"data": <base64>, ...}}`), wherever it sits in a
    # kept entry; the note put in their place says how many characters the data had.
    IMAGE, IMAGE_SOURCE, IMAGE_DATA, IMAGE_NOTE = 'image', 'source', 'data', 'data_left_out'

    USER, ASSISTANT, TEXT = 'user', 'assistant', 'text'
    # How a `user` entry that is a slash command's own text starts (`<command-message>…` or `<command-name>…`), or
    # its output (`<local-command-stdout>…`, e.g. after `/model`): what Claude Code writes for the command, not
    # something the user said.
    SLASH_COMMAND = ('<command-message>', '<command-name>', '<local-command-stdout>')

    def helper_file(self, session_file, helper):
        stem = session_file[:-len('.jsonl')] if session_file.endswith('.jsonl') else session_file
        return os.path.join(stem, self.SUBAGENTS, self.HELPER_FILE % helper)

    def _texts(self, content):
        if isinstance(content, str):
            return [content]
        if isinstance(content, list):
            return [b['text'] for b in content if isinstance(b, dict) and b.get('type') == self.TEXT
                    and isinstance(b.get('text'), str)]
        return []

    def said(self, d):
        """What an entry (a JSON object, or None) said as the agent: the text of an `assistant` entry that says
        something, else None."""
        if d is None or d.get('type') != self.ASSISTANT or not isinstance(d.get('message'), dict):
            return None
        texts = self._texts(d['message'].get('content'))
        return '\n'.join(texts) if texts else None

    def asked(self, d):
        """What an entry asked as the user: the text of a `user` entry that says something (not a tool's result, not a
        meta entry, not a slash command's own text), else None."""
        if d is None or d.get('type') != self.USER or d.get('isMeta') or not isinstance(d.get('message'), dict):
            return None
        texts = self._texts(d['message'].get('content'))
        if texts and not '\n'.join(texts).lstrip().startswith(self.SLASH_COMMAND):
            return '\n'.join(texts)
        return None

    def last_message(self, path):
        """The text of the last `assistant` entry that says something, or None when the file holds none."""
        with open_regular(path) as f:
            for line in lines_from_end(f):
                said = self.said(_entry(line))
                if said is not None:
                    return said
        return None

    def brief(self, path):
        """The text of the first `user` entry that says something (`asked`)."""
        with open_regular(path) as f:
            for line in f:
                asked = self.asked(_entry(line))
                if asked is not None:
                    return asked
        return None

    def meta_of(self, raw, where):
        """{'type': ..., 'tool_call': ...} from the bytes of a helper's .meta.json; `where` names the file in a refusal."""
        try:
            meta = json.loads(raw)
        except ValueError:
            raise Incomplete('%s is not JSON.' % where) from None
        if not isinstance(meta, dict):
            raise Unreadable('%s does not hold a JSON object.' % where)
        return {'type': meta.get(self.META_TYPE), 'tool_call': meta.get(self.META_TOOL_CALL)}

    def helper_meta(self, helper_file):
        """{'type': ..., 'tool_call': ...} from the .meta.json beside the helper's file; None while it is not there."""
        stem = helper_file[:-len('.jsonl')] if helper_file.endswith('.jsonl') else helper_file
        path = stem + self.META_ENDING
        try:
            f = open_regular(path)
        except FileNotFoundError:
            return None
        with f:
            raw = f.read()
        return self.meta_of(raw, path)

    def _drop_images(self, x):
        """Replace the data of every image block inside `x` by its length; True when something was replaced."""
        changed = False
        if isinstance(x, dict):
            source = x.get(self.IMAGE_SOURCE)
            if x.get('type') == self.IMAGE and isinstance(source, dict) and self.IMAGE_DATA in source:
                data = source.pop(self.IMAGE_DATA)
                source[self.IMAGE_NOTE] = len(data) if isinstance(data, str) else len(compact(data))
                changed = True
            for v in x.values():
                changed = self._drop_images(v) or changed
        elif isinstance(x, list):
            for v in x:
                changed = self._drop_images(v) or changed
        return changed

    def kept(self, line):
        """One line of a file as it is saved: the bytes to write (without the line end), or None to leave it out."""
        d = _entry(line)
        if d is None:
            return line
        t = d.get('type')
        if t in self.LEFT_OUT_ENTRIES:
            return None
        if t == self.ATTACHMENT and isinstance(d.get(self.ATTACHMENT), dict) \
                and d[self.ATTACHMENT].get('type') in self.LEFT_OUT_ATTACHMENTS:
            return None
        changed = False
        for field in self.LEFT_OUT_FIELDS:
            if field in d:
                del d[field]
                changed = True
        message = d.get('message')
        if isinstance(message, dict) and isinstance(message.get('content'), list):
            for b in message['content']:
                if isinstance(b, dict) and b.get('type') == self.THINKING and self.SIGNATURE in b:
                    del b[self.SIGNATURE]
                    changed = True
        changed = self._drop_images(d) or changed
        return compact(d) if changed else line

    def pack(self, f):
        """An open binary file as it is kept in the record (`kept`, line by line), packed: (packed bytes, size before
        packing)."""
        packer, size, out = zlib.compressobj(), 0, []
        for raw in f:
            line = raw[:-1] if raw.endswith(b'\n') else raw
            kept = self.kept(line)
            if kept is None:
                continue
            kept += b'\n'
            size += len(kept)
            out.append(packer.compress(kept))
        out.append(packer.flush())
        return b''.join(out), size

    def save(self, path):
        with open_regular(path) as f:
            return self.pack(f)

    # What the runtime writes in the user's name that the user did not type, known by the tag its text starts
    # with: a slash command's name and output, the caveat before it, a background task's end, a reminder, a shell
    # command typed after "!" and its output. Each is a `runtime` entry, named by its tag. Entries marked `isMeta`
    # (instructions and reminders the runtime adds) and `isCompactSummary` (the summary that replaces the earlier
    # conversation after a compaction) are `runtime` entries too.
    RUNTIME_TAGS = ('command-name', 'command-message', 'command-args', 'local-command-stdout', 'local-command-stderr',
                    'local-command-caveat', 'task-notification', 'system-reminder', 'bash-input', 'bash-stdout',
                    'bash-stderr')
    META, COMPACT_SUMMARY, API_ERROR = 'isMeta', 'isCompactSummary', 'isApiErrorMessage'
    TOOL_USE, TOOL_RESULT, REDACTED_THINKING = 'tool_use', 'tool_result', 'redacted_thinking'
    SYSTEM, QUEUED = 'system', 'queued_command'     # a `system` entry's `subtype`; what the user typed while it worked

    def _runtime_tag(self, text):
        t = text.lstrip()
        for tag in self.RUNTIME_TAGS:
            if t.startswith('<%s>' % tag):
                return tag
        return None

    def _said_by_user(self, text):
        tag = self._runtime_tag(text)
        return runtime_entry(tag, text) if tag else {'kind': 'user', 'text': text}

    def _shown(self, d):
        t, m = d.get('type'), d.get('message')
        if t == self.USER and isinstance(m, dict):
            content = m.get('content')
            if d.get(self.META) or d.get(self.COMPACT_SUMMARY):
                return [runtime_entry('meta' if d.get(self.META) else 'compaction summary', block_text(content))]
            if isinstance(content, str):
                return [self._said_by_user(content)]
            out = []
            for b in content if isinstance(content, list) else ():
                if not isinstance(b, dict):
                    continue
                if b.get('type') == self.TOOL_RESULT:
                    out.append({'kind': 'result', 'text': block_text(b.get('content')), 'failed': bool(b.get('is_error'))})
                elif b.get('type') == self.TEXT and isinstance(b.get('text'), str):
                    out.append(self._said_by_user(b['text']))
                elif b.get('type') == self.IMAGE:
                    out.append({'kind': 'user', 'text': IMAGE_TEXT})
                else:
                    out.append(runtime_entry('user ' + str(b.get('type')), b))
            return out
        if t == self.ASSISTANT and isinstance(m, dict):
            if d.get(self.API_ERROR):
                return [runtime_entry('error', block_text(m.get('content')))]
            out = []
            for b in m.get('content') if isinstance(m.get('content'), list) else ():
                if not isinstance(b, dict):
                    continue
                k = b.get('type')
                if k == self.TEXT and isinstance(b.get('text'), str):
                    out.append({'kind': 'agent', 'text': b['text']})
                elif k == self.THINKING:
                    out.append({'kind': 'think', 'text': b.get('thinking') if isinstance(b.get('thinking'), str) else ''})
                elif k == self.REDACTED_THINKING:
                    out.append({'kind': 'think', 'text': ''})
                elif k == self.TOOL_USE:
                    out.append({'kind': 'call', 'tool': b.get('name'), 'input': b.get('input'),
                                'short': short_form(b.get('input')), 'call_id': b.get('id')})
                else:
                    out.append(runtime_entry('agent ' + str(k), b))
            return out
        if t == self.ATTACHMENT and isinstance(d.get(self.ATTACHMENT), dict):
            a = d[self.ATTACHMENT]
            if a.get('type') == self.QUEUED and isinstance(a.get('prompt'), str):
                return [self._said_by_user(a['prompt'])]
            return [runtime_entry('attachment: %s' % a.get('type'), a)]
        if t == self.SYSTEM:
            return [runtime_entry(d.get('subtype') or t, d['content'] if isinstance(d.get('content'), str) else d)]
        return [runtime_entry(str(t), d)]

    def entries(self, lines, helpers):
        """Claude Code's entries as the page shows them. Each line is first made what saving makes of it (`kept`),
        so the runtime's own file and its saved record give the same entries."""
        out = []
        for line in whole_lines(lines):
            line = self.kept(line)
            if line is None:
                continue
            d = _entry(line)
            out.extend(self._shown(d) if d is not None else [runtime_entry('a line that is not JSON', _text(line))])
        return place_helpers(out, helpers)


class PiReader(Reader):
    """pi's files (read on pi 1.6.1 with pi-subagents 0.84.0).

    A session's file is `<sessions folder>/<start time>_<session id>.jsonl`. Its first line is a header (`type`
    `session`) with the session's `id`; every other line is an entry. A helper (a child the `subagent` tool started)
    writes a file of its own from its first second, `<the session's file without its ending>/<run id>/run-<n>/
    session.jsonl`, whose header names the session's file as `parentSession`. A helper's commands tell the service
    nothing about it (a foreground child's carry no marker at all), so its row comes from these files: the session's
    file holds the `subagent` tool call that started the child (its `agent` is the child's type), the tool's result
    that names the run (for a foreground child, that result is its end; for a background child it is the launch,
    whose details carry `asyncId`), and, for a background child, a `subagent-notify` entry naming the run at its end.
    Messages are `message` entries whose `message` has a `role` and a `content` of blocks.
    """

    name = 'pi'

    ENDING = '.jsonl'
    HEADER, HEADER_ID, HEADER_PARENT = 'session', 'id', 'parentSession'
    CHILD_FILE, RUN_PREFIX = 'session.jsonl', 'run-'
    MESSAGE, USER, ASSISTANT, TOOL_RESULT, TEXT, TOOL_CALL = 'message', 'user', 'assistant', 'toolResult', 'text', 'toolCall'
    SUBAGENT_TOOL = 'subagent'              # the tool that starts a child; its call's `arguments.agent` is the type
    LAUNCH = 'asyncId'                      # in the details of the tool's result that launched a background child
    CUSTOM_MESSAGE, NOTIFY = 'custom_message', 'subagent-notify'    # a background child's end, `details.runs[].runId`

    def _texts(self, content):
        if isinstance(content, str):
            return [content]
        if isinstance(content, list):
            return [b['text'] for b in content if isinstance(b, dict) and b.get('type') == self.TEXT
                    and isinstance(b.get('text'), str)]
        return []

    def _said(self, d, role):
        """The text of a message entry of this role, or None."""
        if d is None or d.get('type') != self.MESSAGE or not isinstance(d.get('message'), dict) \
                or d['message'].get('role') != role:
            return None
        texts = self._texts(d['message'].get('content'))
        return '\n'.join(texts) if texts else None

    def said(self, d):
        """What an entry said as the agent: the text of an assistant message that says something, else None."""
        return self._said(d, self.ASSISTANT)

    def asked(self, d):
        """What an entry asked as the user: the text of a user message, else None."""
        return self._said(d, self.USER)

    def last_message(self, path):
        """The text of the last assistant message that says something, or None when the file holds none."""
        with open_regular(path) as f:
            for line in lines_from_end(f):
                said = self.said(_entry(line))
                if said is not None:
                    return said
        return None

    def brief(self, path):
        """The text of the first user message (for a helper, the task it was given)."""
        with open_regular(path) as f:
            for line in f:
                asked = self.asked(_entry(line))
                if asked is not None:
                    return asked
        return None

    def header_of(self, line, where):
        """The header a file's first line (bytes, with its line end) holds, or None while it is not written whole yet;
        `where` names the file in a refusal."""
        if not line.endswith(b'\n'):
            return None
        d = _entry(line)
        if d is None or d.get('type') != self.HEADER or not isinstance(d.get(self.HEADER_ID), str):
            raise Unreadable('%s does not start with a pi session header.' % where)
        return d

    def _header(self, path):
        """A file's header, or None while its first line is not written whole yet."""
        with open_regular(path) as f:
            line = f.readline()
        return self.header_of(line, path)

    def session_id(self, path):
        header = self._header(path)
        if header is None:
            raise Unreadable('%s has no session header written yet.' % path)
        return header[self.HEADER_ID]

    def _child_files(self, session_file):
        stem = session_file[:-len(self.ENDING)] if session_file.endswith(self.ENDING) else session_file
        return sorted(glob.glob(os.path.join(glob.escape(stem), '*', self.RUN_PREFIX + '*', self.CHILD_FILE)))

    @staticmethod
    def _run_id(child_file):
        """The run a child's file belongs to: the folder above its `run-<n>`."""
        return os.path.basename(os.path.dirname(os.path.dirname(child_file)))

    def started_by(self, launches, run_id):
        """(the id of the tool call that started a run, the type it names) from `launches`."""
        call, _ = self._started_by(launches, run_id)
        return call, launches[0].get(call)

    def launch_line(self, line):
        """Whether a line can say something about a child (`launches` reads no other line)."""
        return self.SUBAGENT_TOOL.encode() in line

    def launches(self, lines):
        """What a session's lines (an open file, or some of its lines) say about the children it started, in one pass.

        (calls, results, notified): the `subagent` tool calls by id with the agent each names; each `subagent`
        tool result in order as (call id, it launched a background child, its line); the run ids that
        `subagent-notify` entries name.
        """
        calls, results, notified = {}, [], set()
        for line in lines:
            if not self.launch_line(line):
                continue            # every entry read below names the tool; the rest is never parsed
            d = _entry(line)
            if d is None:
                continue
            if d.get('type') == self.CUSTOM_MESSAGE and d.get('customType') == self.NOTIFY:
                runs = (d.get('details') or {}).get('runs') if isinstance(d.get('details'), dict) else None
                for r in runs if isinstance(runs, list) else ():
                    if isinstance(r, dict) and isinstance(r.get('runId'), str):
                        notified.add(r['runId'])
                continue
            m = d.get('message') if d.get('type') == self.MESSAGE else None
            if not isinstance(m, dict):
                continue
            if m.get('role') == self.ASSISTANT and isinstance(m.get('content'), list):
                for b in m['content']:
                    if isinstance(b, dict) and b.get('type') == self.TOOL_CALL and b.get('name') == self.SUBAGENT_TOOL \
                            and isinstance(b.get('id'), str):
                        args = b.get('arguments') if isinstance(b.get('arguments'), dict) else {}
                        calls[b['id']] = args.get('agent') if isinstance(args.get('agent'), str) else None
            elif m.get('role') == self.TOOL_RESULT and m.get('toolName') == self.SUBAGENT_TOOL:
                details = m.get('details') if isinstance(m.get('details'), dict) else {}
                results.append((m.get('toolCallId'), self.LAUNCH in details, line))
        return calls, results, notified

    def _launches(self, session_file):
        with open_regular(session_file) as f:
            return self.launches(f)

    def _started_by(self, launches, run_id):
        """(the id of the tool call that started the run, the run has ended) from `_launches`.

        The call is the one whose result first names the run: a later result may name it too (a status check).
        That result ends a foreground child (a failed one's result names the run only in its text); a background
        child ends with the `subagent-notify` entry that names it. While a foreground child runs its call has no
        result yet: it is the one `subagent` call still waiting for its result, when there is exactly one.
        """
        calls, results, notified = launches
        needle = run_id.encode()
        for call, launch, line in results:
            if needle in line:
                return call, (not launch) or run_id in notified
        answered = {call for call, _, _ in results}
        waiting = [c for c in calls if c not in answered]
        return (waiting[0] if len(waiting) == 1 else None), run_id in notified

    def helper_file(self, session_file, helper):
        for path in self._child_files(session_file):
            header = self._header(path)
            if header is not None and header[self.HEADER_ID] == helper:
                return path
        return None

    def helper_meta(self, helper_file):
        """{'type': ..., 'tool_call': ...} from the session's file the helper's file names; None while either file
        is not there (or the helper's header is not written yet)."""
        header = self._header(helper_file)
        parent = header and header.get(self.HEADER_PARENT)
        if not isinstance(parent, str):
            return None
        try:
            launches = self._launches(parent)
        except FileNotFoundError:
            return None
        call, _ = self._started_by(launches, self._run_id(helper_file))
        return {'type': launches[0].get(call), 'tool_call': call}

    def children(self, session_file):
        files = self._child_files(session_file)
        if not files:
            return []
        launches = self._launches(session_file)
        out = []
        for path in files:
            header = self._header(path)
            if header is None:
                continue            # a child that is starting: the next look finds it
            call, ended = self._started_by(launches, self._run_id(path))
            out.append({'id': header[self.HEADER_ID], 'file': path, 'type': launches[0].get(call), 'tool_call': call,
                        'ended': ended})
        return out

    def parent_of(self, path):
        """The session file a child's file names, when `path` has a child's shape; None when it has not."""
        if os.path.basename(path) != self.CHILD_FILE \
                or not os.path.basename(os.path.dirname(path)).startswith(self.RUN_PREFIX):
            return None
        header = self._header(path)
        parent = header and header.get(self.HEADER_PARENT)
        if not isinstance(parent, str) or not parent:
            raise Unreadable('%s has the shape of a pi helper\'s file but names no session it belongs to.' % path)
        return parent

    # For showing: a thinking block; the system message (the prompt in named sections, and the tools it adds); the
    # entries whose words are a summary (a compaction, a summary of a branch left); a custom entry's own word.
    THINKING, SYSTEM = 'thinking', 'system'
    SUMMARY_ENTRIES = ('compaction', 'branch_summary')
    CUSTOM = 'custom'

    def _system_text(self, m):
        """The system message's words: its content, its sections, and the names of the tools it adds."""
        parts = [block_text(m.get('content'))]
        sections = m.get('sections') if isinstance(m.get('sections'), dict) else {}
        parts += [v for v in sections.values() if isinstance(v, str)]
        added = m.get('toolsAdded') if isinstance(m.get('toolsAdded'), list) else []   # anything but a list: none
        tools = [t.get('name') for t in added if isinstance(t, dict) and isinstance(t.get('name'), str)]
        if tools:
            parts.append('Tools added: ' + ', '.join(tools))
        return '\n\n'.join(p for p in parts if p)

    def _shown(self, d):
        t = d.get('type')
        m = d.get('message') if t == self.MESSAGE else None
        if isinstance(m, dict):
            role = m.get('role')
            if role == self.USER:
                return [{'kind': 'user', 'text': block_text(m.get('content'))}]
            if role == self.ASSISTANT:
                out = []
                for b in m.get('content') if isinstance(m.get('content'), list) else ():
                    if not isinstance(b, dict):
                        continue
                    k = b.get('type')
                    if k == self.TEXT and isinstance(b.get('text'), str):
                        out.append({'kind': 'agent', 'text': b['text']})
                    elif k == self.THINKING:
                        out.append({'kind': 'think', 'text': b.get('thinking') if isinstance(b.get('thinking'), str) else ''})
                    elif k == self.TOOL_CALL:
                        out.append({'kind': 'call', 'tool': b.get('name'), 'input': b.get('arguments'),
                                    'short': short_form(b.get('arguments')), 'call_id': b.get('id')})
                    else:
                        out.append(runtime_entry('agent ' + str(k), b))
                if isinstance(m.get('errorMessage'), str) and m['errorMessage']:
                    out.append(runtime_entry('error', m['errorMessage']))
                return out
            if role == self.TOOL_RESULT:
                return [{'kind': 'result', 'text': block_text(m.get('content')), 'failed': bool(m.get('isError'))}]
            if role == self.SYSTEM:
                return [runtime_entry('system prompt', self._system_text(m))]
            return [runtime_entry('message: %s' % role, m)]
        if t == self.CUSTOM_MESSAGE:
            return [runtime_entry(str(d.get('customType') or t), block_text(d.get('content')))]
        if t in self.SUMMARY_ENTRIES and isinstance(d.get('summary'), str):
            return [runtime_entry(t, d['summary'])]
        if t == self.CUSTOM:
            return [runtime_entry('%s: %s' % (t, d.get('customType')), d)]
        return [runtime_entry(str(t), d)]

    def entries(self, lines, helpers):
        """pi's entries as the page shows them. Entries form a tree (each names its parent); the branch shown is
        the one that ends at the file's last entry. The header and anything without an id of its own is not part
        of the tree and is shown where it stands."""
        parsed = [(_entry(line), line) for line in whole_lines(lines)]

        def in_tree(d):
            return d is not None and d.get('type') != self.HEADER and isinstance(d.get('id'), str)

        by_id = {d['id']: d for d, _ in parsed if in_tree(d)}
        branch, d = set(), next((d for d, _ in reversed(parsed) if in_tree(d)), None)
        while d is not None and d['id'] not in branch:
            branch.add(d['id'])
            parent = d.get('parentId')
            d = by_id.get(parent) if isinstance(parent, str) else None
        out = []
        for d, line in parsed:
            if d is None:
                out.append(runtime_entry('a line that is not JSON', _text(line)))
            elif not in_tree(d) or d['id'] in branch:
                out.extend(self._shown(d))
        return place_helpers(out, helpers)

    def pack(self, f):
        """pi leaves nothing out: an open binary file as it is, byte for byte, packed: (packed bytes, size before
        packing)."""
        packer, size, out = zlib.compressobj(), 0, []
        while True:
            chunk = f.read(READ_CHUNK)
            if not chunk:
                break
            size += len(chunk)
            out.append(packer.compress(chunk))
        out.append(packer.flush())
        return b''.join(out), size

    def save(self, path):
        with open_regular(path) as f:
            return self.pack(f)


READERS = {r.name: r for r in (ClaudeReader(), PiReader())}
