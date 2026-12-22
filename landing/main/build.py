"""Assemble the main page from parts/ into the file named by the first argument. Run by ../build.py."""
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
def rd(n):
    with open(os.path.join(here, 'parts', n), encoding='utf-8') as f:
        return f.read().rstrip('\n')
servers = ['search', 'aldine', 'survey-db']
rows = [('station-logs', 0, 'search aldine'), ('corpus-tagger', 0, 'search'), ('survey-2024', 0, 'search survey-db'), ('survey-2024 / extracts', 1, 'survey-db'), ('scratch', 0, '')]
def row(n, b, on):
    label = '└ ' + n.split(' / ')[1] if b else n
    bs = ''.join(f'<button type="button" class="mb{" on" if s in on.split() else ""}" aria-pressed="{str(s in on.split()).lower()}" data-w="{n}">{s}</button>' for s in servers)
    return f'<div class="mrow{" bxr" if b else ""}"><span>{label}</span><span class="mbs">{bs}</span></div>'
# The New Project window's cards (Research and Base only): fixed data of this page, kept with its other parts.
wf = json.loads(rd('workflows.json'))
host = [('corpus-tagger', 'dev', '', 'running', 2241, '3.1 GB'), ('pilot-2023', 'researcher', 't-res', 'stopped', 2246, '1.2 GB'), ('reading-notes', 'open-knowledge', '', 'running', 2242, '0.6 GB'), ('scratch', 'sandbox-dind', 't-sb', 'running', 2245, '0.9 GB'), ('station-logs', 'lab', 't-res', 'running', 2240, '6.4 GB'), ('survey-2024', 'researcher', 't-res', 'running', 2243, '4.8 GB')]
hostrows = ''.join(f'<tr><td>{n}</td><td><span class="tb {c}">{w}</span></td><td class="{"run" if st == "running" else "off"}">{st}</td><td><code>localhost:{pt}</code></td><td data-size="{sz}">—</td><td>{"<span class=fb>Attach</span>" if st == "stopped" else ""}</td></tr>' for n, w, c, st, pt, sz in host)
us = [('station-logs', '12 Dec', ['1.9M', '14.20', '1.9M', '14.20'], None, [('Opus', ['1.4M', '12.90', '1.4M', '12.90'], None), ('Sonnet', ['0.5M', '1.30', '0.5M', '1.30'], None)]),
      ('corpus-tagger', '2 Dec', ['0.8M', '6.05', '0.8M', '6.05'], None, [('Opus', ['0.8M', '6.05', '0.8M', '6.05'], None)]),
      ('survey-2024', '14 Oct', ['0.3M', '2.60', '2.2M', '17.40'], ['0.2M', '1.10', '0.6M', '3.05'], [('Opus', ['0.3M', '2.60', '2.2M', '17.40'], None), ('openrouter/z-ai/glm-5.3', None, ['0.2M', '1.10', '0.6M', '3.05'])]),
      ('scratch', '30 Nov', ['41.2k', '0.38', '41.2k', '0.38'], None, [('Opus', ['41.2k', '0.38', '41.2k', '0.38'], None)]),
      ('reading-notes', '8 Nov', ['12.7k', '0.11', '96.0k', '0.84'], None, [('Opus', ['12.7k', '0.11', '96.0k', '0.84'], None)])]
def cells(c, p):
    return ''.join(f'<td class="uc">{x}</td>' for x in (c or ['–'] * 4)) + ''.join(f'<td class="upi">{x}</td>' for x in (p or ['–'] * 4))
usage = ''.join(f'<tr data-u="{n}"><td><button type="button" aria-expanded="false">{n}</button><small>counted since {s}</small></td>{cells(c, p)}</tr>' + ''.join(f'<tr class="m" data-m="{n}" hidden><td>{mn}</td>{cells(mc, mp)}</tr>' for mn, mc, mp in ms) for n, s, c, p, ms in us)
ns = {}
exec(rd('bento.py'), ns)
page = rd('page.html').replace('@WIN@', rd('win.html'))
js = rd('app.js').replace('@FLOW@', rd('rs-flow.js')).replace('@ICONS@', rd('rs-icons.js')).replace('@WORKFLOWS@', json.dumps(wf, ensure_ascii=False).replace('</', '<\\/')).replace('@LAB@', rd('lab.js')).replace('@OKJS@', rd('ok.js')).replace('@BENTO@', json.dumps(ns['B'], ensure_ascii=False).replace('</', '<\\/'))
for k, v in {'@EDDEV@': rd('eddev.html'), '@EDLAB@': rd('edlab.html'), '@REPORT@': rd('report.html'), '@HOSTROWS@': hostrows, '@USAGE@': usage, '@GITEADASH@': rd('gitea.html').replace('@GSTART@', 'dash'), '@GITEA@': rd('gitea.html').replace('@GSTART@', 'pr'), '@OKPANE@': rd('ok.html'),  '@FETCH@': rd('fetch.html'), '@ALDINE@': rd('aldine.html'), '@ACTIVITY@': rd('activity.html'), '@MCP@': rd('mcp.html').replace('@ROWS@', '\n'.join(row(*r) for r in rows)), '@LOGO@': rd('logo.html'), '@THEMEHEAD@': rd('theme-head.html'), '@THEMEJS@': rd('theme.js'), '@CSS@': rd('base.css') + '\n' + rd('d.css') + '\n' + rd('css3.css') + '\n' + rd('css5.css') + '\n' + rd('ok.css') + '\n' + rd('css7.css') + '\n' + rd('theme.css'), '@JS@': js}.items():
    page = page.replace(k, v)
with open(sys.argv[1], 'w', encoding='utf-8') as f:
    f.write(page + '\n')
print(sys.argv[1], len(page))
