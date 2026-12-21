$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
$python=Join-Path $root '.venv\Scripts\python.exe'
$tool=Get-Command cloudflared.exe -ErrorAction SilentlyContinue
if ($tool) { $binary=$tool.Source } else {
  $binary=Join-Path $PSScriptRoot 'cloudflared-win.exe'
  $release=Invoke-RestMethod 'https://api.github.com/repos/cloudflare/cloudflared/releases/latest'
  $asset=$release.assets | Where-Object name -eq 'cloudflared-windows-amd64.exe'
  if ($asset.digest -notmatch '^sha256:[a-f0-9]{64}$') {throw 'Missing release checksum'}
  if (!(Test-Path $binary) -or "sha256:$((Get-FileHash $binary).Hash)" -ne $asset.digest) {
    $partial="$binary.$($release.tag_name).part"
    curl.exe -fsSL --retry 3 -C - $asset.browser_download_url -o $partial
    if ($LASTEXITCODE -or "sha256:$((Get-FileHash $partial).Hash)" -ne $asset.digest){throw 'Cloudflare download failed checksum verification'}
    Move-Item -LiteralPath $partial -Destination $binary -Force
  }
}
if (Get-NetTCPConnection -State Listen -LocalPort 8010 -ErrorAction SilentlyContinue){throw 'Gateway port already in use'}
$gateway=Start-Process -FilePath $python -ArgumentList '-m','uvicorn','app.ingress:app','--host','127.0.0.1','--port','8010','--no-access-log' -WindowStyle Hidden -WorkingDirectory "$root\backend" -PassThru
try {
  for ($i=0;$i -lt 15;$i++){
    try { $probe=Invoke-RestMethod http://127.0.0.1:8010/ready -TimeoutSec 2;break }catch{Start-Sleep 1}
  }
  if ($gateway.HasExited -or $probe.service -ne 'SocialPilot webhook gateway'){throw 'Unable to start webhook gateway'}
  & $binary tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:8010
}finally{if(!$gateway.HasExited){$gateway.Kill($true)}}
