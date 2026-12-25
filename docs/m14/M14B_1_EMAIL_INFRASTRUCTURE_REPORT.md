# RideFlow M14B.1 — Email Infrastructure Implementation Report

**Branch:** `feat/m14-backend-completion`  
**Base Commit:** `dbdc33d` (with preserved M14A working-tree changes)  
**Scope:** M14B.1 Email Infrastructure only (SMTP provider, configuration validation, Mailpit & Compose worker services, targeted tests). No auth-lifecycle endpoints, DB migrations, frontend changes, commits, or pushes were made.

---

## 1. Changed & Added Files

### Modified Files
- `backend/app/core/config.py` — Added validated SMTP configuration settings (`NOTIFICATION_EMAIL_SMTP_*`) and extended `NOTIFICATION_EMAIL_PROVIDER` to allow `"smtp"` alongside `"fake"`, `"http"`, and `"disabled"`.
- `backend/app/modules/notifications/email_provider.py` — Implemented `SmtpEmailProvider` (stdlib `smtplib` + `email.message.EmailMessage` via `asyncio.to_thread`), added CR/LF/NUL header-injection validation in `EmailSendRequest` and `SmtpEmailProvider`, and extended `build_email_provider(...)`.
- `backend/app/modules/notifications/email_worker.py`, `outbox_relay.py`, `retention_worker.py` — Added `register_all_models()` at CLI startup so standalone worker containers resolve SQLAlchemy relationships (`User` / `RefreshToken`), and added `loop.add_signal_handler(...)` / `call_soon_threadsafe(...)` so SIGTERM wakes sleeping poll loops immediately for clean exit `0`.
- `compose.yaml` — Added `mailpit` (`dev`, `workers` profiles, loopback-bound `127.0.0.1:1026->1025` and `127.0.0.1:8026->8025` to avoid colliding with existing host port `1025`/`8025` listeners) and separate worker services (`email_worker`, `outbox_relay`, `retention_worker` under `workers` profile).

### New Files
- `backend/Dockerfile` — Python 3.12-slim non-root container image for running notification worker services in Docker Compose.
- `backend/tests/test_email_infrastructure_phase14b1.py` — 5 targeted test suites covering SMTP validation, safety guards, STARTTLS/SSL/Mailpit success, error classifications, header injection rejection, fake/disabled compatibility, and worker CLI `--dry-run` compatibility.
- `docs/m14/M14B_1_EMAIL_INFRASTRUCTURE_REPORT.md` — This implementation report.

*(All existing M14A files and unrelated working-tree files remain preserved and uncommitted.)*

---

## 2. SMTP Provider & Safety Configuration

### Settings (`backend/app/core/config.py`)
| Setting | Default | Validation / Safety Rule |
|---|---|---|
| `NOTIFICATION_EMAIL_PROVIDER` | `None` (`"fake"` in dev/test, `"disabled"` in staging/prod) | Allowed: `"fake"`, `"http"`, `"smtp"`, `"disabled"` |
| `NOTIFICATION_EMAIL_SMTP_HOST` | `""` | Required non-empty when `"smtp"` is active in `staging`/`production` |
| `NOTIFICATION_EMAIL_SMTP_PORT` | `587` | Must be `1..65535` |
| `NOTIFICATION_EMAIL_SMTP_USERNAME` | `""` | Must be paired with `NOTIFICATION_EMAIL_SMTP_PASSWORD` when set |
| `NOTIFICATION_EMAIL_SMTP_PASSWORD` | `""` | Must be paired with `NOTIFICATION_EMAIL_SMTP_USERNAME` when set |
| `NOTIFICATION_EMAIL_SMTP_USE_TLS` | `True` | Cannot be `True` simultaneously with `USE_SSL`; `USE_TLS` or `USE_SSL` required in `staging`/`production` |
| `NOTIFICATION_EMAIL_SMTP_USE_SSL` | `False` | Implicit SMTPS (`smtplib.SMTP_SSL`) |
| `NOTIFICATION_EMAIL_SMTP_TIMEOUT_SECONDS` | `10.0` | Must be `> 0` |
| `NOTIFICATION_EMAIL_DELIVERY_ENABLED` | `False` | Global kill switch preserved |
| `NOTIFICATION_EMAIL_ALLOW_REAL_SENDING` | `False` | Forbidden in `development`/`test`/`testing`; required `True` in `staging`/`production` |

### `SmtpEmailProvider` Behavior (`backend/app/modules/notifications/email_provider.py`)
- **Protocols & Transports:** Supports standard SMTP, STARTTLS (`use_tls=True`), and implicit SMTPS (`use_ssl=True`) via Python stdlib (`smtplib` + `ssl.create_default_context()`), with zero extra third-party dependencies in `backend/requirements.txt`.
- **Header Injection Guard:** Rejects `\r`, `\n`, and `\x00` in `from_address`, `recipient_email`, and `subject` with `EmailRequestValidationError`.
- **Outcome Classification:**
  - `2xx` send completion -> `"sent"` with generated RFC `Message-ID`
  - `SMTPAuthenticationError` / `5xx` recipient/sender/data rejections -> `"permanent_failure"` (credentials are never included in error messages or logs)
  - Connect/EHLO/STARTTLS timeouts, `ConnectionRefusedError`, `SMTPConnectError`, `4xx` SMTP codes -> `"transient_failure"`
  - Disconnect/timeout/IO error during `send_message` -> `"uncertain"`
- **Environment Isolation:**
  - `test`/`testing`: Unconditionally blocked (`EmailSafetyConfigurationError`).
  - `development`: Permits `"smtp"` **only** for local Mailpit hosts (`localhost`, `127.0.0.1`, `::1`, `mailpit`) when explicitly enabled; remote SMTP hosts remain blocked.
  - `staging`/`production`: Requires `NOTIFICATION_EMAIL_DELIVERY_ENABLED=True`, `NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=True`, non-empty `NOTIFICATION_EMAIL_SMTP_HOST`, and TLS or SSL enabled.

---

## 3. Mailpit & Docker Compose Worker Usage

- **Mailpit (`compose.yaml`):**
  - Image: `axllent/mailpit:latest` (`rideflow_mailpit`)
  - Ports bound strictly to loopback: `127.0.0.1:${MAILPIT_SMTP_PORT:-1026}:1025` (SMTP) and `127.0.0.1:${MAILPIT_UI_PORT:-8026}:8025` (Web UI); internal containers on `rideflow_net` connect to `mailpit:1025`.
  - Start Mailpit only for local dev: `docker compose --profile dev up -d mailpit`
  - Open Mailpit UI locally: `http://127.0.0.1:8026`
- **Separate Worker Services (`compose.yaml`, `workers` profile):**
  - `email_worker`: `python -m app.modules.notifications.email_worker --poll-interval 2.0`
  - `outbox_relay`: `python -m app.modules.notifications.outbox_relay --poll-interval 1.0`
  - `retention_worker`: `python -m app.modules.notifications.retention_worker --poll-interval 300.0`
  - Start Mailpit + all workers locally: `docker compose --profile workers up -d --build`
  - Local CLI one-shot/dry-run commands (from `backend/`):
    - `.\.venv\Scripts\python.exe -m app.modules.notifications.email_worker --once --dry-run`
    - `.\.venv\Scripts\python.exe -m app.modules.notifications.outbox_relay --once --dry-run`
    - `.\.venv\Scripts\python.exe -m app.modules.notifications.retention_worker --once --dry-run`

---

## 4. Verification Results

- **Targeted M14B.1 + Existing Notification Regression (`APP_ENV=testing` against `rideflow_test`):**
  - Pre-runtime full notification batch: `.\.venv\Scripts\pytest.exe -q tests/test_email_infrastructure_phase14b1.py tests/test_notifications_phase11a.py tests/test_notifications_phase11b.py tests/test_notifications_phase11c.py tests/test_notifications_phase11d.py tests/test_notifications_phase11e_providers.py tests/test_notifications_phase11e_worker.py tests/test_notifications_phase11f.py` → **`35 passed in 311.14s (0:05:11)`**, `0` failed, `0` skipped.
  - Post-worker-CLI-fix targeted batch: `tests/test_email_infrastructure_phase14b1.py`, `test_notifications_phase11d.py`, `test_notifications_phase11e_providers.py`, `test_notifications_phase11e_worker.py`, `test_notifications_phase11f.py` → **`25 passed in 57.05s`**, `0` failed, `0` skipped.
- **Runtime Verification (Mailpit, Compose Workers & Safety Guards):**
  - `docker compose --profile dev config --quiet` & `docker compose --profile workers config --quiet`: exited `0`.
  - `rideflow_mailpit` started healthy on `127.0.0.1:1026->1025` and `127.0.0.1:8026->8025`; live `SmtpEmailProvider` test email delivered (`outcome="sent"`) and verified in `http://127.0.0.1:8026/api/v1/messages` (`mailpit_count=1`, matching sender, recipient, and subject).
  - `rideflow_email_worker`, `rideflow_outbox_relay`, and `rideflow_retention_worker` started cleanly with PostgreSQL & Redis connectivity, logged zero errors, and exited with code `0` on graceful SIGTERM (`docker compose --profile workers stop`).
- **Full Backend Suite:** Intentionally **not run** per M14B.1 instructions.

---

## 5. Limitations & Next Steps
- `SmtpEmailProvider` sets `supports_idempotency = False` (standard SMTP lacks provider-side idempotency keys), so an `"uncertain"` mid-`DATA` failure transitions `EmailDeliveryWorker` rows to `UNCERTAIN_MANUAL_REVIEW` for operator inspection.
- Auth-lifecycle endpoints (`forgot-password`, `reset-password`, `change-password`, `verify-email`, `resend-verification`, `PATCH /users/me`) and database migrations remain deferred to **M14B.2**.
