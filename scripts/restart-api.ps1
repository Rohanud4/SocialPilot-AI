# Reload only the local SocialPilot API, leaving Next.js and other projects alone.
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
$python=Join-Path $root '.venv\Scripts\python.exe'
$backend=Join-Path $root 'backend'
Push-Location $backend
try {
  & $python -c "from app.main import app"
  if ($LASTEXITCODE) { throw 'Check backend/.env before restarting.' }
  $listener=Get-NetTCPConnection -State Listen -LocalPort 8000 -ErrorAction SilentlyContinue
  if ($listener) {
    $process=Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
    if (!$process.CommandLine.Contains($python) -or $process.CommandLine -notmatch 'uvicorn app\.main:app') {
      throw 'Port 8000 is occupied by another service. No changes made.'
    }
    Stop-Process -Id $process.ProcessId
  }
  & $python -m alembic upgrade head
  if ($LASTEXITCODE) { throw 'Migration failed' }
  $server=Start-Process -FilePath $python -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000','--no-access-log' -WindowStyle Hidden -WorkingDirectory $backend -RedirectStandardError "$root\pilot-api.log" -PassThru
  for ($i=0;$i -lt 30;$i++) {
    if ($server.HasExited){throw 'Startup failed. Check pilot-api.log'}
    try {
      $health=Invoke-RestMethod http://127.0.0.1:8000/health -TimeoutSec 2
      if ($health.status -eq 'ok'){Write-Output "API ready. Demo mode = $($health.demo)";return}
    } catch {Start-Sleep 1}
  }
  throw 'API startup timed out. Check pilot-api.log'
} finally { Pop-Location }
