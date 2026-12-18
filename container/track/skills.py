"""Earned skills: ways of working a session found and proved, kept as files beside the tracking record and copied
into the agents' own skill folders once they are promoted.

A skill is a folder named `earned-<name>` with its SKILL.md (the instructions, with the name and the description at
its top) and the other files its proposal listed. A proposed skill is a candidate: it sits under
`<data folder>/skills/candidates/` and no agent loads it. A candidate with a use that went well since it was last
proposed or retired can be promoted: its folder moves to `<data folder>/skills/active/`, and its listed files are
copied into each agent's skill folder that is there (Claude Code's `~/.claude/skills/<name>/`, pi's
`~/.local/share/pi-agent/agent/skills/<name>/`). Retiring takes it back to the candidates and removes those copies,
file by file. One set per project; nothing of it is in the database. The log of each skill's proposals, uses,
promotions and retirements is one file beside the two folders (`skills.log`), one line per event.

The service runs as the agents' user, so `~` is the agents' home. Every path here is built from the data folder, the
two agent folders and a skill name (or a file name) that passed the rules below; nothing is ever removed recursively.
Python standard library only.
"""
import json
import os
import re
import tempfile
from pathlib import Path

from store import Refused, now

SKILLS_DIR = 'skills'                  # under the service's data folder
CANDIDATES, ACTIVE = 'candidates', 'active'
LOG_NAME = 'skills.log'                # beside the two folders
# The Agent Skills naming rule Claude Code and pi share: lowercase letters, digits and single hyphens, at most 64
# characters. An earned skill's name starts with `earned-` (added when the name given lacks it).
SKILL_NAME = re.compile(r'[a-z0-9]+(-[a-z0-9]+)*')
SKILL_NAME_MAX = 64
SKILL_PREFIX = 'earned-'
SKILL_FILE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')    # another file of a skill: a plain name
SKILL_MD = 'SKILL.md'
# The agents' own folders, under the agents' home: a skill is copied into `<folder>/skills/<name>/` only where the
# agent's folder is there. pi's counts only with pi's settings in it: the folder itself is in every project, for the
# link to the session logs (agent/rs-logs-link).
AGENT_FOLDERS = (('Claude Code', ('.claude',)), ('pi', ('.local', 'share', 'pi-agent', 'agent')))
PI_SETTINGS = 'settings.json'
# The log's events.
PROPOSED, USED_OK, USED_FAILED, PROMOTED, RETIRED = 'proposed', 'used-ok', 'used-failed', 'promoted', 'retired'


def single_line(text):
    return ' '.join(str(text).split())


def skill_name(raw):
    """The skill's name (with `earned-` in front when the name given lacks it), or Refused."""
    name = raw if raw.startswith(SKILL_PREFIX) else SKILL_PREFIX + raw
    if not SKILL_NAME.fullmatch(name) or len(name) > SKILL_NAME_MAX:
        raise Refused('%r is not a skill name: use lowercase letters, digits and single hyphens, at most %d characters '
                      '(earned- is put in front), as rs-track skill propose tidy-csv.'
                      % (raw, SKILL_NAME_MAX - len(SKILL_PREFIX)))
    return name


def check_file_name(given, name):
    """Refused when `name` (the last part of the path `given`) is not a plain file name a skill may hold."""
    if not SKILL_FILE_NAME.fullmatch(name) or name == SKILL_MD:
        raise Refused('%s: a skill\'s other file has a plain name (letters, digits, dot, dash, underscore, not starting '
                      'with a dot) and is not SKILL.md, which rs-track skill propose writes from --body.' % given)


def skills_root(data_dir):
    return Path(data_dir) / SKILLS_DIR


def skill_dir(data_dir, state, name):
    return skills_root(data_dir) / state / name


def state_of(data_dir, name):
    for state in (CANDIDATES, ACTIVE):
        if skill_dir(data_dir, state, name).is_dir():
            return state
    return None


def agent_folders():
    """(the agent, its skills folder) for each agent whose own folder is in the agents' home."""
    home = Path.home()
    out = []
    for who, parts in AGENT_FOLDERS:
        folder = home.joinpath(*parts)
        if folder.is_dir() and (who != 'pi' or (folder / PI_SETTINGS).is_file()):
            out.append((who, folder / SKILLS_DIR))
    return out


def _write(path, content):
    """Write bytes through a fresh temp file and a rename: a reader never sees half a file, and a link at the name is
    replaced, never followed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.%s.' % path.name, dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(content)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _log(data_dir, event, name, detail=''):
    skills_root(data_dir).mkdir(parents=True, exist_ok=True)
    line = ('%s %s %s %s' % (now(), event, name, single_line(detail))).rstrip() + '\n'
    fd = os.open(skills_root(data_dir) / LOG_NAME, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, 'a', encoding='utf-8') as f:
        f.write(line)


def _log_lines(data_dir):
    """The log, each line as [time, event, name, detail]."""
    try:
        text = (skills_root(data_dir) / LOG_NAME).read_text(encoding='utf-8')
    except FileNotFoundError:
        return []
    return [line.split(' ', 3) for line in text.splitlines() if line.strip()]


def listed_files(data_dir, name):
    """The skill's files, as its last proposal listed them (SKILL.md first)."""
    files = []
    for parts in _log_lines(data_dir):
        if len(parts) >= 4 and parts[1] == PROPOSED and parts[2] == name:
            files = [f for f in parts[3].removeprefix('files=').split(',') if f]
    return files


# ------------------------------------------------------------------ the verbs

def propose(data_dir, name, description, body, extras):
    """A new candidate, or a candidate changed: `body` is the instructions' text, `extras` [(file name, bytes)]."""
    if not single_line(description or ''):
        raise Refused('A skill needs a description, which says when an agent should use it: rs-track skill propose %s '
                      '--description <text> --body <path>.' % name)
    if len({n for n, _ in extras}) != len(extras):
        raise Refused('Two of the files given with --file share a name; a skill keeps one file of each name.')
    if state_of(data_dir, name) == ACTIVE:
        raise Refused('%s is active; retire it first to change it (rs-track skill retire %s --reason <text>).'
                      % (name, name))
    d = skill_dir(data_dir, CANDIDATES, name)
    listed = [SKILL_MD] + [n for n, _ in extras]
    for stale in (listed_files(data_dir, name) if d.is_dir() else []):
        if stale not in listed and (d / stale).is_file():
            raise Refused('%s already holds %s, which this proposal does not list; propose it under another name.'
                          % (name, stale))
    text = ('---\nname: %s\ndescription: %s\n---\n\n%s\n'
            % (name, json.dumps(single_line(description)), body.strip()))
    _write(d / SKILL_MD, text.encode('utf-8'))
    written = [SKILL_MD]
    for n, content in extras:
        try:
            _write(d / n, content)
        except OSError as e:
            raise Refused('%s could not be written into %s (%s). What this call wrote there is kept: %s. The proposal '
                          'was not logged; run rs-track skill propose again once the file can be written.'
                          % (n, d, e.strerror, ', '.join(written))) from None
        written.append(n)
    _log(data_dir, PROPOSED, name, 'files=' + ','.join(listed))
    return ('%s proposed: a candidate, which no agent loads, in %s. Log each use with rs-track skill used %s --ok or '
            '--failed; it can be promoted after a use that went well.' % (name, d, name))


def used(data_dir, name, ok, failed, note):
    if ok == failed:
        raise Refused('Say how the use went: rs-track skill used %s --ok, or --failed.' % name)
    if not state_of(data_dir, name):
        raise Refused('There is no skill %s: rs-track skill list lists them.' % name)
    event = USED_OK if ok else USED_FAILED
    _log(data_dir, event, name, note or '')
    return '%s: a use that %s is logged.' % (name, 'went well' if ok else 'failed')


def _copy_into(data_dir, name, folder, files):
    """Copy a skill's listed files into one agent's skills folder: a problem to report, or None."""
    target = folder / name
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        return '%s is not a folder, so %s was not placed there.' % (target, name)
    try:
        target.mkdir(parents=True, exist_ok=True)
        for f in files:
            _write(target / f, (skill_dir(data_dir, ACTIVE, name) / f).read_bytes())
    except OSError as e:
        return '%s could not be copied into %s (%s).' % (name, target, e.strerror)
    return None


def promote(data_dir, name):
    state = state_of(data_dir, name)
    if state != CANDIDATES:
        raise Refused('%s is not a candidate skill%s: rs-track skill list lists them.'
                      % (name, ' (it is active already)' if state == ACTIVE else ''))
    ok_since_change = False
    for parts in _log_lines(data_dir):
        if len(parts) >= 3 and parts[2] == name:
            if parts[1] in (PROPOSED, RETIRED):
                ok_since_change = False         # a changed or retired skill is proved again
            elif parts[1] == USED_OK:
                ok_since_change = True
    if not ok_since_change:
        raise Refused('%s has no use that went well logged since it was last proposed or retired; promote it after '
                      'rs-track skill used %s --ok.' % (name, name))
    listed = listed_files(data_dir, name)
    extra = sorted(f.name for f in skill_dir(data_dir, CANDIDATES, name).iterdir()
                   if f.name not in listed and not f.name.startswith('.'))
    if extra:
        raise Refused('%s holds %s, which its proposal does not list; propose it again (rs-track skill propose) with '
                      'every file it needs.' % (name, ', '.join(extra)))
    skill_dir(data_dir, ACTIVE, name).parent.mkdir(parents=True, exist_ok=True)
    os.replace(skill_dir(data_dir, CANDIDATES, name), skill_dir(data_dir, ACTIVE, name))
    folders = agent_folders()
    problems = [p for p in (_copy_into(data_dir, name, f, listed) for _, f in folders) if p]
    _log(data_dir, PROMOTED, name)
    if folders:
        line = '%s promoted: it is in the agents\' skill folders from now on (%s).' % (
            name, ', '.join(str(f) for _, f in folders))
    else:
        line = ('%s promoted. No agent\'s folder is here, so it was copied nowhere yet; rs-track skill sync copies it '
                'once one is.' % name)
    return '\n'.join([line] + ['warning: ' + p for p in problems])


def retire(data_dir, name, reason):
    if not single_line(reason or ''):
        raise Refused('Retiring a skill needs a reason: rs-track skill retire %s --reason <text>.' % name)
    if state_of(data_dir, name) != ACTIVE:
        raise Refused('%s is not an active skill: rs-track skill list lists them.' % name)
    files = listed_files(data_dir, name)
    kept, links = [], []
    for _, folder in agent_folders():
        target = folder / name
        if target.is_symlink():
            links.append(str(target))
            continue
        if not target.is_dir():
            continue
        for f in files:
            p = target / f
            if p.is_file() or p.is_symlink():
                p.unlink()
        try:
            target.rmdir()
        except OSError:
            kept.append(str(target))
    os.replace(skill_dir(data_dir, ACTIVE, name), skill_dir(data_dir, CANDIDATES, name))
    _log(data_dir, RETIRED, name, reason)
    lines = ['%s retired: back among the candidates, and its files are gone from the agents\' skill folders.' % name]
    lines += ['note: %s still holds files the skill does not list, so the folder was left in place.' % k for k in kept]
    lines += ['note: %s is a link, not a folder, so it was left as it is and nothing in it was removed.' % k
              for k in links]
    return '\n'.join(lines)


def sync(data_dir):
    """Copy every active skill's listed files into each agent's skills folder that is there. Removes nothing."""
    root = skills_root(data_dir) / ACTIVE
    names, problems = [], []
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if d.is_dir() and d.name.startswith(SKILL_PREFIX) and SKILL_NAME.fullmatch(d.name) \
                    and len(d.name) <= SKILL_NAME_MAX:
                names.append(d.name)
            else:
                problems.append('%s is not an earned skill\'s folder (a folder named earned-<name>), so it was not '
                                'copied.' % d)
    folders = agent_folders()
    if not names:
        lines = ['No earned skill is active: nothing to copy.']
    elif not folders:
        lines = ['No agent\'s folder is here (%s), so no earned skill was copied.'
                 % ', '.join(str(Path.home().joinpath(*parts)) for _, parts in AGENT_FOLDERS)]
    else:
        for name in names:
            files = listed_files(data_dir, name)
            problems += [p for p in (_copy_into(data_dir, name, f, files) for _, f in folders) if p]
        lines = ['%d active earned skill%s (%s) copied into %s.'
                 % (len(names), '' if len(names) == 1 else 's', ', '.join(names), ', '.join(str(f) for _, f in folders))]
    return '\n'.join(lines + ['warning: ' + p for p in problems])


def listing(data_dir):
    uses = {}
    for parts in _log_lines(data_dir):
        if len(parts) >= 3 and parts[1] in (USED_OK, USED_FAILED):
            c = uses.setdefault(parts[2], [0, 0])
            c[0 if parts[1] == USED_OK else 1] += 1
    rows = []
    for state, word in ((ACTIVE, 'active'), (CANDIDATES, 'candidate')):
        d = skills_root(data_dir) / state
        if d.is_dir():
            for s in sorted(d.iterdir()):
                if s.is_dir():
                    ok, bad = uses.get(s.name, [0, 0])
                    rows.append('%s (%s): %d ok, %d failed' % (s.name, word, ok, bad))
    if not rows:
        return 'No earned skills yet: rs-track skill propose <name> --description <text> --body <path> proposes one.'
    return '\n'.join(rows)
