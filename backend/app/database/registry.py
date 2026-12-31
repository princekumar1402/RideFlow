"""
RideFlow — Central ORM Model Registration

Ensures all SQLAlchemy ORM models are imported and registered with
`Base.metadata` / `Base.registry` before mapper configuration when
running standalone CLI scripts or workers outside FastAPI startup.
"""


def register_all_models() -> None:
    """Import all domain model modules so string-based relationships resolve."""
    import app.database.models  # noqa: F401
    import app.modules.admin.models  # noqa: F401
    import app.modules.auth.models  # noqa: F401
    import app.modules.dispatch.models  # noqa: F401
    import app.modules.documents.models  # noqa: F401
    import app.modules.drivers.models  # noqa: F401
    import app.modules.fares.models  # noqa: F401
    import app.modules.notifications.models  # noqa: F401
    import app.modules.payments.models  # noqa: F401
    import app.modules.rides.models  # noqa: F401
    import app.modules.saved_places.models  # noqa: F401
    import app.modules.tracking.models  # noqa: F401
    import app.modules.trips.models  # noqa: F401
    import app.modules.users.models  # noqa: F401
    import app.modules.vehicles.models  # noqa: F401
