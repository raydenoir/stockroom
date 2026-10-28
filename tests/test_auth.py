from datetime import UTC, datetime, timedelta

import jwt


async def test_login_and_user_response_do_not_leak_password_hash(client, actors):
    response = await client.post(
        "/api/auth/token", json={"username": "buyer", "password": "demo-password"}
    )
    assert response.status_code == 200
    token = response.json()["access_token"]
    user = await client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert user.status_code == 200
    assert user.json()["role"] == "customer"
    assert "password_hash" not in user.json()


async def test_unknown_login_and_wrong_password_share_error(client, actors):
    responses = [
        await client.post(
            "/api/auth/token", json={"username": username, "password": "wrong"}
        )
        for username in ("buyer", "missing")
    ]
    assert [response.status_code for response in responses] == [401, 401]
    assert responses[0].json() == responses[1].json()


async def test_missing_and_expired_token_are_rejected(client, actors, settings):
    assert (await client.get("/api/auth/me")).status_code == 401
    token = jwt.encode(
        {
            "sub": str(actors["buyer"].id),
            "iss": "stockroom",
            "iat": datetime.now(UTC) - timedelta(hours=2),
            "exp": datetime.now(UTC) - timedelta(hours=1),
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )
    response = await client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401
