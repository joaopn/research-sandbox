"""The research tracking service: the one verb list, who may call each verb, and the port that serves them.

Agents call it through the command `rs-track`, which sends its words, its folder, its pid and who is calling as
one JSON request to `POST /call`; the answer is JSON with the exit code, the text to print, the handle of what was
recorded and what others changed since the caller's last call. Every verb is one entry of `VERBS`: its words, who
may call it and its function. The parser, the help text and the refusal of a wrong caller all come from that list.

Python standard library only. Run: `python3 service.py [--data-dir DIR] [--host HOST] [--port PORT]`.
"""
import argparse
import json
import mimetypes
import os
import re
import signal
import socket
import stat
import sys
import threading
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from store import DATA_DIR, Refused, Store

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

# ------------------------------------------------------------------ the words of the record

# States, in plain words.
QUESTION_OPEN, QUESTION_CLOSED, QUESTION_DROPPED = 'open', 'closed', 'dropped'
FINDING_KEPT, FINDING_WITHDRAWN = 'kept', 'withdrawn'
DECISION_OPEN, DECISION_ANSWERED = 'open', 'answered'
KEPT = 'kept'                          # a note, a source, a definition, a figure
MINOR, MAJOR = 'minor', 'major'        # a finding's level

# The verbs of the versions the service writes (the store writes `recorded`, `linked` and `tagged`).
RAISED, LOWERED, WITHDRAWN, CLOSED, ANSWERED, AMENDED, RESTORED = (
    'raised', 'lowered', 'withdrawn', 'closed', 'answered', 'amended', 'restored')
UPDATED = 'updated'                    # a report's appended line about one of its findings
RERUN_GIVEN = 'rerun given'            # the command that re-runs a finding, given when it is raised
LINK_VERBS = ('linked', 'tagged')      # events on a piece that are not versions of a field

# The relations `link` writes; the others are written by the verbs they belong to.
LINK_RELATIONS = ('rests on', 'contradicts', 'led to')
OTHER_RELATIONS = {
    'shows': 'a figure is joined to its finding by --figure on `rs-track add finding`',
    'tagged': 'a tag is added with `rs-track tag <handle> <tag>`',
    'includes': "a report's findings are joined by the verb that writes the report",
    'checks': 'a check is joined to its finding by the check itself',
}
# Fields that have their own verb, so `amend` never changes them.
OWN_VERB = {
    'level': 'a finding is made major or minor with `rs-track raise` and `rs-track lower`',
    'state': 'the state changes with `rs-track withdraw`, `rs-track close` and `rs-track answer`',
    'chosen': 'a choice is recorded with `rs-track answer`',
    'rerun': 'the re-run command is given with `rs-track raise <handle> --rerun <command>`',
    'mark': "the check mark is set by the finding's checks",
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

CLAUDE_SESSION = 'CLAUDE_CODE_SESSION_ID'
CLAUDE_HELPER = 'RS_TRACK_SUBAGENT'            # stamped on a helper's command by the hook before a shell command
PI_SESSION = 'PI_SESSION_ID'
PI_CHILD = 'PI_SUBAGENT_CHILD'                 # '1' in a pi helper
PI_PARENT = 'PI_SUBAGENT_PARENT_SESSION'       # a pi helper's session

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
    """One entry of the verb list: its name (one or two words), its arguments, who may call it, its function."""

    def __init__(self, name, args, who, fn, help):
        self.name, self.args, self.who, self.fn, self.help = name, args, who, fn, help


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
    `restart`, which ends the service once the calls in progress are answered."""

    def __init__(self, store, worker, cwd, restart):
        self.store, self.worker, self.cwd, self.restart = store, worker, cwd, restart
        self.me = worker['id']
        self.role = ROLE_OF_MODE[worker['mode']]
        if worker['mode'] == 'subagent':
            # A helper works in its session's package as it is now, so a session moved to a package takes its
            # helpers with it.
            self.scope = store.worker(worker['parent_id'])['scope_id']
        else:
            self.scope = worker['scope_id']


def _name(a, text):
    return a.get('name') or text.split('\n')[0]


def _piece(ctx, handle, want=None, verb=None):
    p = ctx.store.piece(ctx.store.resolve(handle))
    if want and p['type'] != want:
        raise Refused('%s is a %s, not a %s: `rs-track %s` takes the handle of a %s.' % (handle, p['type'], want, verb, want))
    return p


def _amendable(ctx, type):
    spec = ctx.store.type_row(type)['fields']
    return ['name'] + [f for f, x in spec.items() if x.get('amend')]


def _stamp():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')


def append_report_lines(ctx, finding_id, what):
    """Append one dated line to every report that includes the finding, with a version of its own.

    Called whenever a finding's statement, level, withdrawal or check mark changes. The line says what changed
    and the finding's status now: its level, its state and its mark. Returns how many reports got a line.
    """
    s = ctx.store
    reports = [r['other']['id'] for r in s.relations(finding_id) if r['direction'] == 'in' and r['relation'] == 'includes']
    if not reports:
        return 0
    f = s.piece(finding_id)
    d = f['data']
    # The line is shown on the surface, which never shows handles: it names the finding; the version's event
    # carries the finding itself as its other piece.
    line = '%s: "%s" %s by %s. Now %s, %s, mark %s.' % (
        _stamp(), f['name'], what, ctx.worker['name'], d.get('level'), f['state'], d.get('mark') or 'none')
    for rid in reports:
        updates = list(s.piece(rid)['data'].get('updates', [])) + [line]
        s.edit(ctx.me, rid, 'updates', updates, verb=UPDATED, other_id=finding_id, note=line)
    return len(reports)


# ------------------------------------------------------------------ the verbs

def v_add_finding(ctx, a):
    s = ctx.store
    if 'caption' in a and 'figure' not in a:
        raise Refused('--caption describes a figure: give the figure with it, as --figure <path> --caption <text>.')
    question = s.resolve(a['question'])
    text = a['statement']
    wid, handle = s.record(ctx.me, 'finding', 'finding', _name(a, text), state=FINDING_KEPT, scope_id=ctx.scope,
                           question_id=question, data={'statement': text, 'level': MINOR})
    lines = ['%s recorded: a minor finding under the question %s.' % (handle, a['question'])]
    if 'figure' in a:
        path = Path(a['figure'])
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
        if 'caption' in a:
            data['caption'] = a['caption']
        fid, fhandle = s.add_figure(ctx.me, content, name=a.get('caption', path.name).split('\n')[0] or path.name,
                                    state=KEPT, scope_id=ctx.scope, data=data)
        s.link(ctx.me, wid, 'shows', fid)
        lines.append('%s recorded: the figure %s, shown under %s.' % (fhandle, path, handle))
    for t in a.get('tag', []):
        s.tag(ctx.me, wid, t)
    if a.get('tag'):
        lines.append('Tagged: %s.' % ', '.join(a['tag']))
    return '\n'.join(lines), handle


def v_add_question(ctx, a):
    data = {'text': a['text']}
    if 'expect' in a:
        data['expect'] = a['expect']
    _, handle = ctx.store.record(ctx.me, 'question', 'question', _name(a, a['text']), state=QUESTION_OPEN,
                                 scope_id=ctx.scope, data=data)
    return '%s recorded: an open question.' % handle, handle


def v_add_note(ctx, a):
    kind = a.get('kind', 'note')
    if 'kind' in a:
        ctx.store.define_kind(kind, 'note')
    _, handle = ctx.store.record(ctx.me, 'note', kind, _name(a, a['body']), state=KEPT, scope_id=ctx.scope,
                                 data={'body': a['body']})
    return '%s recorded: a note of kind %s.' % (handle, kind), handle


def v_add_source(ctx, a):
    data = {'body': a['body']}
    if 'locator' in a:
        data['locator'] = a['locator']
    _, handle = ctx.store.record(ctx.me, 'reference', 'source', _name(a, a['body']), state=KEPT, scope_id=ctx.scope, data=data)
    return '%s recorded: a source.' % handle, handle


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


def v_tag(ctx, a):
    wid = ctx.store.resolve(a['handle'])
    for t in a['tags']:
        ctx.store.tag(ctx.me, wid, t)
    return '%s tagged: %s.' % (a['handle'], ', '.join(a['tags'])), None


def v_amend(ctx, a):
    s = ctx.store
    p = _piece(ctx, a['handle'])
    main = s.type_row(p['type'])['main']
    field = a.get('field') or main
    if field is None:
        raise Refused('A %s has no text of its own to amend; give --field name to rename it.' % p['type'])
    amendable = _amendable(ctx, p['type'])
    if field not in amendable:
        own = OWN_VERB.get(field)
        raise Refused('amend does not change the field %r of a %s%s. amend changes: %s.'
                      % (field, p['type'], ' (%s)' % own if own else '', ', '.join(amendable)))
    n = s.edit(ctx.me, p['id'], field, a['text'], verb=AMENDED, note=a['reason'])
    if p['type'] == 'finding' and field == main:
        append_report_lines(ctx, p['id'], 'had its statement amended')
    return '%s amended: %s (version %d).' % (a['handle'], field, n), None


def v_withdraw(ctx, a):
    p = _piece(ctx, a['handle'], 'finding', 'withdraw')
    n = ctx.store.edit(ctx.me, p['id'], 'state', FINDING_WITHDRAWN, verb=WITHDRAWN, note=a['reason'])
    append_report_lines(ctx, p['id'], 'was withdrawn')
    return '%s withdrawn (version %d).' % (a['handle'], n), None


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
    append_report_lines(ctx, p['id'], 'was raised to major')
    return '%s raised: major (version %d).' % (a['handle'], n), None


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
    note = a.get('note', '')
    s.edit(ctx.me, p['id'], 'chosen', a['options'], verb=ANSWERED, note=note)
    n = s.edit(ctx.me, p['id'], 'state', DECISION_ANSWERED, verb=ANSWERED, note=note)
    return '%s answered: option %s (version %d).' % (a['handle'], ', '.join(map(str, a['options'])), n), None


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


def _value(s, p, field, value):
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
    if e['verb'] == 'tagged':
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
    lines.append('recorded by %s at %s' % (p['made_by_name'], p['made_at']))
    for field, value in p['data'].items():
        lines.append('%s: %s' % (field, _value(s, p, field, value)))
    relations = s.relations(p['id'])
    if relations:
        lines.append('relations:')
        for r in relations:
            o = r['other']
            lines.append('  %s %s %s "%s"' % (r['reads'], o['handle'], o['type'], o['name']))
    lines.append('history (each version with its number; rs-track restore %s --version <number>):' % p['handle'])
    for e in s.history(p['id']):
        line = '  %d %s %s by %s' % (e['number'], e['at'], e['verb'], e['actor_name'])
        if e['verb'] in LINK_VERBS:
            line += ': ' + _link_words(e)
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
    amendable = _amendable(ctx, p['type'])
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
    for field, value in targets.items():
        last = s.edit(ctx.me, p['id'], field, value, verb=RESTORED, note='back to version %d' % n)
    if p['type'] == 'finding' and s.type_row('finding')['main'] in targets:
        append_report_lines(ctx, p['id'], 'had its statement restored')
    return '%s restored to version %d: %s (version %d).' % (a['handle'], n, ', '.join(targets), last), None


def v_backup(ctx, a):
    return 'Backup written: %s' % ctx.store.backup(), None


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
        raise WrongWords('There is no verb "%s".' % ' '.join(words))
    return verb_help(verb), None


NAME = Arg('name', OPTION, 'the short name shown for it (default: the first line of the text)', meta='text')
REASON = Arg('reason', OPTION, 'why', required=True, meta='text')
HANDLE = Arg('handle', WORD, 'the handle of the piece (w12)', required=True)

VERBS = [
    Verb('add finding', [
        Arg('question', OPTION, 'the question it was found for', required=True, meta='handle'),
        Arg('figure', OPTION, 'an image file that shows it (a relative path is read from your folder)', meta='path'),
        Arg('caption', OPTION, "the figure's caption", meta='text'),
        NAME,
        Arg('tag', OPTION, 'a tag (created if new); may be given more than once', repeat=True),
        Arg('statement', TEXT, 'what was found', required=True),
    ], ANYONE, v_add_finding, 'Record a finding: minor, under its question, in your package.'),
    Verb('add question', [
        NAME,
        Arg('expect', OPTION, 'what you expect before looking', meta='text'),
        Arg('text', TEXT, 'the question', required=True),
    ], ANYONE, v_add_question, 'Record a research question.'),
    Verb('add note', [
        Arg('kind', OPTION, 'what kind of note (a new word is added)', meta='word'),
        NAME,
        Arg('body', TEXT, 'the note', required=True),
    ], ANYONE, v_add_note, 'Record a note of the working record.'),
    Verb('add source', [
        Arg('locator', OPTION, 'where it is (a link, a file, a page)', meta='where'),
        NAME,
        Arg('body', TEXT, 'what it is and what it says', required=True),
    ], ANYONE, v_add_source, 'Record a source that findings rest on.'),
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
    Verb('tag', [
        HANDLE,
        Arg('tags', WORDS, 'one or more tags (a tag is created if new)', required=True, meta='tag'),
    ], ANYONE, v_tag, 'Tag a piece.'),
    Verb('amend', [
        HANDLE,
        REASON,
        Arg('field', OPTION, "the field to change (default: the piece's main text)", meta='field'),
        Arg('text', TEXT, 'the new text', required=True),
    ], ANYONE, v_amend, "Correct a piece's text; the earlier text is kept as a version."),
    Verb('withdraw', [HANDLE, REASON], ANYONE, v_withdraw, 'Withdraw a finding.'),
    Verb('close', [
        HANDLE,
        REASON,
        Arg('dropped', SWITCH, 'the question is dropped rather than answered'),
    ], ANYONE, v_close, 'Close a question, or drop it.'),
    Verb('raise', [
        HANDLE,
        Arg('rerun', OPTION, 'the command that produces the finding again (needed unless it has one)', meta='command'),
    ], (SESSION, USER), v_raise, 'Make a finding major.'),
    Verb('lower', [HANDLE, Arg('reason', OPTION, 'why', meta='text')], (SESSION, USER), v_lower, 'Make a finding minor.'),
    Verb('answer', [
        HANDLE,
        Arg('options', WORDS, 'the number of each option chosen', required=True, type=int, meta='n'),
        Arg('note', OPTION, 'what the user said with the choice', meta='text'),
    ], (SESSION, USER), v_answer, "Record the user's choice on a decision."),
    Verb('search', [
        Arg('type', OPTION, 'only pieces of this type', meta='type'),
        Arg('kind', OPTION, 'only pieces of this kind', meta='kind'),
        Arg('state', OPTION, 'only pieces in this state', meta='state'),
        Arg('level', OPTION, 'only findings of this level (minor, major)', meta='level'),
        Arg('tag', OPTION, 'only pieces with this tag', meta='tag'),
        Arg('question', OPTION, 'only pieces made for this question', meta='handle'),
        Arg('all', SWITCH, 'every type (without filters: major findings, reports and questions)'),
        Arg('words', WORDS, 'words the name or the text holds', meta='word'),
    ], ANYONE, v_search, 'Find pieces by words and filters.'),
    Verb('show', [HANDLE], ANYONE, v_show, 'Show a piece with its package, question, relations and history.'),
    Verb('restore', [
        HANDLE,
        Arg('version', OPTION, 'the number of the version, as show prints it', required=True, type=int, meta='n'),
    ], ANYONE, v_restore, 'Put an earlier version of a text back.'),
    Verb('backup', [], ANYONE, v_backup, 'Write a copy of the record.'),
    Verb('restart', [], ANYONE, v_restart, 'Restart the tracking service; the same record is served again.'),
    Verb('help', [Arg('verb', WORDS, 'a verb', meta='verb')], ANYONE, v_help, 'Show this text, or the words of one verb.'),
]


# ------------------------------------------------------------------ the service

def _answer(exit, text, handle=None, changes=()):
    return {'exit': exit, 'text': text, 'handle': handle, 'changes': list(changes)}


def _change_line(e):
    line = '  %s %s "%s": %s' % (e['handle'] or '-', e['type'] or '', e['name'] or '', e['verb'])
    if e['verb'] in LINK_VERBS:
        line += ' %s' % _link_words(e)
    elif e['field']:
        line += ' ' + e['field']
    return line + ' by %s' % e['actor_name']


FAILED_TEXT = ('The tracking service hit an error of its own, and nothing of this call was kept. '
               'Its log has the details; the same call can be tried again.')


class Service:
    """Serves calls: works out who is calling, parses the words, runs the verb in one transaction, adds the tail."""

    def __init__(self, store, restart):
        self.store = store
        self.restart = restart      # ends the service as SIGTERM does (`rs-track restart`)

    def _session(self, runtime, runtime_id):
        s = self.store
        w, _ = s.worker_for(runtime, runtime_id, mode='session', kind=SESSION_KIND, name='%s session %s' % (runtime, runtime_id),
                            parent_id=s.user()['id'], scope_id=s.project())
        return w

    def caller(self, env):
        """The caller's worker row, added at its first call. No session id in `env` is the user."""
        env = env or {}
        claude, pi = env.get(CLAUDE_SESSION), env.get(PI_SESSION)
        if claude and pi:
            raise Refused('This call carries the session ids of both Claude Code and pi, so the tracking service cannot '
                          'tell which runtime is calling. Run rs-track from the shell of the session itself.')
        if not claude and not pi:
            return self.store.user()
        with self.store.transaction():
            if claude:
                runtime, session, helper = 'claude', self._session('claude', claude), env.get(CLAUDE_HELPER)
            elif env.get(PI_CHILD) == '1':
                parent = env.get(PI_PARENT)
                if not parent:
                    raise Refused('This call says it comes from a pi helper but names no session it belongs to, so the '
                                  'tracking service cannot record it. Run rs-track from the helper pi started.')
                runtime, session, helper = 'pi', self._session('pi', parent), pi
            else:
                runtime, session, helper = 'pi', self._session('pi', pi), None
            if not helper:
                return session
            w, _ = self.store.worker_for(runtime, helper, mode='subagent', kind=HELPER_KIND,
                                         name='%s helper %s' % (runtime, helper), parent_id=session['id'],
                                         scope_id=session['scope_id'])
            return w

    def call(self, words, cwd=None, env=None):
        """One call: returns the answer as a dict (exit, text, handle, changes)."""
        try:
            worker = self.caller(env)
            verb = find_verb(words) if words else find_verb(['help'])
            if verb is None:
                raise WrongWords('There is no verb "%s".' % ' '.join(words[:2]))
            args = parse(verb, words[len(verb.name.split()):] if words else [])
            ctx = Ctx(self.store, worker, cwd, self.restart)
            if ctx.role not in verb.who:
                raise Refused('`rs-track %s` may be run by %s; this call comes from %s. %s'
                              % (verb.name, _who_words(verb.who), ROLE_WORDS[ctx.role], INSTEAD[ctx.role]))
            with self.store.transaction():
                seen = self.store.worker(ctx.me)['seen_event']
                text, handle = verb.fn(ctx, args)
                changes = self.store.changes_since(seen, not_by=ctx.me, scope=ctx.scope)
                self.store.set_seen(ctx.me, self.store.latest_event())
            if changes:
                text += '\n\nWhat others changed since your last call:\n' + '\n'.join(_change_line(e) for e in changes)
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
        # `pid` (and CLAUDE_PID in `env`) are carried for a later hold of a package; nothing is stored from them yet.
        return self.call(req['words'], req.get('cwd'), req.get('env'))


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != CALL_PATH:
            return self._not_found()
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            length = None
        if length is not None and not 0 <= length <= sys.maxsize:
            length = None       # a length no read can take is treated as one that is not a number
        # With a length that is not a number no body is read; the empty body gets the wrong-shape answer.
        body = self.rfile.read(length) if length is not None else b''
        if not self.server.begin_call():
            self.send_response(503)         # the service is ending: the call is not served
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        try:
            out = json.dumps(self.server.service.call_body(body)).encode()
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

    do_GET = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_found

    def log_request(self, code='-', size='-'):
        pass        # one line per call would bury the errors in the log


class _Server(ThreadingHTTPServer):
    # A connection that is open and silent must not hold up the end, so the handler threads are not waited for;
    # `finish_calls` waits for the calls in progress instead.
    daemon_threads = True
    # How many connections may wait to be accepted. The standard library's default (5) resets callers that
    # arrive together (agents and their helpers calling at once); the system's own maximum bounds it instead.
    request_queue_size = socket.SOMAXCONN

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._calls = threading.Condition()
        self._in_progress = 0           # calls whose body was read and whose answer is not written yet
        self._ending = False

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


def main(argv=None):
    p = argparse.ArgumentParser(description='The research tracking service.')
    p.add_argument('--data-dir', default=DATA_DIR, help='the folder of the database (default: %(default)s)')
    p.add_argument('--host', default=HOST, help='the address to listen on (default: %(default)s)')
    p.add_argument('--port', type=int, default=PORT, help='the port to listen on; 0 picks a free one (default: %(default)s)')
    a = p.parse_args(argv)
    try:
        store = Store(a.data_dir)
    except Refused as e:
        print(e.sentence, file=sys.stderr)
        return EXIT_REFUSED
    try:
        server = _Server((a.host, a.port), _Handler)
        stop = threading.Event()
        server.service = Service(store, restart=stop.set)
        signal.signal(signal.SIGTERM, lambda signum, frame: stop.set())
        serving = threading.Thread(target=server.serve_forever)
        serving.start()
        print('tracking service listening on %s:%d' % server.server_address[:2], flush=True)
        stop.wait()
        server.shutdown()           # no new connections
        serving.join()
        server.finish_calls()       # waits for the calls in progress; a call that arrives later is answered 503
        server.server_close()
    finally:
        store.close()
    return EXIT_DONE


if __name__ == '__main__':
    sys.exit(main())
