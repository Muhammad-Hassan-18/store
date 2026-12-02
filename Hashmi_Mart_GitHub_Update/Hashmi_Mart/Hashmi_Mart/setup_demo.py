"""Create a local Compose configuration without fixed or committed secrets."""
from pathlib import Path
import secrets

path = Path(__file__).resolve().parent / '.env'
try:
    with path.open('x', encoding='utf-8') as f:
        f.write('POSTGRES_PASSWORD=' + secrets.token_hex(24) + '\n')
        f.write('ADMIN_EMAIL=admin@hashmimart.test\n')
        f.write('ADMIN_PASSWORD=' + secrets.token_urlsafe(24) + '\n')
        f.write('DEMO_MODE=1\n')
    print('Created .env with unique local credentials. Open it privately to obtain the admin password.')
except FileExistsError:
    print('.env already exists; preserving existing credentials.')
