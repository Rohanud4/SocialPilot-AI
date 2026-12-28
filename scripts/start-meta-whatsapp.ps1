# Opt-in, process-only activation for an existing live installation.
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
Push-Location $root
try {
  $python=Join-Path $root '.venv\Scripts\python.exe'
  # Only allow an ephemeral setup value when the live admin already exists.
  $needsSetup=& $python -c "from dotenv import dotenv_values; from pathlib import Path; import sqlite3; e=dotenv_values('backend/.env'); assert e.get('DEMO_MODE')=='false' and e['DATABASE_URL'].startswith('sqlite:///'); db=(Path('backend')/e['DATABASE_URL'][10:]).resolve(); assert db.name=='socialpilot_live.db' and sqlite3.connect(db.as_uri()+'?mode=ro',uri=True).execute('select count(*) from users where name=? and role=1',('admin',)).fetchone()[0]==1; print(int(len(e.get('ADMIN_PASSWORD','').strip())<12))"
  if ($LASTEXITCODE) {throw 'Expected existing live database and admin. No restart.'}
  if ($needsSetup -eq '1' -and !$env:ADMIN_PASSWORD) {
    $env:ADMIN_PASSWORD=(& $python -c "import secrets; print(secrets.token_urlsafe(40))")
  }
  $env:WHATSAPP_REPLIES_FROM=[DateTimeOffset]::UtcNow.ToString('o')
  $env:WHATSAPP_FORWARD_FROM=$env:WHATSAPP_REPLIES_FROM
  $env:ALLOW_WHATSAPP_REPLIES='true'
  $env:ALLOW_WHATSAPP='true'
  & "$PSScriptRoot\restart-api.ps1"
} finally {Pop-Location}
