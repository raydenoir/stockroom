from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_user
from app.database import get_db
from app.models import User
from app.order_service import read_order, reserve
from app.schemas import OrderCreate, OrderRead

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post(
    "", response_model=OrderRead, status_code=201, summary="Зарезервировать товары"
)
async def create_order(
    data: OrderCreate,
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    order = await reserve(
        db, user, data, request.app.state.settings.reservation_seconds
    )
    response.headers["Location"] = f"/api/orders/{order.id}"
    return order


@router.get("/{order_id}", response_model=OrderRead, summary="Заказ и его позиции")
async def get_order(
    order_id: UUID,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    return await read_order(db, order_id, user)
