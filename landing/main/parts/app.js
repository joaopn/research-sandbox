(function(){
'use strict';
var $=function(s,r){return (r||document).querySelector(s)},$$=function(s,r){return Array.prototype.slice.call((r||document).querySelectorAll(s))};
var calm=matchMedia('(prefers-reduced-motion: reduce)').matches;
function on(e,t,f){e.addEventListener(t,f)}
function press(list,b){list.forEach(function(x){x.setAttribute('aria-pressed',x===b)})}
/* tabs: arrow keys, Home and End move; one tab stop */
function tabs(list,panels,show){
  var t=$$('[role=tab]',list),cur=0;
  function go(i,focus){cur=(i+t.length)%t.length;t.forEach(function(b,n){var s=n===cur;b.setAttribute('aria-selected',s);b.tabIndex=s?0:-1;if(panels[n])panels[n].hidden=!s});if(focus)t[cur].focus();if(show)show(cur)}
  t.forEach(function(b,i){on(b,'click',function(){go(i)});on(b,'keydown',function(e){var k={ArrowRight:cur+1,ArrowLeft:cur-1,Home:0,End:t.length-1}[e.key];if(k===undefined)return;e.preventDefault();go(k,true)})});
  go(0);return go}
@LAB@
$$('.lab').forEach(function(e){Lab(e)});
/* ---- MCP table, reviews, boxes ---- */
$$('.mcp').forEach(function(m){on(m,'click',function(e){var b=e.target.closest('.mb');if(!b||b.classList.contains('wait'))return;b.classList.add('wait');setTimeout(function(){var o=b.classList.toggle('on');b.classList.remove('wait');b.setAttribute('aria-pressed',o);$('.mcp-said',m).textContent=b.dataset.w+(o?' may use ':' may no longer use ')+b.textContent+(o?', from its next session on.':'. The gateway refuses it from now on.')},calm?0:350)})});
$$('.gtx').forEach(function(g){$$('.gx-f pre span',g).forEach(function(l){var c=l.textContent.charAt(0);if(c==='+')l.className='ad';if(c==='-')l.className='rm'});
  var RP={fork:['agent-corpus-tagger / corpus-tagger','forked from <button type="button" data-g="repo" data-r="mirror">sandbox-admin/corpus-tagger</button>','dev','212 commits, 3 branches, 11 tags'],mirror:['sandbox-admin / corpus-tagger','mirror of <a>https://github.com/you/corpus-tagger</a>','dev','209 commits, 1 branch, 9 tags'],mirror2:['sandbox-admin / pdf-tables','mirror of <a>https://github.com/you/pdf-tables</a>','main','87 commits, 1 branch, 4 tags'],fork2:['agent-scratch.tables / pdf-tables','forked from <button type="button" data-g="repo" data-r="mirror2">sandbox-admin/pdf-tables</button>','main','88 commits, 2 branches, 4 tags']},ICO={f:$('.gx-ic',g).innerHTML,m:$('.gd-side li svg',g).outerHTML},LS={mirror2:1,fork2:1},base=$('.gx-l.gx-cd',g).innerHTML;
  function repo(k){var r=RP[k];g.dataset.rp=k;$('.gx-ic',g).innerHTML=/^m/.test(k)?ICO.m:ICO.f;$('.gx-nm',g).textContent=r[0];$('.gx-fk',g).innerHTML=r[1];$('.gx-br',g).textContent=r[2];$('.gx-ct',g).textContent=r[3];$('.gx-l.gx-cd',g).innerHTML=LS[k]?'<li><b>pdftables</b><small>Keep the order of the columns</small></li><li><b>tests</b><small>Add a table over two pages</small></li><li><b>pyproject.toml</b><small>Raise the version to 1.4</small></li><li><b>README.md</b><small>Say which tables are read</small></li>':base;
    $$('.gx-tabs [data-g=issues],.gx-tabs [data-g=prs]',g).forEach(function(b){b.hidden=k!=='fork'});$$('.gx-tabs span:not(.end)',g).forEach(function(s){s.hidden=/^m/.test(k)&&s.textContent!=='Activity'})}
  function show(v){g.dataset.gt=v;$('.gx-head',g).hidden=$('.gx-b',g).hidden=v==='dash';$$('[data-gv]',g).forEach(function(x){x.hidden=x.dataset.gv.split(' ').indexOf(v)<0});$$('.gx-tabs [data-g],.gx-sub [data-g]',g).forEach(function(b){var o=b.dataset.g===v||(b.dataset.g==='prs'&&(v==='pr'||v==='files'));b.classList.toggle('on',o);b.setAttribute('aria-pressed',o)})}
  on(g,'click',function(e){var b=e.target.closest('[data-g]');if(b){var v=b.dataset.g;if(v==='repo'){repo(b.dataset.r);v=b.dataset.r==='fork'?'prs':'code'}else if(v==='pr'||v==='prs')repo('fork');show(v);g.scrollTop=0}});show(g.dataset.start)});
/* a dev project's tabs, in the hero and in the tour */
$$('#devwin,#win').forEach(function(w){$$('[data-dt]',w).forEach(function(b){on(b,'click',function(){$$('[data-dt]',w).forEach(function(x){x.classList.toggle('on',x===b);x.setAttribute('aria-pressed',x===b)});$$('[data-dv]',w).forEach(function(x){x.hidden=x.dataset.dv!==b.dataset.dt})})})});
/* Aldine: the agent's comments on the paper */
$$('.ald').forEach(function(al){
  function file(f){$$('[data-af]',al).forEach(function(b){b.classList.toggle('on',b.dataset.af===f);b.setAttribute('aria-pressed',b.dataset.af===f)});$$('[data-as]',al).forEach(function(p){p.hidden=p.dataset.as!==f})}
  $$('[data-af]',al).forEach(function(b){on(b,'click',function(){file(b.dataset.af)})});file('main');
  function pick(c){$$('.sel',al).forEach(function(x){x.classList.remove('sel')});c.classList.add('sel');var m=$('mark[data-am="'+c.dataset.ac+'"]',al);file(m.closest('[data-as]').dataset.as);m.classList.add('sel')}
  function done(c,w){var m=$('mark[data-am="'+c.dataset.ac+'"]',al),p=document.createElement('p');c.classList.add('dn');c.classList.remove('sel');m.classList.remove('sel');m.classList.add('dn');p.className='dt2';p.setAttribute('role','status');p.textContent=w;c.appendChild(p);var n=$$('.al-c article:not(.dn)',al).length;$('.al-n',al).textContent=n+' open'}
  $$('.al-c article',al).forEach(function(c){on(c,'click',function(e){if(c.classList.contains('dn'))return;var b=e.target.closest('button');pick(c);
    if(b&&b.classList.contains('acc')){var m=$('mark[data-am="1"]',al);$('.al-old',m).hidden=true;$('.al-new',m).hidden=false;m.classList.add('ok');var t=$('.al-pt',al);t.textContent='At three mountain sites, unheated cup anemometers lost 9% of the winter hours [2].';t.classList.add('nw2');done(c,'Resolved: you accepted the rewording.')}
    else if(b)done(c,'Resolved by you.')})});
  $$('mark',al).forEach(function(m){on(m,'click',function(){var c=$('[data-ac="'+m.dataset.am+'"]',al);if(!c.classList.contains('dn'))pick(c)})})});
(function(){var g=$$('.bx-g button'),pick=g[1];g.forEach(function(b){on(b,'click',function(){pick=b;press(g,b);$('#bxname').textContent={websearcher:'web-search','open-knowledge':'notes','data-wrangler':'extracts','paper-orchestra':'paper'}[$('b',b).textContent]||$('b',b).textContent})});
 on($('#addbox'),'click',function(){$('.bx-said').textContent=$('#bxname').textContent+' was added to scratch. Its terminal is the tab '+$('#bxname').textContent+' (CLI).'})})();
/* ---- the tour ---- */
var sd=$('#sdemo'),sT,seen={};
function box(h,name,when,busy){return '<div class="cc" tabindex="0" role="log" aria-label="The agent’s session in the project’s terminal">'+h+tFoot(busy)+'</div><div class="byo"><span>['+name+'] <b>0:claude*</b></span><span>2026-12-19 '+when+'</span></div>'}
/* search: submitted, running, ended, collected */
function step(i){sd.dataset.step=i;var h=tT('Ice on the anemometers could explain the winter gaps. I ask what is known, and go on with the maintenance log.')+tK('search - search_submit (MCP)','question: "Do unheated anemometers lose hours in winter? Quote the passage."','{"search_id": "5f1c…", "state": "queued", "ahead_in_queue": 0}');
  if(i>0)h+=tK('Bash','python analyses/gaps/after_visit.py --min-hours 6','212 of 251 long gaps start within two days');
  if(i>1)h+=tK('search - search_wait (MCP)','search_ids: ["5f1c…"]','{"searches": [{"search_id": "5f1c…", "state": "done"…');
  if(i>2)h+=tK('search - search_collect (MCP)','search_id: "5f1c…"','{"search_id": "5f1c…", "state": "done",<br>… +42 lines (ctrl+o to expand)')+tK('Bash','rs-track add source "Icing of unheated anemometers: at three mountain sites, unheated cup anemometers lost 9% of the winter hours, heated ones 1% (p. 7)"','w24 recorded: a source.');
  if(i>3)h+=tT('At three mountain sites, unheated anemometers lost 9% of the winter hours and heated ones 1% (p. 7). It is recorded as a source of the question.');
  $('#sterm').innerHTML=box(h,'lab','14:4'+Math.min(i+1,5)+':20',i<4?'Analysing':'');$('#sterm .cc').scrollTop=1e5;$('.a-run',sd).hidden=i>1;$('.a-end',sd).hidden=i<2;$('#actl').textContent='Activity ('+(i<2?2:1)+')'}
function rep(o){$('.rep-x',sd).hidden=!o;$('.a-rep',sd).setAttribute('aria-expanded',o)}
on($('.a-rep',sd),'click',function(){rep($('.rep-x',sd).hidden)});
$$('.a-rep',$('#win')).forEach(function(b){on(b,'click',function(){var r=$('.rep-x',b.closest('.sv'));r.hidden=!r.hidden;b.setAttribute('aria-expanded',!r.hidden)})});
function search(){clearTimeout(sT);if(calm){step(4);rep(true);return}var w=[2200,3600,1800,2400];rep(false);(function n(i){step(i);if(i===4)rep(true);else sT=setTimeout(function(){n(i+1)},w[i])})(0)}
step(4);rep(true);
($('#aterm')||{}).innerHTML=box(tU('/paper-check Gaps in station logs')+tK('aldine - read_file (MCP)','path: "main.tex"','\\documentclass[11pt]{article}<br>… +58 lines (ctrl+o to expand)')+tK('Bash','python bibpass.py references.bib','4 entries looked up, 1 with a wrong year')+tK('Task','source-checker: Icing of unheated anemometers','Done (9 tool uses · 24.1k tokens · 1m 32s)')+tK('Task','source-checker: Heating of wind sensors','Done (6 tool uses · 15.8k tokens · 58s)')+tK('aldine - add_comment (MCP)','quote: "Unheated cup anemometers, which ice…"','added')+tK('aldine - add_comment (MCP)','quote: "year = {2012}"','added')+tK('aldine - add_comment (MCP)','quote: "logging [CITE]"','added')+tT('Four sources checked, three comments posted; one source was read as an abstract only. Every verdict is in paper-check/gaps/checks.md. I changed nothing in the paper.'),'lab','15:40:12','');
$('#pterm').innerHTML=termBox(5,null);
var tour=tabs($('#tourtabs'),$$('.tp'),function(i){$$('.cc',$$('.tp')[i]).forEach(function(c){c.scrollTop=1e5});if(i===3&&!seen.s){seen.s=1;search()}});
$$('#tourtabs [role=tab]').forEach(function(t,i){var p=$$('.tp')[i];t.id='tt'+i;p.id='tp'+i;p.setAttribute('role','tabpanel');p.setAttribute('aria-labelledby',t.id);t.setAttribute('aria-controls',p.id)});
$$('[data-tour]').forEach(function(a){on(a,'click',function(){tour(+a.dataset.tour)})});
/* ---- the hero window ---- */
@FLOW@
@ICONS@
var win=$('#win'),hl=$('#herolab').lab,ht=$('#heroterm'),auto=!calm,cur=[-1,null],here='research',last='research';
$$('[data-ic]',win).forEach(function(b){b.innerHTML=NAV_ICON_SVG[b.dataset.ic]+'<span>'+b.textContent+'</span>'});
hl.onstate=function(S){if(cur[0]===S.s&&cur[1]===S.ch)return;cur=[S.s,S.ch];ht.innerHTML=termBox(S.s,S.ch);$('.cc',ht).scrollTop=1e5;
  $('#acts').innerHTML=(S.s!==5&&S.s!==7?'<i class="ac w" title="working">1</i>':'<i class="ac a" title="waiting for you">1</i>')+(S.s===2?'<i class="ac s" title="subagents running">2</i>':S.s===3?'<i class="ac s" title="subagents running">1</i>':'')};
hl.onsession=function(){var t=$('#tcol');t.classList.add('look');$('.cc',t).focus({preventScroll:true});setTimeout(function(){t.classList.remove('look')},1200)};
hl.render();
$('#devterm').innerHTML=box(tU('Hyphenated words count as two tokens. Fix that and open a pull request.')+tT('I keep a hyphen inside a word as part of it, and leave a dash between spaces alone.')+tK('Bash','rs-wt new hyphenated-tokens','/workspace/wt/hyphenated-tokens')+tK('Update','tagger/tokenize.py','Updated with 2 additions and 1 removal')+tK('Update','tests/test_tokenize.py','Updated with 5 additions and 1 removal')+tK('Bash','python -m pytest -q','148 passed in 6.21s')+tK('Bash','git push -u origin agent/hyphenated-tokens','branch \'agent/hyphenated-tokens\' set up to track origin')+tT('Pull request #14 is open against dev. When you approve it I land it with rs-land 14.'),'dev','12:58:40','');
setInterval(function(){if(!document.hidden)$$('.sec').forEach(function(e){e.textContent=+e.textContent+1})},1000);
var PAGES={gitea:1,services:1,search:1,host:1},FLOAT={'new':1,create:1,settings:1,lock:1},LABV={research:1,aldine:1,editor:1,ok:1},sel=$$('#herotabs [role=tab]'),back=null,okpan;
function go(v,quiet){
  win.classList.remove('drw');
  if(FLOAT[v]){$$('.fl',win).forEach(function(f){f.hidden=f.id!=='fl-'+v});back=document.activeElement;var f=$('#fl-'+v+' input[type=password],#fl-'+v+' .flx,#fl-'+v+' button');if(f&&!quiet)f.focus({preventScroll:true});$('#fl-'+v+' .flb').scrollTop=0;rail(v);return}
  $$('.fl',win).forEach(function(f){f.hidden=true});here=v;if(!PAGES[v])last=v;
  $$('[data-pane]',win).forEach(function(p){p.hidden=p.dataset.pane!==v});
  $$('[data-strip]',win).forEach(function(p){p.hidden=p.dataset.strip!==(LABV[v]?'lab':v)});
  win.classList.toggle('page',!!PAGES[v]);win.classList.toggle('noterm',v==='aldine'||v==='ok');if(v==='ok')okpan();term(v==='dev'?'dev':'lab');$$('.tbox .cc',win).forEach(function(c){c.scrollTop=1e5});
  $$('.stab[data-go]',win).forEach(function(b){b.classList.toggle('on',b.dataset.go===v)});rail(v);
  sel.forEach(function(t){var o=t.dataset.go===v;t.setAttribute('aria-selected',o);t.tabIndex=o?0:-1});if(PAGES[v]&&!sel.some(function(t){return t.dataset.go===v}))sel.filter(function(t){return t.dataset.go===last})[0].tabIndex=0}
function term(w){$$('#tcol .tbox').forEach(function(b){b.hidden=b.dataset.tm!==w});$$('#tcol [data-tt]').forEach(function(b){b.classList.toggle('on',true)})}
$$('#tcol [data-tt]').forEach(function(b){on(b,'click',function(){if(here!=='dev')term(b.dataset.tt);$$('#tcol .cc').forEach(function(c){c.scrollTop=1e5})})});
function rail(v){$$('.rail [data-go]',win).forEach(function(b){var o=b.dataset.go===(v==='create'?'new':v)||(b.dataset.go==='research'&&!!LABV[v]);b.classList.toggle('on',o);if(o)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current')})}
function shut(){$$('.fl',win).forEach(function(f){f.hidden=true});rail(here);if(back&&back.isConnected&&back.offsetParent)back.focus({preventScroll:true})}
$$('[data-go]',win).forEach(function(b){on(b,'click',function(){go(b.dataset.go);if(b.dataset.tab)sv(+b.dataset.tab)})});
sel.forEach(function(t,i){on(t,'click',function(){go(t.dataset.go)});on(t,'keydown',function(e){var k={ArrowRight:i+1,ArrowLeft:i-1,Home:0,End:sel.length-1}[e.key];if(k===undefined)return;e.preventDefault();k=(k+sel.length)%sel.length;go(sel[k].dataset.go);sel[k].focus()})});
$$('[data-drawer]',win).forEach(function(b){on(b,'click',function(){win.classList.toggle('drw')})});
function subtabs(l,p){var q=$$('.sv',$('[data-pane='+p+']',win)),t=tabs($(l),q);$$('[role=tab]',$(l)).forEach(function(b,i){b.id=l.slice(1)+i;q[i].setAttribute('role','tabpanel');q[i].setAttribute('aria-labelledby',b.id)});return t}
var sv=subtabs('#svtabs','services'),se=subtabs('#setabs','search'),ho=subtabs('#hotabs','host');se(1);
$$('.sv .lab',win).forEach(function(l){l.lab.render()});
@OKJS@
/* Host */
on($('#msz'),'click',function(){$$('[data-size]',win).forEach(function(t){t.textContent=t.dataset.size})});
on($('#usage'),'click',function(e){var r=e.target.closest('tr[data-u]');if(!r)return;var b=$('button',r),o=b.getAttribute('aria-expanded')!=='true';b.setAttribute('aria-expanded',o);$$('tr[data-m="'+r.dataset.u+'"]',win).forEach(function(m){m.hidden=!o})});
$$('[data-ua]',win).forEach(function(c){on(c,'change',function(){$('#usage').parentNode.classList.toggle('no'+c.dataset.ua,!c.checked)})});
/* Settings, New Project, Lock vault */
tabs($('#sttabs'),$$('.stp',win));
var WF=@WORKFLOWS@,GR=[['research','Research','#3fa045'],['base','Base','#17a2b8']];
$('#wfs').innerHTML='<p class="i">Pick a workflow to create a project.</p>'+GR.map(function(g){return '<h5>'+g[1]+'</h5><div class="wfg">'+WF.map(function(w,i){return w.g===g[0]?'<button type="button" class="wfc" style="--k:'+g[2]+'" data-w="'+i+'"><b>'+w.t+'</b><span>'+(w.l||w.d)+'</span><div>'+w.x.map(function(t){return '<i class="t-'+t+'">'+t+'</i>'}).join('')+'</div></button>':''}).join('')+'</div>'}).join('');
var sw={};
function create(w){var res=w.n==='lab'||w.n==='researcher';sw={planner:'off',subagents:'on',checks:w.n==='lab'?'on':'staged'};var one=w.n==='sandbox';
  $('#cwb').innerHTML='<div class="chd"><div><b>'+w.t+'</b><p>'+(w.l||w.d)+'</p></div>'+(w.l?'<span class="xpl">Details</span>':'')+'</div>'+
   (res?'<div class="swb"><div>'+[['planner','Planner',[['off','Off'],['on','On']]],['subagents','Subagents',[['off','Off'],['on','On']]],['checks','Checks',w.n==='lab'?[['off','Off'],['on','On']]:[['off','Off'],['staged','Staged'],['all','All']]]].map(function(r){return '<div class="sw"><label>'+r[1]+'</label><div class="bcs" role="group" aria-label="'+r[1]+'">'+r[2].map(function(v){return '<button type="button" data-sw="'+r[0]+'" data-v="'+v[0]+'">'+v[1]+'</button>'}).join('')+'</div></div>'}).join('')+'</div><div><div id="flow"></div><p id="gf"></p><p id="pf"></p></div></div>':w.n==='dev'?'<div class="crw"><div class="f"><label for="cw1">GitHub repo (https)</label><input type="text" id="cw1" placeholder="https://github.com/owner/repo"></div><div class="f"><label for="cw2">Branch</label><input type="text" id="cw2" placeholder="e.g. main"></div></div>':'')+
   '<div class="crw"><div class="f"><label for="cwn">Project name</label><input type="text" id="cwn"></div><div class="f"><span>Agents</span><div class="bcs"><button type="button" data-ag aria-pressed="'+!one+'">claude</button>'+(w.n==='research'?'':'<button type="button" data-ag aria-pressed="false">pi</button>')+'</div></div></div>'+
   '<details><summary>Agent settings</summary><div>'+(res||w.n==='dev'?'<label class="ck"><input type="checkbox" checked> Block the agent’s own web search</label><label class="ck"><input type="checkbox"> Block handmade subagents</label>':'')+'<span>Agent: Opus, high effort</span><label class="ck"><input type="checkbox" checked> Block links to the Anthropic account</label></div></details><details><summary>'+(w.n==='research'?'Extensions':'Extensions &amp; MCPs')+'</summary><div><label class="ck"><input type="checkbox" checked> Editor</label><label class="ck"><input type="checkbox" checked> Status bar</label>'+(w.n==='research'?'':'<span>MCP tools</span><label class="ck"><input type="checkbox" checked> search</label><label class="ck"><input type="checkbox"> aldine</label><label class="ck"><input type="checkbox"> survey-db</label>')+'</div></details><details><summary>Settings</summary><div><span>Security</span><div class="bcs" style="padding:0;display:flex">'+['Open','Locked','Allowlist'].map(function(m){return '<button type="button" data-eg aria-pressed="'+(m===(w.n==='research'?'Open':'Locked'))+'">'+m+'</button>'}).join('')+'</div><label class="ck"><input type="checkbox"> Share folders</label></div></details>'+(w.n==='lab'?'<details><summary>Import</summary><div><label class="f" style="display:grid;gap:4px">Researcher project<select><option>No import</option><option disabled>survey-2024 (running: stop it first)</option></select></label></div></details>':'')+
   '<div class="bt"><button type="button" class="ub" data-close>Create</button><button type="button" class="sb" data-cancel>Cancel</button></div>';
  if(res)flow(w);go('create')}
function flow(w){$$('[data-sw]',win).forEach(function(b){b.setAttribute('aria-pressed',sw[b.dataset.sw]===b.dataset.v)});$('#flow').innerHTML=researchFlowSvg(sw);if(w.n==='lab'){$('#gf').textContent=RESEARCH_LAB_GOOD_FOR[sw.subagents+'|'+sw.checks];$('#pf').textContent=RESEARCH_LAB_PLANNER_GOOD_FOR[sw.planner]}}
var cw;on($('#wfs'),'click',function(e){var b=e.target.closest('[data-w]');if(b){cw=WF[b.dataset.w];create(cw)}});
on($('#cwb'),'click',function(e){var b=e.target.closest('button');if(!b)return;if(b.dataset.sw){sw[b.dataset.sw]=b.dataset.v;flow(cw)}else if('ag' in b.dataset)b.setAttribute('aria-pressed',b.getAttribute('aria-pressed')!=='true');else if('eg' in b.dataset)press($$('[data-eg]',win),b);else if('cancel' in b.dataset)go('new');else if('close' in b.dataset)shut()});
$$('.flx',win).forEach(function(b){on(b,'click',shut)});$$('.fl',win).forEach(function(f){on(f,'click',function(e){if(e.target===f||f.id==='fl-lock'){e.preventDefault();shut()}});on(f,'keydown',function(e){if(e.key==='Escape'||(f.id==='fl-lock'&&e.key!=='Tab'&&e.key!=='Shift')){e.preventDefault();e.stopPropagation();shut()}})});
/* the Settings window names the theme the page shows */
function theme(){var w=document.documentElement.dataset.theme==='light',o=$$('#fl-settings select');o[0].value=w?'Light':'Nord';o[1].value=w?'Nord':'Same as the interface'}
on(document,'rs-theme',theme);theme();
/* the demonstration */
var ghost=$('.ghost'),vis=true,fake=false,play=$('#play'),run=0;
function wait(ms,me){return new Promise(function(ok,no){(function n(left){if(me!==run)return no();if(left<=0)return ok();setTimeout(function(){n(vis&&!document.hidden?left-100:left)},100)})(ms)})}
function click(s,me){var b=$(s,win);if(!b||!b.offsetParent)return Promise.resolve();var m=b.closest('.l-main,.l-body');if(m){var a=b.getBoundingClientRect(),c=m.getBoundingClientRect();if(a.bottom>c.bottom||a.top<c.top)m.scrollTop+=a.top-c.top-c.height/2}
  var w=win.getBoundingClientRect(),r=b.getBoundingClientRect(),x=r.left-w.left+Math.min(r.width/2,90),y=r.top-w.top+Math.min(r.height/2,14);ghost.classList.add('on');ghost.style.transform='translate('+(x-5)+'px,'+(y-3)+'px)';
  return wait(1000,me).then(function(){var c=document.createElement('i');c.className='clickring';c.style.left=x+'px';c.style.top=y+'px';win.appendChild(c);setTimeout(function(){c.remove()},650);var t=$(s,win);fake=true;if(t)t.click();fake=false})}
function loop(){var me=++run,W=function(ms){return function(){return wait(ms,me)}},C=function(s){return function(){return click(s,me)}},N=function(i){return function(){hl.step(i)}};
  go('research',1);hl.home(0);
  W(3200)().then(N(1)).then(W(3000)).then(N(2)).then(W(3600)).then(N(3)).then(W(3200)).then(N(4)).then(W(3600)).then(N(5)).then(W(3000))
  .then(C('.l-box.need a')).then(W(4600)).then(C('.l-pick')).then(W(5600)).then(C('.l-side a')).then(W(4200)).then(C('.pj[data-go=dev]')).then(W(5200)).then(C('[data-pane=dev] [data-g=files]')).then(W(4200)).then(C('.pj[data-go=research]')).then(W(900)).then(C('.stab[data-go=aldine]')).then(W(5200)).then(loop).catch(function(){})}
function stop(full){run++;auto=false;ghost.classList.remove('on');play.classList.add('off');play.setAttribute('aria-label','Play the demonstration');if(full&&hl.S.s<5)setTimeout(function(){hl.step(5)},0)}
on(play,'click',function(){if(auto)stop(false);else{auto=true;play.classList.remove('off');play.setAttribute('aria-label','Pause the demonstration');loop()}});
['pointerdown','keydown','click'].forEach(function(t){[win,$('#herotabs')].forEach(function(x){x.addEventListener(t,function(e){if((auto||hl.S.s<5)&&!fake&&e.key!=='Tab'&&t!=='pointerdown')stop(true)},true)})});
new IntersectionObserver(function(e){vis=e[0].isIntersecting},{threshold:.25}).observe(win);
go('research',1);if(auto)loop();
/* a link into a folded section opens it first */
function unfold(h){var t=h&&h.length>1&&document.getElementById(h.slice(1));if(!t)return;var d=t.closest('details');while(d){d.open=true;d=d.parentElement.closest('details')}}
on(document,'click',function(e){var a=e.target.closest('a[href^="#"]');if(a)unfold(a.getAttribute('href'))});on(window,'hashchange',function(){unfold(location.hash)});if(location.hash){unfold(location.hash);var lt=document.getElementById(location.hash.slice(1));if(lt)lt.scrollIntoView()}
/* ---- the cards ---- */
var B=@BENTO@;
var bento=$('#bento'),dlg=$('#dlg');
bento.innerHTML=B.map(function(c,i){return '<button type="button" class="bc'+(c.w?' w':'')+'" data-i="'+i+'"><span class="art">'+c.a+'</span><h3>'+c.t+'</h3><span class="ci">Click to inspect</span></button>'}).join('');
on(bento,'click',function(e){var b=e.target.closest('.bc');if(!b)return;var c=B[b.dataset.i];$('.dl-a',dlg).innerHTML='<div class="art">'+(c.b||c.a)+'</div>';$('#dlgt').textContent=c.t;$('.dl-t div',dlg).innerHTML='<p>'+c.p+'</p><a href="docs/'+c.d+'">Read more in the docs</a>';dlg.showModal();dlg.scrollTop=0});
on($('.x',dlg),'click',function(){dlg.close()});on(dlg,'click',function(e){if(e.target===dlg)dlg.close()});
/* ---- copy ---- */
on($('#copy'),'click',function(){var b=this,t=$$('#cmds>span').map(function(s){return s.textContent.replace(/\s+#.*$/,'')}).join('\n')+'\n';
  function ok(){b.textContent='Copied';setTimeout(function(){b.textContent='Copy'},1800)}
  function old(){var a=document.createElement('textarea');a.value=t;a.style.position='fixed';a.style.opacity=0;document.body.appendChild(a);a.select();var r=document.execCommand('copy');a.remove();b.focus();if(r)ok();else b.textContent='Select it'}
  if(navigator.clipboard&&isSecureContext)navigator.clipboard.writeText(t).then(ok,old);else old()});
})();
