from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas import OrderCreate


@pytest.mark.parametrize("quantity", [0, -1, True, 1.5, "2", 1001])
def test_order_quantity_is_a_positive_integer(quantity):
    with pytest.raises(ValidationError):
        OrderCreate(
            store_id=uuid4(), items=[{"product_id": uuid4(), "quantity": quantity}]
        )


def test_order_rejects_duplicate_products_and_user_override():
    product_id = uuid4()
    with pytest.raises(ValidationError):
        OrderCreate(
            store_id=uuid4(),
            items=[
                {"product_id": product_id, "quantity": 1},
                {"product_id": product_id, "quantity": 2},
            ],
        )
    with pytest.raises(ValidationError):
        OrderCreate(
            store_id=uuid4(),
            user_id=uuid4(),
            items=[
                {"product_id": product_id, "quantity": 1},
            ],
        )
