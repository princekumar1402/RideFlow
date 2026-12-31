"""
RideFlow — Versioned API Router (v1)

Each domain module registers its own router here via include_router().
Adding a module's routes is a one-line change, keeping main.py clean.
"""

from fastapi import APIRouter

from app.api.v1.endpoints.health import router as health_router
from app.modules.admin.router import router as admin_router
from app.modules.auth.router import router as auth_router
from app.modules.dispatch.router import router as dispatch_router
from app.modules.documents.router import router as driver_documents_router
from app.modules.drivers.router import router as drivers_router
from app.modules.fares.router import router as fares_router
from app.modules.notifications.router import (
    admin_notifications_router,
    router as notifications_router,
)
from app.modules.payments.router import (
    admin_payment_router,
    driver_earnings_router,
    refunds_router,
    router as payments_router,
    webhook_router as payment_webhooks_router,
)
from app.modules.rides.router import router as rides_router
from app.modules.saved_places.router import router as saved_places_router
from app.modules.tracking.router import router as tracking_router
from app.modules.trips.router import router as trips_router
from app.modules.users.router import router as users_router
from app.modules.vehicles.router import router as vehicles_router

api_router = APIRouter()

# Health / observability — always first so ops tools can find it easily.
api_router.include_router(health_router, prefix="/health", tags=["health"])

# Authentication & User Identity (Milestone 4)
api_router.include_router(auth_router, prefix="/auth", tags=["auth"])
api_router.include_router(users_router, prefix="/users", tags=["users"])
api_router.include_router(
    saved_places_router,
    prefix="/users/me/saved-places",
    tags=["saved-places"],
)

# Drivers & Vehicles (Milestone 4 & Milestone 5)
api_router.include_router(drivers_router, prefix="/drivers", tags=["drivers"])
api_router.include_router(vehicles_router, prefix="/drivers", tags=["vehicles"])
api_router.include_router(
    driver_documents_router, prefix="/drivers", tags=["driver-documents"]
)
api_router.include_router(admin_router, prefix="/admin", tags=["admin"])

# Rides (Milestone 6)
api_router.include_router(rides_router, prefix="/rides", tags=["rides"])

# Dispatch & Matching (Milestone 7)
api_router.include_router(dispatch_router, prefix="/dispatch", tags=["dispatch"])

# Trips (Milestone 8)
api_router.include_router(trips_router, prefix="/trips", tags=["trips"])

# Real-Time Tracking & WebSocket Tickets (Milestone 9)
api_router.include_router(tracking_router, prefix="/ws", tags=["tracking"])

# Fares & Estimates (Milestone 10)
api_router.include_router(fares_router, prefix="/fares", tags=["fares"])

# Payments (Milestone 10, Phase 2 & 3)
api_router.include_router(payments_router, prefix="/trips", tags=["payments"])
api_router.include_router(
    payment_webhooks_router, prefix="/webhooks", tags=["payment-webhooks"]
)
api_router.include_router(
    admin_payment_router, prefix="/admin", tags=["admin-payments"]
)
api_router.include_router(refunds_router, prefix="", tags=["refunds"])
api_router.include_router(
    driver_earnings_router, prefix="/drivers", tags=["driver-earnings"]
)

# Notifications (Milestone 11, Checkpoint 11C & 11F)
api_router.include_router(
    notifications_router, prefix="/notifications", tags=["notifications"]
)
api_router.include_router(
    admin_notifications_router,
    prefix="/admin/notifications",
    tags=["admin-notifications"],
)
