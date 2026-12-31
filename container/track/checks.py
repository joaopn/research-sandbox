"""The checks a raised finding gets: the list of them, how each is started and read, and the mark's rule; and the
editor's run, which is built as a check's run is, and the check of the pages it writes.

Raising a finding starts every check of `CHECKS` on it. A check is one entry of the list: the kind of its row in the
record (a word of the vocabulary under the type `check`), the kind and name of the worker row of its run, the task
text it is given (a file of this folder, or none), how its command line is made under each runtime, how its result
is read from its folder, and which of its conclusions are objections. A new check is a new entry and its text.
Beside the list, the second reading of a referee's objection runs as a check does (its own section below).

Each check runs as a process that leads a session and process group of its own, started through `WRAPPER`, in the
workspace's top folder, with the service's environment minus the variables that name a session plus the marker
`CHECK_MARKER`. Its folder, `checks/<the check's id>/` under the data folder, holds its output (`OUT_FILE`,
`ERR_FILE`), once it ended its exit status (`EXIT_FILE`), and in a folder of its own, `GIVEN_DIR`, what it was given
(`TASK_FILE`, `FINDING_FILE`, the figures' files, the other files attached to the finding whose bytes the record holds,
the files of the sources it rests on): its task names that folder only, so that no reader is given its own log. The
service (service.py) starts, waits for, ends and records the checks; this file knows no store.

`mark` is the one rule that turns a finding's checks, its amendments and the referee's checks the user kept it over
into its mark and the line of reason.

Python standard library only.
"""
import json
import os
import re
import signal
import subprocess
from pathlib import Path

# ------------------------------------------------------------------ a check's run and its folder

CHECKS_DIR = 'checks'                   # under the data folder: one folder per check, named by the check's id
GIVEN_DIR = 'given'                     # inside a check's folder: what the check is given, its task text among it
TASK_FILE = 'referee.md'                # the task text, its {folder} filled in (an entry with a task)
FINDING_FILE = 'finding.md'             # the finding as recorded when it was raised
FIGURE_STEM = 'figure'                  # a figure's file: this name (one figure) or this name, -1, -2, ...
                                        # (several, in the order they were shown), with the ending of the
                                        # file each was read from
SOURCE_STEM = 'source'                  # the file of a source the finding rests on: this name, -1, -2, ... (in the
                                        # order of its `rests on` links), with the ending of the file it was read from
ATTACHED_STEM = 'attached'              # a file attached to the finding that is no figure, when the record holds its
                                        # bytes: this name, -1, -2, ... (in the order they were joined to it), with
                                        # the ending of the file it was read from
OUT_FILE, ERR_FILE = 'out', 'err'       # the run's standard output and standard error
EXIT_FILE = 'exit'                      # the run's exit status, written by the wrapper when the run ends

# Set in a check's environment, to the check's id: a check's run is not a session (every reader of the marker tests
# only that it is set), and a process that carries this value is the run's (`run_identity`).
CHECK_MARKER = 'RS_TRACK_CHECK'
# The variables that name a session: a check's run is started without them, so that nothing it runs is taken for
# the session that raised the finding (Claude Code's and pi's own, and pi's helper markers).
SESSION_VARS = ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_PID')
SESSION_PREFIXES = ('PI_SESSION_', 'PI_SUBAGENT_')

# The wrapper every check runs through, as `/bin/sh -c WRAPPER rs-track-check <folder> <command>...`: it runs the
# command, then writes the command's exit status into the folder (a temporary name, then a rename, so the file is
# whole or absent) and ends with that status. A run whose group is ended leaves no exit status.
WRAPPER = ('f=$1; shift; "$@"; s=$?; printf "%s\\n" "$s" > "$f/exit.tmp" && mv "$f/exit.tmp" "$f/exit"; '
           'exit "$s"')
WRAPPER_NAME = 'rs-track-check'         # the wrapper's $0, as `ps` shows it

# Mirrors SETUP_SHELL_PRELUDE in cli/rscore.py (the prelude every setup command of RS runs behind): the image's
# conda set-up, then the agents' programs folder first on PATH. A bare `bash -c` is never used: in it `conda
# activate` fails and the agents' programs are not found. A test keeps the two equal.
SETUP_SHELL_PRELUDE = ('if [ -f /etc/profile.d/conda.sh ]; then '
                       '. /etc/profile.d/conda.sh; fi; '
                       'export PATH="$HOME/.local/bin:$PATH"')

# How much of the end of a re-run's output the record keeps (the whole output stays in the check's folder). A reader
# of the record needs to see why a command failed: the error's last lines, which for a Python traceback are the
# message and its last few frames, one to three kilobytes. At half this value a deep traceback keeps its message
# but loses the frames that say where it came from; at ten times every re-run carries pages of progress output
# into the record, the page and the reports' readers, while the reason it failed is still in its last lines.
RERUN_TAIL_BYTES = 4096


class NoResult(Exception):
    """A check that gives no conclusion: `reason` says why, and is kept as the check's text."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def check_env(environ, check_id):
    """The environment of a check's run: `environ` (the service's) without the variables that name a session, with
    the marker set to the check's id."""
    env = {k: v for k, v in environ.items() if k not in SESSION_VARS and not k.startswith(SESSION_PREFIXES)}
    env[CHECK_MARKER] = str(check_id)
    return env


def _open_new(path):
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)


def spawn(argv, folder, cwd, env, merge):
    """Start a check's command through the wrapper: a child that leads its own session and process group, standard
    input empty, output into the folder (standard error into the same file when `merge`). Returns the Popen; raises
    OSError when it cannot be started."""
    out = _open_new(Path(folder) / OUT_FILE)
    try:
        err = out if merge else _open_new(Path(folder) / ERR_FILE)
        try:
            return subprocess.Popen(['/bin/sh', '-c', WRAPPER, WRAPPER_NAME, str(folder)] + list(argv), cwd=cwd,
                                    env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err, close_fds=True,
                                    start_new_session=True)
        finally:
            if err != out:
                os.close(err)
    finally:
        os.close(out)


def _stat(pid):
    """(process group, start time) of a process from /proc/<pid>/stat, or None when it is gone or a zombie."""
    try:
        with open('/proc/%d/stat' % pid, 'rb') as f:
            raw = f.read().decode('ascii', 'replace')
    except OSError:
        return None
    fields = raw[raw.rfind(')') + 2:].split()      # state, ppid, pgrp, ...
    if len(fields) < 20 or fields[0] == 'Z':
        return None
    return int(fields[2]), fields[19]


def _group(pgid):
    """The pids of the live processes that carry the process group number `pgid`."""
    out = []
    for name in os.listdir('/proc'):
        if name.isdigit():
            st = _stat(int(name))
            if st is not None and st[0] == pgid:
                out.append(int(name))
    return out


def _carries_marker(pid, check_id):
    """Whether the process `pid` was started with the marker set to `check_id` (its /proc/<pid>/environ)."""
    try:
        with open('/proc/%d/environ' % pid, 'rb') as f:
            env = f.read().split(b'\0')
    except OSError:
        return False
    return ('%s=%s' % (CHECK_MARKER, check_id)).encode() in env


def run_identity(pid, start, check_id):
    """What the run of check `check_id` that was started as `pid` at `start` is now: 'ours' when its group can be
    told to be the run's (the process `pid` has the recorded start time; or no process `pid` exists any more and a
    process of that group still carries the marker with the check's id: a group's number is handed out again once
    the group is wholly gone, so the number alone does not tell); 'stranger' when a process `pid` with another start
    time runs, or the group's processes carry no such marker; 'gone' when no process carries that group number."""
    st = _stat(pid)
    if st is not None:
        return 'ours' if st[1] == start else 'stranger'
    members = _group(pid)
    if not members:
        return 'gone'
    return 'ours' if any(_carries_marker(p, check_id) for p in members) else 'stranger'


def end_run(pid, start, check_id):
    """End a check's run by its process group, with a kill signal, only when the group is the run's own
    (`run_identity`). Returns whether a signal was sent."""
    if not isinstance(pid, int) or start is None or run_identity(pid, start, check_id) != 'ours':
        return False
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        return False
    return True


def read_exit(folder):
    """The run's exit status as the wrapper wrote it, or None when there is none."""
    try:
        text = (Path(folder) / EXIT_FILE).read_text()
    except OSError:
        return None
    text = text.strip()
    return int(text) if text.isdigit() else None


def _read_text(path):
    try:
        return Path(path).read_bytes().decode('utf-8', 'replace')
    except OSError:
        return ''


def single_line(s):
    return ' '.join(str(s).split())

# ------------------------------------------------------------------ the referee

# The referee's command line, as the researcher's memory tool runs it (rs-memory's referee_argv and its constants):
# a headless run with the reading tools only, its own system prompt, no session kept, no MCP, no slash commands,
# its answer as JSON.
CLAUDE_REFEREE_TOOLS = 'Read,Grep,Glob'
PI_REFEREE_TOOLS = 'read,grep,find,ls'
REFEREE_SYSTEM = ('You are an independent research referee. Use only the file-reading tools you are given, and '
                  'answer in plain text.')
REFEREE_PROMPT = 'Read the file %s and do exactly what it says. It is the whole task.'
VERDICTS = ('supported', 'overreaches', 'unsupported')
VERDICT_RE = re.compile(r'\AVERDICT: (supported|overreaches|unsupported)\Z')
NARROWER_MARK = 'Narrower claim:'


# The agents a reading run can run on, and the keys of the project's record (in its `harness`) that hold the choices
# for the referee and editor: a fixed agent, switched, or the session itself.
AGENTS = ('claude', 'pi')
REFEREE_AGENT = 'referee_agent'
EDITOR_AGENT = 'editor_agent'


def referee_argv(runtime, prompt, model_flags, system=REFEREE_SYSTEM):
    """The command line of a reading run under `runtime` (the referee's, and the editor's with its own `system`)."""
    if runtime == 'claude':
        return ['claude', '-p', prompt, '--restricted', '--tools', CLAUDE_REFEREE_TOOLS, '--system-prompt',
                system, '--no-session-persistence', '--strict-mcp-config', '--disable-slash-commands',
                '--output-format', 'json', *model_flags]
    return ['pi', '-p', prompt, '-ne', '-ns', '-nc', '-np', '--no-mcp', '--offline', '--no-session', '--tools',
            PI_REFEREE_TOOLS, '--system-prompt', system, '--mode', 'json', *model_flags]


def _record_data(record, whose):
    """The project's record (`record`, its path) as a dict, or NoResult naming `whose` model is then not known."""
    try:
        data = json.loads(Path(record).read_bytes())
    except (OSError, ValueError, RecursionError) as e:
        raise NoResult("the project's record %s cannot be read (%s), so %s model is not known"
                       % (record, e.strerror if isinstance(e, OSError) else e, whose)) from None
    return data if isinstance(data, dict) else {}


def run_agent(job, key, whose):
    """The agent a reading run of `job` runs on: the one chosen under `key` in the project's record, read at every run,
    else the job's `runtime` (its session's, or None). NoResult, naming `whose` model, when the record cannot be
    read."""
    harness = _record_data(job['record'], whose).get('harness')
    chosen = harness.get(key) if isinstance(harness, dict) else None
    if chosen == 'switched':
        return {'claude': 'pi', 'pi': 'claude'}.get(job['runtime'])
    return chosen if chosen in AGENTS else job['runtime']


def referee_model(record, runtime):
    """The model flags of the referee under `runtime`, from the project's record (`record`, its path): under Claude
    Code `models.referee` (model, and effort when set); under pi `pi_models.referee`, else pi's agent model
    `pi_models.agent` (model, and thinking when set). No model recorded is no result, never the runtime's default."""
    data = _record_data(record, "the referee's")
    if runtime == 'claude':
        models = data.get('models') if isinstance(data.get('models'), dict) else {}
        pair = models.get('referee')
        m = pair.get('model') if isinstance(pair, dict) else None
        if not isinstance(m, str) or not m.strip():
            raise NoResult("no referee model is recorded for Claude Code in the project's record (models.referee); "
                           "the user sets it in the project's settings")
        e = pair.get('effort') or ''
        return ['--model', m.strip()] + (['--effort', e.strip()] if isinstance(e, str) and e.strip() else [])
    blk = data.get('pi_models') if isinstance(data.get('pi_models'), dict) else {}
    pair = blk.get('referee')
    m = pair.get('model') if isinstance(pair, dict) else None
    if not isinstance(m, str) or not m.strip():
        pair = blk.get('agent')
        m = pair.get('model') if isinstance(pair, dict) else None
    if not isinstance(m, str) or not m.strip():
        raise NoResult("no referee model is recorded for pi in the project's record (pi_models.referee, or pi's own "
                       "model pi_models.agent); the user sets it in the project's settings")
    t = pair.get('thinking') or ''
    return ['--model', m.strip()] + (['--thinking', t.strip()] if isinstance(t, str) and t.strip() else [])


def parse_claude_output(text):
    """Claude Code's JSON answer: {'answer': text} or {'error': why}."""
    try:
        d = json.loads(text)
    except (ValueError, RecursionError):
        return {'error': 'its output is not the JSON record Claude Code writes'}
    if not isinstance(d, dict) or d.get('type') != 'result':
        return {'error': 'its output has no result record'}
    if d.get('is_error') or not isinstance(d.get('result'), str):
        return {'error': 'the run failed (%s): %s' % (d.get('terminal_reason'), single_line(str(d.get('result'))))}
    return {'answer': d['result']}


def parse_pi_output(text):
    """pi's JSON lines: the last message the model ended, {'answer': text} or {'error': why}."""
    last = None
    for line in text.splitlines():
        try:
            d = json.loads(line)
        except (ValueError, RecursionError):
            continue
        msg = d.get('message') if isinstance(d, dict) and d.get('type') == 'message_end' else None
        if isinstance(msg, dict) and msg.get('role') == 'assistant':
            last = msg
    if last is None:
        return {'error': "pi's output has no answer from the model"}
    if last.get('stopReason') in ('error', 'aborted'):
        return {'error': 'the run failed (%s): %s' % (last.get('stopReason'), single_line(str(last.get('errorMessage'))))}
    content = last.get('content')
    return {'answer': ''.join(b.get('text', '') for b in content if isinstance(b, dict) and b.get('type') == 'text')
            if isinstance(content, list) else ''}


def parse_verdict(answer):
    """The verdict is the answer's last line, exactly: {'verdict', 'narrower', 'findings'} or {'error': why}."""
    lines = answer.rstrip().split('\n')
    m = VERDICT_RE.match(lines[-1].strip()) if lines else None
    if not m:
        return {'error': 'its last line is not VERDICT: supported, overreaches or unsupported'}
    verdict = m.group(1)
    body = '\n'.join(lines[:-1]).strip()
    findings, mark, narrower = body.partition(NARROWER_MARK)
    if mark:
        findings = re.sub(r'\n\W*\d*\W*\Z', '', findings.rstrip()).rstrip()
    narrower = single_line(narrower) if mark else ''
    if verdict == 'overreaches' and not narrower:
        return {'error': 'an overreaches verdict without its narrower claim (%s)' % NARROWER_MARK}
    return {'verdict': verdict, 'narrower': narrower if verdict == 'overreaches' else '', 'findings': findings.strip()}


def first_finding(findings):
    """The first of a referee's numbered findings, on one line (its first line of text when it numbered none)."""
    text = re.sub(r'\A\s*Findings:\s*', '', findings)
    m = re.search(r'^\s*1[.)]\s*(.+?)(?=^\s*2[.)]|\Z)', text, re.S | re.M)
    return single_line(m.group(1) if m else text)


def _reading_argv(job, task, system):
    """How a reading run that is given the task file `task` of its GIVEN_DIR and the system prompt `system` is started
    (as `Check.start`), on the agent chosen for the referee, else the job's runtime, with the referee's model there; or
    NoResult: no agent to run it on, no model recorded."""
    agent = run_agent(job, REFEREE_AGENT, "the referee's")
    if agent not in AGENTS:
        raise NoResult("no session's runtime to run it under (the user recorded the finding and raised it)")
    prompt = REFEREE_PROMPT % (Path(job['folder']) / GIVEN_DIR / task)
    return referee_argv(agent, prompt, referee_model(job['record'], agent), system=system), False, agent


def start_referee(job):
    """The referee's start for the job (`_reading_argv`), or NoResult."""
    return _reading_argv(job, TASK_FILE, REFEREE_SYSTEM)


def read_answer(runtime, folder, status, who):
    """The answer a reading run (the referee's, the editor's) gave, from its output in `folder` under `runtime`, or
    NoResult; `who` names the run in the reason ("the referee's run")."""
    text = _read_text(Path(folder) / OUT_FILE)
    run = parse_claude_output(text) if runtime == 'claude' else parse_pi_output(text)
    if status != 0:
        # What it said on standard error is in the folder (ERR_FILE); the reason names the exit and what the output
        # says, as the referee of the researcher's memory tool does.
        raise NoResult("%s exited %d%s" % (who, status, ': ' + run['error'] if 'error' in run else ''))
    if 'error' in run:
        raise NoResult(run['error'])
    return run['answer']


def read_referee(job, status):
    """(verdict, the referee's answer as it gave it) from the run's folder, or NoResult."""
    answer = read_answer(job['agent'], job['folder'], status, "the referee's run")
    result = parse_verdict(answer)
    if 'error' in result:
        raise NoResult(result['error'])
    return result['verdict'], answer


def referee_reason(outcome, body, status, second=''):
    """The mark's line for the referee's objection; `second`: what a second reading of it is or concluded, in a few
    words, put before the narrower claim or the first finding so that the line's cut never takes it."""
    result = parse_verdict(body)
    second = ' (%s)' % second if second else ''
    if outcome == 'overreaches':
        return 'the referee found it overreaches%s; the narrower claim: %s' % (second, result.get('narrower', ''))
    return 'the referee found it unsupported%s: %s' % (second, first_finding(result.get('findings', '')))

# ------------------------------------------------------------------ the re-run


def start_rerun(job):
    """The re-run's command line: the command given with the finding, through `bash -c` behind the prelude."""
    return ['bash', '-c', SETUP_SHELL_PRELUDE + '\n' + job['rerun']], True, None


def read_rerun(job, status):
    """('ran' or 'failed', the end of its output, at most RERUN_TAIL_BYTES of it)."""
    path = Path(job['folder']) / OUT_FILE
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(f.tell() - RERUN_TAIL_BYTES, 0))
            tail = f.read().decode('utf-8', 'replace')
    except OSError as e:
        raise NoResult('its output %s cannot be read (%s)' % (path, e.strerror)) from None
    return ('ran' if status == 0 else 'failed'), tail


def rerun_reason(outcome, body, status, second=''):
    return 'the re-run ended with an error (exit %s)' % status

# ------------------------------------------------------------------ the second reading
#
# Every objection of the referee to a major finding gets a second reading: another run that only reads, started as the
# referee's is (its command line, its model, the agent chosen for the referee, else the session's), with another task
# (SECOND_TASK): it checks the referee's findings where they point, looks for what the referee missed, and for an
# overreaches verdict checks the narrower claim. Its GIVEN_DIR holds what the referee was given (FINDING_FILE, the
# figures', the attached and the sources' files) and the referee's whole answer (OBJECTION_FILE). It is not an entry of
# `CHECKS`: a raise does not start it, the referee's objection does (service.py, `Checker`), and it never counts for a
# finding's mark by itself; the mark's line of reason says what it is or concluded. A confirmed narrower claim is
# applied by the service itself.

REFEREE_KIND = 'referee reading'            # the referee's check kind: the one whose objections get a second reading
SECOND_KIND = 'second reading'              # the kind of its row in the record
SECOND_RUNNER = 'second reader'             # the worker kind of its run
SECOND_NAME = 'the second reader'           # its run's worker row's name
SECOND_WORDS = "a second reader's run that reads a referee's objection to a raised finding against the files"
SECOND_TASK = 'second-reader.md'            # the task text of this folder, its {folder} filled in, under this name
OBJECTION_FILE = 'objection.md'             # the referee's whole answer, in the second reading's GIVEN_DIR
SECOND_SYSTEM = ("You are an independent second reader of a referee's objection to a research finding. Use only the "
                 'file-reading tools you are given, and answer in plain text.')
REVIEWS = ('agrees', 'reworded', 'disagrees')
REVIEW_RE = re.compile(r'\AREVIEW: (%s)\Z' % '|'.join(REVIEWS))
CLAIM_MARK = 'Claim:'
READING_MARK = 'Reading:'
# A figure's, an attached file's or a source's file in a check's GIVEN_DIR (FIGURE_STEM, ATTACHED_STEM, SOURCE_STEM):
# what the second reader is given of the referee's beside FINDING_FILE.
GIVEN_FILE = re.compile(r'\A(?:%s)(?:-[0-9]+)?(?:\.[^/]*)?\Z'
                        % '|'.join(re.escape(x) for x in (FIGURE_STEM, ATTACHED_STEM, SOURCE_STEM)))


def referee_given(folder):
    """What the referee whose check's folder is `folder` was given, as its GIVEN_DIR holds it, for the second reader:
    [(name, bytes)], the finding's file first, then the figures', the attached and the sources' files by name; or
    NoResult when that folder cannot be read."""
    folder = Path(folder) / GIVEN_DIR
    try:
        names = sorted(n for n in os.listdir(folder) if GIVEN_FILE.match(n))
        return [(n, (folder / n).read_bytes()) for n in [FINDING_FILE] + names]
    except OSError as e:
        raise NoResult("the referee's folder %s could not be read (%s)" % (folder, e.strerror)) from None


def _marked_line(lines, mark):
    """The text after `mark` on the one line that starts with it (on one line), '' when none does, or None when more
    than one does."""
    found = [single_line(line.strip()[len(mark):]) for line in lines if line.strip().startswith(mark)]
    return None if len(found) > 1 else (found[0] if found else '')


def parse_review(answer, verdict):
    """The second reader's outcome is its answer's last line, exactly: {'review', 'claim', 'reading'} or {'error': why}.
    `verdict`: the referee's verdict it read. `reworded` needs its claim (a line starting CLAIM_MARK) and an overreaches
    verdict; `disagrees` needs its reading (a line starting READING_MARK, then one of VERDICTS) and may give a claim."""
    lines = answer.rstrip().split('\n')
    m = REVIEW_RE.match(lines[-1].strip()) if lines else None
    if not m:
        return {'error': 'its last line is not REVIEW: agrees, reworded or disagrees'}
    review, body = m.group(1), lines[:-1]
    claim, reading = _marked_line(body, CLAIM_MARK), _marked_line(body, READING_MARK)
    if claim is None:
        return {'error': 'more than one line of its answer starts with %s' % CLAIM_MARK}
    if reading is None:
        return {'error': 'more than one line of its answer starts with %s' % READING_MARK}
    if review == 'reworded' and verdict != 'overreaches':
        return {'error': 'a reworded review of a referee verdict of %s, which gives no claim to reword' % verdict}
    if review == 'reworded' and not claim:
        return {'error': 'a reworded review without its claim (%s)' % CLAIM_MARK}
    if review == 'disagrees' and reading not in VERDICTS:
        return {'error': 'a disagrees review without its reading (%s followed by supported, overreaches or '
                         'unsupported)' % READING_MARK}
    return {'review': review, 'claim': claim if review != 'agrees' else '',
            'reading': reading if review == 'disagrees' else ''}


def start_second(job):
    """The second reader's start for the job: the referee's, given its own task and system prompt; or NoResult."""
    return _reading_argv(job, SECOND_TASK, SECOND_SYSTEM)


def read_second(job, status):
    """(review, the second reader's answer as it gave it) from the run's folder, or NoResult. The job's `verdict` is
    the referee's verdict it read."""
    answer = read_answer(job['agent'], job['folder'], status, "the second reader's run")
    result = parse_review(answer, job['verdict'])
    if 'error' in result:
        raise NoResult(result['error'])
    return result['review'], answer


def second_words(c, verdict):
    """What a second reading (`c`, as `mark` takes a check) of a referee's `verdict` is or concluded, in a few words."""
    if c['state'] == RUNNING:
        return 'a second reading runs'
    if c['state'] != DONE:
        return 'the second reading ended without a result'
    if c['outcome'] == 'agrees':
        return 'a second reading agrees'
    if c['outcome'] == 'reworded':
        return 'a second reading agrees with other wording'
    reading = parse_review(c['body'], verdict).get('reading')
    return 'a second reading disagrees%s' % (': it reads it as %s' % reading if reading else '')

# ------------------------------------------------------------------ the editor
#
# After a session records its report (`rs-track report`), the editor, another agent that only reads, writes two pages
# for the user from it: the report's own page, and the page of the package (or of the project) the session worked in,
# amended; and it may flag, on the report's Discussion, what it found missing, unclear or contradictory for a reader of
# the pages (each flag a note, recorded by the service). It is no check of a finding, but its run is built as a
# check's run is: the same wrapper, environment and
# process group, a folder of its own under the data folder with what it is given, its output, its exit status, and
# the same reading of the runtime's answer. The service (service.py, `Editor`) starts it, keeps its pages and runs
# it a second time when its pages fail the check below; this part knows no store.

EDITOR_KIND = 'editor'                  # the worker kind of an editor's run
EDITOR_NAME = 'the editor'              # its worker row's name, as "what others changed" names who wrote a page
EDITOR_DIR = 'editor'                   # under the data folder: one folder per run, named by its worker row's id
EDITOR_TASK = 'editor.md'               # the task text: this folder's template, filled per run, under the same name
REPORT_FILE = 'report.md'               # the report: headline, context, what is not settled, bullets, the full body
PIECES_FILE = 'pieces.md'               # the pieces of the package (or project) and those the report names elsewhere
PAGE_FILE = 'page.md'                   # the package's (or project's) page as it stands; absent when it has none
REPORT_PAGE_FILE = 'report-page.md'     # the report's own page as it stands; absent when it has none yet
DISCUSSION_FILE = 'discussion.md'       # the editor's earlier flags on the report and the notes in reply; absent when
                                        # nothing was flagged on it yet
STYLE_FILE = 'style.md'                 # the project's standing writing style; absent when the style is none
FIGURE_FILE = 'figure-%s%s'             # a figure's file: its handle and the ending of the file it was read from
ANSWER_FILE = 'answer.md'               # the first run's answer as it gave it, for the second run
AGAIN_FILE = 'again.md'                 # the second run's task: what the first answer's pages lacked
AGAIN_DIR = 'again'                     # inside the run's folder: the second run's output and exit status
EDITOR_SYSTEM = ("You are the editor of a research project's wiki. Use only the file-reading tools you are given, "
                 'and answer in plain text.')
EDITOR_AGAIN_PROMPT = ('Read the files %s and %s and do exactly what they say. They are the whole task.')
# The parts of the editor's answer: the report's page, then the page of the package or of the project, then, only when
# it flags something, its Discussion: one flag per section, a line `## <the flag in one line>` and its text.
REPORT_PART = '=== REPORT PAGE ==='
SCOPE_PARTS = {'package': '=== PACKAGE PAGE ===', 'project': '=== PROJECT PAGE ==='}
DISCUSSION_PART = '=== DISCUSSION ==='
FLAG_LINE = re.compile(r'^## +(\S.*?) *$')
# The kind of note a flag is recorded as, by the editor's run, joined to the report by "led to" (schema.sql's seed).
FLAG_KIND = "editor's flag"

# The form of the pages, one text per kind of piece the session held (EDITOR_FORM % 'package' or 'project'), put in
# the task at its {form}; and the task's other words that differ between the two (EDITOR_WORDS, at their {<key>}).
EDITOR_FORM = 'editor-%s.md'
EDITOR_WORDS = {
    'package': {'mark_handles': "a finding's, a question's or a decision's",
                'project_described': '',
                'not_known': 'this package'},
    'project': {'mark_handles': "a finding's, a question's, a decision's or a package's",
                'project_described': ' beyond what the form below asks for it',
                'not_known': 'what the project itself has found'},
}

# The handles a page may use: a link, a mark, a figure; any other w<number> left in the text is bare. A link to a
# section of the same page names the section's title after a #.
PAGE_FIGURE = re.compile(r'!\[([^\]]*)\]\((w[0-9]+)\)')
PAGE_LINK = re.compile(r'(?<!!)\[([^\]]+)\]\((w[0-9]+)\)')
PAGE_MARK = re.compile(r'(?<![!\]])\[(w[0-9]+)\](?!\()')
PAGE_SECTION_LINK = re.compile(r'(?<!!)\[([^\]]+)\]\(#([^)]+)\)')
PAGE_SECTION = re.compile(r'^(#{2,3}) +(.+?) *$', re.M)
PAGE_BARE = re.compile(r'\bw[0-9]+\b')
PAGE_PATH = re.compile(r'/workspace\S*')
# What a mark may rest on: the page draws a finding's mark as its standing, the others' as their state.
MARK_KINDS = ('finding', 'question', 'decision', 'package')
# The first section of each page, by the form: the report's page, and the page of a package or of the project.
FIRST_SECTIONS = {'report': 'Context', 'package': 'About this package', 'project': 'About this project'}
# The section the project's page starts with while the project has no description recorded (editor-project.md): its
# About this project is then left out. The check refuses that section on such a page and names this one.
UNDESCRIBED_FIRST_SECTION = 'Where it stands'


def editor_task(template, form, folder, scope_kind):
    """The editor's task text: `template` (EDITOR_TASK of this folder) with the form of its pages (`form`, the text of
    EDITOR_FORM for `scope_kind`), its folder, and the words of a package's page or of the project's page
    (`scope_kind`: package or project; EDITOR_WORDS)."""
    text = template.replace('{form}', form.strip()).replace('{folder}', str(folder))
    for key, words in EDITOR_WORDS[scope_kind].items():
        text = text.replace('{%s}' % key, words)
    return text.replace('{scope}', scope_kind).replace('{SCOPE}', scope_kind.upper())


def editor_model(record, runtime):
    """The model flags of the editor under `runtime`, from the project's record (`record`, its path): under Claude
    Code `models.editor` (model, and effort when set), and none when the record has none (Claude Code's own default);
    under pi `pi_models.editor`, else pi's agent model `pi_models.agent` (model, and thinking when set), and no result
    when neither is recorded."""
    data = _record_data(record, "the editor's")
    if runtime == 'claude':
        models = data.get('models') if isinstance(data.get('models'), dict) else {}
        pair = models.get('editor')
        m = pair.get('model') if isinstance(pair, dict) else None
        if not isinstance(m, str) or not m.strip():
            return []
        e = pair.get('effort') or ''
        return ['--model', m.strip()] + (['--effort', e.strip()] if isinstance(e, str) and e.strip() else [])
    blk = data.get('pi_models') if isinstance(data.get('pi_models'), dict) else {}
    pair = blk.get('editor')
    m = pair.get('model') if isinstance(pair, dict) else None
    if not isinstance(m, str) or not m.strip():
        pair = blk.get('agent')
        m = pair.get('model') if isinstance(pair, dict) else None
    if not isinstance(m, str) or not m.strip():
        raise NoResult("no editor model is recorded for pi in the project's record (pi_models.editor, or pi's own "
                       "model pi_models.agent); the user sets it in the project's settings")
    t = pair.get('thinking') or ''
    return ['--model', m.strip()] + (['--thinking', t.strip()] if isinstance(t, str) and t.strip() else [])


def editor_argv(runtime, prompt, record):
    """The editor's command line under `runtime`, or NoResult: no session's runtime, no model for pi."""
    if runtime not in AGENTS:
        raise NoResult("no session's runtime to run it under")
    return referee_argv(runtime, prompt, editor_model(record, runtime), system=EDITOR_SYSTEM)


def split_pages(answer, scope_kind):
    """The editor's answer as its two pages and its Discussion: (the report's page, the package's or project's page,
    the text before the first part, which is no page, the Discussion's text: '' when the answer has none), or NoResult
    when it does not have the two parts: each part's line once, the report's first, the part of a project for a
    project (`scope_kind`) and of a package for a package; and the Discussion's line at most once, after them."""
    want = (REPORT_PART, SCOPE_PARTS[scope_kind])
    lines = answer.split('\n')
    at = {w: [n for n, line in enumerate(lines) if line.strip() == w] for w in want + (DISCUSSION_PART,)}
    if (any(len(at[w]) != 1 for w in want) or at[want[0]][0] > at[want[1]][0] or len(at[DISCUSSION_PART]) > 1
            or any(d < at[want[1]][0] for d in at[DISCUSSION_PART])):
        raise NoResult('its answer does not have the two parts, a line %s and then a line %s, each once, and after '
                       'them at most once a line %s' % (want + (DISCUSSION_PART,)))
    r, p = at[want[0]][0], at[want[1]][0]
    d = at[DISCUSSION_PART][0] if at[DISCUSSION_PART] else len(lines)
    return ('\n'.join(lines[r + 1:p]).strip(), '\n'.join(lines[p + 1:d]).strip(), '\n'.join(lines[:r]).strip(),
            '\n'.join(lines[d + 1:]).strip())


def split_flags(discussion):
    """The editor's Discussion as its flags: ([(the flag's line, its text)], the text before the first flag's line,
    which is in no flag). An empty Discussion has no flag."""
    flags, lead = [], []
    for line in discussion.split('\n'):
        m = FLAG_LINE.match(line)
        if m:
            flags.append((m.group(1), []))
        elif flags:
            flags[-1][1].append(line)
        else:
            lead.append(line)
    return [(title, '\n'.join(body).strip()) for title, body in flags], '\n'.join(lead).strip()


def _title_key(title):
    """A section's title as a link names it: its words, compared ignoring case and punctuation."""
    return ' '.join(re.sub(r'[^\w\s]', ' ', title.lower()).split())


def _with_article(words):
    """`words` after "a", or "an" before a vowel."""
    return '%s %s' % ('an' if words[0] in 'aeiou' else 'a', words)


def page_problems(text, piece_of, page, must, must_words, questions=(), question_words='', figures=(), described=True):
    """What a page breaks of the rules the service checks before it keeps it, each in one sentence (an empty list
    when it breaks none). `piece_of(handle)`: None when no piece of the record has that handle, else (kind, name),
    the kind 'finding', 'figure' (a figure's file that some piece shows) or another type's word, a package's
    'package'. `page`: which page it is ('report', 'package' or 'project'), which names its first section
    (FIRST_SECTIONS); `described`: for the project's page, whether the project has a description recorded, without
    which the page must not have that section at all. `must`: [(handle, name)], the findings the page must mark;
    `must_words` names them ("a bullet of the report"). `questions`: [(handle, name)], the questions whose state the
    page must mark; `question_words` names them ("a question of package gaps"). `figures`: [(handle, name, whose)],
    the figures the page must place, `whose` naming what shows each ("a figure of the report itself")."""
    out = []
    first = next((line for line in text.split('\n') if line.strip()), '')
    if not first.startswith('# '):
        out.append('the page does not start with its title, one line "# <title>"')
    sections = [t for _, t in PAGE_SECTION.findall(text)]
    want = FIRST_SECTIONS[page]
    if page == 'project' and not described:
        # No description of the project is recorded: the page says nothing of what the project is about.
        if not sections:
            out.append('the page has no section: its first section is "## %s"' % UNDESCRIBED_FIRST_SECTION)
        elif any(_title_key(t) == _title_key(want) for t in sections):
            out.append('the page has the section "## %s", and the project has no description recorded (the pieces say '
                       'it has no charter): leave that section out, and start the page with "## %s"'
                       % (want, UNDESCRIBED_FIRST_SECTION))
    elif not sections:
        out.append('the page has no section: its first section is "## %s"' % want)
    elif _title_key(sections[0]) != _title_key(want):
        out.append('the first section of the page is "%s": its first section is "## %s"' % (sections[0], want))
    figured = PAGE_FIGURE.findall(text)
    links = PAGE_LINK.findall(text)
    marks = PAGE_MARK.findall(text)
    for h in dict.fromkeys([h for _, h in figured] + [h for _, h in links] + marks):
        if piece_of(h) is None:
            out.append('the handle %s names no piece of this record' % h)
    for h in dict.fromkeys(marks):
        found = piece_of(h)
        if found is not None and found[0] not in MARK_KINDS:
            out.append('the mark [%s] is on %s, %s "%s": a mark is on a finding, a question, a decision or a '
                       'package; %s' % (h, _with_article(found[0]), h, found[1],
                                        'place a figure as ![caption](%s)' % h if found[0] == 'figure'
                                        else 'link %s as [words](%s)' % (_with_article(found[0]), h)))
    for h in dict.fromkeys(h for _, h in figured):
        found = piece_of(h)
        if found is not None and found[0] != 'figure':
            out.append('![...](%s) is not a figure among the pieces: %s "%s" is %s'
                       % (h, h, found[1], _with_article(found[0])))
    titles = {_title_key(t) for t in sections}
    for words, title in dict.fromkeys(PAGE_SECTION_LINK.findall(text)):
        if _title_key(title) not in titles:
            out.append('the link [%s](#%s) names no section of this page: its sections are %s'
                       % (words, title, ', '.join('"%s"' % t for t in sections) or 'none'))
    rest = PAGE_SECTION_LINK.sub('', PAGE_MARK.sub('', PAGE_LINK.sub('', PAGE_FIGURE.sub('', text))))
    for h in dict.fromkeys(PAGE_BARE.findall(rest)):
        out.append('the handle %s stands bare in the text: a handle appears only in a link [words](%s), a mark [%s] '
                   'or a figure ![caption](%s)' % (h, h, h, h))
    for path in dict.fromkeys(PAGE_PATH.findall(text)):
        out.append('a file path is in the text: %s' % path)
    marked = set(marks)
    for h, name in must:
        if h not in marked:
            out.append('%s, %s "%s", is not marked: a sentence that states its result ends with [%s]'
                       % (must_words, h, name, h))
    for h, name in questions:
        if h not in marked:
            out.append('%s, %s "%s", has no state mark: its link is followed by [%s]' % (question_words, h, name, h))
    placed = {h for _, h in figured}
    for h, name, whose in figures:
        if h not in placed:
            out.append('%s, %s "%s", is not placed: it stands on a line of its own as ![caption](%s)'
                       % (whose, h, name, h))
    return out


# ------------------------------------------------------------------ the list


class Check:
    """One check: `kind` (its row's kind), `runner` and `runner_name` (its run's worker kind and name), `task` (the
    file of this folder it is given, or None), `start(job)` -> (argv, whether standard error goes with standard
    output, the agent it runs on or None for a run without one) or NoResult, `read(job, status)`, the job's `agent`
    being that one, -> (outcome, text) or NoResult, `objections` (the outcomes that object)
    and `reason(outcome, text, status, second)` (the mark's line for an objection; `second`: what a second reading of
    it is or concluded, or '')."""

    def __init__(self, kind, runner, runner_name, runner_words, task, start, read, supports, objections, reason):
        self.kind, self.runner, self.runner_name, self.runner_words = kind, runner, runner_name, runner_words
        self.task, self.start, self.read = task, start, read
        self.supports, self.objections, self.reason = supports, objections, reason


CHECKS = [
    Check(REFEREE_KIND, 'referee', 'the referee', "a referee's run that reads a raised finding against the files",
          TASK_FILE, start_referee, read_referee, ('supported',), ('overreaches', 'unsupported'), referee_reason),
    Check('re-run', 're-runner', 'the re-run', "the run of a raised finding's command again",
          None, start_rerun, read_rerun, ('ran',), ('failed',), rerun_reason),
]
BY_KIND = {c.kind: c for c in CHECKS}
# The second reading, beside the list: started and read as a check is, never part of a finding's mark by itself
# (it supports nothing and objects to nothing).
SECOND_READING = Check(SECOND_KIND, SECOND_RUNNER, SECOND_NAME, SECOND_WORDS, SECOND_TASK, start_second, read_second,
                       (), (), None)
# Everything that runs as a check's run does, by its row's kind: how each is started and read. Its runs' worker kinds.
ENTRIES = dict(BY_KIND, **{SECOND_KIND: SECOND_READING})
RUN_KINDS = tuple(c.runner for c in ENTRIES.values())

# ------------------------------------------------------------------ the mark

RUNNING, DONE, NO_RESULT = 'running', 'done', 'no result'           # a check's states
CHECKED, OBJECTED, BEING_CHECKED, NOT_CHECKED = 'checked', 'objected', 'being checked', 'not checked'
# A finding the user kept as it reads over a referee's objection (the decision the service asks on a disputed one).
KEPT_OVER_OBJECTION = 'kept over objection'
# What the referee found, in the words of a kept objection's line of reason, by its verdict.
KEPT_VERDICT_WORDS = {'overreaches': 'that it says more than the files show',
                      'unsupported': 'that the files do not support it'}

# How long a mark's line of reason may be, in characters, with the mark that says it was cut. The line goes into every
# `rs-track news` line and every bullet of a session's start text; what an agent needs from it to act is the
# referee's narrower claim or first finding, or the last line of an error, which is one or two sentences: up to about
# 300 characters. At half this value a two-sentence claim loses its end, where the narrowing usually is; at ten times
# one finding's line runs to half a page in each of those places. The whole text stays in the check, which
# `rs-track show` gives.
MARK_REASON_MAX_CHARS = 400
REASON_CUT = ' [cut; rs-track show on the check gives its whole text]'


def _bounded(reason):
    if len(reason) <= MARK_REASON_MAX_CHARS:
        return reason
    return reason[:MARK_REASON_MAX_CHARS - len(REASON_CUT)].rstrip() + REASON_CUT


def standing_checks(checks, amendments):
    """Each kind of the list's standing conclusion, {kind: check}, from a finding's checks and its amendments, as
    `mark` takes them: the latest check of that kind (by start) that has a result, except that an objection stays
    standing until the finding was amended after its result and a check of that kind started after that amendment
    supports it. A check with no result, and a check of a kind outside the list (a second reading), do not count."""
    standing = {}
    for c in sorted(checks, key=lambda c: c['started']):
        if c['state'] != DONE or c['kind'] not in BY_KIND:
            continue
        entry, prev = BY_KIND[c['kind']], standing.get(c['kind'])
        if prev is not None and prev['outcome'] in entry.objections and c['outcome'] not in entry.objections:
            if not any(prev['ended'] < a < c['started'] for a in amendments):
                continue
        standing[c['kind']] = c
    return standing


def mark(checks, amendments, kept=()):
    """A finding's mark and its one line of reason, from its checks, its amendments and what the user kept it over.

    `checks`: every check of the finding, each a dict with `kind`, `state` (running, done, no result), `outcome`,
    `body` (its text), `status` (its run's exit status), `started` (the number of the event that recorded it) and
    `ended` (the number of the event that gave its result); and, from the record, `id` (the check's id) and `reads`
    (for a second reading, the id of the referee's check it reads). `amendments`: the numbers of the events that
    changed the finding's statement, what it covers, its hedge or its re-run command. `kept`: the ids of the referee's
    checks the user kept the finding over, as it read, against their objection.

    Only the kinds of the list count: a kind's standing conclusion is `standing_checks`'. A referee's standing
    objection the user kept the finding over does not object; it holds for that check only, so a later referee check
    that objects is a new objection. Objected when any other kind's standing conclusion is an objection, also while
    another check runs; otherwise being checked while a check of the list runs; otherwise, when every kind of the list
    has a standing conclusion, kept over objection when the referee's is an objection the user kept it over (the line
    of reason says so, and what the other kinds concluded), else checked; otherwise not checked. A second reading never
    makes a finding checked, objected or being checked: when the referee's standing objection has one, the line of
    reason says what the latest of them is or concluded (`second_words`), before the narrower claim or the first
    finding. The line of reason is cut at MARK_REASON_MAX_CHARS.
    """
    standing = standing_checks(checks, amendments)
    kept_over = None
    for entry in CHECKS:
        c = standing.get(entry.kind)
        if c is not None and c['outcome'] in entry.objections:
            if entry.kind == REFEREE_KIND and c.get('id') is not None and c['id'] in kept:
                kept_over = c
                continue
            seconds = [s for s in checks if s['kind'] == SECOND_KIND and c.get('id') is not None
                       and s.get('reads') == c['id']]
            second = (second_words(max(seconds, key=lambda s: s['started']), c['outcome'])
                      if seconds else '')
            return OBJECTED, _bounded(single_line(entry.reason(c['outcome'], c['body'], c.get('status'), second)))
    running = [c['kind'] for c in checks if c['state'] == RUNNING and c['kind'] in BY_KIND]
    if running:
        return BEING_CHECKED, 'running: %s' % ', '.join(dict.fromkeys(running))
    if all(e.kind in standing for e in CHECKS):
        if kept_over is not None:
            kept_words = ('the referee found %s, and the user kept it as it reads'
                          % KEPT_VERDICT_WORDS[kept_over['outcome']])
            return KEPT_OVER_OBJECTION, _bounded(single_line('; '.join(
                [kept_words] + ['%s: %s' % (e.kind, standing[e.kind]['outcome']) for e in CHECKS
                                if e.kind != REFEREE_KIND])))
        return CHECKED, '; '.join('%s: %s' % (e.kind, standing[e.kind]['outcome']) for e in CHECKS)
    missing = []
    for e in CHECKS:
        if e.kind in standing:
            continue
        mine = [c for c in sorted(checks, key=lambda c: c['started']) if c['kind'] == e.kind]
        missing.append('%s: %s' % (e.kind, 'no result (%s)' % mine[-1]['body'] if mine else 'not run'))
    return NOT_CHECKED, _bounded(single_line('; '.join(missing)))
