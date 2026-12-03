"""
RideFlow — Server-Authoritative Fare Engine (Milestone 10, Phase 1)

Pure, deterministic fare calculation using:
- Integer minor units (INR paise) for all persisted monetary outputs
- Python `Decimal` for intermediate calculations
- `ROUND_HALF_UP` for final paise rounding
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math
from typing import Any

from app.core.config import settings
from app.modules.rides.models import RideType


class FareEngineError(Exception):
    """Base exception for fare engine validation and calculation errors."""


class InvalidPricingConfigError(FareEngineError):
    """Raised when pricing configuration values are invalid or negative."""


class InvalidFareInputError(FareEngineError):
    """Raised when fare inputs (coordinates, distance, duration, surge) are invalid."""


@dataclass(frozen=True)
class RidePricingRule:
    """Validated pricing rule for a specific `RideType`."""

    ride_type: RideType
    currency: str
    base_fare_paise: int
    per_km_paise: int
    per_minute_paise: int
    minimum_fare_paise: int
    platform_fee_paise: int

    def __post_init__(self) -> None:
        if not isinstance(self.currency, str) or len(self.currency) != 3 or not self.currency.isalpha():
            raise InvalidPricingConfigError("currency must be a 3-letter ISO code.")
        for field_name in (
            "base_fare_paise",
            "per_km_paise",
            "per_minute_paise",
            "minimum_fare_paise",
            "platform_fee_paise",
        ):
            val = getattr(self, field_name)
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                raise InvalidPricingConfigError(f"{field_name} must be a non-negative integer.")


@dataclass(frozen=True)
class FareBreakdown:
    """Deterministic integer-paise fare breakdown produced by `FareEngine`."""

    ride_type: RideType
    currency: str
    distance_meters: float
    duration_seconds: int
    base_fare_paise: int
    distance_fare_paise: int
    time_fare_paise: int
    platform_fee_paise: int
    cancellation_fee_paise: int
    total_amount_paise: int
    surge_multiplier: Decimal
    minimum_fare_applied: bool
    pricing_snapshot: dict[str, Any]


def get_pricing_rule_for_ride_type(ride_type: RideType) -> RidePricingRule:
    """Build and validate the `RidePricingRule` for `ride_type` from `Settings`."""
    mapping = {
        RideType.STANDARD: (
            settings.FARE_STANDARD_BASE_PAISE,
            settings.FARE_STANDARD_PER_KM_PAISE,
            settings.FARE_STANDARD_PER_MIN_PAISE,
            settings.FARE_STANDARD_MIN_FARE_PAISE,
        ),
        RideType.PREMIUM: (
            settings.FARE_PREMIUM_BASE_PAISE,
            settings.FARE_PREMIUM_PER_KM_PAISE,
            settings.FARE_PREMIUM_PER_MIN_PAISE,
            settings.FARE_PREMIUM_MIN_FARE_PAISE,
        ),
        RideType.XL: (
            settings.FARE_XL_BASE_PAISE,
            settings.FARE_XL_PER_KM_PAISE,
            settings.FARE_XL_PER_MIN_PAISE,
            settings.FARE_XL_MIN_FARE_PAISE,
        ),
    }
    if ride_type not in mapping:
        raise InvalidPricingConfigError(f"Unsupported ride_type: {ride_type!r}")
    base_p, per_km_p, per_min_p, min_p = mapping[ride_type]
    return RidePricingRule(
        ride_type=ride_type,
        currency=settings.FARE_CURRENCY,
        base_fare_paise=base_p,
        per_km_paise=per_km_p,
        per_minute_paise=per_min_p,
        minimum_fare_paise=min_p,
        platform_fee_paise=settings.FARE_PLATFORM_FEE_PAISE,
    )


class FareEngine:
    """Stateless server-authoritative fare calculation engine."""

    @staticmethod
    def calculate(
        *,
        rule: RidePricingRule,
        distance_meters: float,
        duration_seconds: int | float,
        surge_multiplier: Decimal | None = None,
        cancellation_fee_paise: int = 0,
    ) -> FareBreakdown:
        """
        Compute a deterministic integer-paise `FareBreakdown` using `Decimal`
        intermediate math and `ROUND_HALF_UP` rounding.
        """
        if (
            isinstance(distance_meters, bool)
            or not isinstance(distance_meters, (int, float))
            or not math.isfinite(distance_meters)
            or distance_meters < 0.0
        ):
            raise InvalidFareInputError("distance_meters must be finite and >= 0.")

        if (
            isinstance(duration_seconds, bool)
            or not isinstance(duration_seconds, (int, float))
            or not math.isfinite(duration_seconds)
            or duration_seconds < 0
        ):
            raise InvalidFareInputError("duration_seconds must be finite and >= 0.")

        if (
            isinstance(cancellation_fee_paise, bool)
            or not isinstance(cancellation_fee_paise, int)
            or cancellation_fee_paise < 0
        ):
            raise InvalidFareInputError("cancellation_fee_paise must be >= 0.")

        eff_surge = (
            surge_multiplier
            if surge_multiplier is not None
            else settings.FARE_DEFAULT_SURGE_MULTIPLIER
        )
        try:
            eff_surge = Decimal(eff_surge).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise InvalidFareInputError("Invalid surge_multiplier.") from exc

        if not eff_surge.is_finite() or eff_surge < Decimal("1.00"):
            raise InvalidFareInputError("surge_multiplier must be finite and >= 1.00.")

        dist_dec = Decimal(str(distance_meters))
        dur_dec = Decimal(str(duration_seconds))

        distance_km = dist_dec / Decimal("1000")
        duration_min = dur_dec / Decimal("60")

        distance_fare_paise = int(
            (distance_km * Decimal(rule.per_km_paise)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
        time_fare_paise = int(
            (duration_min * Decimal(rule.per_minute_paise)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )

        raw_subtotal = Decimal(rule.base_fare_paise + distance_fare_paise + time_fare_paise)
        surged_subtotal = int(
            (raw_subtotal * eff_surge).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
        minimum_fare_applied = surged_subtotal < rule.minimum_fare_paise
        ride_fare_after_min = max(surged_subtotal, rule.minimum_fare_paise)
        total_amount_paise = (
            ride_fare_after_min + rule.platform_fee_paise + cancellation_fee_paise
        )

        snapshot: dict[str, Any] = {
            "ride_type": rule.ride_type.value,
            "currency": rule.currency,
            "base_fare_paise": rule.base_fare_paise,
            "per_km_paise": rule.per_km_paise,
            "per_minute_paise": rule.per_minute_paise,
            "minimum_fare_paise": rule.minimum_fare_paise,
            "platform_fee_paise": rule.platform_fee_paise,
            "surge_multiplier": str(eff_surge),
            "minimum_fare_applied": minimum_fare_applied,
        }

        return FareBreakdown(
            ride_type=rule.ride_type,
            currency=rule.currency,
            distance_meters=float(distance_meters),
            duration_seconds=int(round(duration_seconds)),
            base_fare_paise=rule.base_fare_paise,
            distance_fare_paise=distance_fare_paise,
            time_fare_paise=time_fare_paise,
            platform_fee_paise=rule.platform_fee_paise,
            cancellation_fee_paise=cancellation_fee_paise,
            total_amount_paise=total_amount_paise,
            surge_multiplier=eff_surge,
            minimum_fare_applied=minimum_fare_applied,
            pricing_snapshot=snapshot,
        )
