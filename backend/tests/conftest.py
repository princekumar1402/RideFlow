"""
pytest configuration and shared fixtures for RideFlow backend test suite.
"""

import os
import re
from urllib.parse import urlparse

from sqlalchemy import event

_initial_env = os.environ.get("APP_ENV", "").strip().lower()
if _initial_env in {"production", "staging"}:
    raise RuntimeError(
        f"Refusing to run pytest with APP_ENV='{_initial_env}'."
    )

from app.core.config import Settings, validate_test_database_url  # noqa: E402

_bootstrap_settings = Settings()
_test_db_url = validate_test_database_url(
    os.environ.get("TEST_DATABASE_URL") or _bootstrap_settings.TEST_DATABASE_URL,
    dev_url=_bootstrap_settings.DATABASE_URL,
)
_test_db_name = urlparse(_test_db_url).path.lstrip("/")
if _test_db_name != "rideflow_test":
    raise RuntimeError(
        f"Pytest must target 'rideflow_test' exclusively, got '{_test_db_name}'."
    )

_test_db_sync_url = (
    os.environ.get("TEST_DATABASE_URL_SYNC")
    or _bootstrap_settings.TEST_DATABASE_URL_SYNC
    or _test_db_url.replace("postgresql+asyncpg://", "postgresql://", 1)
)
if urlparse(_test_db_sync_url).path.lstrip("/") != "rideflow_test":
    raise RuntimeError("TEST_DATABASE_URL_SYNC must target 'rideflow_test'.")

# Pin environment to isolated test database BEFORE importing app.database.session
os.environ["APP_ENV"] = "testing"
os.environ["DATABASE_URL"] = _test_db_url
os.environ["DATABASE_URL_SYNC"] = _test_db_sync_url

from app.core.config import settings  # noqa: E402

settings.APP_ENV = "testing"
settings.DATABASE_URL = _test_db_url
settings.DATABASE_URL_SYNC = _test_db_sync_url

from app.database.registry import register_all_models  # noqa: E402
from app.database.session import async_engine  # noqa: E402

register_all_models()

if urlparse(settings.DATABASE_URL).path.lstrip("/") != "rideflow_test":
    raise RuntimeError("settings.DATABASE_URL is not isolated to 'rideflow_test'.")
if async_engine.url.database != "rideflow_test":
    raise RuntimeError(
        f"async_engine is not isolated to 'rideflow_test' (got '{async_engine.url.database}')."
    )

_DELETE_USERS_WHERE_RE = re.compile(
    r"^\s*DELETE\s+FROM\s+users\s+WHERE\s+(.+?)(?:\s+RETURNING\b.*)?$",
    re.IGNORECASE | re.DOTALL,
)


@event.listens_for(async_engine.sync_engine, "before_cursor_execute")
def _cleanup_notification_deliveries_before_user_delete(
    conn, cursor, statement, parameters, context, executemany
):
    """
    Test-only teardown helper: M6-M10 tests delete test `users` in `finally:`
    blocks. Since M11 Checkpoint 11F emits durable notifications during M6-M10
    domain operations, `users -> notifications (CASCADE)` would otherwise hit
    `notification_deliveries -> notifications (RESTRICT)`. Clear matching
    `notification_deliveries` rows first in the same transaction.
    """
    if executemany:
        return
    m = _DELETE_USERS_WHERE_RE.match(statement)
    if not m:
        return
    if conn.engine.url.database != "rideflow_test":
        raise RuntimeError(
            f"Refusing destructive test teardown on non-test database '{conn.engine.url.database}'."
        )
    where_clause = m.group(1)
    cleanup_attempts_sql = (
        "DELETE FROM notification_delivery_attempts "
        "WHERE notification_id IN ("
        "SELECT n.id FROM notifications n "
        "JOIN users ON users.id = n.recipient_user_id "
        f"WHERE {where_clause}"
        ")"
    )
    cursor.execute("ALTER TABLE notification_delivery_attempts DISABLE TRIGGER ALL")
    try:
        cursor.execute(cleanup_attempts_sql, parameters)
    finally:
        cursor.execute("ALTER TABLE notification_delivery_attempts ENABLE TRIGGER ALL")
    cleanup_sql = (
        "DELETE FROM notification_deliveries "
        "WHERE notification_id IN ("
        "SELECT n.id FROM notifications n "
        "JOIN users ON users.id = n.recipient_user_id "
        f"WHERE {where_clause}"
        ")"
    )
    cursor.execute(cleanup_sql, parameters)
