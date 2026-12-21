$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
$python=Join-Path $root '.venv\Scripts\python.exe'
Push-Location "$root\backend"
try {
  & $python -m alembic upgrade head
  if ($LASTEXITCODE) {throw 'Migration failed'}
  $server=Start-Process -FilePath $python -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000','--no-access-log' -WindowStyle Hidden -PassThru -RedirectStandardError "$root\api.log"
  Set-Location "$root\frontend"
  npm.cmd run dev -- -H 127.0.0.1
} finally {
  if ($server -and !$server.HasExited) {$server.Kill($true)}
  Pop-Location
}
