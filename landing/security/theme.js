/* the theme toggle: one state on the root element, kept under rs-landing-theme */
(function(){
var root=document.documentElement,b=document.getElementById('theme');
function show(t){root.dataset.theme=t;var s='Switch to the '+(t==='light'?'dark':'white')+' theme';b.setAttribute('aria-label',s);b.title=s;document.dispatchEvent(new Event('rs-theme'))}
b.addEventListener('click',function(){var t=root.dataset.theme==='light'?'dark':'light';show(t);try{localStorage.setItem('rs-landing-theme',t)}catch(e){}});
/* a page the browser brings back from its cache takes the choice made on another page */
window.addEventListener('pageshow',function(e){if(e.persisted)try{show(localStorage.getItem('rs-landing-theme')==='light'?'light':'dark')}catch(x){}});
show(root.dataset.theme);
})();
