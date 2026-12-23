r"""
RideFlow — Safe Admin Bootstrap Script (Milestone 4, Phase 3)

Creates the initial Admin account securely via CLI without exposing any
hardcoded credentials or permitting public Admin registration.

Usage (from RideFlow/backend):
    .\.venv\Scripts\python.exe -m scripts.create_admin

Credentials may be supplied via environment variables:
    RIDEFLOW_ADMIN_EMAIL
    RIDEFLOW_ADMIN_PASSWORD
or entered interactively via secure prompt (`getpass`).

Safeguards:
- Validates email syntax and enforces the project's password policy (6–128 chars).
- Never prints or logs plaintext passwords or hashes.
- Never silently promotes an existing non-admin account; requires explicit
  `--promote-existing` flag (or interactive confirmation when TTY).
"""

import argparse
import asyncio
from dataclasses import dataclass
from getpass import getpass
import os
import sys
from collections.abc import Callable

from email_validator import EmailNotValidError, validate_email
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password, validate_password_policy
from app.database.registry import register_all_models
from app.database.session import async_session_factory, close_db_connection
from app.modules.users.models import UserRole
from app.modules.users.repository import UserRepository

register_all_models()


class AdminBootstrapError(Exception):
    """Raised when admin bootstrap preconditions or validations fail."""


@dataclass(frozen=True)
class AdminBootstrapResult:
    email: str
    action: str  # "created" | "already_admin" | "promoted"


async def bootstrap_admin(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    promote_existing: bool = False,
    confirm_promotion: Callable[[str], bool] | None = None,
) -> AdminBootstrapResult:
    """
    Create an initial Admin user or safely handle an existing account.

    - Validates email format and password policy (never truncates).
    - If email does not exist: creates new active ADMIN account.
    - If email already exists as ADMIN: leaves unchanged and returns "already_admin".
    - If email exists with another role: refuses silent promotion unless
      `promote_existing=True` or `confirm_promotion(email)` explicitly returns True.
    """
    if not isinstance(email, str) or not email.strip():
        raise AdminBootstrapError("Admin email must be provided.")

    try:
        validated = validate_email(email.strip(), check_deliverability=False)
        normalized_email = validated.normalized.strip().lower()
    except EmailNotValidError as exc:
        raise AdminBootstrapError(f"Invalid admin email format: {exc}") from exc

    try:
        validate_password_policy(password)
    except ValueError as exc:
        raise AdminBootstrapError(str(exc)) from exc

    repo = UserRepository(session)
    owns_tx = not session.in_transaction()

    async def _run() -> AdminBootstrapResult:
        existing = await repo.get_by_email(normalized_email)
        if existing is None:
            await repo.create(
                email=normalized_email,
                hashed_password=hash_password(password),
                role=UserRole.ADMIN,
                is_active=True,
            )
            return AdminBootstrapResult(email=normalized_email, action="created")

        if existing.role == UserRole.ADMIN:
            return AdminBootstrapResult(email=normalized_email, action="already_admin")

        # Existing non-admin user: forbid silent promotion
        approved = promote_existing
        if not approved and confirm_promotion is not None:
            approved = confirm_promotion(normalized_email)

        if not approved:
            raise AdminBootstrapError(
                f"Account '{normalized_email}' already exists with role "
                f"'{existing.role.value}'. Refusing silent promotion; pass "
                "--promote-existing to confirm deliberate promotion."
            )

        existing.role = UserRole.ADMIN
        existing.is_active = True
        await session.flush()
        return AdminBootstrapResult(email=normalized_email, action="promoted")

    if owns_tx:
        async with session.begin():
            return await _run()
    else:
        async with session.begin_nested():
            return await _run()


def _interactive_confirm_promotion(email: str) -> bool:
    if not sys.stdin.isatty():
        return False
    answer = input(
        f"User '{email}' already exists with a non-admin role. "
        "Promote to ADMIN? [y/N]: "
    ).strip().lower()
    return answer in {"y", "yes"}


def _resolve_credentials(cli_email: str | None) -> tuple[str, str]:
    email = cli_email or os.environ.get("RIDEFLOW_ADMIN_EMAIL")
    if not email:
        if not sys.stdin.isatty():
            raise AdminBootstrapError(
                "Admin email required via --email or RIDEFLOW_ADMIN_EMAIL."
            )
        email = input("Admin email: ").strip()

    password = os.environ.get("RIDEFLOW_ADMIN_PASSWORD")
    if not password:
        if not sys.stdin.isatty():
            raise AdminBootstrapError(
                "Admin password required via RIDEFLOW_ADMIN_PASSWORD or interactive TTY."
            )
        password = getpass("Admin password (6-128 chars): ")
        confirm = getpass("Confirm admin password: ")
        if password != confirm:
            raise AdminBootstrapError("Passwords do not match.")

    return email, password


async def _main(args: argparse.Namespace) -> int:
    try:
        email, password = _resolve_credentials(args.email)
        async with async_session_factory() as session:
            result = await bootstrap_admin(
                session,
                email=email,
                password=password,
                promote_existing=args.promote_existing,
                confirm_promotion=_interactive_confirm_promotion,
            )
        if result.action == "created":
            print(f"Admin account created for {result.email}.")
        elif result.action == "promoted":
            print(f"Existing account {result.email} deliberately promoted to admin.")
        else:
            print(f"Admin account already exists for {result.email}; no changes made.")
        return 0
    except AdminBootstrapError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        await close_db_connection()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create initial RideFlow Admin user safely.")
    parser.add_argument("--email", help="Admin email (or set RIDEFLOW_ADMIN_EMAIL)")
    parser.add_argument(
        "--promote-existing",
        action="store_true",
        help="Explicitly allow promoting an existing non-admin user to admin",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_main(args)))


if __name__ == "__main__":
    main()
