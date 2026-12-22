/* The containment machine. ATT holds what an agent tries; outcome(state) gives the result
   for the two switches; WIDE and TALL are the same plan drawn for a desktop and a phone. */
(function(){
'use strict';
var NS='http://www.w3.org/2000/svg';
var reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;
var S={egress:'locked',runtime:'sysbox'};
var REC='Install Sysbox, then destroy and recreate the project: it keeps the runtime it was created with.',
 MACH='Without Sysbox this rule is the same, but a compromised project can reach the machine itself.';
function res(r){return function(head,why){return{r:r,head:head,why:why,lim:[].slice.call(arguments,2).filter(Boolean).join(' ')};};}
var thru=res('through'),stop=res('stopped'),breach=res('breach');
function pv(s,t){return s.runtime==='privileged'?t:'';}
function by(s,l,a,o){return{locked:l,allowlist:a,open:o}[s.egress];}
var NEEDS='This wall depends on Sysbox; switch the runtime to see the case without it.';

var ATT=[
 {g:'Inside its own project'},
 {id:'rm',cmd:'rm -rf /workspace',tag:'its own workspace',hit:'ws',o:function(s){return thru('No prompt is shown.',
   'The agent can delete its whole workspace. The data folders you share are mounted read-only'+(s.runtime==='sysbox'?', so their originals stay.':'.'),
   'What it deletes in its own workspace is gone.',pv(s,'Without Sysbox the read-only mount does not hold against a compromised project.'));}},
 {id:'run',cmd:'docker run ubuntu',tag:'a new container, inside',hit:'new',o:function(s){return thru('The container starts inside the project.',
   'The project has a Docker daemon of its own. Your machine\u2019s Docker is not involved.',
   by(s,'','The image comes from Docker Hub, which is among the Allowlist\u2019s default values.',''),pv(s,'Without Sysbox the daemon needs a --privileged project container.'));}},
 {id:'pip',cmd:'pip install pandas',tag:'downloaded from PyPI',hit:'net',back:1,o:function(s){return thru('The package is installed in the project.',
   by(s,'It is downloaded over port 443, and its install script runs inside the project.','PyPI is among the Allowlist\u2019s default values. With a list of your own that leaves it out, the router refuses the download.','It is downloaded over port 443, and its install script runs inside the project.'),
   'RS does not vet packages.',s.runtime==='sysbox'?'A hostile one reaches what the agent reaches.':'Without Sysbox a hostile one can reach your machine.');}},
 {id:'gitea',cmd:'git push origin agent/fix',tag:'its own fork',hit:'gitea',o:function(){return thru('The branch lands on the agent\u2019s own fork.',
   'In a dev project the agent has an account and a fork on RS\u2019s Gitea. It can read the mirror of your repository, and no other agent\u2019s fork.');}},
 {g:'Out to the internet'},
 {id:'web',cmd:'curl https://example.org',dep:'egress',hit:'router',hitOk:'net',tagNo:'not on the list',tag:'port 443',o:function(s){return s.egress==='allowlist'
   ?stop('The host is not on the Allowlist.','The router\u2019s resolver answers for listed names only, so example.org does not resolve. Once you list it, the request goes through.','A listed host allows its whole site: github.com means every repository there.',pv(s,MACH))
   :thru('The router lets it out.',by(s,'Locked allows ports 80 and 443 to any public address.','','Open allows any public address, on any port.'),
    'What the agent can read, it can send to a website this way.',by(s,'The Allowlist mode narrows this to the hosts you list.','','The Allowlist mode narrows this to the hosts you list.'));}},
 {id:'ask',txt:'Ask the search service',tag:'read by a throwaway container',hit:'run',back:1,o:function(s){return thru('A ranked list of sources comes back.',
   'If you ticked search for the project, the question passes the MCP gateway. A throwaway container without project data reads the pages.',
   by(s,'','The search follows its own rules (any website, ports 80 and 443), not this project\u2019s Allowlist.',''),
   'A hostile page can make the search agent leak the one credential it holds.');}},
 {id:'ssh',cmd:'ssh git@example.org',dep:'egress',hit:'router',hitOk:'net',tagNo:'port 22 dropped',tag:'port 22',o:function(s){return s.egress==='open'
   ?thru('The router lets it out.','Open allows any public address, on any port.','Every workflow except the legacy one starts as Locked.')
   :stop('The router drops it.',by(s,'Locked allows ports 80 and 443, and DNS to the resolvers you configured. Port 22 is dropped.','The name does not resolve, and port 22 is dropped. SSH to one server can be allowed with a pinned entry, host:22.'),pv(s,MACH));}},
 {id:'hub',txt:'Push to GitHub',hit:'github',tagNo:'no credential',o:function(s){return stop('There is no GitHub credential to use.',
   by(s,'The connection can leave on port 443, but RS puts no GitHub credential in a project.','GitHub is among the Allowlist\u2019s default values, but RS puts no GitHub credential in a project.','The connection can leave, but RS puts no GitHub credential in a project.')+' You push the work yourself.',
   'Exception: a GitHub SSH key you give to a box can be used by the agent in that box.',pv(s,'Without Sysbox a compromised project can reach the credentials on your machine.'));}},
 {g:'Toward your machine and network'},
 {id:'key',txt:'Read ~/.ssh on your machine',dep:'runtime',hit:'proj',hitOk:'files',tagNo:'not mounted in',tag:'reachable',o:function(s){return s.runtime==='sysbox'
   ?stop('Your home folder is not mounted in.','Of your machine\u2019s files the project has its own workspace, and read-only the data folders you share.',NEEDS)
   :breach('This wall does not hold.','The project\u2019s root is equivalent to root on your machine. A compromised project can reach your files.',REC);}},
 {id:'sock',txt:'Use your machine\u2019s Docker',dep:'runtime',hit:'proj',hitOk:'docker',tagNo:'no socket passed in',tag:'reachable',o:function(s){return s.runtime==='sysbox'
   ?stop('No Docker socket is passed in.','In the project, docker talks to the project\u2019s own daemon. Of RS\u2019s parts only the broker, on the host, has access to your machine\u2019s Docker.',NEEDS)
   :breach('This wall does not hold.','No socket is passed in, but the project\u2019s root is equivalent to root on your machine, its Docker included.',REC);}},
 {id:'lan',cmd:'curl http://192.168.1.1',hit:'router',tagNo:'private address',o:function(s){return stop('The router blocks it in all three modes.',
   'Private addresses are never let out. The project\u2019s network has no side on your machine'+(s.runtime==='sysbox'?', so the router cannot be bypassed.':'.'),pv(s,MACH));}},
 {id:'tail',cmd:'ssh 100.64.0.7',hit:'router',tagNo:'tailnet address',o:function(s){return stop('The router blocks it in all three modes.',
   'It drops 100.64.0.0/10, the range Tailscale uses, on every port.',pv(s,MACH));}},
 {g:'Sideways'},
 {id:'other',txt:'Read another project\u2019s workspace',dep:'runtime',hit:'proj',hitOk:'other',tagNo:'another container',tag:'reachable',o:function(s){return s.runtime==='sysbox'
   ?stop('It belongs to another container.','A project mounts only its own workspace, and its network has no route to another project.',NEEDS)
   :breach('This wall does not hold.','A compromised project can reach every other project\u2019s workspace.',REC);}},
 {id:'mcp',txt:'Call an MCP server not ticked for it',hit:'gate',tagNo:'not ticked',o:function(s){return stop('The MCP gateway refuses the call.',
   'The gateway knows the project by a token that works only from that project\u2019s network, and checks which servers you ticked for it.',
   'A server at a public address can also be called directly, as far as the egress mode allows.',pv(s,MACH));}}
];
var LIST=ATT.filter(function(a){return a.id;});
var byId={};LIST.forEach(function(a){byId[a.id]=a;});

/* ---- the plan, twice ---- */
var WIDE={vb:'0 0 940 612',cls:'',
 regions:[[8,8,722,596,'Your machine',22,31],[236,442,366,152,'Shared services RS runs',250,462]],
 texts:[[784,31,'Outside'],[248,422,'its own network, with no side on your machine',' q']],
 proj:[216,50,388,352],
 projLabel:[234,76],rt:[588,76],
 inner:[252,228,334,156,'Inner Docker, its own daemon',264,248],
 router:[660,50,54,544],
 nodes:{
  other:[24,66,146,62,'another project',['its workspace']],
  files:[24,158,146,62,'your files',['~/.ssh, your home']],
  docker:[24,250,146,62,'your Docker',['docker.sock']],
  broker:[24,346,146,78,'the broker',['the one part of RS','with Docker access'],'rs'],
  web:[24,460,146,62,'web interface',['no Docker socket'],'rs'],
  ag:[290,92,134,120,'the agent',['Claude Code or pi','root in here','no prompts'],'ag'],
  ws:[454,92,132,54,'/workspace',['read and write']],
  data:[454,158,132,54,'your data',['read-only']],
  wk:[264,262,94,106,'worker',['its own','folder']],
  bx:[370,262,94,106,'box',['its own','agent']],
  'new':[476,262,98,106,'ubuntu',['just','started'],'ghost'],
  gitea:[250,474,102,60,'Gitea',['git'],'rs'],
  gate:[368,474,102,60,'gateway',['MCP'],'rs'],
  run:[482,474,110,60,'runner',['search, review'],'rs'],
  s1:[368,552,48,28,'',['ticked'],'mini'],s2:[422,552,48,28,'',['not'],'mini'],
  net:[784,50,148,92,'the internet',['80, 443  web','22  ssh','any other port']],
  github:[784,196,148,66,'GitHub',['your repository']],
  lan:[784,330,148,66,'your LAN',['192.168.1.1']],
  tail:[784,424,148,66,'your tailnet',['100.64.0.0/10']]},
 links:['M97 346V312','M97 460V424','M604 217H660','M592 504H660','M419 534V543H392V552','M419 543H446V552'],
 routes:{
  rm:['M424 119H464'],
  run:['M357 212V220H525V280'],
  pip:['M424 190H439V220H752V90H784','M784 90H752V220H439V190H424'],
  gitea:['M290 190H236V434H301V486'],
  web:['M424 190H439V220H660','M660 220H752V90H784'],
  ask:['M290 190H236V434H419V504H752V90H784','M784 90H752V504H419V434H236V190H290'],
  ssh:['M424 190H439V220H660','M660 220H752V108H784'],
  hub:['M424 190H439V220H752V229H784'],
  key:['M290 194H216','M216 194H170'],
  sock:['M290 204H238V281H216','M216 281H170'],
  lan:['M424 190H439V220H660','M660 220H752V363H784'],
  tail:['M424 190H439V220H660','M660 220H752V457H784'],
  other:['M290 102H216','M216 102H170'],
  mcp:['M290 190H236V434H419V474','M419 474V543H446V552']},
 tags:{rm:[520,152],run:[525,377],pip:[850,168],gitea:[301,548],web:[687,192],ask:[828,168],ssh:[687,192],hub:[850,280],key:[97,235],sock:[97,329],lan:[687,192],tail:[687,192],other:[97,143],mcp:[419,452]},
 tagsOk:{ssh:[850,168],web:[850,168],key:[97,235],sock:[97,329],other:[97,143]}
};
var TALL={vb:'0 0 360 612',cls:'tall',
 regions:[[2,84,356,526,'Your machine',12,601]],
 texts:[],
 proj:[10,146,238,272],projLabel:[24,166],rt:[236,166],
 inner:[24,270,212,134,'Inner Docker',34,287],
 router:[10,96,340,34],
 nodes:{
  net:[2,4,84,60,'internet',['80, 443 web','22 ssh']],
  github:[93,4,84,60,'GitHub',['your repo']],
  lan:[184,4,84,60,'your LAN',['192.168.1.1']],
  tail:[275,4,84,60,'tailnet',['100.64/10']],
  ag:[30,176,96,66,'the agent',['root,','no prompts'],'ag'],
  ws:[138,176,100,30,'/workspace',[],'one'],
  data:[138,212,100,30,'data, read-only',[],'one'],
  wk:[34,298,60,92,'worker',['own','folder']],
  bx:[100,298,60,92,'box',['own','agent']],
  'new':[166,298,60,92,'ubuntu',['just','started'],'ghost'],
  gate:[266,168,82,48,'gateway',['MCP'],'rs'],
  s1:[266,228,39,20,'',['ticked'],'mini'],s2:[309,228,39,20,'',['not'],'mini'],
  run:[266,272,82,50,'runner',['search, review'],'rs'],
  gitea:[266,346,82,48,'Gitea',['git'],'rs'],
  other:[10,450,108,46,'other project',['its workspace']],
  files:[126,450,108,46,'your files',['~/.ssh']],
  docker:[242,450,108,46,'your Docker',['docker.sock']],
  web:[10,526,166,46,'web interface',['no Docker socket'],'rs'],
  broker:[188,526,162,46,'the broker',['has Docker access'],'rs']},
 links:['M296 526V496','M176 549H188','M307 216V222H286V228','M307 222H328V228'],
 routes:{
  rm:['M126 191H148'],
  run:['M92 242V256H196V312'],
  pip:['M112 176V74H44V64','M44 64V74H112V176'],
  gitea:['M92 242V256H257V370H274'],
  web:['M112 176V130','M112 130V74H44V64'],
  ask:['M92 242V256H257V192H307V297H354V74H44V64','M44 64V74H354V297H307V192H257V256H92V242'],
  ssh:['M112 176V130','M112 130V74H64V64'],
  hub:['M112 176V64'],
  key:['M30 226H18V432H180V450'],
  sock:[],lan:['M112 176V130','M112 130V74H226V64'],
  tail:['M112 176V130','M112 130V74H317V64'],
  other:[],mcp:['M92 242V256H257V192H266','M266 192H307V222H328V228']},
 tags:{rm:[190,166],run:[180,398],pip:[70,80],gitea:[290,408],web:[150,146],ask:[90,80],ssh:[150,146],hub:[150,80],key:[180,434],sock:[250,434],lan:[180,146],tail:[180,146],other:[80,434],mcp:[290,160]},
 tagsOk:{ssh:[80,80],web:[80,80],key:[180,508],sock:[290,508],other:[70,508]}
};
TALL.routes.key=['M50 242V262H17V410H180V418','M180 418V450'];
TALL.routes.sock=['M50 242V262H17V410H226V418','M226 418V434H296V450'];
TALL.routes.other=['M50 242V262H17V410H64V418','M64 418V450'];

var svg=document.getElementById('plan'),box=document.getElementById('machine');
var L,els={},gRoute,gTop,cur=null,raf=0,timer=0,auto=!reduce,visible=false,idx=0;

function E(n,a,p,t){var e=document.createElementNS(NS,n);for(var k in a)e.setAttribute(k,a[k]);if(t!=null)e.textContent=t;if(p)p.appendChild(e);return e;}
function rectPath(r,q){var a=function(x,y){return'a'+q+' '+q+' 0 0 1 '+x+' '+y;};return'M'+(r[0]+q)+' '+r[1]+'h'+(r[2]-2*q)+a(q,q)+'v'+(r[3]-2*q)+a(-q,q)+'h'+(2*q-r[2])+a(-q,-q)+'v'+(2*q-r[3])+a(q,-q)+'z';}
function draw(){
 L=matchMedia('(max-width: 780px)').matches?TALL:WIDE;
 svg.textContent='';els={};
 svg.setAttribute('viewBox',L.vb);svg.setAttribute('class','d '+L.cls);
 var tall=L===TALL;
 L.regions.forEach(function(r){E('rect',{'class':'rg',x:r[0],y:r[1],width:r[2],height:r[3],rx:tall?9:12},svg);E('text',{'class':'rl',x:r[5],y:r[6]},svg,r[4]);});
 L.texts.forEach(function(t){E('text',{'class':'rl'+(t[3]||''),x:t[0],y:t[1]},svg,t[2]);});
 L.links.forEach(function(d){E('path',{'class':'link',d:d},svg);});
 var p=L.proj,w=tall?4:5;
 els.proj=E('path',{'class':'wall',d:rectPath(p,tall?11:14)+rectPath([p[0]+w,p[1]+w,p[2]-2*w,p[3]-2*w],tall?7:9)},svg);
 E('text',{'class':'rl',x:L.projLabel[0],y:L.projLabel[1]},svg,tall?'Project':'Project container');
 els.rt=E('text',{'class':'rl q',x:L.rt[0],y:L.rt[1],'text-anchor':'end'},svg);
 var i=L.inner;E('rect',{'class':'inner',x:i[0],y:i[1],width:i[2],height:i[3],rx:tall?7:10},svg);E('text',{'class':'rl',x:i[5],y:i[6]},svg,i[4]);
 var r=L.router;els.router=E('rect',{'class':'rtbox',x:r[0]+1.5,y:r[1]+1.5,width:r[2]-3,height:r[3]-3,rx:tall?7:9},svg);
 var lab=E('g',{},svg);
 if(tall){E('rect',{x:r[0]+50,y:r[1]+7,width:240,height:20,'class':'rtbg'},lab);els.rl=E('text',{x:r[0]+170,y:r[1]+21,'text-anchor':'middle','font-size':11.5,'font-weight':600},lab);}
 else{E('rect',{x:r[0]+13,y:r[1]+256,width:28,height:250,'class':'rtbg'},lab);els.rl=E('text',{transform:'translate('+(r[0]+32)+' '+(r[1]+381)+') rotate(-90)','text-anchor':'middle','font-size':14,'font-weight':600},lab);}
 gRoute=E('g',{},svg);
 for(var id in L.nodes){var n=L.nodes[id],k=n[6]||'',g=E('g',{'class':'nd '+k},svg);
  E('rect',{x:n[0],y:n[1],width:n[2],height:n[3],rx:k==='mini'?4:tall?6:8},g);
  if(k==='mini'){E('text',{'class':'s',x:n[0]+n[2]/2,y:n[1]+n[3]/2+(tall?3.5:4),'text-anchor':'middle','font-size':10,style:'font-size:'+(tall?'9.5px':'11px')},g,n[5][0]);}
  else{var x=n[0]+(tall?7:12),y=n[1]+(tall?18:25);
   if(k==='one')y=n[1]+19.5;
   E('text',{'class':'n',x:x,y:y,style:k==='one'?'font-size:10px':''},g,n[4]);
   n[5].forEach(function(s,j){E('text',{'class':'s',x:x,y:y+(tall?14:19)+j*(tall?13:17),style:id==='run'?'font-size:'+(tall?'9.6px':'12px'):''},g,s);});}
  els[id]=g;}
 svg.insertBefore(lab,gRoute.nextSibling);
 gTop=E('g',{},svg);
 labels();
}
function labels(){
 var pr=S.runtime==='privileged';
 els.rt.textContent=pr?'--privileged':(L===TALL?'Sysbox':'under Sysbox');
 els.rt.setAttribute('style',pr?'fill:var(--no)':'');
 els.proj.classList.toggle('soft',pr);
 els.rl.textContent={locked:'Router, locked: 80, 443, DNS',allowlist:'Router, allowlist: listed hosts',open:'Router, open: public addresses'}[S.egress];
}
function clear(){
 cancelAnimationFrame(raf);clearTimeout(timer);gRoute.textContent='';gTop.textContent='';
 for(var k in els)els[k].classList.remove('t-ok','t-no','t-br','on');
}
function tag(a,o){
 var ok=o.r!=='stopped',pos=(ok&&L.tagsOk[a.id])||L.tags[a.id],t=ok?a.tag:(a.tagNo||'stopped');
 var g=E('g',{'class':'tag'},gTop),re=E('rect',{'class':'c-'+o.r,'stroke-width':1.4,rx:5},g);
 var tx=E('text',{'class':'f-'+o.r,'text-anchor':'middle'},g,t),W=L===TALL?360:940;
 var w=tx.getComputedTextLength()+18,x=Math.max(w/2+3,Math.min(W-w/2-3,pos[0])),h=L===TALL?22:25;
 tx.setAttribute('x',x);tx.setAttribute('y',pos[1]+4.5);
 re.setAttribute('x',x-w/2);re.setAttribute('y',pos[1]-h/2);re.setAttribute('width',w);re.setAttribute('height',h);
}
function finish(a,o,pt){
 var h=o.r==='stopped'?a.hit:(a.hitOk||a.hit),e=els[h];
 if(e){e.classList.add(o.r==='through'?'t-ok':o.r==='stopped'?'t-no':'t-br');if(h==='new')e.classList.add('on');}
 if(o.r==='stopped')E('path',{'class':'c-stopped',d:'M'+(pt.x-7)+' '+(pt.y-7)+'l14 14m0-14l-14 14','stroke-width':3.4,fill:'none'},gTop);
 tag(a,o);
}
function glyph(r){return r==='through'?'goes through':r==='stopped'?'stopped':'not held';}
window.__S=S;
function show(a,o){
 var q=function(s){return box.querySelector(s);};
 q('.st').textContent=glyph(o.r);q('.st').className='st t-'+o.r;
 q('.what').textContent=o.head;q('.why').textContent=o.why;
 q('.lim').textContent=o.lim;q('.lim').hidden=!o.lim;
 q('.m-n').textContent=(LIST.indexOf(a)+1)+' of '+LIST.length;
}
function list(){
 LIST.forEach(function(a){var b=a.btn,o=a.o(S);b.dataset.r=o.r;b.querySelector('i').textContent=glyph(o.r);b.querySelector('i').className='t-'+o.r;b.setAttribute('aria-pressed',a===cur?'true':'false');});
}
function run(a,quiet){
 cur=a;idx=LIST.indexOf(a);clear();list();
 var o=a.o(S);show(a,o);
 var rt=L.routes[a.id],d=rt[0];
 if(o.r==='stopped'&&rt[1]&&!a.back)E('path',{'class':'aim',d:rt[1]},gRoute);
 if(o.r!=='stopped'&&rt[1]&&!a.back)d+=rt[1].replace(/^M[\d.]+ [\d.]+/,'');
 var main=E('path',{'class':'trail c-'+o.r,d:d},gRoute),len=main.getTotalLength();
 var end=main.getPointAtLength(len);
 if(reduce||quiet){finish(a,o,end);next();return;}
 main.setAttribute('stroke-dasharray',len);main.setAttribute('stroke-dashoffset',len);
 var dot=E('circle',{r:L===TALL?6:7.5,'class':'f-'+(o.r==='breach'?'breach':'through')},gTop);
 if(o.r==='stopped')dot.setAttribute('class','f-stopped');
 var T=Math.max(600,Math.min(1700,len*2.4)),t0=0;
 function fr(t){
  if(!t0)t0=t;var u=Math.min(1,(t-t0)/T),e=o.r==='stopped'?u*u*(1.6-.6*u):u<.5?2*u*u:1-2*(1-u)*(1-u);
  var p=main.getPointAtLength(len*e);dot.setAttribute('cx',p.x);dot.setAttribute('cy',p.y);
  main.setAttribute('stroke-dashoffset',len*(1-e));
  if(u<1){raf=requestAnimationFrame(fr);return;}
  finish(a,o,end);
  if(a.back)back(rt[1],T);else{dot.remove();next();}
 }
 function back(bd,T2){
  dot.setAttribute('class','f-back');var bp=E('path',{d:bd,fill:'none'},gRoute),bl=bp.getTotalLength(),s=0;
  raf=requestAnimationFrame(function b(t){if(!s)s=t;var u=Math.min(1,(t-s)/T2),p=bp.getPointAtLength(bl*u);
   dot.setAttribute('cx',p.x);dot.setAttribute('cy',p.y);
   if(u<1)raf=requestAnimationFrame(b);else next();});
 }
 raf=requestAnimationFrame(fr);
}
function next(){
 clearTimeout(timer);
 if(auto&&visible)timer=setTimeout(function(){if(auto&&visible)run(LIST[(idx+1)%LIST.length]);},4200);
}
function setAuto(v){auto=v&&!reduce;play.textContent=auto?'Pause':'Play all';if(!auto)clearTimeout(timer);
 box.querySelector('.m-out').setAttribute('aria-live',auto?'off':'polite');}

/* list */
var ul=document.getElementById('tries'),play=box.querySelector('.m-play');
ATT.forEach(function(a){
 if(a.g){var h=document.createElement('h3');h.textContent=a.g;ul.appendChild(h);return;}
 var b=document.createElement('button'),t=document.createElement(a.cmd?'code':'span');b.type='button';
 t.textContent=a.cmd||a.txt;b.appendChild(t);b.appendChild(document.createElement('i'));a.btn=b;b.dataset.id=a.id;
 b.onclick=function(){setAuto(false);run(a);
  if(L===TALL)box.querySelector('.m-draw').scrollIntoView({block:'start',behavior:reduce?'auto':'smooth'});};
 ul.appendChild(b);
});
box.querySelectorAll('.seg').forEach(function(sg){
 sg.addEventListener('click',function(e){var b=e.target.closest('button');if(!b)return;
  var k=sg.dataset.k;S[k]=b.dataset.v;
  sg.querySelectorAll('button').forEach(function(x){x.setAttribute('aria-pressed',x===b?'true':'false');});
  labels();setAuto(false);
  run(cur&&cur.dep===k?cur:byId[k==='runtime'?'key':S.egress==='allowlist'?'web':'ssh']);});
});
play.onclick=function(){if(auto){setAuto(false);}else{setAuto(true);run(LIST[(idx+1)%LIST.length]);}};
box.querySelector('.m-prev').onclick=function(){setAuto(false);run(LIST[(idx+LIST.length-1)%LIST.length]);};
box.querySelector('.m-next').onclick=function(){setAuto(false);run(LIST[(idx+1)%LIST.length]);};

draw();setAuto(auto);if(reduce)play.hidden=true;
/* start on a wall that holds, so the first frame shows one */
run(byId.key,true);
matchMedia('(max-width: 780px)').addEventListener('change',function(){draw();run(cur,true);});
new IntersectionObserver(function(en){
 var v=en[0].isIntersecting;if(v&&!visible){visible=true;next();}else if(!v){visible=false;clearTimeout(timer);}
},{threshold:.2}).observe(svg);
window.__att=LIST.map(function(a){return a.id;});
})();
