def chips(xs, hi=()):
    return '<div class="chips">' + ''.join(f'<span{" class=hi" if x in hi else ""}>{x}</span>' for x in xs) + '</div>'
def rows(l, w=330, m=''):
    return f'<div class="pt {m}" style="max-width:{w}px">' + ''.join(f'<div><span>{a}</span><span class="{c}">{b}</span></div>' for a, b, c in l) + '</div>'
B = [
 dict(w=1, t='Eleven workflows', d='user-guide/workflows.html',
  a=chips(['lab', 'researcher', 'companion', 'research', 'dev', 'sandbox-dind', 'sandbox', 'open-knowledge', 'social-data-pipeline', 'academic-research-skills', 'scientific-agent-skills'], ('lab', 'dev')),
  p='A workflow is chosen when a project is created, and decides what its container holds. Four are for research, three are bases, and four set up a public project. The older <code>research</code> workflow is kept as legacy.'),
 dict(t='Claude Code and pi', d='architecture/Projects.html',
  a='<div class="row"><span class="wallx"><b>Claude Code</b><br><span class="mu">a Claude account</span></span><span class="wallx"><b>pi</b><br><span class="mu">an API key</span></span></div>',
  p='Both agents receive the same instructions and reach the same services. A project can carry both. The legacy research workflow runs on Claude Code only.'),
 dict(t='Working modes', d='user-guide/working-mode.html',
  a='<div class="row"><span class="bxx">plan</span><span class="mu">→</span><span class="bxx">doer</span><span class="mu">→</span><span class="bxx">checker</span></div>',
  p='A dev project has a working mode, which sets who implements and who reviews. The modes are direct, doer-checker, checker-doer and planner-doer-checker. In each, the agent shows its plan and waits for your go.'),
 dict(t='Shared data folders', d='architecture/Projects.html',
  a='<div class="row m"><span class="bxx">~/data</span><span class="mu">→</span><span class="wallx">mnt/data</span></div>',
  p='Folders you share with a project appear under <code>/workspace/mnt</code>, read-only. They are chosen when the project is created and can be changed later.'),
 dict(t='Usage', d='user-guide/browser-ui.html',
  a=rows([('station-logs', '1.9 M · $14.20', 'mu'), ('corpus-tagger', '0.8 M · $6.05', 'mu'), ('survey-2024', '0.5 M · $3.70', 'mu')], 240),
  p='Host → Usage lists the tokens and dollars of each project’s agents, for the last 30 days and in total. A row opens to one line per model. The figures here are examples.'),
 dict(w=1, t='Sessions at a glance', d='user-guide/browser-ui.html',
  a='<div class="pt" style="max-width:380px"><div><span>station-logs</span><span><i class="ac w">1</i> <i class="ac s">2</i></span></div><div><span>corpus-tagger</span><span><i class="ac a">1</i></span></div><div><span>survey-2024</span><span><i class="ac w">1</i></span></div></div>',
  p='Each project in the sidebar counts its agent sessions: green for working, amber for waiting for you, blue for subagents. A project can send a browser notification when a session hands back.'),
 dict(w=1, t='Three egress modes', d='user-guide/egress-modes.html',
  a=rows([('Locked', 'web ports and DNS', 'mu'), ('Allowlist', 'the hosts on your list', 'mu'), ('Open', 'any public address', 'mu')], 360),
  p='The egress mode sets what a project can reach on the internet. It is changed in the project’s settings, without a restart. Private, LAN and tailnet addresses are blocked in all three modes.'),
 dict(t='Backup of the services', d='user-guide/browser-ui.html',
  a=chips(['Gitea', 'Aldine', 'MCP servers', 'accounts', 'reviews', 'search settings']),
  p='One encrypted file holds the services and their data. You choose its passphrase, and a lost passphrase cannot be recovered. Projects are not part of it.'),
 dict(t='Hold on new releases', d='user-guide/security-model.html',
  a='<div class="days"><div class="bar"><i style="left:8%"></i><i style="left:38%"></i><i class="h" style="left:78%"></i></div><p><span>older</span><span>held</span><span>today</span></p></div>',
  p='An optional setting, off by default: a refresh of the agents, the editor and the reader takes only releases at least a number of days old. It does not cover Claude Code’s self-update inside a project.'),
]
