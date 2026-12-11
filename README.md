# Repair Dispatch

Repair Dispatch gives home appliance service teams a shared workspace for work orders, technician visits, parts approvals, and repair history. It is Project 9 of the web portfolio. The interface supports Turkish and English and adapts to desktop and mobile.

## Screenshots

| Dispatcher service board | Work order and visit | Technician view in Turkish |
| --- | --- | --- |
| [![English service board](docs/screenshots/board-en.png)](docs/screenshots/board-en.png) | [![English work order](docs/screenshots/job-en.png)](docs/screenshots/job-en.png) | [![Turkish mobile technician view](docs/screenshots/technician-tr-mobile.png)](docs/screenshots/technician-tr-mobile.png) |

## Features

- Dispatchers log customer requests, select a technician, schedule or reschedule a visit, and approve a parts request.
- Technicians see their own work orders, record diagnoses, request parts when needed, and close repairs with a service note.
- The searchable queue accepts an order reference, issue, or district and filters by stage. The visit schedule uses Istanbul time.
- PostgreSQL row locks protect against concurrent overlapping bookings, and versioned form submissions protect against stale edits. Workflow changes and history entries commit together.
- Django group membership governs access. The application uses session authentication, CSRF-protected forms, and environment-based settings.
- The language switch keeps the page and queue filters. Demo data contains both languages. Live descriptions display the operator’s text with optional Turkish overrides.

## Architecture

| Technology | Role |
| --- | --- |
| Python 3.14 and Django 6.1 | Server-rendered pages, localized forms, session authentication, routing, and migrations |
| Django templates and CSS | Responsive navigation, status indicators, visit cards, and keyboard-friendly forms |
| PostgreSQL 17 and Psycopg | Transactional workflow, indexed queues, and row-level locking |
| Gunicorn, WhiteNoise, and Docker Compose | Application runtime, fingerprinted static files, and repeatable local setup |
| Django’s test runner, Coverage.py, Playwright, and axe | Workflow, permissions, concurrent database writes, browser checks, and accessibility regression tests |
| GitHub Actions | Branch builds, test reports, and verified runtime artifacts |

```mermaid
flowchart LR
    Browser["Dispatcher or technician"] --> Views["Localized Django views and forms"]
    Views --> Auth["Sessions and group permissions"]
    Views --> Workflow["Transactional workflow services"]
    Views --> Templates["Django templates and CSS"]
    Workflow --> ORM["Django models and constraints"]
    Auth --> ORM
    ORM --> PostgreSQL[("PostgreSQL 17")]
```

The state machine lives in `dispatch/workflow.py`. A dispatcher moves intake to scheduled. An assigned technician moves scheduled to diagnosing and either starts the repair directly or requests parts. A dispatcher approves parts and moves the job to repairing. The technician records the outcome and completes the repair. Every change records the actor, stage, and timestamp.

## Database schema

```mermaid
erDiagram
    AUTH_USER o|--o{ SERVICE_JOB : "assigned technician"
    AUTH_USER ||--o{ JOB_EVENT : records
    AUTH_USER ||--o{ PART_REQUEST : requests
    AUTH_USER o|--o{ PART_REQUEST : approves
    SERVICE_JOB ||--o| PART_REQUEST : needs
    SERVICE_JOB ||--o{ JOB_EVENT : records
    SERVICE_JOB {
      bigint id PK
      string title
      string customer
      string district
      string priority
      string stage
      bigint technician_id FK
      int revision
      timestamp starts_at
      timestamp ends_at
      timestamp completed_at
    }
    JOB_EVENT {
      bigint id PK
      bigint job_id FK
      bigint actor_id FK
      string kind
      string from_stage
      string to_stage
      string note
      timestamp created_at
    }
    PART_REQUEST {
      bigint id PK
      bigint job_id FK
      bigint requested_by_id FK
      bigint approved_by_id FK
      string name
      smallint quantity
      timestamp requested_at
      timestamp approved_at
    }
    SIGN_IN_WINDOW {
      string key PK
      timestamp window
      int attempts
    }
```

The initial migration creates these application tables and uses Django’s built-in user, group, and session tables. Adjacent visit windows are allowed. The overlap query runs under a lock on the target technician. The work order’s revision guards updates from stale browser tabs.

## Project layout

```text
repair-dispatch/
├── .github/workflows/verify.yml
├── dispatch/
│   ├── management/commands/
│   ├── migrations/
│   ├── static/dispatch/
│   ├── templates/
│   ├── templatetags/
│   ├── tests/
│   ├── copy.py
│   ├── forms.py
│   ├── models.py
│   ├── permissions.py
│   ├── urls.py
│   ├── views.py
│   └── workflow.py
├── docs/screenshots/
├── repair_dispatch/
├── scripts/screenshots.mjs
├── tests/browser/
├── compose.yml
├── Dockerfile
├── manage.py
├── playwright.config.mjs
└── requirements.txt
```

## Local setup

Install Docker with Compose. Browser tests require Node.js 24 or newer. From a Bash-compatible terminal in a fresh checkout, generate local settings and start the services.

```bash
cp .env.example .env
printf 'POSTGRES_PASSWORD=%s\nREPAIR_SECRET_KEY=%s\nREPAIR_DEMO_PASSWORD=%s\nREPAIR_DEMO=true\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 48)" "$(openssl rand -hex 24)" > .env
docker compose up --build -d --wait
docker compose run --rm migrate python manage.py seed_demo
```

Open [the English workspace](http://127.0.0.1:4193/en/) or [the Turkish workspace](http://127.0.0.1:4193/tr/) and choose a demo role. The migration service waits for PostgreSQL before applying migrations. The image serves the static files and binds locally to port 4193. PostgreSQL stores data in the named `repair_data` volume, and `docker compose down` preserves it.

For an instance with real records, disable demo mode and provision staff accounts. The interactive `-e` options below forward values from your shell to the single provisioning command.

```bash
export REPAIR_USER_ROLE=dispatcher
export REPAIR_USER_USERNAME=service-lead
export REPAIR_USER_NAME='Service Lead'
read -rsp 'Set a staff password: ' REPAIR_USER_PASSWORD
export REPAIR_USER_PASSWORD
docker compose run --rm -e REPAIR_USER_ROLE -e REPAIR_USER_USERNAME -e REPAIR_USER_NAME -e REPAIR_USER_PASSWORD migrate python manage.py create_worker
unset REPAIR_USER_PASSWORD
```

Use `technician` for a technician account. For HTTPS deployments, set `REPAIR_ALLOWED_HOSTS`, `REPAIR_CSRF_ORIGINS`, and `REPAIR_SECURE_COOKIES=true`. Set `REPAIR_TRUST_TLS_PROXY=true` when your trusted TLS proxy overwrites `X-Forwarded-Proto` on incoming requests. The repository includes fictional demo customers only.

## Tests

```bash
python -m pip install -r requirements-dev.txt
ruff check .
ruff format --check .
docker compose run --rm migrate python manage.py makemigrations --check --dry-run
docker compose run --rm --no-deps --user root migrate sh -c 'pip install --no-cache-dir coverage==7.18.0 && coverage run manage.py test && coverage report'
npm ci
npx playwright install chromium
npm run test:e2e
npm run screenshots
```

The PostgreSQL suite uses a separate test database and requires 65% application coverage. The browser suite verifies the role handoff from intake to completion, keyboard navigation, Turkish mobile layout, and automated WCAG checks on the desktop board. Run browser tests on a demo instance because they create sample work orders. Set `REPAIR_TEST_URL` to point the browser suite at another demo instance.

GitHub Actions verifies every push to `main`, `dev`, or `test` and attaches the Docker image. A successful branch run records the verified revision against the corresponding GitHub Environment. A public hosting target can consume the image separately.

## Planned improvements

- Dispatcher notifications for overdue work and parts approvals.
- Organization-level workspaces for teams with separate queues and technicians.
- Visit history export and support for multiple parts on a single work order.

## Visual assets and license

The workshop image is an original AI-generated asset bundled with the app. DM Sans is distributed under the SIL Open Font License included in the font directory.

<details>
<summary>Workshop image generation prompt</summary>

> Photorealistic landscape 3:2 editorial photograph for a modern home-appliance repair dispatch dashboard. A neat appliance repair workshop, a single adult technician in a navy work overshirt with sleeves down, in profile from waist up, concentrating as they inspect the open front of a white front-loading washing machine; hands resting on the edge with a small insulated hand tool. Bright directional daylight from upper right, calming blue tones, soft grey workbench, realistic off-white enamel, organized wall and workshop textures. Put the person and washer in the center-right with safe margin on top and sides for a crop. Professional, documentary, highly plausible, no logos, no readable writing, no watermarks, no additional people.

</details>

Project code is available under the [MIT License](LICENSE).
