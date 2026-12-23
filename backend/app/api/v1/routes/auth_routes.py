"""Login and current-account endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.database.connection import get_db
from app.models.user import User
from app.schemas.auth_schema import LoginRequest, TokenResponse, UserOut
from app.services import auth_service

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request,
          db: Session = Depends(get_db)) -> TokenResponse:
    client = request.client.host if request.client else "unknown"
    rate_key = f"{auth_service.normalize_email(payload.email)}|{client}"
    try:
        user = auth_service.authenticate_user(
            db, payload.email, payload.password, rate_key
        )
    except auth_service.RateLimitError as exc:
        raise HTTPException(
            status_code=429, detail="Too many login attempts; try again later"
        ) from exc
    except auth_service.AuthError as exc:
        # Generic: never reveal whether the account exists or is inactive.
        raise HTTPException(
            status_code=401, detail="Invalid email or password"
        ) from exc
    return TokenResponse(
        access_token=auth_service.create_access_token(user),
        expires_in_minutes=auth_service.ACCESS_TOKEN_MINUTES,
        user=UserOut.model_validate(user),
    )


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return user
