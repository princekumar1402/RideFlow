# RideFlow M20.1 — Passenger Saved Places Backend Implementation Report

**Milestone:** M20.1 — Passenger Saved Places Backend (API-009)  
**Branch:** `feat/m20-saved-places`  
**Base Commit:** `2ea8a9c` (`main` after M19 PR #11 merge)  
**Alembic Head:** `g20a1b0d9e13` (revises `f19a3b0d9e12`)  
**Status:** Implementation & Testing Complete (Pending Independent Review)

---

## 1. Architecture

The Passenger Saved Places backend is implemented as a dedicated modular-monolith module under `backend/app/modules/saved_places/`, following RideFlow's existing router -> service -> repository -> model layering:

- **Models (`models.py`)**: `SavedPlaceType` (`home`, `work`, `custom`) and `SavedPlace` ORM entity owned by `users.id` (`ON DELETE CASCADE`).
- **Schemas (`schemas.py`)**: Pydantic v2 request/response contracts reusing `validate_trimmed_text` and `validate_coordinate` from `app.utils.validators`, enforcing `MAX_SAVED_PLACES_PER_USER = 20`, `extra="forbid"`, and non-null required fields on `PATCH`.
- **Repository (`repository.py`)**: Strictly user-scoped queries (`count_for_user`, `list_for_user`, `get_by_id_for_user`, `has_label_conflict`, `has_singleton_type_conflict`, `create`, `delete`).
- **Service (`service.py`)**: `SavedPlaceService` serializes concurrent `create_saved_place` and `update_saved_place` mutations per user by locking the parent `User` row via `UserRepository.get_by_id_for_update()`, then checks the 20-place quota (`422`), case-insensitive label uniqueness (`409`), and `home`/`work` singleton uniqueness (`409`).
- **Router (`router.py`)**: Mounted at `/api/v1/users/me/saved-places` in `backend/app/api/v1/router.py` and protected by `require_passenger` (`app.modules.auth.dependencies`).

---

## 2. Files Changed

### Modified Tracked Files (3)
- `backend/app/api/v1/router.py` — Mounted `saved_places_router` at prefix `/users/me/saved-places`.
- `backend/app/database/registry.py` — Imported `app.modules.saved_places.models` in `register_all_models()`.
- `backend/migrations/env.py` — Imported `app.modules.saved_places.models` for Alembic autogenerate/check visibility.

### New M20.1 Files (9)
- `backend/app/modules/saved_places/__init__.py`
- `backend/app/modules/saved_places/models.py`
- `backend/app/modules/saved_places/schemas.py`
- `backend/app/modules/saved_places/repository.py`
- `backend/app/modules/saved_places/service.py`
- `backend/app/modules/saved_places/router.py`
- `backend/migrations/versions/g20a1b0d9e13_add_saved_places.py`
- `backend/tests/test_m20_1_saved_places.py`
- `docs/m20/M20_1_SAVED_PLACES_BACKEND_IMPLEMENTATION_REPORT.md`

All pre-existing untracked files (`M19_3_INDEPENDENT_CODE_REVIEW.zip`, `docs/ROADMAP_M15_M22_CURRENT_STATUS_AUDIT.md`, `docs/m13/M13_POST_MERGE_VERIFICATION_REPORT.md`, `docs/m17/M17_POST_MERGE_VERIFICATION_REPORT.md`, `docs/m18b/M18B_POST_MERGE_VERIFICATION_REPORT.md`, `docs/m20/`, `docs/stitch/`, `frontend/tsconfig*.tsbuildinfo`) were preserved untouched.

---

## 3. Database Schema

**Table:** `saved_places`

| Column | Type | Nullable | Constraints / Notes |
| --- | --- | --- | --- |
| `id` | `UUID` | No | Primary key |
| `user_id` | `UUID` | No | FK -> `users.id` (`ON DELETE CASCADE`) |
| `place_type` | `saved_place_type` enum (`home`, `work`, `custom`) | No | Server default `'custom'` |
| `label` | `VARCHAR(60)` | No | Trimmed, non-empty (1–60 chars) |
| `address` | `VARCHAR(255)` | No | Trimmed, non-empty (3–255 chars) |
| `landmark` | `VARCHAR(120)` | Yes | Optional trimmed text (up to 120 chars) |
| `latitude` | `DOUBLE PRECISION` | No | `-90.0 <= latitude <= 90.0` |
| `longitude` | `DOUBLE PRECISION` | No | `-180.0 <= longitude <= 180.0` |
| `created_at` | `TIMESTAMPTZ` | No | Default `now()` |
| `updated_at` | `TIMESTAMPTZ` | No | Default `now()`, updated on `PATCH` |

**Check Constraints:**
- `ck_saved_places_label_len`: `length(btrim(label)) BETWEEN 1 AND 60`
- `ck_saved_places_address_len`: `length(btrim(address)) BETWEEN 3 AND 255`
- `ck_saved_places_latitude_range`: `latitude >= -90.0 AND latitude <= 90.0`
- `ck_saved_places_longitude_range`: `longitude >= -180.0 AND longitude <= 180.0`

**Indexes:**
- `ix_saved_places_user_id_updated_at`: `(user_id, updated_at)`
- `uq_saved_places_user_label_lower`: unique index on `(user_id, lower(label))`
- `uq_saved_places_user_home_work`: partial unique index on `(user_id, place_type)` where `place_type IN ('home', 'work')`

---

## 4. Migration Details

- **Revision:** `g20a1b0d9e13` (`backend/migrations/versions/g20a1b0d9e13_add_saved_places.py`)
- **Down Revision:** `f19a3b0d9e12`
- **Isolated Verification (`APP_ENV=testing`, `rideflow_test`):**
  - `alembic upgrade head` -> exit 0
  - `alembic downgrade -1` -> exit 0 (drops `saved_places` indexes, table, and `saved_place_type` enum cleanly)
  - `alembic upgrade head` -> exit 0
  - `alembic current` -> `g20a1b0d9e13 (head)`
  - `alembic heads` -> `g20a1b0d9e13 (head)`
  - `alembic check` -> `No new upgrade operations detected.` (exit 0)

---

## 5. API Contracts

All endpoints are under `/api/v1/users/me/saved-places` and require an authenticated passenger (`require_passenger`).

| Method & Path | Status | Request / Query | Response |
| --- | --- | --- | --- |
| `POST /api/v1/users/me/saved-places` | `201 Created` | `SavedPlaceCreate` (`place_type`, `label`, `address`, `landmark?`, `latitude`, `longitude`) | `SavedPlaceRead` |
| `GET /api/v1/users/me/saved-places` | `200 OK` | `limit` (1–50, default 20), `offset` (>= 0), `place_type?` | `SavedPlacePage` (`items`, `total`, `limit`, `offset`) |
| `GET /api/v1/users/me/saved-places/{place_id}` | `200 OK` | Path `place_id: UUID` | `SavedPlaceRead` |
| `PATCH /api/v1/users/me/saved-places/{place_id}` | `200 OK` | `SavedPlaceUpdate` (partial; `extra="forbid"`; non-null required fields; `landmark: null` clears landmark) | `SavedPlaceRead` |
| `DELETE /api/v1/users/me/saved-places/{place_id}` | `204 No Content` | Path `place_id: UUID` | Empty body |

**Error Semantics:**
- `401 Unauthorized`: missing/invalid authentication token.
- `403 Forbidden`: non-passenger roles (e.g., driver/admin).
- `404 Not Found`: unknown `place_id` or `place_id` belonging to another user (no existence leak).
- `409 Conflict`: case-insensitive duplicate `label` for the same user, or duplicate `home`/`work` `place_type` for the same user.
- `422 Unprocessable Entity`: invalid coordinates, empty/oversized text, unknown fields, `null` for non-nullable fields on `PATCH`, or exceeding `20` saved places per user.

---

## 6. Security Measures

- **Authentication & RBAC:** Every endpoint uses `require_passenger`; unauthenticated requests receive `401` and driver/admin tokens receive `403`.
- **Ownership Isolation:** All repository reads, updates, and deletes filter by `SavedPlace.user_id == current_user.id`. Cross-user access returns `404 Not Found`.
- **Concurrency Safety:** `create_saved_place` and `update_saved_place` acquire a `FOR UPDATE` row lock on `users` (`UserRepository.get_by_id_for_update`), preventing TOCTOU races on the 20-place quota and matching PostgreSQL unique indexes (`uq_saved_places_user_label_lower`, `uq_saved_places_user_home_work`).
- **Input Validation:** Strict Pydantic schemas (`extra="forbid"`), trimmed non-empty strings, coordinate range validation (`[-90, 90]`, `[-180, 180]`), and database-level `CheckConstraint`s.

---

## 7. Test Commands & Actual Results

Executed against isolated `rideflow_test` (`APP_ENV=testing`):

```powershell
cd backend; $env:APP_ENV = 'testing'; .\.venv\Scripts\python.exe -m pytest tests/test_m20_1_saved_places.py -v
```

- `tests/test_m20_1_saved_places.py::test_saved_places_crud_pagination_filtering_and_cross_user_isolation` — **PASSED**
- `tests/test_m20_1_saved_places.py::test_saved_places_validation_uniqueness_and_concurrent_limit` — **PASSED**
- **Result:** `2 passed in 13.09s`

Verified behaviors in `test_m20_1_saved_places.py`:
- Create, list, filter by `place_type`, paginate (`limit`/`offset`), get by ID, partial `PATCH` (including clearing `landmark` to `null`), and `DELETE` (`204` + subsequent `404`).
- `401` unauthenticated and `403` non-passenger (driver) enforcement across endpoints.
- Cross-user `GET`/`PATCH`/`DELETE` isolation returning `404`.
- Validation rejections (`422` for invalid lat/lng, empty label, extra field, null required field on `PATCH`) and conflict rejections (`409` for case-insensitive duplicate label and duplicate `home`/`work`).
- Concurrent `asyncio.gather` creation at 19/20 places: exactly one request succeeds (`201`) and the competing request is rejected (`422`), preserving the 20-place cap.

---

## 8. Regression Results

Executed against isolated `rideflow_test` (`APP_ENV=testing`):

```powershell
cd backend; $env:APP_ENV = 'testing'; .\.venv\Scripts\python.exe -m pytest tests/test_users_profile.py tests/test_user_identity_phase14b4.py tests/test_m18b3_ride_search.py tests/test_rides_models_phase1.py tests/test_rides_phase2.py -q
```

- **Result:** `29 passed in 71.36s (0:01:11)`
- **Git hygiene:** `git diff --check` exited `0` with no whitespace or conflict marker issues.

---

## 9. Known Limitations

- **M20.1 Scope Only:** Frontend Saved Places UI, `BookRidePage` saved-place picker integration, Passenger Wallet, and Refund Dispute Queue are intentionally out of scope for M20.1 and deferred to subsequent M20 phases.
- **Targeted Regression Scope:** Regression execution covered user profile/identity and ride search/models/phase2 suites (29 tests) rather than the entire backend test suite.
