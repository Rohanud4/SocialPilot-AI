"""Generate a fresh local demo configuration without overwriting user settings."""
import secrets
from pathlib import Path
from cryptography.fernet import Fernet
root=Path(__file__).resolve().parents[1]
values={'META_VERIFY_TOKEN':secrets.token_urlsafe(32),'POSTGRES_PASSWORD':secrets.token_hex(24),'JWT_SECRET':secrets.token_hex(40),'ENCRYPTION_KEY':Fernet.generate_key().decode()}
if (root/'backend/local.key').exists():
 values['ENCRYPTION_KEY']=(root/'backend/local.key').read_text().strip()
with (root/'.env').open('x',encoding='utf-8') as target:
 for line in (root/'.env.example').read_text().splitlines():
  name=line.partition('=')[0]
  print(line+values.get(name,''),file=target)
