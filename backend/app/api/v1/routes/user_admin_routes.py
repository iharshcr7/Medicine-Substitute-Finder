"""Administrator-only account management."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.dependencies import admin_access
from app.database.connection import get_db
from app.models.user import User
from app.schemas.auth_schema import (
    PasswordResetRequest,
    UserCreateRequest,
    UserOut,
    UserUpdateRequest,
)
from app.services import auth_service

router = APIRouter(prefix="/api/v1/admin/users", tags=["admin-users"])


@router.get("", response_model=list[UserOut])
def list_users(admin: User = Depends(admin_access),
               db: Session = Depends(get_db)) -> list[UserOut]:
    return auth_service.list_users(db)


@router.post("", response_model=UserOut, status_code=201)
def create_user(payload: UserCreateRequest, admin: User = Depends(admin_access),
                db: Session = Depends(get_db)) -> UserOut:
    try:
        return auth_service.create_user(
            db, email=payload.email, password=payload.password,
            role=payload.role, actor=admin, reason=payload.reason,
        )
    except auth_service.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: int, payload: UserUpdateRequest,
                admin: User = Depends(admin_access),
                db: Session = Depends(get_db)) -> UserOut:
    if payload.role is None and payload.is_active is None:
        raise HTTPException(status_code=400, detail="Provide role or is_active")
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=404, detail="User not found")
    try:
        user = db.get(User, user_id)
        if payload.role is not None:
            user = auth_service.change_role(
                db, user_id, payload.role, actor=admin, reason=payload.reason
            )
        if payload.is_active is not None:
            user = auth_service.set_active(
                db, user_id, payload.is_active, actor=admin, reason=payload.reason
            )
    except auth_service.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return user


@router.post("/{user_id}/reset-password", response_model=UserOut)
def reset_password(user_id: int, payload: PasswordResetRequest,
                   admin: User = Depends(admin_access),
                   db: Session = Depends(get_db)) -> UserOut:
    try:
        return auth_service.reset_password(
            db, user_id, payload.new_password, actor=admin, reason=payload.reason
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except auth_service.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
