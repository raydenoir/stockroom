from uuid import uuid4

from app.demo_data import PRODUCT_ID, STORE_ID


async def test_catalog_shows_available_stock(client, actors):
    response = await client.get(f"/api/stores/{STORE_ID}/products")
    assert response.status_code == 200
    products = {item["id"]: item for item in response.json()}
    assert products[str(PRODUCT_ID)]["available"] == 5
    assert products[str(PRODUCT_ID)]["price_minor"] == 350000
    assert "reserved" not in products[str(PRODUCT_ID)]


async def test_unknown_store_is_not_an_empty_catalog(client, database):
    response = await client.get(f"/api/stores/{uuid4()}/products")
    assert response.status_code == 404
