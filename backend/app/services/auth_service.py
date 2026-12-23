"""Authentication, role authorization and account management.

Passwords are hashed with Argon2id; access tokens are short-lived HS256 JWTs.
The caller-supplied reviewer identity is never trusted: routes derive it from
the authenticated user.
"""

from __future__ import annotations

import os
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.admin_audit_event import AdminAuditEvent
from app.models.user import ROLES, User

JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_MINUTES = int(os.getenv("JWT_ACCESS_TOKEN_MINUTES", "30"))
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 60

_hasher = PasswordHasher()  # Argon2id by default
# Used to equalize timing when an account does not exist.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing-1")
_login_attempts: dict[str, deque[float]] = defaultdict(deque)


class AuthError(ValueError):
    """Invalid credentials, policy violation or forbidden account change."""


class RateLimitError(AuthError):
    """Too many login attempts in the current window."""


@dataclass(frozen=True)
class Actor:
    """Who performed an action, as established by authentication."""

    user_id: int | None
    identifier: str
    role: str | None = None


def actor_for(user: User) -> Actor:
    return Actor(user_id=user.id, identifier=user.email, role=user.role)


# --------------------------------------------------------------------------- passwords


def normalize_email(email: str) -> str:
    return " ".join(str(email or "").split()).lower()


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise AuthError(f"password must be at most {MAX_PASSWORD_LENGTH} characters")
    classes = sum(bool(re.search(pattern, password)) for pattern in (
        r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]",
    ))
    if classes < 3:
        raise AuthError(
            "password must use at least three of: lowercase, uppercase, digit, symbol"
        )


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError):
        return False


# --------------------------------------------------------------------------- tokens


def _jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET", "")
    if not secret:
        raise RuntimeError("JWT_SECRET is not configured")
    return secret


def create_access_token(user: User) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "email": user.email,
        "role": user.role,
        "iat": now,
        "exp": now + timedelta(minutes=ACCESS_TOKEN_MINUTES),
    }
    return jwt.encode(payload, _jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(
            token, _jwt_secret(), algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthError("invalid or expired access token") from exc


# --------------------------------------------------------------------------- rate limiting


def check_login_rate_limit(key: str) -> None:
    window = _login_attempts[key]
    now = time.monotonic()
    while window and now - window[0] > LOGIN_WINDOW_SECONDS:
        window.popleft()
    if len(window) >= LOGIN_MAX_ATTEMPTS:
        raise RateLimitError("too many login attempts; try again later")


def register_failed_login(key: str) -> None:
    _login_attempts[key].append(time.monotonic())


def clear_login_attempts(key: str) -> None:
    _login_attempts.pop(key, None)


def reset_rate_limits() -> None:
    _login_attempts.clear()


# --------------------------------------------------------------------------- audit


def record_admin_event(
    session: Session,
    *,
    action: str,
    actor: User | None = None,
    actor_user_id: int | None = None,
    actor_email: str | None = None,
    actor_role: str | None = None,
    target_user_id: int | None = None,
    previous_state: str | None = None,
    new_state: str | None = None,
    reason: str | None = None,
    metadata: dict | None = None,
) -> None:
    session.add(AdminAuditEvent(
        actor_user_id=actor.id if actor is not None else actor_user_id,
        actor_email=actor.email if actor is not None else actor_email,
        actor_role=actor.role if actor is not None else actor_role,
        action=action,
        target_user_id=target_user_id,
        previous_state=previous_state,
        new_state=new_state,
        reason=reason,
        event_metadata=metadata,
    ))


# --------------------------------------------------------------------------- login


def authenticate_user(session: Session, email: str, password: str,
                      rate_key: str) -> User:
    """Validate credentials and account status; errors never reveal existence."""
    check_login_rate_limit(rate_key)
    normalized = normalize_email(email)
    user = session.scalar(select(User).where(User.email == normalized))

    if user is None:
        verify_password(_DUMMY_HASH, password)  # equalize timing
        valid = False
    else:
        valid = verify_password(user.password_hash, password) and user.is_active

    if not valid:
        register_failed_login(rate_key)
        record_admin_event(
            session, action="login_failed",
            actor_email=normalized or None,
            reason="invalid credentials or inactive account",
        )
        session.commit()
        raise AuthError("invalid email or password")

    clear_login_attempts(rate_key)
    record_admin_event(session, action="login_succeeded", actor=user)
    session.commit()
    return user


# --------------------------------------------------------------------------- accounts


def _get_user(session: Session, user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise LookupError(f"User {user_id} not found")
    return user


def _active_admin_count(session: Session, excluding: User | None = None) -> int:
    users = session.scalars(select(User).where(
        User.role == "admin", User.is_active.is_(True)
    )).all()
    return sum(1 for user in users if excluding is None or user.id != excluding.id)


def create_user(session: Session, *, email: str, password: str, role: str,
                actor: User | None, reason: str = "account created") -> User:
    normalized = normalize_email(email)
    if "@" not in normalized or normalized.startswith("@"):
        raise AuthError("a valid email address is required")
    if role not in ROLES:
        raise AuthError(f"role must be one of {', '.join(ROLES)}")
    if session.scalar(select(User).where(User.email == normalized)):
        raise AuthError("an account with this email already exists")
    validate_password(password)

    user = User(email=normalized, password_hash=hash_password(password), role=role)
    session.add(user)
    session.flush()
    record_admin_event(
        session, action="user_created", actor=actor, target_user_id=user.id,
        new_state=role, reason=reason, metadata={"email": normalized},
    )
    session.commit()
    session.refresh(user)
    return user


def change_role(session: Session, user_id: int, role: str, *, actor: User,
                reason: str) -> User:
    if role not in ROLES:
        raise AuthError(f"role must be one of {', '.join(ROLES)}")
    user = _get_user(session, user_id)
    if user.role == role:
        return user
    if user.role == "admin" and _active_admin_count(session, excluding=user) == 0:
        raise AuthError("cannot change the role of the last active administrator")
    previous = user.role
    user.role = role
    record_admin_event(
        session, action="role_changed", actor=actor, target_user_id=user.id,
        previous_state=previous, new_state=role, reason=reason,
        metadata={"email": user.email},
    )
    session.commit()
    session.refresh(user)
    return user


def set_active(session: Session, user_id: int, active: bool, *, actor: User,
               reason: str) -> User:
    user = _get_user(session, user_id)
    if user.is_active == active:
        return user
    if not active and user.id == actor.id:
        raise AuthError("you cannot deactivate your own account")
    if not active and user.role == "admin" and _active_admin_count(session, excluding=user) == 0:
        raise AuthError("cannot deactivate the last active administrator")
    previous = "active" if user.is_active else "inactive"
    user.is_active = active
    record_admin_event(
        session, action="user_reactivated" if active else "user_deactivated",
        actor=actor, target_user_id=user.id,
        previous_state=previous, new_state="active" if active else "inactive",
        reason=reason, metadata={"email": user.email},
    )
    session.commit()
    session.refresh(user)
    return user


def reset_password(session: Session, user_id: int, new_password: str, *,
                   actor: User, reason: str) -> User:
    user = _get_user(session, user_id)
    validate_password(new_password)
    user.password_hash = hash_password(new_password)
    record_admin_event(
        session, action="password_reset", actor=actor, target_user_id=user.id,
        reason=reason, metadata={"email": user.email},
    )
    session.commit()
    session.refresh(user)
    return user


def bootstrap_admin(session: Session, *, email: str, password: str) -> User:
    """Create the first administrator. Refuses if any administrator exists."""
    existing = session.scalar(select(User).where(User.role == "admin"))
    if existing is not None:
        raise AuthError("an administrator already exists; refusing to bootstrap")
    normalized = normalize_email(email)
    if "@" not in normalized:
        raise AuthError("a valid email address is required")
    validate_password(password)
    user = User(email=normalized, password_hash=hash_password(password), role="admin")
    session.add(user)
    session.flush()
    record_admin_event(
        session, action="admin_bootstrapped", target_user_id=user.id,
        new_state="admin", reason="initial administrator bootstrap",
        metadata={"email": normalized},
    )
    session.commit()
    session.refresh(user)
    return user


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.email)))
