# Hashmi Mart

A Python e-commerce and Data Structures & Algorithms university project. Four initial departments (Grocery, Garments, Shoes, Crockery), 30 starter products, customer accounts, order management, and an administrator dashboard. HTML/Jinja templates and CSS form the interface; the actual store logic is Python.

## Run on Windows (local demonstration)

Install Python 3.11 or newer. Extract the project ZIP, open the folder, then double-click `run.bat`. Alternatively, open a terminal in this folder and run:

```powershell
py -m pip install "Jinja2>=3.1.6,<4"
py app.py
```

Open **http://localhost:8000**. A local SQLite database (`hashmi.db`) is created automatically. Leave the terminal running while using the store.

Local demonstration admin:
- Email: `admin@hashmimart.test`
- Password: `HashmiLocal!2026`

These credentials are for the local classroom demonstration only. Do not reuse them in a public deployment. Register a separate customer account. The six-digit verification code is displayed on the verification page in demonstration mode. Sign out to switch between accounts.

## Suggested classroom demonstration

1. Register a customer, verify the displayed OTP, and sign in.
2. Search for `basm`, sort by price, or choose a department.
3. Add several items, update quantities, and remove an item.
4. Place a cash-on-delivery order using fictional contact details.
5. Sign in as the administrator. View inventory and today's order value.
6. In Order fulfillment, mark the order packed, shipped, and delivered. The delivery action records COD collection. The actual payment chart updates based on the collection date.
7. Add a product, change its price, remove it, and restore it; add a new department.
8. Place a simulated card order, or choose Declined (test) to demonstrate a failed payment without stock changes. Cancel an eligible order to demonstrate inventory restoration.

## Deploy on Render

Upload the contents of this folder (not the ZIP itself) to the root of your GitHub repository. The supplied `render.yaml` is a Render Blueprint defining a free web service and a free PostgreSQL database, with database connection and generated administrator password wired through environment variables. Review the free plan restrictions and any pricing before deployment. Free Render Postgres databases expire after 30 days; use durable storage appropriate for the desired project lifetime and make backups.

On Render, choose **New > Blueprint**, connect the repository, and apply the configuration. The actual public URL appears in the resulting service dashboard. The admin email is `admin@hashmimart.test`; retrieve the generated `ADMIN_PASSWORD` privately from the service's environment settings. The local fixed demo password is not used on Render.

Manual service configuration if a database already exists:
- Runtime: Python
- Build: `pip install -r requirements.txt`
- Start: `python app.py --init && gunicorn app:application --bind 0.0.0.0:$PORT --workers 2 --threads 2`
- Health check: `/health`
- Environment: `DATABASE_URL`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` (at least 12 characters), and `DEMO_MODE=1` for a classroom demo.

Avoid SQLite on a free Render web service for data you want to keep: its filesystem is ephemeral. PostgreSQL code and configuration are included but a live PostgreSQL deployment has not been integration-tested here.

## Payment modes and email

- **COD:** working order creation, payment due until the admin records successful delivery and cash collection. The software does not arrange delivery or collect cash by itself.
- **Card simulation:** approved and declined test paths; no real charges, no card details, not counted as money actually received. A cancelled simulated order is voided.
- **Optional hosted Stripe Checkout:** set `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and `PUBLIC_BASE_URL` (HTTPS). Configure the Stripe webhook endpoint at `/webhooks/stripe` for `checkout.session.completed`, `checkout.session.async_payment_succeeded`, and `checkout.session.expired`. Currency is PKR and prices are represented as integer rupees in the database, converted to minor units when creating checkout. Use a supported merchant account and test keys first. The integration tests use a mocked gateway and verify signatures, amount, reference, and duplicate events; actual Stripe credentials and live settlement have not been tested. A signed webhook, not a browser redirect, marks the order paid. Card details stay with the hosted provider. A paid online order cannot be cancelled from the admin UI until a proper refund workflow is implemented. Pending orders reserve stock; provider expiry releases it, but a pending order whose session cannot be created needs reconciliation. The integration does not imply that a merchant in Pakistan can open a Stripe account directly.
- **Email OTP:** configure SMTP settings (`SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_USER`, `SMTP_PASSWORD`) for delivery. In demo mode without SMTP, the code is shown on screen. Set `DEMO_MODE=0` to disable the simulated card path and visible OTP; configure real SMTP before doing so. SMTP delivery was not tested against an actual provider.

Do not commit real secrets to GitHub. The `.env.example` is a variable reference, not an automatically loaded configuration file. Set variables in the operating system or Render's environment panel. Only the local `python app.py` demonstration sets fixed admin credentials. When deploying publicly, use unique generated secrets. Use test information only in demo mode.

## Architecture

```text
Browser / Jinja2 templates / CSS
            |
       app.py (WSGI routes, CSRF, role checks)
       /     |         |          \
 auth.py commerce.py dsa.py   payments.py
       \     |                    /
        db.py (transactions, constraints, schema)
           SQLite / PostgreSQL
```

| File | Purpose |
| --- | --- |
| `app.py` | Request routing, HTML rendering, user/admin workflow |
| `auth.py` | Registration, hashed passwords, OTP, session rotation, login limits |
| `commerce.py` | Cart, pricing, order processing, stock management, admin operations |
| `db.py` | Schema, connection abstraction, constraints, seeding, transactions |
| `dsa.py` | Trie, stable merge sort, FIFO queue, heap top-k, hash-map aggregation |
| `payments.py` | Optional hosted checkout and signed payment events |
| `templates/`, `static/` | Responsive interface |
| `tests/` | Automated integration and concurrency tests |

## Data structures and algorithms

- **Trie:** stores word prefixes from product names, categories and departments. Building the index is proportional to the total number of indexed characters plus stored ID memberships. A prefix lookup follows the prefix length, then returns matching IDs. The index is rebuilt per catalog query for simplicity in this academic version.
- **Merge sort:** implemented recursively in Python for stable price/name/stock ordering; time O(n log n), additional memory O(n).
- **Hash maps and sets:** intersections of matching product IDs, daily sales/payment aggregation, and order-item lookup. Expected constant-time hash lookup; aggregation O(n).
- **Queue (`deque`):** oldest active orders first in the administrator fulfillment workflow. Insertion/removal at endpoints O(1); persisted order sorting comes from the database.
- **Heap:** top-k best-selling products using `heapq.nlargest`, O(n log k) for small k.
- **Relational indexes and constraints:** improve retrieval and enforce uniqueness, references, and nonnegative stock at the database layer.

## Reliability and testing

Inventory deduction, order insertion, immutable price snapshots, and cart clearing share one transaction. Failed checkout rolls back all changes. A per-user request identifier prevents duplicate order placement. Stock is rechecked at checkout; stale price quotes are rejected. PostgreSQL locks rows in stable order and SQLite serializes writers. Admin inventory edits use an optimistic version field to avoid overwriting stock changes. Product removal is a reversible soft delete so order history is preserved. Eligible cancellations restore stock exactly once. Payment state and fulfillment state are separate.

Run the tests:

```powershell
py -m unittest discover -s tests -v
```

Eight automated integration tests passed locally on SQLite, including concurrent purchase attempts, checkout rollback, authorization, price changes, COD fulfillment, card simulation and mocked signed hosted payment events. The available browser automation environment blocked local network navigation; a full graphical browser end-to-end run could not be completed. No actual public deployment or live external payment/email delivery was verified.

This is a robust university demonstration, not a production-certified retail platform. A real store additionally needs merchant onboarding, refund/reconciliation procedures, delivery and tax rules, privacy policies, monitoring, backup/restore, abuse controls, and a production security review.

## Docker and CI (containerization update)

See [BACKEND_HANDOVER.md](BACKEND_HANDOVER.md) for the Compose commands, backend file map, local admin credentials, PostgreSQL integration tests and GitHub Actions setup. The existing native Render deployment does not need to be replaced. Docker and PostgreSQL CI execution must be verified on a Docker-enabled machine or GitHub runner before claiming containerized execution.
