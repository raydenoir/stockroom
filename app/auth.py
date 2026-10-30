from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from sqlalchemy import select

from app.config import Settings
from app.database import Database
from app.errors import ServiceError
from app.models import User
from app.schemas import ErrorResponse, Login, TokenRead, UserRead, ValidationResponse

password_hash = PasswordHash.recommended()
dummy_hash = password_hash.hash("not-a-stockroom-account")
bearer = HTTPBearer(auto_error=False)
router = APIRouter(
    prefix="/api/auth",
    tags=["auth"],
    responses={
        401: {"model": ErrorResponse, "description": "Неверные данные входа или JWT"},
        422: {"model": ValidationResponse, "description": "Некорректные данные"},
        503: {"model": ErrorResponse, "description": "База временно недоступна"},
    },
)


def create_token(user_id: UUID, settings: Settings) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iat": now,
            "exp": now + timedelta(hours=settings.token_hours),
            "iss": "stockroom",
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )


async def user_from_token(database: Database, settings: Settings, token: str) -> User:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            issuer="stockroom",
            options={"require": ["sub", "iat", "exp", "iss"]},
        )
        user_id = UUID(payload["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise ServiceError(401, "invalid_token", "Сначала войдите в аккаунт") from None
    async with database.sessions() as db:
        user = await db.get(User, user_id)
    if user is None:
        raise ServiceError(401, "invalid_token", "Сначала войдите в аккаунт")
    return user


async def authenticate(database: Database, username: str, password: str) -> User:
    async with database.sessions() as db:
        user = await db.scalar(select(User).where(User.username == username))
    # проверяем пароль и для неизвестного логина, не выдаём его временем ответа
    encoded = user.password_hash if user else dummy_hash
    valid = await run_in_threadpool(password_hash.verify, password, encoded)
    if user is None or not valid:
        raise ServiceError(401, "invalid_credentials", "Неверный логин или пароль")
    return user


async def current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> User:
    if credentials is None:
        raise ServiceError(401, "missing_token", "Нужен Bearer-токен")
    return await user_from_token(
        request.app.state.database, request.app.state.settings, credentials.credentials
    )


@router.post("/token", response_model=TokenRead, summary="Вход по логину и паролю")
async def login(data: Login, request: Request):
    user = await authenticate(
        request.app.state.database, data.username, data.password.get_secret_value()
    )
    return TokenRead(access_token=create_token(user.id, request.app.state.settings))


@router.get("/me", response_model=UserRead, summary="Текущий пользователь")
async def me(user: User = Depends(current_user)):
    return user
