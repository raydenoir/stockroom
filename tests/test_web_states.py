import re
from html import unescape
from html.parser import HTMLParser

from app.demo_data import PRODUCT_ID, STORE_ID
from tests.helpers.orders import make_due, order_body
from tests.web_helpers import form_fields, login


class SelectedOptions(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.selected = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "option" and "selected" in attrs:
            self.selected.append(attrs.get("value"))


async def test_filter_selected_option_matches_the_data_and_url(client, actors, headers):
    created = await client.post(
        "/api/orders", json=order_body(), headers=headers(actors["buyer"])
    )
    await client.post(
        created.headers["Location"] + "/cancel", headers=headers(actors["buyer"])
    )
    await login(client)
    for path in ("/orders", "/orders?status="):
        response = await client.get(path)
        assert response.status_code == 200
        assert SelectedOptions(response.text).selected == [""]
        assert "Отменён" in response.text
    cancelled = await client.get("/orders?status=cancelled")
    assert SelectedOptions(cancelled.text).selected == ["cancelled"]


async def test_stock_error_preserves_the_actual_form_and_updated_balance(
    client, actors
):
    await login(client)
    catalogue = await client.get("/", params={"store_id": str(STORE_ID)})
    # берём hidden поля именно формы клавиатуры выбранного магазина
    forms = re.findall(
        r'<form method="post" action="/reserve".*?</form>', catalogue.text, re.S
    )
    selected = next(form for form in forms if f'value="{PRODUCT_ID}"' in form)

    class Html:
        text = selected

    fields = form_fields(Html())
    fields["quantity"] = "6"
    response = await client.post("/reserve", data=fields)
    assert response.status_code == 409
    assert SelectedOptions(response.text).selected == [str(STORE_ID)]
    assert 'value="6"' in response.text
    assert 'role="alert"' in response.text
    assert "Недостаточно товара" in response.text
    fields["csrf"] = form_fields(response)["csrf"]
    fields["quantity"] = "1"
    assert (await client.post("/reserve", data=fields)).status_code == 303


async def test_overdue_order_explains_pending_release_and_hides_issue_button(
    client, database, actors, headers
):
    created = await client.post(
        "/api/orders", json=order_body(), headers=headers(actors["buyer"])
    )
    await make_due(database, created.json()["id"])
    await login(client, "staff")
    detail = await client.get(created.headers["Location"].replace("/api", ""))
    assert "ожидается освобождение" in detail.text
    assert "Подтвердить выдачу" not in detail.text
    assert re.search(r"\d{2}:\d{2}:\d{2} UTC", detail.text)
    assert '<time datetime="' in detail.text
    queue = await client.get("/staff")
    assert "Срок резерва" in queue.text
    assert "Сотрудник · Центр" in queue.text
    assert 'aria-current="page"' in queue.text
    assert queue.headers["Cache-Control"] == "no-store"
    expired = await client.post(
        created.headers["Location"].replace("/api", "") + "/confirm",
        data={"csrf": form_fields(queue)["csrf"]},
    )
    assert expired.status_code == 409
    assert "Состав заказа" in expired.text
    assert 'role="alert"' in expired.text


async def test_bad_login_keeps_username_but_never_password(client, actors):
    page = await client.get("/login")
    response = await client.post(
        "/login",
        data={
            "username": "buyer",
            "password": "wrong-private-password",
            "csrf": form_fields(page)["csrf"],
        },
    )
    assert response.status_code == 401
    assert 'value="buyer"' in response.text
    assert "wrong-private-password" not in response.text


async def test_selected_filter_survives_next_page_and_return(client, actors, headers):
    for _ in range(21):
        created = await client.post(
            "/api/orders", json=order_body(), headers=headers(actors["buyer"])
        )
        await client.post(
            created.headers["Location"] + "/cancel", headers=headers(actors["buyer"])
        )
    await login(client)
    first = await client.get("/orders?status=cancelled")
    next_url = unescape(
        re.search(r'class="next-page" href="([^"]+)"', first.text).group(1)
    )
    assert "status=cancelled" in next_url
    second = await client.get(next_url)
    assert SelectedOptions(second.text).selected == ["cancelled"]
    first_ids = set(re.findall(r"/orders/([a-f0-9-]{36})", first.text))
    second_ids = set(re.findall(r"/orders/([a-f0-9-]{36})", second.text))
    assert len(first_ids) == 20 and len(second_ids) == 1
    assert not first_ids & second_ids
    returned = await client.get("/orders?status=cancelled")
    assert SelectedOptions(returned.text).selected == ["cancelled"]
    assert set(re.findall(r"/orders/([a-f0-9-]{36})", returned.text)) == first_ids
