#!/bin/sh
set -eu
# Fail early rather than silently creating a demo administrator with a default password.
python - <<'PY'
import os
assert os.getenv('DATABASE_URL'), 'DATABASE_URL is required in the container'
assert os.getenv('ADMIN_EMAIL'), 'ADMIN_EMAIL is required in the container'
assert 12 <= len(os.getenv('ADMIN_PASSWORD', '')) <= 128, 'ADMIN_PASSWORD must be 12–128 characters'
PY
python app.py --init
exec gunicorn app:application --bind "0.0.0.0:${PORT:-8000}" --workers "${WEB_CONCURRENCY:-2}" --threads 2 --access-logfile - --error-logfile -
