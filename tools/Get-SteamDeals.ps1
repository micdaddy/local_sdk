$repo = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "_LOCAL_AI_SDK" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($repo -and $PWD.Path -ne $repo) { Set-Location $repo }
$base = "https://store." + "steampowered" + ".com"; $cdn = "https://shared.fastly." + "steamstatic" + ".com/store_item_assets/steam/apps"
$deals = [System.Collections.Generic.List[object]]::new()

for ($start = 0; $start -lt 800; $start += 100) {
    Write-Host "Scanning deals $($start + 1)..$($start + 100)..." -ForegroundColor DarkCyan
    $r = Invoke-RestMethod "$base/search/results/?query&start=$start&count=100&specials=1&category1=998&cc=us&l=english&infinite=1"
    foreach ($row in ($r.results_html -split '<a\s+href=')) {
        if ($row -match 'data-ds-appid="(\d+)"' -and $row -match 'discount_pct">-(\d+)%') {
            $d = [int]$matches[1]; if ($d -lt 50) { continue }
            $id = if ($row -match 'data-ds-appid="(\d+)"') { $matches[1] } else { continue }
            $title = if ($row -match 'class="title">(.*?)</span>') { $matches[1] -replace '<.*?>','' } else { "App $id" }
            $orig = if ($row -match 'discount_original_price">\$([\d\.]+)') { [double]$matches[1] } else { 0 }
            $sale = if ($row -match 'discount_final_price">\$([\d\.]+)') { [double]$matches[1] } else { 0 }
            $rev = if ($row -match 'search_review_summary\s+(positive|mixed|negative)') { $matches[1] } else { 'none' }
            $tier = if ($rev -eq 'positive' -and $orig -ge 24.99) { 'top' } elseif ($rev -eq 'positive') { 'indie' } else { 'other' }
            $deals.Add([PSCustomObject]@{ id=$id; name=$title; disc=$d; orig=$orig; sale=$sale; tier=$tier; img="$cdn/$id/header.jpg"; url="$base/app/$id/" })
        }
    }
}
$arr = @($deals | Group-Object id | ForEach-Object { $_.Group[0] } | Sort-Object disc -Descending)
$json = if ($arr.Count -eq 1) { "[$($arr | ConvertTo-Json -Compress)]" } elseif (-not $arr) { "[]" } else { $arr | ConvertTo-Json -Compress }
$outFile = Join-Path $PWD.Path "steam_deals.html"
@"
<!DOCTYPE html><html><head><meta charset="utf-8"><title>Steam Deals ★ SIR</title><link rel="icon" href="pokeball.ico"><style>
html,body{margin:0;padding:0;min-height:100vh;font-family:'Trebuchet MS',sans-serif;color:#fff;background:#0d1a14 url('sir_bg.png') center/cover no-repeat fixed}
body{box-sizing:border-box;border:12px solid;border-image:linear-gradient(135deg,#e2e8f0,#f6d365,#94a3b8,#fde68a,#cbd5e1) 1;box-shadow:inset 0 0 40px #ffffff55}
.wrap{max-width:1060px;margin:0 auto;padding:18px 24px 36px}
.sir-top,.bar,.ftr{display:flex;gap:8px;align-items:center;padding:10px 14px;border-radius:10px;background:#0b141a88;backdrop-filter:blur(5px);border:1px solid #f6d36588;margin-bottom:10px;flex-wrap:wrap}
.sir-top,.ftr{justify-content:space-between} .tag{background:linear-gradient(90deg,#f6d365,#fda085);color:#111;font-weight:900;padding:3px 10px;border-radius:4px;font-size:12px}
.hp{color:#ff6b6b;font-weight:900;font-size:18px} h1{margin:0 auto 0 0;color:#ffe57f;font-size:18px} input,select{background:#162633cc;color:#fff;border:1px solid #f6d36588;padding:7px;border-radius:6px}
.list{display:flex;flex-direction:column;gap:8px}
.row{display:flex;align-items:center;background:#0d182199;backdrop-filter:blur(4px);border:1px solid #ffffff28;border-radius:8px;overflow:hidden;text-decoration:none;color:inherit;transition:.15s}.row:hover{background:#1b3244cc;border-color:#f6d365}
.row img{width:184px;height:69px;object-fit:cover}.title{flex:1;padding:0 15px;font-size:15px;font-weight:bold;text-shadow:0 1px 4px #000}
.badge{background:linear-gradient(135deg,#4c6b22ee,#7cb342ee);color:#eaff8f;font-weight:bold;font-size:18px;padding:10px 14px}
.prices{background:#00000077;padding:6px 14px;text-align:right;min-width:78px}.orig{text-decoration:line-through;color:#b0bec5;font-size:11px}.sale{color:#beee11;font-size:15px;font-weight:bold}
</style></head><body><div class="wrap"><div class="sir-top"><span class="tag">SPECIAL ILLUSTRATION RARE</span><span style="font-weight:900;font-size:17px">STEAM DEALS ex</span><span class="hp">HP 340 ⚡</span></div>
<div class="bar"><h1>50%+ DEALS (<span id="cnt">0</span>)</h1><input id="q" placeholder="Filter titles..." oninput="render()">
<select id="tier" onchange="render()"><option value="good" selected>All Quality (Positive Reviews)</option><option value="top">Top Titles ($25+ Base, Positive)</option><option value="indie">Indie & Budget Gems (Positive)</option><option value="all">Include Mixed/Unrated</option></select>
<select id="min" onchange="render()"><option value="50" selected>50%+ Off</option><option value="70">70%+ Off</option><option value="80">80%+ Off</option><option value="90">90%+ Off</option></select>
<select id="s" onchange="render()"><option value="disc">Highest Discount %</option><option value="sale">Lowest Price</option><option value="name">Name A-Z</option></select>
</div><div id="list" class="list"></div><div class="ftr" style="margin-top:12px"><span>Illus. Poké-Forest</span><span>251/198 ★★★ SIR • Steam Vault</span></div></div><script>
const D=$json; function render(){const q=document.getElementById('q').value.toLowerCase(),t=document.getElementById('tier').value,m=+document.getElementById('min').value,s=document.getElementById('s').value;
const f=D.filter(x=>x.disc>=m && x.name.toLowerCase().includes(q) && (t==='all'||(t==='good'&&x.tier!=='other')||x.tier===t)).sort((a,b)=>s==='name'?a.name.localeCompare(b.name):s==='sale'?a.sale-b.sale:b.disc-a.disc);
document.getElementById('cnt').textContent=f.length;
document.getElementById('list').innerHTML=f.map(x=>'<a class="row" href="'+x.url+'" target="_blank"><img src="'+x.img+'" onerror="this.onerror=null;this.src=\'$cdn/'+x.id+'/capsule_184x69.jpg\'"><div class="title">'+x.name+'</div><div class="badge">-'+x.disc+'%</div><div class="prices"><div class="orig">$'+x.orig.toFixed(2)+'</div><div class="sale">$'+x.sale.toFixed(2)+'</div></div></a>').join('');}
render();</script></body></html>
"@ | Set-Content -Path $outFile -Encoding UTF8; $brave = @("$env:ProgramFiles\BraveSoftware\Brave-Browser\Application\brave.exe","${env:ProgramFiles(x86)}\BraveSoftware\Brave-Browser\Application\brave.exe","$env:LOCALAPPDATA\BraveSoftware\Brave-Browser\Application\brave.exe") | Where-Object { Test-Path $repo = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "_LOCAL_AI_SDK" } | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($repo -and $PWD.Path -ne $repo) { Set-Location $repo }
$base = "https://store." + "steampowered" + ".com"; $cdn = "https://shared.fastly." + "steamstatic" + ".com/store_item_assets/steam/apps"
$deals = [System.Collections.Generic.List[object]]::new()

for ($start = 0; $start -lt 800; $start += 100) {
    Write-Host "Scanning deals $($start + 1)..$($start + 100)..." -ForegroundColor DarkCyan
    $r = Invoke-RestMethod "$base/search/results/?query&start=$start&count=100&specials=1&category1=998&cc=us&l=english&infinite=1"
    foreach ($row in ($r.results_html -split '<a\s+href=')) {
        if ($row -match 'data-ds-appid="(\d+)"' -and $row -match 'discount_pct">-(\d+)%') {
            $d = [int]$matches[1]; if ($d -lt 50) { continue }
            $id = if ($row -match 'data-ds-appid="(\d+)"') { $matches[1] } else { continue }
            $title = if ($row -match 'class="title">(.*?)</span>') { $matches[1] -replace '<.*?>','' } else { "App $id" }
            $orig = if ($row -match 'discount_original_price">\$([\d\.]+)') { [double]$matches[1] } else { 0 }
            $sale = if ($row -match 'discount_final_price">\$([\d\.]+)') { [double]$matches[1] } else { 0 }
            $rev = if ($row -match 'search_review_summary\s+(positive|mixed|negative)') { $matches[1] } else { 'none' }
            $tier = if ($rev -eq 'positive' -and $orig -ge 24.99) { 'top' } elseif ($rev -eq 'positive') { 'indie' } else { 'other' }
            $deals.Add([PSCustomObject]@{ id=$id; name=$title; disc=$d; orig=$orig; sale=$sale; tier=$tier; img="$cdn/$id/header.jpg"; url="$base/app/$id/" })
        }
    }
}
$arr = @($deals | Group-Object id | ForEach-Object { $_.Group[0] } | Sort-Object disc -Descending)
$json = if ($arr.Count -eq 1) { "[$($arr | ConvertTo-Json -Compress)]" } elseif (-not $arr) { "[]" } else { $arr | ConvertTo-Json -Compress }
$outFile = Join-Path $PWD.Path "steam_deals.html"
@"
<!DOCTYPE html><html><head><meta charset="utf-8"><title>Steam Deals ★ SIR</title><link rel="icon" href="pokeball.ico"><style>
html,body{margin:0;padding:0;min-height:100vh;font-family:'Trebuchet MS',sans-serif;color:#fff;background:#0d1a14 url('sir_bg.png') center/cover no-repeat fixed}
body{box-sizing:border-box;border:12px solid;border-image:linear-gradient(135deg,#e2e8f0,#f6d365,#94a3b8,#fde68a,#cbd5e1) 1;box-shadow:inset 0 0 40px #ffffff55}
.wrap{max-width:1060px;margin:0 auto;padding:18px 24px 36px}
.sir-top,.bar,.ftr{display:flex;gap:8px;align-items:center;padding:10px 14px;border-radius:10px;background:#0b141a88;backdrop-filter:blur(5px);border:1px solid #f6d36588;margin-bottom:10px;flex-wrap:wrap}
.sir-top,.ftr{justify-content:space-between} .tag{background:linear-gradient(90deg,#f6d365,#fda085);color:#111;font-weight:900;padding:3px 10px;border-radius:4px;font-size:12px}
.hp{color:#ff6b6b;font-weight:900;font-size:18px} h1{margin:0 auto 0 0;color:#ffe57f;font-size:18px} input,select{background:#162633cc;color:#fff;border:1px solid #f6d36588;padding:7px;border-radius:6px}
.list{display:flex;flex-direction:column;gap:8px}
.row{display:flex;align-items:center;background:#0d182199;backdrop-filter:blur(4px);border:1px solid #ffffff28;border-radius:8px;overflow:hidden;text-decoration:none;color:inherit;transition:.15s}.row:hover{background:#1b3244cc;border-color:#f6d365}
.row img{width:184px;height:69px;object-fit:cover}.title{flex:1;padding:0 15px;font-size:15px;font-weight:bold;text-shadow:0 1px 4px #000}
.badge{background:linear-gradient(135deg,#4c6b22ee,#7cb342ee);color:#eaff8f;font-weight:bold;font-size:18px;padding:10px 14px}
.prices{background:#00000077;padding:6px 14px;text-align:right;min-width:78px}.orig{text-decoration:line-through;color:#b0bec5;font-size:11px}.sale{color:#beee11;font-size:15px;font-weight:bold}
</style></head><body><div class="wrap"><div class="sir-top"><span class="tag">SPECIAL ILLUSTRATION RARE</span><span style="font-weight:900;font-size:17px">STEAM DEALS ex</span><span class="hp">HP 340 ⚡</span></div>
<div class="bar"><h1>50%+ DEALS (<span id="cnt">0</span>)</h1><input id="q" placeholder="Filter titles..." oninput="render()">
<select id="tier" onchange="render()"><option value="good" selected>All Quality (Positive Reviews)</option><option value="top">Top Titles ($25+ Base, Positive)</option><option value="indie">Indie & Budget Gems (Positive)</option><option value="all">Include Mixed/Unrated</option></select>
<select id="min" onchange="render()"><option value="50" selected>50%+ Off</option><option value="70">70%+ Off</option><option value="80">80%+ Off</option><option value="90">90%+ Off</option></select>
<select id="s" onchange="render()"><option value="disc">Highest Discount %</option><option value="sale">Lowest Price</option><option value="name">Name A-Z</option></select>
</div><div id="list" class="list"></div><div class="ftr" style="margin-top:12px"><span>Illus. Poké-Forest</span><span>251/198 ★★★ SIR • Steam Vault</span></div></div><script>
const D=$json; function render(){const q=document.getElementById('q').value.toLowerCase(),t=document.getElementById('tier').value,m=+document.getElementById('min').value,s=document.getElementById('s').value;
const f=D.filter(x=>x.disc>=m && x.name.toLowerCase().includes(q) && (t==='all'||(t==='good'&&x.tier!=='other')||x.tier===t)).sort((a,b)=>s==='name'?a.name.localeCompare(b.name):s==='sale'?a.sale-b.sale:b.disc-a.disc);
document.getElementById('cnt').textContent=f.length;
document.getElementById('list').innerHTML=f.map(x=>'<a class="row" href="'+x.url+'" target="_blank"><img src="'+x.img+'" onerror="this.onerror=null;this.src=\'$cdn/'+x.id+'/capsule_184x69.jpg\'"><div class="title">'+x.name+'</div><div class="badge">-'+x.disc+'%</div><div class="prices"><div class="orig">$'+x.orig.toFixed(2)+'</div><div class="sale">$'+x.sale.toFixed(2)+'</div></div></a>').join('');}
render();</script></body></html>
"@ | Set-Content -Path $outFile -Encoding UTF8; Start-Process $outFile
 } | Select-Object -First 1; if ($brave) { Start-Process $brave $outFile } else { Start-Process $outFile }

