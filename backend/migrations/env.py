import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context
from geoalchemy2 import alembic_helpers

# Import application settings and declarative models metadata
from app.core.config import settings, validate_test_database_url
from app.database.base import Base
# Ensure all models are imported so their metadata is registered with Base
import app.database.models  # noqa: F401
import app.modules.users.models  # noqa: F401
import app.modules.auth.models  # noqa: F401
import app.modules.drivers.models  # noqa: F401
import app.modules.vehicles.models  # noqa: F401
import app.modules.documents.models  # noqa: F401
import app.modules.admin.models  # noqa: F401
import app.modules.rides.models  # noqa: F401
import app.modules.dispatch.models  # noqa: F401
import app.modules.trips.models  # noqa: F401
import app.modules.tracking.models  # noqa: F401
import app.modules.fares.models  # noqa: F401
import app.modules.payments.models  # noqa: F401
import app.modules.notifications.models  # noqa: F401
import app.modules.saved_places.models  # noqa: F401

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Set SQLAlchemy URL dynamically from application settings (avoids hardcoding in alembic.ini).
# In test mode, require an explicit isolated TEST_DATABASE_URL and never fall back to dev.
if settings.APP_ENV.strip().lower() in {"test", "testing"}:
    alembic_db_url = validate_test_database_url(settings.TEST_DATABASE_URL)
else:
    alembic_db_url = settings.DATABASE_URL
config.set_main_option("sqlalchemy.url", alembic_db_url)

# add your model's MetaData object here for 'autogenerate' support
target_metadata = Base.metadata

# PostGIS extension tables that should be ignored by Alembic autogenerate
IGNORED_SYSTEM_TABLES = {
    "spatial_ref_sys",
    "topology",
    "layer",
    "geography_columns",
    "geometry_columns",
}


def include_object(object, name, type_, reflected, compare_to):
    """
    Filter out PostGIS system/extension tables so Alembic does not attempt
    to drop or alter them during autogeneration.
    """
    if type_ == "table" and name in IGNORED_SYSTEM_TABLES:
        return False
    return True


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well. By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.
    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=include_object,
        render_item=alembic_helpers.render_item,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        include_object=include_object,
        render_item=alembic_helpers.render_item,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.
    """
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
