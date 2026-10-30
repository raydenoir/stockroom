import pytest


@pytest.mark.parametrize(
    "password", ["private-marker-" * 100, {"secret": "private-marker"}]
)
async def test_validation_does_not_echo_password_or_nested_context(
    client, password, caplog
):
    response = await client.post(
        "/api/auth/token", json={"username": "buyer", "password": password}
    )
    assert response.status_code == 422
    assert "private-marker" not in response.text
    assert "private-marker" not in caplog.text
    errors = response.json()["detail"]
    assert any(item["loc"][-1] == "password" for item in errors)
    assert all(set(item) == {"loc", "msg", "type"} for item in errors)
