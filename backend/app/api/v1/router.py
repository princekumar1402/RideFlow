"""
RideFlow — Versioned API Router (v1)

Each domain module registers its own router here via include_router().
Adding a module's routes is a one-line change, keeping main.py clean.
"""

from fastapi import APIRouter

from app.api.v1.endpoints.health import router as health_router

api_router = APIRouter()

# Health / observability — always first so ops tools can find it easily.
api_router.include_router(health_router, prefix="/health", tags=["health"])

# Domain module routers will be added here as milestones progress, e.g.:
# from app.modules.auth.router import router as auth_router
# api_router.include_router(auth_router, prefix="/auth", tags=["auth"])
