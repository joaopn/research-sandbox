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

Two more questions come from pi, whose helpers tell the service nothing themselves (its readers' answers for Claude
Code are empty, since Claude Code's hooks name every helper):

- `children(session_file)`: the helpers a session's files show, each with its own id, file, type, the tool call
  that started it and whether it has ended;
- `parent_of(path)`: the session file a helper's file names as its parent, or None when the file is not a
  helper's; and `session_id(path)`, a session's id from its own file.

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

    def last_message(self, path):
        """The text of the last `assistant` entry that says something, or None when the file holds none."""
        with open_regular(path) as f:
            for line in lines_from_end(f):
                d = _entry(line)
                if d is None or d.get('type') != self.ASSISTANT or not isinstance(d.get('message'), dict):
                    continue
                texts = self._texts(d['message'].get('content'))
                if texts:
                    return '\n'.join(texts)
        return None

    def brief(self, path):
        """The text of the first `user` entry that says something (not a tool's result, not a meta entry, not a slash
        command's own text)."""
        with open_regular(path) as f:
            for line in f:
                d = _entry(line)
                if d is None or d.get('type') != self.USER or d.get('isMeta') or not isinstance(d.get('message'), dict):
                    continue
                texts = self._texts(d['message'].get('content'))
                if texts and not '\n'.join(texts).lstrip().startswith(self.SLASH_COMMAND):
                    return '\n'.join(texts)
        return None

    def helper_meta(self, helper_file):
        """{'type': ..., 'tool_call': ...} from the .meta.json beside the helper's file; None while it is not there."""
        stem = helper_file[:-len('.jsonl')] if helper_file.endswith('.jsonl') else helper_file
        path = stem + self.META_ENDING
        try:
            f = open_regular(path)
        except FileNotFoundError:
            return None
        with f:
            try:
                meta = json.loads(f.read())
            except ValueError:
                raise Incomplete('%s is not JSON.' % path) from None
        if not isinstance(meta, dict):
            raise Unreadable('%s does not hold a JSON object.' % path)
        return {'type': meta.get(self.META_TYPE), 'tool_call': meta.get(self.META_TOOL_CALL)}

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

    def save(self, path):
        packer, size, out = zlib.compressobj(), 0, []
        with open_regular(path) as f:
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

    def last_message(self, path):
        """The text of the last assistant message that says something, or None when the file holds none."""
        with open_regular(path) as f:
            for line in lines_from_end(f):
                said = self._said(_entry(line), self.ASSISTANT)
                if said is not None:
                    return said
        return None

    def brief(self, path):
        """The text of the first user message (for a helper, the task it was given)."""
        with open_regular(path) as f:
            for line in f:
                said = self._said(_entry(line), self.USER)
                if said is not None:
                    return said
        return None

    def _header(self, path):
        """A file's header, or None while its first line is not written whole yet."""
        with open_regular(path) as f:
            line = f.readline()
        if not line.endswith(b'\n'):
            return None
        d = _entry(line)
        if d is None or d.get('type') != self.HEADER or not isinstance(d.get(self.HEADER_ID), str):
            raise Unreadable('%s does not start with a pi session header.' % path)
        return d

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

    def _launches(self, session_file):
        """What a session's file says about the children it started, in one pass over the file.

        (calls, results, notified): the `subagent` tool calls by id with the agent each names; each `subagent`
        tool result in order as (call id, it launched a background child, its line); the run ids that
        `subagent-notify` entries name.
        """
        calls, results, notified = {}, [], set()
        name = self.SUBAGENT_TOOL.encode()
        with open_regular(session_file) as f:
            for line in f:
                if name not in line:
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

    def save(self, path):
        """pi leaves nothing out: the file as it is, byte for byte."""
        packer, size, out = zlib.compressobj(), 0, []
        with open_regular(path) as f:
            while True:
                chunk = f.read(READ_CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                out.append(packer.compress(chunk))
        out.append(packer.flush())
        return b''.join(out), size


READERS = {r.name: r for r in (ClaudeReader(), PiReader())}
