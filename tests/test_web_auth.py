from app.web import SESSION_COOKIE
from tests.web_helpers import form_fields, login


async def test_browser_login_sets_an_httponly_cookie_and_api_still_needs_bearer(
    client, actors
):
    response = await login(client)
    assert SESSION_COOKIE in client.cookies
    assert any(
        "httponly" in cookie.lower() and "samesite=strict" in cookie.lower()
        for cookie in response.headers.get_list("set-cookie")
    )
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_login_without_a_bound_csrf_cookie_is_rejected(client, actors):
    page = await client.get("/login")
    token = form_fields(page)["csrf"]
    client.cookies.clear()
    response = await client.post(
        "/login", data={"username": "buyer", "password": "demo-password", "csrf": token}
    )
    assert response.status_code == 403
    assert SESSION_COOKIE not in client.cookies


async def test_old_form_is_invalid_after_login_and_new_form_can_logout(client, actors):
    page = await client.get("/login")
    old_token = form_fields(page)["csrf"]
    await client.post(
        "/login",
        data={"username": "buyer", "password": "demo-password", "csrf": old_token},
    )
    assert (await client.post("/logout", data={"csrf": old_token})).status_code == 403
    new_page = await client.get("/login")
    assert (
        await client.post("/logout", data={"csrf": form_fields(new_page)["csrf"]})
    ).status_code == 303
    assert SESSION_COOKIE not in client.cookies
