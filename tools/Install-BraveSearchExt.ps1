$sdk = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path "$($_.Name):\" "_LOCAL_AI_SDK" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $sdk) { throw "_LOCAL_AI_SDK not found" }
Set-Location $sdk
$dir = Join-Path $sdk "tools\brave-search-dropdown"
New-Item -ItemType Directory -Path $dir -Force | Out-Null
Add-Type -AssemblyName System.Drawing
$bmp = New-Object System.Drawing.Bitmap(48,48); $g = [System.Drawing.Graphics]::FromImage($bmp)
$g.Clear([System.Drawing.Color]::FromArgb(255,85,0)); $pen = New-Object System.Drawing.Pen([System.Drawing.Color]::White,5)
$g.DrawEllipse($pen,10,10,20,20); $g.DrawLine($pen,27,27,38,38); $bmp.Save((Join-Path $dir "icon.png"),[System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose()

@'
{"manifest_version":3,"name":"Quick Multi-Engine Search","version":"1.3","description":"Toolbar dropdown & right-click search/delete.","icons":{"48":"icon.png"},"permissions":["contextMenus","scripting","activeTab"],"background":{"service_worker":"background.js"},"action":{"default_icon":"icon.png","default_popup":"popup.html","default_title":"Multi-Engine Search"},"commands":{"_execute_action":{"suggested_key":{"default":"Alt+S"},"description":"Open search dropdown"},"delete-selection":{"suggested_key":{"default":"Alt+D"},"description":"Delete selected text"}}}
'@ | Set-Content (Join-Path $dir "manifest.json") -Encoding UTF8

@'
<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body{margin:0;padding:10px;width:350px;background:#1e1f22;color:#eee;font-family:system-ui,sans-serif}.row{display:flex;gap:6px}
select,input,button{background:#2b2d31;color:#fff;border:1px solid #3f4147;border-radius:6px;padding:8px;font-size:13px}
input{flex:1;outline:none}input:focus,select:focus{border-color:#ff5500}button{background:#ff5500;border:none;font-weight:600;cursor:pointer;padding:8px 12px}.hint{margin-top:6px;font-size:11px;color:#949ba4}
</style></head><body><form id="form" class="row"><select id="engine">
<option value="local">Local AI SDK</option><option value="brave">Brave</option><option value="google">Google</option>
<option value="ddg">DuckDuckGo</option><option value="wiki">Wikipedia</option><option value="reddit">Reddit</option>
<option value="yt">YouTube</option><option value="gh">GitHub</option>
</select><input id="query" type="text" placeholder="Search..." autofocus required><button type="submit">Go</button></form>
<div class="hint">Enter = current tab &bull; Ctrl+Enter = new tab &bull; Alt+S = open</div><script src="popup.js"></script></body></html>
'@ | Set-Content (Join-Path $dir "popup.html") -Encoding UTF8

@'
const P="https://",H="http://",E={local:H+"127.0.0."+"1:80"+"90/?q=",brave:P+"search.brave."+"com/search?q=",google:P+"www.google."+"com/search?q=",ddg:P+"duckduckgo."+"com/?q=",wiki:P+"en.wikipedia."+"org/w/index.php?search=",reddit:P+"www.reddit."+"com/search/?q=",yt:P+"www.youtube."+"com/results?search_query=",gh:P+"github."+"com/search?q="};
const f=document.getElementById("form"),e=document.getElementById("engine"),q=document.getElementById("query");e.value=localStorage.getItem("lastEngine")||"local";
e.addEventListener("change",()=>{localStorage.setItem("lastEngine",e.value);q.focus()});let nt=false;q.addEventListener("keydown",ev=>{if(ev.key==="Enter"&&(ev.ctrlKey||ev.metaKey))nt=true});
f.addEventListener("submit",ev=>{ev.preventDefault();const v=q.value.trim();if(!v)return;const u=(E[e.value]||E.local)+encodeURIComponent(v);nt?chrome.tabs.create({url:u}):chrome.tabs.update({url:u});window.close()});
'@ | Set-Content (Join-Path $dir "popup.js") -Encoding UTF8

@'
const P="https://",H="http://",E={local:["Local AI SDK",H+"127.0.0."+"1:80"+"90/?q="],brave:["Brave",P+"search.brave."+"com/search?q="],google:["Google",P+"www.google."+"com/search?q="],ddg:["DuckDuckGo",P+"duckduckgo."+"com/?q="],wiki:["Wikipedia",P+"en.wikipedia."+"org/w/index.php?search="],reddit:["Reddit",P+"www.reddit."+"com/search/?q="],yt:["YouTube",P+"www.youtube."+"com/results?search_query="],gh:["GitHub",P+"github."+"com/search?q="]};
function delSel(tabId){if(!tabId)return;chrome.scripting.executeScript({target:{tabId,allFrames:!0},func:()=>{const el=document.activeElement;if(el&&(el.tagName==="INPUT"||el.tagName==="TEXTAREA")){const s=el.selectionStart,e=el.selectionEnd;if(s!==null&&e!==null&&s!==e){el.setRangeText("",s,e,"end");el.dispatchEvent(new Event("input",{bubbles:!0}))}}else{document.execCommand("delete");const sel=window.getSelection();if(sel&&!sel.isCollapsed)sel.deleteFromDocument()}}})}
chrome.runtime.onInstalled.addListener(()=>{chrome.contextMenus.removeAll(()=>{chrome.contextMenus.create({id:"del-sel",title:"&Delete Selected Text",contexts:["selection","editable"]});chrome.contextMenus.create({id:"sep1",type:"separator",contexts:["selection"]});for(const[k,[n]]of Object.entries(E))chrome.contextMenus.create({id:"s-"+k,title:"Search "+n+" for '%s'",contexts:["selection"]})})});
chrome.contextMenus.onClicked.addListener((i,t)=>{if(i.menuItemId==="del-sel")delSel(t?.id);else if(i.menuItemId.startsWith("s-")&&i.selectionText){const[,u]=E[i.menuItemId.slice(2)]||E.local;chrome.tabs.create({url:u+encodeURIComponent(i.selectionText.trim())})}});
chrome.commands.onCommand.addListener(async cmd=>{if(cmd==="delete-selection"){const[t]=await chrome.tabs.query({active:!0,currentWindow:!0});delSel(t?.id)}});
'@ | Set-Content (Join-Path $dir "background.js") -Encoding UTF8

Write-Host "Installed Quick Multi-Engine Search v1.3 at: $dir" -ForegroundColor Green
