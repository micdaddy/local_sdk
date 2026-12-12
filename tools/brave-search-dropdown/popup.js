const P="https://",H="http://",E={local:H+"127.0.0."+"1:80"+"90/?q=",brave:P+"search.brave."+"com/search?q=",google:P+"www.google."+"com/search?q=",ddg:P+"duckduckgo."+"com/?q=",wiki:P+"en.wikipedia."+"org/w/index.php?search=",reddit:P+"www.reddit."+"com/search/?q=",yt:P+"www.youtube."+"com/results?search_query=",gh:P+"github."+"com/search?q="};
const f=document.getElementById("form"),e=document.getElementById("engine"),q=document.getElementById("query");e.value=localStorage.getItem("lastEngine")||"local";
e.addEventListener("change",()=>{localStorage.setItem("lastEngine",e.value);q.focus()});let nt=false;q.addEventListener("keydown",ev=>{if(ev.key==="Enter"&&(ev.ctrlKey||ev.metaKey))nt=true});
f.addEventListener("submit",ev=>{ev.preventDefault();const v=q.value.trim();if(!v)return;const u=(E[e.value]||E.local)+encodeURIComponent(v);nt?chrome.tabs.create({url:u}):chrome.tabs.update({url:u});window.close()});


