"""
RideFlow — Users Domain Schemas (Milestone 4, Phase 3)
"""

from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict, EmailStr

from app.modules.users.models import UserRole


class UserRead(BaseModel):
    """Public/authenticated representation of a User (never exposes hashed_password)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    role: UserRole
    is_active: bool
    created_at: datetime
    updated_at: datetime
