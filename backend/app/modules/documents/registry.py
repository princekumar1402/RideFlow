"""
RideFlow — Configurable KYC Document-Type Registry (Milestone 16)

Allows enabling additional Driver/Vehicle document categories in configuration
without requiring PostgreSQL ENUM migrations.
"""

from dataclasses import dataclass

from app.modules.documents.models import KycOwnerType

DEFAULT_ALLOWED_MIME_TYPES: frozenset[str] = frozenset(
    {"image/jpeg", "image/png", "application/pdf"}
)


@dataclass(frozen=True)
class DocumentCategorySpec:
    key: str
    owner_type: KycOwnerType
    label: str
    enabled: bool
    supports_expiry: bool = True
    allowed_mime_types: frozenset[str] = DEFAULT_ALLOWED_MIME_TYPES


DOCUMENT_CATEGORY_REGISTRY: dict[str, DocumentCategorySpec] = {
    # --- Enabled in M16 ---
    "driving_license": DocumentCategorySpec(
        key="driving_license",
        owner_type=KycOwnerType.DRIVER,
        label="Driving Licence",
        enabled=True,
        supports_expiry=True,
    ),
    "registration_certificate": DocumentCategorySpec(
        key="registration_certificate",
        owner_type=KycOwnerType.VEHICLE,
        label="Registration Certificate (RC)",
        enabled=True,
        supports_expiry=True,
    ),
    # --- Deferred Categories (ready to enable later without DB enum changes) ---
    "identity_document": DocumentCategorySpec(
        key="identity_document",
        owner_type=KycOwnerType.DRIVER,
        label="Identity Document",
        enabled=False,
        supports_expiry=True,
    ),
    "address_proof": DocumentCategorySpec(
        key="address_proof",
        owner_type=KycOwnerType.DRIVER,
        label="Address Proof",
        enabled=False,
        supports_expiry=False,
    ),
    "profile_photo": DocumentCategorySpec(
        key="profile_photo",
        owner_type=KycOwnerType.DRIVER,
        label="Profile Photograph",
        enabled=False,
        supports_expiry=False,
        allowed_mime_types=frozenset({"image/jpeg", "image/png"}),
    ),
    "vehicle_insurance": DocumentCategorySpec(
        key="vehicle_insurance",
        owner_type=KycOwnerType.VEHICLE,
        label="Vehicle Insurance",
        enabled=False,
        supports_expiry=True,
    ),
    "pollution_certificate": DocumentCategorySpec(
        key="pollution_certificate",
        owner_type=KycOwnerType.VEHICLE,
        label="Pollution Certificate (PUC)",
        enabled=False,
        supports_expiry=True,
    ),
    "fitness_permit": DocumentCategorySpec(
        key="fitness_permit",
        owner_type=KycOwnerType.VEHICLE,
        label="Fitness / Commercial Permit",
        enabled=False,
        supports_expiry=True,
    ),
}


def resolve_enabled_category(
    category: str,
    *,
    expected_owner_type: KycOwnerType,
) -> DocumentCategorySpec:
    """Validate that `category` exists, is enabled, and matches `expected_owner_type`."""
    normalized = category.strip().lower()
    spec = DOCUMENT_CATEGORY_REGISTRY.get(normalized)
    if spec is None or not spec.enabled:
        raise ValueError(f"Unsupported or disabled document category: '{category}'.")
    if spec.owner_type != expected_owner_type:
        raise ValueError(
            f"Document category '{normalized}' is not valid for {expected_owner_type.value} uploads."
        )
    return spec
