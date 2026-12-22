"""Assembles the security page from the parts in this folder into the file named by the first argument. Run by ../build.py."""
import os, html, sys
H = os.path.dirname(os.path.abspath(__file__))
rd = lambda n: open(os.path.join(H, n), encoding='utf-8').read()

AG = '<rect class="a" x="{x}" y="{y}" width="14" height="14" rx="2"/>'
def box(x, y, w, h, c='l'): return f'<rect class="{c}" x="{x}" y="{y}" width="{w}" height="{h}"/>'
def tx(x, y, s, a='start', st=''): return f'<text x="{x}" y="{y}" text-anchor="{a}" {st}>{html.escape(s)}</text>'
def cross(x, y): return f'<path class="x" d="M{x-5} {y-5}l10 10m0-10l-10 10"/>'
def mv(x, y, dx, dy=0, ok=False): return f'<circle class="mv{" ok" if ok else ""}" cx="{x}" cy="{y}" r="4.5" style="--dx:{dx}px;--dy:{dy}px"/>'
ag = lambda x, y: AG.format(x=x, y=y)

W = [
 ('One container per project', 'Each project has its own container, workspace and network, with no route to another project.', 'One project reading or changing another project’s work.', 'Without Sysbox, a compromised project with inner Docker can reach the other workspaces.',
  box(8,18,92,74,'b')+box(140,18,92,74,'b')+ag(24,48)+ag(202,48)+tx(16,108,'project A')+tx(148,108,'project B')+'<path class="o" d="M100 40V70"/>'+mv(44,55,50)),
 ('No host credential, no Docker socket', 'Neither is passed into a project. The agent signs in inside the project, and destroying the project deletes that sign-in.', 'Use of your keys and of your machine’s Docker.', 'This too depends on Sysbox. A GitHub SSH key you choose to give to a box can be used by the agent in it.',
  box(8,18,104,74,'b')+ag(24,48)+box(152,18,80,30)+box(152,62,80,30)+tx(162,37,'~/.ssh')+tx(162,81,'docker')+'<path class="l dash" d="M112 33H152M112 77H152"/><path class="o" d="M112 26V86"/>'+mv(44,55,60)),
 ('Inner Docker under Sysbox', 'A project can run its own Docker daemon for workers, boxes and test containers. Sysbox puts the project in a user namespace, where its root is not root on your machine.', 'Root in the project acting as root on your machine.', 'Without Sysbox RS starts these projects --privileged, and walls 1, 2 and 6 do not hold against a compromised project.',
  box(8,10,224,86)+box(24,22,150,62,'b')+box(66,34,96,38,'b dash')+box(74,42,22,22)+box(103,42,22,22)+box(132,42,22,22)+ag(36,46)+'<path class="o" d="M174 30V76"/>'+tx(182,57,'root')+tx(16,108,'your machine')),
 ('A network with no side on your machine', 'Your machine has no address and no route on a project’s network. The router is its only way to the internet.', 'Connections to your machine’s own services, and routes around the router.', 'If your machine holds a public address, an open project can reach the services on it, as the internet can.',
  box(8,18,70,40,'b')+ag(22,31)+box(166,18,66,40,'g')+tx(199,42,'router','middle')+'<path class="b" d="M78 38H166"/>'+mv(88,38,68,0,True)+box(60,76,120,26)+tx(120,93,'your machine','middle')+'<path class="o" d="M96 62H146"/>'),
 ('The router and its three egress modes', 'Locked, the default of every workflow but the legacy one, allows ports 80 and 443, and DNS to your resolvers. Allowlist allows the hosts on one list you keep; other names do not resolve. Open allows any public address.', 'Private, LAN and tailnet addresses, in all three modes.', 'Locked still allows any website. A host on the Allowlist allows its whole site: github.com means every repository there.',
  ag(14,48)+box(96,10,26,88,'b')+'<path class="g" d="M34 55H64V30H226"/><path class="l" d="M64 55H96M64 55V80H96"/><path class="o" d="M96 46V90"/>'+tx(132,24,'443')+tx(132,59,'22')+tx(132,84,'192.168.1.1')+mv(66,80,24)),
 ('Read-only data', 'The data folders you share are mounted read-only. What the agent writes goes to its own workspace.', 'Changes to your original data.', 'The agent can read the data, and send it wherever the egress mode allows. The mount depends on Sysbox.',
  ag(14,48)+box(150,24,82,62)+tx(191,51,'your data','middle')+tx(191,69,'read-only','middle')+'<path class="g" d="M150 40H40"/><path class="g" d="M46 35l-6 5l6 5"/><path class="o" d="M146 56V80"/>'+mv(42,68,96)),
 ('The broker’s fixed list of verbs', 'The web interface has no Docker access. It asks the broker, which accepts a fixed list of verbs; destroy and a few others need the master password again.', 'Docker commands of their own from someone who has taken over the web interface.', 'They can still do what a signed-in browser can, and can end up with the keys of the shared services.',
  box(8,34,58,42)+tx(37,59,'web','middle')+box(100,12,70,86,'b')+tx(135,32,'create','middle')+tx(135,50,'start','middle')+tx(135,68,'stop','middle')+tx(135,86,'destroy','middle')+box(184,34,54,42)+tx(211,59,'Docker','middle','')+'<path class="g" d="M66 46H100M170 55H184"/><path class="o" d="M97 58V92"/><path class="l" d="M66 70H94"/>'),
 ('One gateway for MCP servers', 'A project reaches the servers you ticked for it, with a token that works only from its own network. The servers’ secrets stay outside the project.', 'Calls through the gateway to a server you did not tick.', 'A server at a public address can also be called directly, as far as the egress mode allows.',
  ag(14,48)+box(92,20,42,70,'b')+box(172,18,60,28,'g')+box(172,64,60,28)+tx(202,36,'ticked','middle')+tx(202,82,'not','middle')+'<path class="g" d="M34 50H60V32H172"/><path class="l" d="M60 60V78H92"/><path class="o" d="M134 64V90"/><path class="l dash" d="M134 78H172"/>'+mv(62,78,64)),
 ('Destroy', 'Destroying a project removes its container, network, workspace, sign-in and router rules.', 'Leftovers of a finished or compromised project.', 'A dev project’s fork stays in Gitea, archived and read-only, until you purge it.',
  box(8,18,96,74,'l dash')+box(20,30,30,22,'l dash')+box(60,30,30,22,'l dash')+box(20,62,70,18,'l dash')+cross(56,55)+tx(120,36,'container')+tx(120,54,'network')+tx(120,72,'workspace')+tx(120,90,'sign-in, rules')+'<path class="x" d="M118 32H186M118 50H172M118 68H186M118 86H222" style="stroke-width:1.2"/>'),
]

esc = lambda x: html.escape(x).replace('--privileged', '<code>--privileged</code>').replace('github.com', '<code>github.com</code>')
walls = ''.join(f'<li><svg class="w" viewBox="0 0 240 114" aria-hidden="true">{d}</svg><div><h3>{esc(t)}</h3><p>{esc(p)}</p></div><dl><dt>Stops</dt><dd>{esc(s)}</dd><dt class="e">Ends</dt><dd>{esc(e)}</dd></dl></li>' for t, p, s, e, d in W)

R = [
 ('A compromised agent leaks the sign-in of its own project.', 'That project’s Claude token or API key.', 'Revoke it at the provider and destroy the project.'),
 ('Without Sysbox, root in a project with inner Docker is equivalent to root on your machine.', 'Your machine and every other project.', 'Install Sysbox, then destroy and recreate the project.'),
 ('A project sends out what it can read.', 'Its workspace and the data you shared with it, to any website under Locked and Open.', 'Use the Allowlist mode. It leaves the listed sites, each as a whole.'),
 ('An agent uses a GitHub SSH key that you gave to its box. RS itself gives no GitHub credential to an agent.', 'Everything that key opens on GitHub.', 'Give a deploy key for one repository, read-only unless the box has to push.'),
 ('A security review sends the diff to the reviewer’s model provider.', 'The diff, private code included, with its title and description.', 'Choose a provider you may show that code to.'),
 ('A hostile page makes a search agent leak its credential.', 'The one account that search runs on. The search holds no project data.', 'Revoke it at the provider.'),
 ('A compromised worker writes a misleading result, and the agent that reads it is misled.', 'The conclusions of that project.', 'Check the evidence before you rely on a result.'),
 ('A dev project’s fork remains after the project is destroyed.', 'The agent’s branches, pull requests, issues and wiki in Gitea, archived and read-only.', 'Purge it on the Services page.'),
 ('Someone chains a kernel exploit through Sysbox or runc.', 'Your machine.', 'Nothing within RS. It does not defend against this.'),
]
rows = '\n'.join(f'<tr><th scope="row">{esc(a)}</th><td data-l="Reaches">{esc(b)}</td><td data-l="You can">{esc(c)}</td></tr>' for a, b, c in R)
js = rd('theme.js') + rd('machine.js') + """
new IntersectionObserver(function(e){e[0].target.classList.toggle('seen',e[0].isIntersecting);}).observe(document.getElementById('wall-list'));
"""
out = rd('page.html')
for k, v in (('@BASE@', rd('base.css')), ('@THEMEHEAD@', rd('theme-head.html').strip()), ('@THEME@', rd('theme.css')), ('@CSS@', rd('style.css')), ('@WALLS@', walls), ('@ROWS@', rows), ('@LOGO@', rd('logo.html').strip()), ('@JS@', js)):
    assert k in out, k
    out = out.replace(k, v)
open(sys.argv[1], 'w', encoding='utf-8').write(out)
print(sys.argv[1], len(out))
