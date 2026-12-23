"""Authentication and role dependencies for FastAPI routes."""

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.models.user import User
from app.services import auth_service

_bearer = HTTPBearer(auto_error=False)

READ_ROLES = ("admin", "reviewer", "read_only")
WRITE_ROLES = ("admin", "reviewer")
ADMIN_ROLES = ("admin",)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise _unauthorized("Authentication required")
    try:
        payload = auth_service.decode_access_token(credentials.credentials)
    except auth_service.AuthError as exc:
        raise _unauthorized("Invalid or expired access token") from exc
    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError) as exc:
        raise _unauthorized("Invalid access token subject") from exc
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized("Account is not active")
    return user


def require_roles(*roles: str):
    def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(
                status_code=403, detail="Insufficient permissions for this operation"
            )
        return user

    return dependency


read_access = require_roles(*READ_ROLES)
write_access = require_roles(*WRITE_ROLES)
admin_access = require_roles(*ADMIN_ROLES)
