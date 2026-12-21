# Switch to a separate local database after the owner provides credentials.
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
Push-Location $root
try {
@'
from pathlib import Path
from dotenv import dotenv_values, set_key
from cryptography.fernet import Fernet
import secrets
p=Path('backend/.env')
if not p.exists():
    p.write_bytes(Path('backend/.env.example').read_bytes())
cfg=dotenv_values(p)
if not (all(cfg.get('META_APP_'+k) for k in ('ID','SECRET')) or all(cfg.get('GOOGLE_CLIENT_'+k) for k in ('ID','SECRET'))):
    raise SystemExit('Add the first OAuth client credentials in backend/.env before switching modes.')
if len(cfg.get('ADMIN_PASSWORD') or '')<12:
    raise SystemExit('Set a unique ADMIN_PASSWORD of at least 12 characters in backend/.env.')
if cfg.get('DATABASE_URL') and cfg.get("DEMO_MODE","true").lower()=="true":
    raise SystemExit("Confirm DATABASE_URL points to a dedicated live database, then set DEMO_MODE=false.")
for key,value in {'ENCRYPTION_KEY':Fernet.generate_key().decode(),'JWT_SECRET':secrets.token_urlsafe(40),'META_VERIFY_TOKEN':secrets.token_urlsafe(32),'DATABASE_URL':'sqlite:///live.db'}.items():
    if not cfg.get(key):set_key(str(p),key,value,quote_mode="never")
for key in ('DEMO_MODE','SAMPLE_DATA','ALLOW_PUBLISH','ALLOW_REPLIES','ALLOW_MODERATION','ALLOW_WHATSAPP'):
    if key.startswith('ALLOW_') and cfg.get('DEMO_MODE','true').lower()=='false' and cfg.get('DATABASE_URL'):continue
    set_key(str(p),key,'false',quote_mode="never")
'@ | & .\.venv\Scripts\python.exe -
if ($LASTEXITCODE) {throw 'Live configuration incomplete. No service restarted.'}
& .\scripts\restart-api.ps1
}finally{Pop-Location}
