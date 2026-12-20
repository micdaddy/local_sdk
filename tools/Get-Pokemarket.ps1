$repo = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "_LOCAL_AI_SDK" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($repo -and $PWD.Path -ne $repo) { Set-Location $repo }
if (-not (Test-Path "data")) { New-Item -ItemType Directory -Path "data" | Out-Null }
$hdr = @{ 'User-Agent' = 'PokemarketLocal/4.1' }; $base = @("https:/","tcgcsv.com","tcgplayer","3") -join "/"
$histFile = Join-Path $PWD.Path "data\pokemarket_history.json"
$prev = @{}; if (Test-Path $histFile) { try { (Get-Content $histFile -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $prev[$_.Name] = [double]$_.Value } } catch {} }
Write-Host "Fetching balanced sets across ALL eras (PRE, D, E, F, G, H, I, J)..." -ForegroundColor Yellow
$all = (Invoke-RestMethod "$base/groups" -Headers $hdr).results | Where-Object { -not $_.isSupplemental -and $_.publishedOn } | Sort-Object publishedOn -Descending
$groups = @($all | Where-Object { $_.publishedOn -ge '2026-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2025-01-01' -and $_.publishedOn -lt '2026-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2024-03-01' -and $_.publishedOn -lt '2025-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2023-03-01' -and $_.publishedOn -lt '2024-03-01' } | Select-Object -First 4) +
          @($all | Where-Object { $_.publishedOn -ge '2022-02-01' -and $_.publishedOn -lt '2023-03-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -ge '2021-03-01' -and $_.publishedOn -lt '2022-02-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -ge '2020-02-01' -and $_.publishedOn -lt '2021-03-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -lt '2020-02-01' } | Select-Object -First 6)
$nextHist = @{}; $cards = foreach ($g in $groups) {
  Start-Sleep -Milliseconds 60
  $prods = (Invoke-RestMethod "$base/$($g.groupId)/products" -Headers $hdr).results
  $prices = (Invoke-RestMethod "$base/$($g.groupId)/prices" -Headers $hdr).results
  $pMap = @{}; foreach ($pr in $prices) { $val = if ($pr.marketPrice) { [double]$pr.marketPrice } elseif ($pr.midPrice) { [double]$pr.midPrice } else { 0 }; if ($val -gt 0 -and (-not $pMap.ContainsKey($pr.productId) -or $val -gt $pMap[$pr.productId].p)) { $pMap[$pr.productId] = @{ p = $val; sub = $pr.subTypeName } } }
  $setCards = foreach ($c in $prods) {
    $hit = $pMap[$c.productId]; if (-not $hit -or $hit.p -lt 0.75) { continue }
    $id = "$($c.productId)"; $mp = [math]::Round($hit.p,2); $nextHist[$id] = $mp
    $delta = if ($prev.ContainsKey($id)) { [math]::Round($mp - $prev[$id], 2) } else { 0 }
    $rar = ($c.extendedData | Where-Object name -eq 'Rarity').value; $num = ($c.extendedData | Where-Object name -eq 'Number').value; $reg = ($c.extendedData | Where-Object name -eq 'RegulationMark').value
    if (-not $reg) { $reg = if (-not $rar -and -not $num) { 'SEALED' } elseif ($g.publishedOn -ge '2026-01-01') { 'J' } elseif ($g.publishedOn -ge '2025-01-01') { 'I' } elseif ($g.publishedOn -ge '2024-03-01') { 'H' } elseif ($g.publishedOn -ge '2023-03-01') { 'G' } elseif ($g.publishedOn -ge '2022-02-01') { 'F' } elseif ($g.publishedOn -ge '2021-03-01') { 'E' } elseif ($g.publishedOn -ge '2020-02-01') { 'D' } else { 'PRE' } }
    $leg = if ($reg -eq 'SEALED') { 'Sealed Product' } elseif ($reg -in @('H','I','J')) { 'Standard Legal' } elseif ($reg -in @('D','E','F','G')) { 'Rotated (Expanded)' } else { 'Rotated (Vintage)' }
    $tag = if ($reg -eq 'SEALED' -or $rar -match 'Special Illustration|Hyper|Illustration Rare|Secret|Holo Rare') { 'Collector Hold' } elseif ($reg -eq 'H') { 'Sell Pre-Rotation' } elseif ($leg -eq 'Standard Legal') { 'Standard Playable' } else { 'Post-Rotation Dip' }
    [PSCustomObject]@{ name=$c.name; set=$g.name; num="$num"; rarity="$rar"; sub="$($hit.sub)"; reg=$reg; leg=$leg; tag=$tag; price=$mp; delta=$delta; img=$c.imageUrl; url=$c.url }
  }
  $setCards | Sort-Object price -Descending | Select-Object -First 75
}
$nextHist | ConvertTo-Json -Compress | Set-Content -Path $histFile -Encoding UTF8
$cards = @($cards | Sort-Object price -Descending)
$json = if ($cards.Count -eq 1) { "[$($cards | ConvertTo-Json -Compress)]" } elseif (-not $cards) { "[]" } else { $cards | ConvertTo-Json -Compress }
$outFile = Join-Path $PWD.Path "pokemarket.html"
@"
<!DOCTYPE html><html><head><meta charset="utf-8"><title>Pokémarket™ v4</title><link rel="icon" href="pokeball.ico"><style>
body{margin:0;padding:22px;font-family:'Segoe UI',sans-serif;font-size:17px;color:#fff;background:#070b14 url('pika_sir_bg.png') center/cover fixed;min-height:100vh}
.sir-frame{max-width:1420px;margin:auto;border:3px solid #facc15;border-radius:22px;background:rgba(6,10,20,.92);backdrop-filter:blur(14px);box-shadow:0 12px 48px rgba(0,0,0,.9);padding:22px}
.bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;background:rgba(15,23,42,.96);border:1px solid rgba(250,204,21,.45);border-radius:14px;padding:13px 16px;margin-bottom:12px}
.chip{padding:5px 11px;border-radius:8px;font-weight:800;cursor:pointer;font-size:14px}.chip.ok{background:#14532d;color:#bbf7d0;border:1px solid #4ade80}.chip.rot{background:#451a1a;color:#fca5a5;border:1px solid #f87171}.chip.sea{background:#1e3a8a;color:#bfdbfe;border:1px solid #60a5fa}
h1{margin:0 auto 0 0;font-size:27px;font-weight:900;color:#fde047}input,select,button{background:#0f172a;color:#fff;font-size:15px;font-weight:700;border:2px solid #facc15;padding:10px 13px;border-radius:10px;outline:none}
button{cursor:pointer;background:#713f12;color:#fef08a}.row{display:flex;align-items:center;gap:16px;background:rgba(12,18,34,.95);border:1px solid rgba(255,255,255,.18);border-radius:14px;padding:13px 18px;margin-bottom:10px;text-decoration:none;color:inherit}.row.owned{border:2px solid #4ade80;background:rgba(20,83,45,.32)}
.card-art{width:58px;height:80px;object-fit:cover;border-radius:8px;border:2px solid rgba(250,204,21,.6);flex-shrink:0}.title{font-weight:800;font-size:19px;color:#fff}.sub{font-size:14px;color:#cbd5e1}
.pill{font-size:12px;font-weight:800;padding:5px 11px;border-radius:999px;text-transform:uppercase}.hold{background:#713f12;color:#fef08a;border:1px solid #facc15}.sell{background:#7f1d1d;color:#fecaca;border:1px solid #f87171}.play{background:#14532d;color:#bbf7d0;border:1px solid #4ade80}
.price{margin-left:auto;text-align:right;font-weight:800;font-size:22px;color:#fde047}.up{color:#4ade80;font-size:13px}.dn{color:#f87171;font-size:13px}
</style></head><body><div class="sir-frame">
<div class="bar"><b style="color:#fde047">2026 ERAS:</b><span class="chip rot" onclick="setReg('PRE')">Pre-Letter</span><span class="chip rot" onclick="setReg('D')">D</span><span class="chip rot" onclick="setReg('E')">E</span><span class="chip rot" onclick="setReg('F')">F</span><span class="chip rot" onclick="setReg('G')">G</span><span class="chip ok" onclick="setReg('H')">H</span><span class="chip ok" onclick="setReg('I')">I</span><span class="chip ok" onclick="setReg('J')">J</span><span class="chip sea" onclick="setReg('SEALED')">Sealed</span><span style="margin-left:auto;font-weight:800;color:#4ade80" id="portVal">Portfolio: $0.00</span></div>
<div class="bar"><h1>&#9733; POKÉMARKET&trade; (<span id="cnt">0</span>)</h1><input id="q" placeholder="Search card, #, set..." oninput="render()">
<select id="reg" onchange="render()"><option value="ALL">All Eras</option><option value="OWN">Owned Only</option><option value="STD">Standard (H/I/J)</option><option value="ROT">Rotated (Pre-G)</option><option value="J">J Mark</option><option value="I">I Mark</option><option value="H">H Mark</option><option value="G">G Mark</option><option value="F">F Mark</option><option value="E">E Mark</option><option value="D">D Mark</option><option value="PRE">Pre-Letter</option><option value="SEALED">Sealed</option></select>
<select id="tag" onchange="render()"><option value="ALL">All Signals</option><option value="Collector Hold">Collector Hold</option><option value="Sell Pre-Rotation">Sell Pre-Rotation</option><option value="Standard Playable">Standard Playable</option><option value="Post-Rotation Dip">Post-Rotation Dip</option></select>
<select id="srt" onchange="render()"><option value="price">Highest $</option><option value="up">Biggest Gain +$</option><option value="dn">Biggest Drop -$</option><option value="name">Name A-Z</option></select>
<input type="file" id="csvIn" accept=".csv,.txt" style="display:none" onchange="loadCsv(this)"><button onclick="document.getElementById('csvIn').click()">Import CSV</button></div>
<div class="bar"><b style="color:#fde047">INVENTORY:</b><input id="own" style="flex:1;min-width:260px" placeholder="Paste cards with qty (4x Dragapult ex, 2x Pikachu ex) or Import CSV..." oninput="saveOwn()"></div>
<div class="bar"><b style="color:#fde047">DECK GAP CALCULATOR:</b><select id="dk" onchange="render()"><option value="-1">Select Limitless Meta Archetype...</option><option value="0">1. Dragapult ex (33.0%)</option><option value="1">2. Basic Box (11.8%)</option><option value="2">3. Slowking (7.4%)</option><option value="3">4. N's Zoroark ex (7.2%)</option><option value="4">5. Mega Excadrill ex (6.3%)</option></select><span id="gapOut" style="font-size:15px;color:#cbd5e1">Pick a meta deck to see missing cards &amp; cost.</span></div>
<div id="list"></div></div><script>
const D=$json,CORES=[
  {c:[{q:4,k:'Dragapult ex'},{q:4,k:'Drakloak'},{q:2,k:'Budew'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Buddy-Buddy Poffin'},{q:4,k:'Iono'},{q:2,k:'Night Stretcher'}]},
  {c:[{q:2,k:'Terapagos ex'},{q:2,k:'Pikachu ex'},{q:2,k:'Teal Mask Ogerpon ex'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Nest Ball'},{q:2,k:'Night Stretcher'}]},
  {c:[{q:4,k:'Slowking'},{q:2,k:'Kyurem'},{q:2,k:'Budew'},{q:4,k:'Buddy-Buddy Poffin'},{q:3,k:'Night Stretcher'}]},
  {c:[{q:4,k:'N\'s Zoroark ex'},{q:4,k:'N\'s Zorua'},{q:2,k:'N\'s Reshiram'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Buddy-Buddy Poffin'}]},
  {c:[{q:3,k:'Mega Excadrill ex'},{q:4,k:'Drilbur'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Nest Ball'},{q:3,k:'Boss\'s Orders'}]}
];document.getElementById('own').value=localStorage.getItem('pm_own')||'';
function setReg(v){document.getElementById('reg').value=v;render();}function saveOwn(){localStorage.setItem('pm_own',document.getElementById('own').value);render();}
function parseOwn(){const m={};document.getElementById('own').value.split(/[\n,]+/).forEach(s=>{const x=s.trim().match(/^(?:(\d+)\s*x?\s+)?(.+)$/i);if(x&&x[2]){const k=x[2].toLowerCase().trim();m[k]=(m[k]||0)+(parseInt(x[1])||1);}});return m;}
function loadCsv(el){const f=el.files[0];if(!f)return;const r=new FileReader();r.onload=e=>{const o=[];e.target.result.split(/\r?\n/).slice(1).forEach(l=>{const p=l.split(',').map(x=>x.replace(/"/g,'').trim());if(!p[0])return;if(/^\d+$/.test(p[0])&&p[1])o.push(p[0]+'x '+p[1]);else if(p[1]&&/^\d+$/.test(p[1]))o.push(p[1]+'x '+p[0]);else o.push(p[0]);});document.getElementById('own').value=o.join(', ');saveOwn();};r.readAsText(f);}
function render(){const q=document.getElementById('q').value.toLowerCase(),r=document.getElementById('reg').value,t=document.getElementById('tag').value,s=document.getElementById('srt').value,own=parseOwn(),ks=Object.keys(own);let tot=0;
D.forEach(x=>{const h=ks.find(k=>x.name.toLowerCase().includes(k));x.qty=h?own[h]:0;if(x.qty)tot+=x.price*x.qty;});document.getElementById('portVal').textContent='Matched Portfolio: $'+tot.toFixed(2);
const di=parseInt(document.getElementById('dk').value);if(di>=0){let miss=[],cost=0;CORES[di].c.forEach(req=>{const hv=Object.entries(own).filter(([k])=>req.k.toLowerCase().includes(k)||k.includes(req.k.toLowerCase())).reduce((a,[,v])=>a+v,0);const nd=Math.max(0,req.q-hv);if(nd>0){const mt=D.filter(x=>x.name.toLowerCase().includes(req.k.toLowerCase())).sort((a,b)=>a.price-b.price)[0];const est=mt?mt.price*nd:0;cost+=est;miss.push(nd+'x '+req.k+(mt?' (~$'+est.toFixed(2)+')':''));}});document.getElementById('gapOut').innerHTML=miss.length?'<b style="color:#fca5a5">Missing:</b> '+miss.join(', ')+' &bull; <b style="color:#fde047">Finish Cost: $'+cost.toFixed(2)+'</b>':'<b style="color:#4ade80">&#10003; Core Complete!</b>';}
const f=D.filter(x=>(r==='ALL'||(r==='OWN'&&x.qty>0)||(r==='STD'&&['H','I','J'].includes(x.reg))||(r==='ROT'&&['PRE','D','E','F','G'].includes(x.reg))||x.reg===r)&&(t==='ALL'||x.tag===t)&&(x.name.toLowerCase().includes(q)||x.set.toLowerCase().includes(q)||x.num.toLowerCase().includes(q))).sort((a,b)=>s==='name'?a.name.localeCompare(b.name):s==='up'?b.delta-a.delta:s==='dn'?a.delta-b.delta:b.price-a.price);
document.getElementById('cnt').textContent=f.length;document.getElementById('list').innerHTML=f.map(x=>{const cls=x.tag.includes('Hold')?'hold':x.tag.includes('Sell')||x.tag.includes('Dip')?'sell':'play';const dH=x.delta>0?'<div class="up">&#9650; +$'+x.delta.toFixed(2)+'</div>':x.delta<0?'<div class="dn">&#9660; -$'+Math.abs(x.delta).toFixed(2)+'</div>':'';return '<a class="row'+(x.qty?' owned':'')+'" href="'+x.url+'" target="_blank"><img class="card-art" src="'+x.img+'" onerror="this.style.display=\'none\'"><div><div class="title">'+(x.qty?'<span style="color:#4ade80">['+x.qty+'x]</span> ':'')+x.name+(x.num?' <span style="color:#94a3b8;font-size:15px">#'+x.num+'</span>':'')+'</div><div class="sub">'+x.set+' &bull; '+(x.rarity||'Sealed')+' &bull; '+(x.sub||'Standard')+' &bull; Mark <b style="color:#fde047">'+x.reg+'</b></div></div><span class="pill '+cls+'">'+x.tag+'</span><div class="price">$'+(x.qty?(x.price*x.qty):x.price).toFixed(2)+dH+'</div></a>';}).join('');}render();
</script></body></html>
"@ | Set-Content -Path $outFile -Encoding UTF8
Copy-Item $outFile "$PSScriptRoot\pokemarket_ext\pokemarket.html" -Force -ErrorAction SilentlyContinue
Get-PSDrive -PSProvider FileSystem | Where-Object { $repo = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "_LOCAL_AI_SDK" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($repo -and $PWD.Path -ne $repo) { Set-Location $repo }
if (-not (Test-Path "data")) { New-Item -ItemType Directory -Path "data" | Out-Null }
$hdr = @{ 'User-Agent' = 'PokemarketLocal/4.1' }; $base = @("https:/","tcgcsv.com","tcgplayer","3") -join "/"
$histFile = Join-Path $PWD.Path "data\pokemarket_history.json"
$prev = @{}; if (Test-Path $histFile) { try { (Get-Content $histFile -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $prev[$_.Name] = [double]$_.Value } } catch {} }
Write-Host "Fetching balanced sets across ALL eras (PRE, D, E, F, G, H, I, J)..." -ForegroundColor Yellow
$all = (Invoke-RestMethod "$base/groups" -Headers $hdr).results | Where-Object { -not $_.isSupplemental -and $_.publishedOn } | Sort-Object publishedOn -Descending
$groups = @($all | Where-Object { $_.publishedOn -ge '2026-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2025-01-01' -and $_.publishedOn -lt '2026-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2024-03-01' -and $_.publishedOn -lt '2025-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2023-03-01' -and $_.publishedOn -lt '2024-03-01' } | Select-Object -First 4) +
          @($all | Where-Object { $_.publishedOn -ge '2022-02-01' -and $_.publishedOn -lt '2023-03-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -ge '2021-03-01' -and $_.publishedOn -lt '2022-02-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -ge '2020-02-01' -and $_.publishedOn -lt '2021-03-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -lt '2020-02-01' } | Select-Object -First 6)
$nextHist = @{}; $cards = foreach ($g in $groups) {
  Start-Sleep -Milliseconds 60
  $prods = (Invoke-RestMethod "$base/$($g.groupId)/products" -Headers $hdr).results
  $prices = (Invoke-RestMethod "$base/$($g.groupId)/prices" -Headers $hdr).results
  $pMap = @{}; foreach ($pr in $prices) { $val = if ($pr.marketPrice) { [double]$pr.marketPrice } elseif ($pr.midPrice) { [double]$pr.midPrice } else { 0 }; if ($val -gt 0 -and (-not $pMap.ContainsKey($pr.productId) -or $val -gt $pMap[$pr.productId].p)) { $pMap[$pr.productId] = @{ p = $val; sub = $pr.subTypeName } } }
  $setCards = foreach ($c in $prods) {
    $hit = $pMap[$c.productId]; if (-not $hit -or $hit.p -lt 0.75) { continue }
    $id = "$($c.productId)"; $mp = [math]::Round($hit.p,2); $nextHist[$id] = $mp
    $delta = if ($prev.ContainsKey($id)) { [math]::Round($mp - $prev[$id], 2) } else { 0 }
    $rar = ($c.extendedData | Where-Object name -eq 'Rarity').value; $num = ($c.extendedData | Where-Object name -eq 'Number').value; $reg = ($c.extendedData | Where-Object name -eq 'RegulationMark').value
    if (-not $reg) { $reg = if (-not $rar -and -not $num) { 'SEALED' } elseif ($g.publishedOn -ge '2026-01-01') { 'J' } elseif ($g.publishedOn -ge '2025-01-01') { 'I' } elseif ($g.publishedOn -ge '2024-03-01') { 'H' } elseif ($g.publishedOn -ge '2023-03-01') { 'G' } elseif ($g.publishedOn -ge '2022-02-01') { 'F' } elseif ($g.publishedOn -ge '2021-03-01') { 'E' } elseif ($g.publishedOn -ge '2020-02-01') { 'D' } else { 'PRE' } }
    $leg = if ($reg -eq 'SEALED') { 'Sealed Product' } elseif ($reg -in @('H','I','J')) { 'Standard Legal' } elseif ($reg -in @('D','E','F','G')) { 'Rotated (Expanded)' } else { 'Rotated (Vintage)' }
    $tag = if ($reg -eq 'SEALED' -or $rar -match 'Special Illustration|Hyper|Illustration Rare|Secret|Holo Rare') { 'Collector Hold' } elseif ($reg -eq 'H') { 'Sell Pre-Rotation' } elseif ($leg -eq 'Standard Legal') { 'Standard Playable' } else { 'Post-Rotation Dip' }
    [PSCustomObject]@{ name=$c.name; set=$g.name; num="$num"; rarity="$rar"; sub="$($hit.sub)"; reg=$reg; leg=$leg; tag=$tag; price=$mp; delta=$delta; img=$c.imageUrl; url=$c.url }
  }
  $setCards | Sort-Object price -Descending | Select-Object -First 75
}
$nextHist | ConvertTo-Json -Compress | Set-Content -Path $histFile -Encoding UTF8
$cards = @($cards | Sort-Object price -Descending)
$json = if ($cards.Count -eq 1) { "[$($cards | ConvertTo-Json -Compress)]" } elseif (-not $cards) { "[]" } else { $cards | ConvertTo-Json -Compress }
$outFile = Join-Path $PWD.Path "pokemarket.html"
@"
<!DOCTYPE html><html><head><meta charset="utf-8"><title>Pokémarket™ v4</title><link rel="icon" href="pokeball.ico"><style>
body{margin:0;padding:22px;font-family:'Segoe UI',sans-serif;font-size:17px;color:#fff;background:#070b14 url('pika_sir_bg.png') center/cover fixed;min-height:100vh}
.sir-frame{max-width:1420px;margin:auto;border:3px solid #facc15;border-radius:22px;background:rgba(6,10,20,.92);backdrop-filter:blur(14px);box-shadow:0 12px 48px rgba(0,0,0,.9);padding:22px}
.bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;background:rgba(15,23,42,.96);border:1px solid rgba(250,204,21,.45);border-radius:14px;padding:13px 16px;margin-bottom:12px}
.chip{padding:5px 11px;border-radius:8px;font-weight:800;cursor:pointer;font-size:14px}.chip.ok{background:#14532d;color:#bbf7d0;border:1px solid #4ade80}.chip.rot{background:#451a1a;color:#fca5a5;border:1px solid #f87171}.chip.sea{background:#1e3a8a;color:#bfdbfe;border:1px solid #60a5fa}
h1{margin:0 auto 0 0;font-size:27px;font-weight:900;color:#fde047}input,select,button{background:#0f172a;color:#fff;font-size:15px;font-weight:700;border:2px solid #facc15;padding:10px 13px;border-radius:10px;outline:none}
button{cursor:pointer;background:#713f12;color:#fef08a}.row{display:flex;align-items:center;gap:16px;background:rgba(12,18,34,.95);border:1px solid rgba(255,255,255,.18);border-radius:14px;padding:13px 18px;margin-bottom:10px;text-decoration:none;color:inherit}.row.owned{border:2px solid #4ade80;background:rgba(20,83,45,.32)}
.card-art{width:58px;height:80px;object-fit:cover;border-radius:8px;border:2px solid rgba(250,204,21,.6);flex-shrink:0}.title{font-weight:800;font-size:19px;color:#fff}.sub{font-size:14px;color:#cbd5e1}
.pill{font-size:12px;font-weight:800;padding:5px 11px;border-radius:999px;text-transform:uppercase}.hold{background:#713f12;color:#fef08a;border:1px solid #facc15}.sell{background:#7f1d1d;color:#fecaca;border:1px solid #f87171}.play{background:#14532d;color:#bbf7d0;border:1px solid #4ade80}
.price{margin-left:auto;text-align:right;font-weight:800;font-size:22px;color:#fde047}.up{color:#4ade80;font-size:13px}.dn{color:#f87171;font-size:13px}
</style></head><body><div class="sir-frame">
<div class="bar"><b style="color:#fde047">2026 ERAS:</b><span class="chip rot" onclick="setReg('PRE')">Pre-Letter</span><span class="chip rot" onclick="setReg('D')">D</span><span class="chip rot" onclick="setReg('E')">E</span><span class="chip rot" onclick="setReg('F')">F</span><span class="chip rot" onclick="setReg('G')">G</span><span class="chip ok" onclick="setReg('H')">H</span><span class="chip ok" onclick="setReg('I')">I</span><span class="chip ok" onclick="setReg('J')">J</span><span class="chip sea" onclick="setReg('SEALED')">Sealed</span><span style="margin-left:auto;font-weight:800;color:#4ade80" id="portVal">Portfolio: $0.00</span></div>
<div class="bar"><h1>&#9733; POKÉMARKET&trade; (<span id="cnt">0</span>)</h1><input id="q" placeholder="Search card, #, set..." oninput="render()">
<select id="reg" onchange="render()"><option value="ALL">All Eras</option><option value="OWN">Owned Only</option><option value="STD">Standard (H/I/J)</option><option value="ROT">Rotated (Pre-G)</option><option value="J">J Mark</option><option value="I">I Mark</option><option value="H">H Mark</option><option value="G">G Mark</option><option value="F">F Mark</option><option value="E">E Mark</option><option value="D">D Mark</option><option value="PRE">Pre-Letter</option><option value="SEALED">Sealed</option></select>
<select id="tag" onchange="render()"><option value="ALL">All Signals</option><option value="Collector Hold">Collector Hold</option><option value="Sell Pre-Rotation">Sell Pre-Rotation</option><option value="Standard Playable">Standard Playable</option><option value="Post-Rotation Dip">Post-Rotation Dip</option></select>
<select id="srt" onchange="render()"><option value="price">Highest $</option><option value="up">Biggest Gain +$</option><option value="dn">Biggest Drop -$</option><option value="name">Name A-Z</option></select>
<input type="file" id="csvIn" accept=".csv,.txt" style="display:none" onchange="loadCsv(this)"><button onclick="document.getElementById('csvIn').click()">Import CSV</button></div>
<div class="bar"><b style="color:#fde047">INVENTORY:</b><input id="own" style="flex:1;min-width:260px" placeholder="Paste cards with qty (4x Dragapult ex, 2x Pikachu ex) or Import CSV..." oninput="saveOwn()"></div>
<div class="bar"><b style="color:#fde047">DECK GAP CALCULATOR:</b><select id="dk" onchange="render()"><option value="-1">Select Limitless Meta Archetype...</option><option value="0">1. Dragapult ex (33.0%)</option><option value="1">2. Basic Box (11.8%)</option><option value="2">3. Slowking (7.4%)</option><option value="3">4. N's Zoroark ex (7.2%)</option><option value="4">5. Mega Excadrill ex (6.3%)</option></select><span id="gapOut" style="font-size:15px;color:#cbd5e1">Pick a meta deck to see missing cards &amp; cost.</span></div>
<div id="list"></div></div><script>
const D=$json,CORES=[
  {c:[{q:4,k:'Dragapult ex'},{q:4,k:'Drakloak'},{q:2,k:'Budew'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Buddy-Buddy Poffin'},{q:4,k:'Iono'},{q:2,k:'Night Stretcher'}]},
  {c:[{q:2,k:'Terapagos ex'},{q:2,k:'Pikachu ex'},{q:2,k:'Teal Mask Ogerpon ex'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Nest Ball'},{q:2,k:'Night Stretcher'}]},
  {c:[{q:4,k:'Slowking'},{q:2,k:'Kyurem'},{q:2,k:'Budew'},{q:4,k:'Buddy-Buddy Poffin'},{q:3,k:'Night Stretcher'}]},
  {c:[{q:4,k:'N\'s Zoroark ex'},{q:4,k:'N\'s Zorua'},{q:2,k:'N\'s Reshiram'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Buddy-Buddy Poffin'}]},
  {c:[{q:3,k:'Mega Excadrill ex'},{q:4,k:'Drilbur'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Nest Ball'},{q:3,k:'Boss\'s Orders'}]}
];document.getElementById('own').value=localStorage.getItem('pm_own')||'';
function setReg(v){document.getElementById('reg').value=v;render();}function saveOwn(){localStorage.setItem('pm_own',document.getElementById('own').value);render();}
function parseOwn(){const m={};document.getElementById('own').value.split(/[\n,]+/).forEach(s=>{const x=s.trim().match(/^(?:(\d+)\s*x?\s+)?(.+)$/i);if(x&&x[2]){const k=x[2].toLowerCase().trim();m[k]=(m[k]||0)+(parseInt(x[1])||1);}});return m;}
function loadCsv(el){const f=el.files[0];if(!f)return;const r=new FileReader();r.onload=e=>{const o=[];e.target.result.split(/\r?\n/).slice(1).forEach(l=>{const p=l.split(',').map(x=>x.replace(/"/g,'').trim());if(!p[0])return;if(/^\d+$/.test(p[0])&&p[1])o.push(p[0]+'x '+p[1]);else if(p[1]&&/^\d+$/.test(p[1]))o.push(p[1]+'x '+p[0]);else o.push(p[0]);});document.getElementById('own').value=o.join(', ');saveOwn();};r.readAsText(f);}
function render(){const q=document.getElementById('q').value.toLowerCase(),r=document.getElementById('reg').value,t=document.getElementById('tag').value,s=document.getElementById('srt').value,own=parseOwn(),ks=Object.keys(own);let tot=0;
D.forEach(x=>{const h=ks.find(k=>x.name.toLowerCase().includes(k));x.qty=h?own[h]:0;if(x.qty)tot+=x.price*x.qty;});document.getElementById('portVal').textContent='Matched Portfolio: $'+tot.toFixed(2);
const di=parseInt(document.getElementById('dk').value);if(di>=0){let miss=[],cost=0;CORES[di].c.forEach(req=>{const hv=Object.entries(own).filter(([k])=>req.k.toLowerCase().includes(k)||k.includes(req.k.toLowerCase())).reduce((a,[,v])=>a+v,0);const nd=Math.max(0,req.q-hv);if(nd>0){const mt=D.filter(x=>x.name.toLowerCase().includes(req.k.toLowerCase())).sort((a,b)=>a.price-b.price)[0];const est=mt?mt.price*nd:0;cost+=est;miss.push(nd+'x '+req.k+(mt?' (~$'+est.toFixed(2)+')':''));}});document.getElementById('gapOut').innerHTML=miss.length?'<b style="color:#fca5a5">Missing:</b> '+miss.join(', ')+' &bull; <b style="color:#fde047">Finish Cost: $'+cost.toFixed(2)+'</b>':'<b style="color:#4ade80">&#10003; Core Complete!</b>';}
const f=D.filter(x=>(r==='ALL'||(r==='OWN'&&x.qty>0)||(r==='STD'&&['H','I','J'].includes(x.reg))||(r==='ROT'&&['PRE','D','E','F','G'].includes(x.reg))||x.reg===r)&&(t==='ALL'||x.tag===t)&&(x.name.toLowerCase().includes(q)||x.set.toLowerCase().includes(q)||x.num.toLowerCase().includes(q))).sort((a,b)=>s==='name'?a.name.localeCompare(b.name):s==='up'?b.delta-a.delta:s==='dn'?a.delta-b.delta:b.price-a.price);
document.getElementById('cnt').textContent=f.length;document.getElementById('list').innerHTML=f.map(x=>{const cls=x.tag.includes('Hold')?'hold':x.tag.includes('Sell')||x.tag.includes('Dip')?'sell':'play';const dH=x.delta>0?'<div class="up">&#9650; +$'+x.delta.toFixed(2)+'</div>':x.delta<0?'<div class="dn">&#9660; -$'+Math.abs(x.delta).toFixed(2)+'</div>':'';return '<a class="row'+(x.qty?' owned':'')+'" href="'+x.url+'" target="_blank"><img class="card-art" src="'+x.img+'" onerror="this.style.display=\'none\'"><div><div class="title">'+(x.qty?'<span style="color:#4ade80">['+x.qty+'x]</span> ':'')+x.name+(x.num?' <span style="color:#94a3b8;font-size:15px">#'+x.num+'</span>':'')+'</div><div class="sub">'+x.set+' &bull; '+(x.rarity||'Sealed')+' &bull; '+(x.sub||'Standard')+' &bull; Mark <b style="color:#fde047">'+x.reg+'</b></div></div><span class="pill '+cls+'">'+x.tag+'</span><div class="price">$'+(x.qty?(x.price*x.qty):x.price).toFixed(2)+dH+'</div></a>';}).join('');}render();
</script></body></html>
"@ | Set-Content -Path $outFile -Encoding UTF8
$uri = ([System.Uri]$outFile).AbsoluteUri; $b = @("$env:ProgramFiles\BraveSoftware\Brave-Browser\Application\brave.exe","${env:ProgramFiles(x86)}\BraveSoftware\Brave-Browser\Application\brave.exe","$env:LOCALAPPDATA\BraveSoftware\Brave-Browser\Application\brave.exe","$env:ProgramFiles\Google\Chrome\Application\chrome.exe","$env:ProgramFiles\Mozilla Firefox\firefox.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1; if ($b) { Start-Process $b $uri } else { Start-Process $uri }
.Root -match '^[C-Z]:\\
$uri = ([System.Uri]$outFile).AbsoluteUri; $b = @("$env:ProgramFiles\BraveSoftware\Brave-Browser\Application\brave.exe","${env:ProgramFiles(x86)}\BraveSoftware\Brave-Browser\Application\brave.exe","$env:LOCALAPPDATA\BraveSoftware\Brave-Browser\Application\brave.exe","$env:ProgramFiles\Google\Chrome\Application\chrome.exe","$env:ProgramFiles\Mozilla Firefox\firefox.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1; if ($b) { Start-Process $b $uri } else { Start-Process $uri }
 } | ForEach-Object {
    $d = if ($repo = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "_LOCAL_AI_SDK" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($repo -and $PWD.Path -ne $repo) { Set-Location $repo }
if (-not (Test-Path "data")) { New-Item -ItemType Directory -Path "data" | Out-Null }
$hdr = @{ 'User-Agent' = 'PokemarketLocal/4.1' }; $base = @("https:/","tcgcsv.com","tcgplayer","3") -join "/"
$histFile = Join-Path $PWD.Path "data\pokemarket_history.json"
$prev = @{}; if (Test-Path $histFile) { try { (Get-Content $histFile -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $prev[$_.Name] = [double]$_.Value } } catch {} }
Write-Host "Fetching balanced sets across ALL eras (PRE, D, E, F, G, H, I, J)..." -ForegroundColor Yellow
$all = (Invoke-RestMethod "$base/groups" -Headers $hdr).results | Where-Object { -not $_.isSupplemental -and $_.publishedOn } | Sort-Object publishedOn -Descending
$groups = @($all | Where-Object { $_.publishedOn -ge '2026-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2025-01-01' -and $_.publishedOn -lt '2026-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2024-03-01' -and $_.publishedOn -lt '2025-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2023-03-01' -and $_.publishedOn -lt '2024-03-01' } | Select-Object -First 4) +
          @($all | Where-Object { $_.publishedOn -ge '2022-02-01' -and $_.publishedOn -lt '2023-03-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -ge '2021-03-01' -and $_.publishedOn -lt '2022-02-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -ge '2020-02-01' -and $_.publishedOn -lt '2021-03-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -lt '2020-02-01' } | Select-Object -First 6)
$nextHist = @{}; $cards = foreach ($g in $groups) {
  Start-Sleep -Milliseconds 60
  $prods = (Invoke-RestMethod "$base/$($g.groupId)/products" -Headers $hdr).results
  $prices = (Invoke-RestMethod "$base/$($g.groupId)/prices" -Headers $hdr).results
  $pMap = @{}; foreach ($pr in $prices) { $val = if ($pr.marketPrice) { [double]$pr.marketPrice } elseif ($pr.midPrice) { [double]$pr.midPrice } else { 0 }; if ($val -gt 0 -and (-not $pMap.ContainsKey($pr.productId) -or $val -gt $pMap[$pr.productId].p)) { $pMap[$pr.productId] = @{ p = $val; sub = $pr.subTypeName } } }
  $setCards = foreach ($c in $prods) {
    $hit = $pMap[$c.productId]; if (-not $hit -or $hit.p -lt 0.75) { continue }
    $id = "$($c.productId)"; $mp = [math]::Round($hit.p,2); $nextHist[$id] = $mp
    $delta = if ($prev.ContainsKey($id)) { [math]::Round($mp - $prev[$id], 2) } else { 0 }
    $rar = ($c.extendedData | Where-Object name -eq 'Rarity').value; $num = ($c.extendedData | Where-Object name -eq 'Number').value; $reg = ($c.extendedData | Where-Object name -eq 'RegulationMark').value
    if (-not $reg) { $reg = if (-not $rar -and -not $num) { 'SEALED' } elseif ($g.publishedOn -ge '2026-01-01') { 'J' } elseif ($g.publishedOn -ge '2025-01-01') { 'I' } elseif ($g.publishedOn -ge '2024-03-01') { 'H' } elseif ($g.publishedOn -ge '2023-03-01') { 'G' } elseif ($g.publishedOn -ge '2022-02-01') { 'F' } elseif ($g.publishedOn -ge '2021-03-01') { 'E' } elseif ($g.publishedOn -ge '2020-02-01') { 'D' } else { 'PRE' } }
    $leg = if ($reg -eq 'SEALED') { 'Sealed Product' } elseif ($reg -in @('H','I','J')) { 'Standard Legal' } elseif ($reg -in @('D','E','F','G')) { 'Rotated (Expanded)' } else { 'Rotated (Vintage)' }
    $tag = if ($reg -eq 'SEALED' -or $rar -match 'Special Illustration|Hyper|Illustration Rare|Secret|Holo Rare') { 'Collector Hold' } elseif ($reg -eq 'H') { 'Sell Pre-Rotation' } elseif ($leg -eq 'Standard Legal') { 'Standard Playable' } else { 'Post-Rotation Dip' }
    [PSCustomObject]@{ name=$c.name; set=$g.name; num="$num"; rarity="$rar"; sub="$($hit.sub)"; reg=$reg; leg=$leg; tag=$tag; price=$mp; delta=$delta; img=$c.imageUrl; url=$c.url }
  }
  $setCards | Sort-Object price -Descending | Select-Object -First 75
}
$nextHist | ConvertTo-Json -Compress | Set-Content -Path $histFile -Encoding UTF8
$cards = @($cards | Sort-Object price -Descending)
$json = if ($cards.Count -eq 1) { "[$($cards | ConvertTo-Json -Compress)]" } elseif (-not $cards) { "[]" } else { $cards | ConvertTo-Json -Compress }
$outFile = Join-Path $PWD.Path "pokemarket.html"
@"
<!DOCTYPE html><html><head><meta charset="utf-8"><title>Pokémarket™ v4</title><link rel="icon" href="pokeball.ico"><style>
body{margin:0;padding:22px;font-family:'Segoe UI',sans-serif;font-size:17px;color:#fff;background:#070b14 url('pika_sir_bg.png') center/cover fixed;min-height:100vh}
.sir-frame{max-width:1420px;margin:auto;border:3px solid #facc15;border-radius:22px;background:rgba(6,10,20,.92);backdrop-filter:blur(14px);box-shadow:0 12px 48px rgba(0,0,0,.9);padding:22px}
.bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;background:rgba(15,23,42,.96);border:1px solid rgba(250,204,21,.45);border-radius:14px;padding:13px 16px;margin-bottom:12px}
.chip{padding:5px 11px;border-radius:8px;font-weight:800;cursor:pointer;font-size:14px}.chip.ok{background:#14532d;color:#bbf7d0;border:1px solid #4ade80}.chip.rot{background:#451a1a;color:#fca5a5;border:1px solid #f87171}.chip.sea{background:#1e3a8a;color:#bfdbfe;border:1px solid #60a5fa}
h1{margin:0 auto 0 0;font-size:27px;font-weight:900;color:#fde047}input,select,button{background:#0f172a;color:#fff;font-size:15px;font-weight:700;border:2px solid #facc15;padding:10px 13px;border-radius:10px;outline:none}
button{cursor:pointer;background:#713f12;color:#fef08a}.row{display:flex;align-items:center;gap:16px;background:rgba(12,18,34,.95);border:1px solid rgba(255,255,255,.18);border-radius:14px;padding:13px 18px;margin-bottom:10px;text-decoration:none;color:inherit}.row.owned{border:2px solid #4ade80;background:rgba(20,83,45,.32)}
.card-art{width:58px;height:80px;object-fit:cover;border-radius:8px;border:2px solid rgba(250,204,21,.6);flex-shrink:0}.title{font-weight:800;font-size:19px;color:#fff}.sub{font-size:14px;color:#cbd5e1}
.pill{font-size:12px;font-weight:800;padding:5px 11px;border-radius:999px;text-transform:uppercase}.hold{background:#713f12;color:#fef08a;border:1px solid #facc15}.sell{background:#7f1d1d;color:#fecaca;border:1px solid #f87171}.play{background:#14532d;color:#bbf7d0;border:1px solid #4ade80}
.price{margin-left:auto;text-align:right;font-weight:800;font-size:22px;color:#fde047}.up{color:#4ade80;font-size:13px}.dn{color:#f87171;font-size:13px}
</style></head><body><div class="sir-frame">
<div class="bar"><b style="color:#fde047">2026 ERAS:</b><span class="chip rot" onclick="setReg('PRE')">Pre-Letter</span><span class="chip rot" onclick="setReg('D')">D</span><span class="chip rot" onclick="setReg('E')">E</span><span class="chip rot" onclick="setReg('F')">F</span><span class="chip rot" onclick="setReg('G')">G</span><span class="chip ok" onclick="setReg('H')">H</span><span class="chip ok" onclick="setReg('I')">I</span><span class="chip ok" onclick="setReg('J')">J</span><span class="chip sea" onclick="setReg('SEALED')">Sealed</span><span style="margin-left:auto;font-weight:800;color:#4ade80" id="portVal">Portfolio: $0.00</span></div>
<div class="bar"><h1>&#9733; POKÉMARKET&trade; (<span id="cnt">0</span>)</h1><input id="q" placeholder="Search card, #, set..." oninput="render()">
<select id="reg" onchange="render()"><option value="ALL">All Eras</option><option value="OWN">Owned Only</option><option value="STD">Standard (H/I/J)</option><option value="ROT">Rotated (Pre-G)</option><option value="J">J Mark</option><option value="I">I Mark</option><option value="H">H Mark</option><option value="G">G Mark</option><option value="F">F Mark</option><option value="E">E Mark</option><option value="D">D Mark</option><option value="PRE">Pre-Letter</option><option value="SEALED">Sealed</option></select>
<select id="tag" onchange="render()"><option value="ALL">All Signals</option><option value="Collector Hold">Collector Hold</option><option value="Sell Pre-Rotation">Sell Pre-Rotation</option><option value="Standard Playable">Standard Playable</option><option value="Post-Rotation Dip">Post-Rotation Dip</option></select>
<select id="srt" onchange="render()"><option value="price">Highest $</option><option value="up">Biggest Gain +$</option><option value="dn">Biggest Drop -$</option><option value="name">Name A-Z</option></select>
<input type="file" id="csvIn" accept=".csv,.txt" style="display:none" onchange="loadCsv(this)"><button onclick="document.getElementById('csvIn').click()">Import CSV</button></div>
<div class="bar"><b style="color:#fde047">INVENTORY:</b><input id="own" style="flex:1;min-width:260px" placeholder="Paste cards with qty (4x Dragapult ex, 2x Pikachu ex) or Import CSV..." oninput="saveOwn()"></div>
<div class="bar"><b style="color:#fde047">DECK GAP CALCULATOR:</b><select id="dk" onchange="render()"><option value="-1">Select Limitless Meta Archetype...</option><option value="0">1. Dragapult ex (33.0%)</option><option value="1">2. Basic Box (11.8%)</option><option value="2">3. Slowking (7.4%)</option><option value="3">4. N's Zoroark ex (7.2%)</option><option value="4">5. Mega Excadrill ex (6.3%)</option></select><span id="gapOut" style="font-size:15px;color:#cbd5e1">Pick a meta deck to see missing cards &amp; cost.</span></div>
<div id="list"></div></div><script>
const D=$json,CORES=[
  {c:[{q:4,k:'Dragapult ex'},{q:4,k:'Drakloak'},{q:2,k:'Budew'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Buddy-Buddy Poffin'},{q:4,k:'Iono'},{q:2,k:'Night Stretcher'}]},
  {c:[{q:2,k:'Terapagos ex'},{q:2,k:'Pikachu ex'},{q:2,k:'Teal Mask Ogerpon ex'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Nest Ball'},{q:2,k:'Night Stretcher'}]},
  {c:[{q:4,k:'Slowking'},{q:2,k:'Kyurem'},{q:2,k:'Budew'},{q:4,k:'Buddy-Buddy Poffin'},{q:3,k:'Night Stretcher'}]},
  {c:[{q:4,k:'N\'s Zoroark ex'},{q:4,k:'N\'s Zorua'},{q:2,k:'N\'s Reshiram'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Buddy-Buddy Poffin'}]},
  {c:[{q:3,k:'Mega Excadrill ex'},{q:4,k:'Drilbur'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Nest Ball'},{q:3,k:'Boss\'s Orders'}]}
];document.getElementById('own').value=localStorage.getItem('pm_own')||'';
function setReg(v){document.getElementById('reg').value=v;render();}function saveOwn(){localStorage.setItem('pm_own',document.getElementById('own').value);render();}
function parseOwn(){const m={};document.getElementById('own').value.split(/[\n,]+/).forEach(s=>{const x=s.trim().match(/^(?:(\d+)\s*x?\s+)?(.+)$/i);if(x&&x[2]){const k=x[2].toLowerCase().trim();m[k]=(m[k]||0)+(parseInt(x[1])||1);}});return m;}
function loadCsv(el){const f=el.files[0];if(!f)return;const r=new FileReader();r.onload=e=>{const o=[];e.target.result.split(/\r?\n/).slice(1).forEach(l=>{const p=l.split(',').map(x=>x.replace(/"/g,'').trim());if(!p[0])return;if(/^\d+$/.test(p[0])&&p[1])o.push(p[0]+'x '+p[1]);else if(p[1]&&/^\d+$/.test(p[1]))o.push(p[1]+'x '+p[0]);else o.push(p[0]);});document.getElementById('own').value=o.join(', ');saveOwn();};r.readAsText(f);}
function render(){const q=document.getElementById('q').value.toLowerCase(),r=document.getElementById('reg').value,t=document.getElementById('tag').value,s=document.getElementById('srt').value,own=parseOwn(),ks=Object.keys(own);let tot=0;
D.forEach(x=>{const h=ks.find(k=>x.name.toLowerCase().includes(k));x.qty=h?own[h]:0;if(x.qty)tot+=x.price*x.qty;});document.getElementById('portVal').textContent='Matched Portfolio: $'+tot.toFixed(2);
const di=parseInt(document.getElementById('dk').value);if(di>=0){let miss=[],cost=0;CORES[di].c.forEach(req=>{const hv=Object.entries(own).filter(([k])=>req.k.toLowerCase().includes(k)||k.includes(req.k.toLowerCase())).reduce((a,[,v])=>a+v,0);const nd=Math.max(0,req.q-hv);if(nd>0){const mt=D.filter(x=>x.name.toLowerCase().includes(req.k.toLowerCase())).sort((a,b)=>a.price-b.price)[0];const est=mt?mt.price*nd:0;cost+=est;miss.push(nd+'x '+req.k+(mt?' (~$'+est.toFixed(2)+')':''));}});document.getElementById('gapOut').innerHTML=miss.length?'<b style="color:#fca5a5">Missing:</b> '+miss.join(', ')+' &bull; <b style="color:#fde047">Finish Cost: $'+cost.toFixed(2)+'</b>':'<b style="color:#4ade80">&#10003; Core Complete!</b>';}
const f=D.filter(x=>(r==='ALL'||(r==='OWN'&&x.qty>0)||(r==='STD'&&['H','I','J'].includes(x.reg))||(r==='ROT'&&['PRE','D','E','F','G'].includes(x.reg))||x.reg===r)&&(t==='ALL'||x.tag===t)&&(x.name.toLowerCase().includes(q)||x.set.toLowerCase().includes(q)||x.num.toLowerCase().includes(q))).sort((a,b)=>s==='name'?a.name.localeCompare(b.name):s==='up'?b.delta-a.delta:s==='dn'?a.delta-b.delta:b.price-a.price);
document.getElementById('cnt').textContent=f.length;document.getElementById('list').innerHTML=f.map(x=>{const cls=x.tag.includes('Hold')?'hold':x.tag.includes('Sell')||x.tag.includes('Dip')?'sell':'play';const dH=x.delta>0?'<div class="up">&#9650; +$'+x.delta.toFixed(2)+'</div>':x.delta<0?'<div class="dn">&#9660; -$'+Math.abs(x.delta).toFixed(2)+'</div>':'';return '<a class="row'+(x.qty?' owned':'')+'" href="'+x.url+'" target="_blank"><img class="card-art" src="'+x.img+'" onerror="this.style.display=\'none\'"><div><div class="title">'+(x.qty?'<span style="color:#4ade80">['+x.qty+'x]</span> ':'')+x.name+(x.num?' <span style="color:#94a3b8;font-size:15px">#'+x.num+'</span>':'')+'</div><div class="sub">'+x.set+' &bull; '+(x.rarity||'Sealed')+' &bull; '+(x.sub||'Standard')+' &bull; Mark <b style="color:#fde047">'+x.reg+'</b></div></div><span class="pill '+cls+'">'+x.tag+'</span><div class="price">$'+(x.qty?(x.price*x.qty):x.price).toFixed(2)+dH+'</div></a>';}).join('');}render();
</script></body></html>
"@ | Set-Content -Path $outFile -Encoding UTF8
$uri = ([System.Uri]$outFile).AbsoluteUri; $b = @("$env:ProgramFiles\BraveSoftware\Brave-Browser\Application\brave.exe","${env:ProgramFiles(x86)}\BraveSoftware\Brave-Browser\Application\brave.exe","$env:LOCALAPPDATA\BraveSoftware\Brave-Browser\Application\brave.exe","$env:ProgramFiles\Google\Chrome\Application\chrome.exe","$env:ProgramFiles\Mozilla Firefox\firefox.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1; if ($b) { Start-Process $b $uri } else { Start-Process $uri }
.Name -eq 'C') { "$env:USERPROFILE\brave-extensions\pokemarket_ext" } else { "$($repo = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "_LOCAL_AI_SDK" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($repo -and $PWD.Path -ne $repo) { Set-Location $repo }
if (-not (Test-Path "data")) { New-Item -ItemType Directory -Path "data" | Out-Null }
$hdr = @{ 'User-Agent' = 'PokemarketLocal/4.1' }; $base = @("https:/","tcgcsv.com","tcgplayer","3") -join "/"
$histFile = Join-Path $PWD.Path "data\pokemarket_history.json"
$prev = @{}; if (Test-Path $histFile) { try { (Get-Content $histFile -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $prev[$_.Name] = [double]$_.Value } } catch {} }
Write-Host "Fetching balanced sets across ALL eras (PRE, D, E, F, G, H, I, J)..." -ForegroundColor Yellow
$all = (Invoke-RestMethod "$base/groups" -Headers $hdr).results | Where-Object { -not $_.isSupplemental -and $_.publishedOn } | Sort-Object publishedOn -Descending
$groups = @($all | Where-Object { $_.publishedOn -ge '2026-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2025-01-01' -and $_.publishedOn -lt '2026-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2024-03-01' -and $_.publishedOn -lt '2025-01-01' } | Select-Object -First 5) +
          @($all | Where-Object { $_.publishedOn -ge '2023-03-01' -and $_.publishedOn -lt '2024-03-01' } | Select-Object -First 4) +
          @($all | Where-Object { $_.publishedOn -ge '2022-02-01' -and $_.publishedOn -lt '2023-03-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -ge '2021-03-01' -and $_.publishedOn -lt '2022-02-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -ge '2020-02-01' -and $_.publishedOn -lt '2021-03-01' } | Select-Object -First 3) +
          @($all | Where-Object { $_.publishedOn -lt '2020-02-01' } | Select-Object -First 6)
$nextHist = @{}; $cards = foreach ($g in $groups) {
  Start-Sleep -Milliseconds 60
  $prods = (Invoke-RestMethod "$base/$($g.groupId)/products" -Headers $hdr).results
  $prices = (Invoke-RestMethod "$base/$($g.groupId)/prices" -Headers $hdr).results
  $pMap = @{}; foreach ($pr in $prices) { $val = if ($pr.marketPrice) { [double]$pr.marketPrice } elseif ($pr.midPrice) { [double]$pr.midPrice } else { 0 }; if ($val -gt 0 -and (-not $pMap.ContainsKey($pr.productId) -or $val -gt $pMap[$pr.productId].p)) { $pMap[$pr.productId] = @{ p = $val; sub = $pr.subTypeName } } }
  $setCards = foreach ($c in $prods) {
    $hit = $pMap[$c.productId]; if (-not $hit -or $hit.p -lt 0.75) { continue }
    $id = "$($c.productId)"; $mp = [math]::Round($hit.p,2); $nextHist[$id] = $mp
    $delta = if ($prev.ContainsKey($id)) { [math]::Round($mp - $prev[$id], 2) } else { 0 }
    $rar = ($c.extendedData | Where-Object name -eq 'Rarity').value; $num = ($c.extendedData | Where-Object name -eq 'Number').value; $reg = ($c.extendedData | Where-Object name -eq 'RegulationMark').value
    if (-not $reg) { $reg = if (-not $rar -and -not $num) { 'SEALED' } elseif ($g.publishedOn -ge '2026-01-01') { 'J' } elseif ($g.publishedOn -ge '2025-01-01') { 'I' } elseif ($g.publishedOn -ge '2024-03-01') { 'H' } elseif ($g.publishedOn -ge '2023-03-01') { 'G' } elseif ($g.publishedOn -ge '2022-02-01') { 'F' } elseif ($g.publishedOn -ge '2021-03-01') { 'E' } elseif ($g.publishedOn -ge '2020-02-01') { 'D' } else { 'PRE' } }
    $leg = if ($reg -eq 'SEALED') { 'Sealed Product' } elseif ($reg -in @('H','I','J')) { 'Standard Legal' } elseif ($reg -in @('D','E','F','G')) { 'Rotated (Expanded)' } else { 'Rotated (Vintage)' }
    $tag = if ($reg -eq 'SEALED' -or $rar -match 'Special Illustration|Hyper|Illustration Rare|Secret|Holo Rare') { 'Collector Hold' } elseif ($reg -eq 'H') { 'Sell Pre-Rotation' } elseif ($leg -eq 'Standard Legal') { 'Standard Playable' } else { 'Post-Rotation Dip' }
    [PSCustomObject]@{ name=$c.name; set=$g.name; num="$num"; rarity="$rar"; sub="$($hit.sub)"; reg=$reg; leg=$leg; tag=$tag; price=$mp; delta=$delta; img=$c.imageUrl; url=$c.url }
  }
  $setCards | Sort-Object price -Descending | Select-Object -First 75
}
$nextHist | ConvertTo-Json -Compress | Set-Content -Path $histFile -Encoding UTF8
$cards = @($cards | Sort-Object price -Descending)
$json = if ($cards.Count -eq 1) { "[$($cards | ConvertTo-Json -Compress)]" } elseif (-not $cards) { "[]" } else { $cards | ConvertTo-Json -Compress }
$outFile = Join-Path $PWD.Path "pokemarket.html"
@"
<!DOCTYPE html><html><head><meta charset="utf-8"><title>Pokémarket™ v4</title><link rel="icon" href="pokeball.ico"><style>
body{margin:0;padding:22px;font-family:'Segoe UI',sans-serif;font-size:17px;color:#fff;background:#070b14 url('pika_sir_bg.png') center/cover fixed;min-height:100vh}
.sir-frame{max-width:1420px;margin:auto;border:3px solid #facc15;border-radius:22px;background:rgba(6,10,20,.92);backdrop-filter:blur(14px);box-shadow:0 12px 48px rgba(0,0,0,.9);padding:22px}
.bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;background:rgba(15,23,42,.96);border:1px solid rgba(250,204,21,.45);border-radius:14px;padding:13px 16px;margin-bottom:12px}
.chip{padding:5px 11px;border-radius:8px;font-weight:800;cursor:pointer;font-size:14px}.chip.ok{background:#14532d;color:#bbf7d0;border:1px solid #4ade80}.chip.rot{background:#451a1a;color:#fca5a5;border:1px solid #f87171}.chip.sea{background:#1e3a8a;color:#bfdbfe;border:1px solid #60a5fa}
h1{margin:0 auto 0 0;font-size:27px;font-weight:900;color:#fde047}input,select,button{background:#0f172a;color:#fff;font-size:15px;font-weight:700;border:2px solid #facc15;padding:10px 13px;border-radius:10px;outline:none}
button{cursor:pointer;background:#713f12;color:#fef08a}.row{display:flex;align-items:center;gap:16px;background:rgba(12,18,34,.95);border:1px solid rgba(255,255,255,.18);border-radius:14px;padding:13px 18px;margin-bottom:10px;text-decoration:none;color:inherit}.row.owned{border:2px solid #4ade80;background:rgba(20,83,45,.32)}
.card-art{width:58px;height:80px;object-fit:cover;border-radius:8px;border:2px solid rgba(250,204,21,.6);flex-shrink:0}.title{font-weight:800;font-size:19px;color:#fff}.sub{font-size:14px;color:#cbd5e1}
.pill{font-size:12px;font-weight:800;padding:5px 11px;border-radius:999px;text-transform:uppercase}.hold{background:#713f12;color:#fef08a;border:1px solid #facc15}.sell{background:#7f1d1d;color:#fecaca;border:1px solid #f87171}.play{background:#14532d;color:#bbf7d0;border:1px solid #4ade80}
.price{margin-left:auto;text-align:right;font-weight:800;font-size:22px;color:#fde047}.up{color:#4ade80;font-size:13px}.dn{color:#f87171;font-size:13px}
</style></head><body><div class="sir-frame">
<div class="bar"><b style="color:#fde047">2026 ERAS:</b><span class="chip rot" onclick="setReg('PRE')">Pre-Letter</span><span class="chip rot" onclick="setReg('D')">D</span><span class="chip rot" onclick="setReg('E')">E</span><span class="chip rot" onclick="setReg('F')">F</span><span class="chip rot" onclick="setReg('G')">G</span><span class="chip ok" onclick="setReg('H')">H</span><span class="chip ok" onclick="setReg('I')">I</span><span class="chip ok" onclick="setReg('J')">J</span><span class="chip sea" onclick="setReg('SEALED')">Sealed</span><span style="margin-left:auto;font-weight:800;color:#4ade80" id="portVal">Portfolio: $0.00</span></div>
<div class="bar"><h1>&#9733; POKÉMARKET&trade; (<span id="cnt">0</span>)</h1><input id="q" placeholder="Search card, #, set..." oninput="render()">
<select id="reg" onchange="render()"><option value="ALL">All Eras</option><option value="OWN">Owned Only</option><option value="STD">Standard (H/I/J)</option><option value="ROT">Rotated (Pre-G)</option><option value="J">J Mark</option><option value="I">I Mark</option><option value="H">H Mark</option><option value="G">G Mark</option><option value="F">F Mark</option><option value="E">E Mark</option><option value="D">D Mark</option><option value="PRE">Pre-Letter</option><option value="SEALED">Sealed</option></select>
<select id="tag" onchange="render()"><option value="ALL">All Signals</option><option value="Collector Hold">Collector Hold</option><option value="Sell Pre-Rotation">Sell Pre-Rotation</option><option value="Standard Playable">Standard Playable</option><option value="Post-Rotation Dip">Post-Rotation Dip</option></select>
<select id="srt" onchange="render()"><option value="price">Highest $</option><option value="up">Biggest Gain +$</option><option value="dn">Biggest Drop -$</option><option value="name">Name A-Z</option></select>
<input type="file" id="csvIn" accept=".csv,.txt" style="display:none" onchange="loadCsv(this)"><button onclick="document.getElementById('csvIn').click()">Import CSV</button></div>
<div class="bar"><b style="color:#fde047">INVENTORY:</b><input id="own" style="flex:1;min-width:260px" placeholder="Paste cards with qty (4x Dragapult ex, 2x Pikachu ex) or Import CSV..." oninput="saveOwn()"></div>
<div class="bar"><b style="color:#fde047">DECK GAP CALCULATOR:</b><select id="dk" onchange="render()"><option value="-1">Select Limitless Meta Archetype...</option><option value="0">1. Dragapult ex (33.0%)</option><option value="1">2. Basic Box (11.8%)</option><option value="2">3. Slowking (7.4%)</option><option value="3">4. N's Zoroark ex (7.2%)</option><option value="4">5. Mega Excadrill ex (6.3%)</option></select><span id="gapOut" style="font-size:15px;color:#cbd5e1">Pick a meta deck to see missing cards &amp; cost.</span></div>
<div id="list"></div></div><script>
const D=$json,CORES=[
  {c:[{q:4,k:'Dragapult ex'},{q:4,k:'Drakloak'},{q:2,k:'Budew'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Buddy-Buddy Poffin'},{q:4,k:'Iono'},{q:2,k:'Night Stretcher'}]},
  {c:[{q:2,k:'Terapagos ex'},{q:2,k:'Pikachu ex'},{q:2,k:'Teal Mask Ogerpon ex'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Nest Ball'},{q:2,k:'Night Stretcher'}]},
  {c:[{q:4,k:'Slowking'},{q:2,k:'Kyurem'},{q:2,k:'Budew'},{q:4,k:'Buddy-Buddy Poffin'},{q:3,k:'Night Stretcher'}]},
  {c:[{q:4,k:'N\'s Zoroark ex'},{q:4,k:'N\'s Zorua'},{q:2,k:'N\'s Reshiram'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Buddy-Buddy Poffin'}]},
  {c:[{q:3,k:'Mega Excadrill ex'},{q:4,k:'Drilbur'},{q:1,k:'Fezandipiti ex'},{q:4,k:'Nest Ball'},{q:3,k:'Boss\'s Orders'}]}
];document.getElementById('own').value=localStorage.getItem('pm_own')||'';
function setReg(v){document.getElementById('reg').value=v;render();}function saveOwn(){localStorage.setItem('pm_own',document.getElementById('own').value);render();}
function parseOwn(){const m={};document.getElementById('own').value.split(/[\n,]+/).forEach(s=>{const x=s.trim().match(/^(?:(\d+)\s*x?\s+)?(.+)$/i);if(x&&x[2]){const k=x[2].toLowerCase().trim();m[k]=(m[k]||0)+(parseInt(x[1])||1);}});return m;}
function loadCsv(el){const f=el.files[0];if(!f)return;const r=new FileReader();r.onload=e=>{const o=[];e.target.result.split(/\r?\n/).slice(1).forEach(l=>{const p=l.split(',').map(x=>x.replace(/"/g,'').trim());if(!p[0])return;if(/^\d+$/.test(p[0])&&p[1])o.push(p[0]+'x '+p[1]);else if(p[1]&&/^\d+$/.test(p[1]))o.push(p[1]+'x '+p[0]);else o.push(p[0]);});document.getElementById('own').value=o.join(', ');saveOwn();};r.readAsText(f);}
function render(){const q=document.getElementById('q').value.toLowerCase(),r=document.getElementById('reg').value,t=document.getElementById('tag').value,s=document.getElementById('srt').value,own=parseOwn(),ks=Object.keys(own);let tot=0;
D.forEach(x=>{const h=ks.find(k=>x.name.toLowerCase().includes(k));x.qty=h?own[h]:0;if(x.qty)tot+=x.price*x.qty;});document.getElementById('portVal').textContent='Matched Portfolio: $'+tot.toFixed(2);
const di=parseInt(document.getElementById('dk').value);if(di>=0){let miss=[],cost=0;CORES[di].c.forEach(req=>{const hv=Object.entries(own).filter(([k])=>req.k.toLowerCase().includes(k)||k.includes(req.k.toLowerCase())).reduce((a,[,v])=>a+v,0);const nd=Math.max(0,req.q-hv);if(nd>0){const mt=D.filter(x=>x.name.toLowerCase().includes(req.k.toLowerCase())).sort((a,b)=>a.price-b.price)[0];const est=mt?mt.price*nd:0;cost+=est;miss.push(nd+'x '+req.k+(mt?' (~$'+est.toFixed(2)+')':''));}});document.getElementById('gapOut').innerHTML=miss.length?'<b style="color:#fca5a5">Missing:</b> '+miss.join(', ')+' &bull; <b style="color:#fde047">Finish Cost: $'+cost.toFixed(2)+'</b>':'<b style="color:#4ade80">&#10003; Core Complete!</b>';}
const f=D.filter(x=>(r==='ALL'||(r==='OWN'&&x.qty>0)||(r==='STD'&&['H','I','J'].includes(x.reg))||(r==='ROT'&&['PRE','D','E','F','G'].includes(x.reg))||x.reg===r)&&(t==='ALL'||x.tag===t)&&(x.name.toLowerCase().includes(q)||x.set.toLowerCase().includes(q)||x.num.toLowerCase().includes(q))).sort((a,b)=>s==='name'?a.name.localeCompare(b.name):s==='up'?b.delta-a.delta:s==='dn'?a.delta-b.delta:b.price-a.price);
document.getElementById('cnt').textContent=f.length;document.getElementById('list').innerHTML=f.map(x=>{const cls=x.tag.includes('Hold')?'hold':x.tag.includes('Sell')||x.tag.includes('Dip')?'sell':'play';const dH=x.delta>0?'<div class="up">&#9650; +$'+x.delta.toFixed(2)+'</div>':x.delta<0?'<div class="dn">&#9660; -$'+Math.abs(x.delta).toFixed(2)+'</div>':'';return '<a class="row'+(x.qty?' owned':'')+'" href="'+x.url+'" target="_blank"><img class="card-art" src="'+x.img+'" onerror="this.style.display=\'none\'"><div><div class="title">'+(x.qty?'<span style="color:#4ade80">['+x.qty+'x]</span> ':'')+x.name+(x.num?' <span style="color:#94a3b8;font-size:15px">#'+x.num+'</span>':'')+'</div><div class="sub">'+x.set+' &bull; '+(x.rarity||'Sealed')+' &bull; '+(x.sub||'Standard')+' &bull; Mark <b style="color:#fde047">'+x.reg+'</b></div></div><span class="pill '+cls+'">'+x.tag+'</span><div class="price">$'+(x.qty?(x.price*x.qty):x.price).toFixed(2)+dH+'</div></a>';}).join('');}render();
</script></body></html>
"@ | Set-Content -Path $outFile -Encoding UTF8
$uri = ([System.Uri]$outFile).AbsoluteUri; $b = @("$env:ProgramFiles\BraveSoftware\Brave-Browser\Application\brave.exe","${env:ProgramFiles(x86)}\BraveSoftware\Brave-Browser\Application\brave.exe","$env:LOCALAPPDATA\BraveSoftware\Brave-Browser\Application\brave.exe","$env:ProgramFiles\Google\Chrome\Application\chrome.exe","$env:ProgramFiles\Mozilla Firefox\firefox.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1; if ($b) { Start-Process $b $uri } else { Start-Process $uri }
.Root)brave-extensions\pokemarket_ext" }
    if (Test-Path $d) { Copy-Item $outFile "$d\pokemarket.html" -Force -ErrorAction SilentlyContinue }
}
$uri = ([System.Uri]$outFile).AbsoluteUri; $b = @("$env:ProgramFiles\BraveSoftware\Brave-Browser\Application\brave.exe","${env:ProgramFiles(x86)}\BraveSoftware\Brave-Browser\Application\brave.exe","$env:LOCALAPPDATA\BraveSoftware\Brave-Browser\Application\brave.exe","$env:ProgramFiles\Google\Chrome\Application\chrome.exe","$env:ProgramFiles\Mozilla Firefox\firefox.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1; if ($b) { Start-Process $b $uri } else { Start-Process $uri }
