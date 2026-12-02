# Hashmi Mart — Backend and containerization handover

Live native-Python deployment: https://hashmi-mart.onrender.com
Repository: https://github.com/Muhammad-Hassan-18/store

## Run the complete local system

Requirements: Docker Desktop (Linux containers, Compose v2) and Python 3 for the credential generator. In this application folder, run:

```powershell
python setup_demo.py
docker compose up --build --wait
```

Open http://localhost:8000 and http://localhost:8000/health. The administrator email is `admin@hashmimart.test`; open the locally generated `.env` privately for its password. Never send the `.env` file. If Python is installed through the Windows launcher, use `py setup_demo.py` instead. Alternatively copy `.env.example` to `.env` and fill both passwords; use a random hexadecimal database password and an administrator password of at least 12 characters.

The web container runs Gunicorn as a non-root user. PostgreSQL 16 runs in a separate container; only the web port is published, on localhost. A named database volume retains data when containers stop. `docker compose down` stops the stack without deleting the volume. Do not use `docker compose down -v` unless you intentionally want to delete the local demo database. This stack uses a separate local database, not the deployed Render database.

## Show the instructor

```powershell
docker compose ps
docker compose logs --tail 50 web
docker compose run --rm --no-deps -e HASHMI_TEST_POSTGRES_DSN= web python -m unittest discover -s tests -v
docker compose run --rm --no-deps web sh -c 'HASHMI_TEST_POSTGRES_DSN="$DATABASE_URL" python -m unittest discover -s tests -v'
```

The last command is intended for a disposable local development database; each test creates and drops its own temporary schema. Never set the test DSN to the production database. For a viva, demonstrate product search, price sorting, customer registration and verification, cart checkout, stock deduction, admin-only dashboard, order fulfillment, and the failed checkout rollback test. Card simulation is not a real payment. SMTP and real hosted checkout need provider configuration.

## Backend map

| File | Responsibility |
|---|---|
| app.py | WSGI request routes, CSRF, role checks, HTML rendering |
| db.py | SQL schema, connection wrapper, initialization, transactions |
| auth.py | OTP, authentication, password hashing, sessions |
| commerce.py | Inventory, cart, checkout, price snapshots, fulfillment |
| dsa.py | Trie, merge sort, deque, hash-map aggregation, heap selection |
| payments.py | Optional hosted checkout and signed webhook handling |
| tests/test_store.py | Eight integration tests; SQLite and optional PostgreSQL |
| Dockerfile | Python image definition, non-root process, health check |
| compose.yaml | Web and PostgreSQL services, private network, named volume |
| docker-entrypoint.sh | Validates configuration, initializes DB, starts Gunicorn |
| .github/workflows/ci.yml | Builds containers, checks HTTP health, runs tests on both DB engines |

## CI upload and evidence

For the existing repository layout, put `.github/workflows/ci.yml` at the repository ROOT (not inside `Hashmi_Mart/Hashmi_Mart`). All other application files belong in `Hashmi_Mart/Hashmi_Mart/`. The separate repository patch zip already has these paths. The workflow runs on GitHub push, pull request, and manual dispatch. It checks the container startup, storefront, SQLite tests and isolated PostgreSQL tests, and cleans up its own disposable volume. Inspect the Actions tab and capture a successful run for the rubric. Native Render deployment remains separate and unchanged; CI is not a gated production deployment pipeline.

## Verification status

Eight SQLite integration tests passed in the preparation environment. Docker CLI/daemon and PostgreSQL were unavailable there, so Docker build, Compose runtime, PostgreSQL integration tests and GitHub Actions execution remain to be verified. GitHub integration rejected writes with HTTP 403. This handover contains the actual new configuration, not a claim that it has already been uploaded or deployed. Existing live Render service uses Python runtime, not Docker. Do not claim live container deployment or load-test results without evidence.
