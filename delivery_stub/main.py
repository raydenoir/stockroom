import asyncio
import os
import secrets
from dataclasses import asdict, dataclass
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field


class Mode(BaseModel):
    mode: Literal["ok", "error", "timeout", "invalid", "oversize"] = "ok"
    delay_ms: int = Field(default=0, ge=0, le=10000)
    fail_first: int = Field(default=0, ge=0, le=100)


@dataclass
class ProviderState:
    mode: str = "ok"
    delay_ms: int = 0
    fail_first: int = 0
    calls: int = 0
    active: int = 0
    peak: int = 0
    chunks_sent: int = 0


def create_stub():
    app = FastAPI(title="Delivery provider demo")
    providers = {"north": ProviderState(), "south": ProviderState()}
    control_key = os.environ.get("STUB_CONTROL_KEY", "local-stub-control")

    def require_control_key(x_stub_key: str = Header(default="")):
        if not secrets.compare_digest(x_stub_key, control_key):
            raise HTTPException(403, "invalid control key")

    def find(provider):
        if provider not in providers:
            raise HTTPException(404, "provider not found")
        return providers[provider]

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.post("/control/{provider}", dependencies=[Depends(require_control_key)])
    async def set_mode(provider: str, mode: Mode):
        state = find(provider)
        state.mode, state.delay_ms, state.fail_first = (
            mode.mode,
            mode.delay_ms,
            mode.fail_first,
        )
        state.calls = 0
        state.chunks_sent = 0
        state.peak = state.active
        return asdict(state)

    @app.get("/control/{provider}", dependencies=[Depends(require_control_key)])
    async def get_mode(provider: str):
        return asdict(find(provider))

    @app.get("/providers/{provider}/quote")
    async def quote(provider: str, postcode: str = Query(pattern=r"^[0-9]{6}$")):
        state = find(provider)
        state.calls += 1
        state.active += 1
        state.peak = max(state.peak, state.active)
        mode, delay, fail = state.mode, state.delay_ms, state.calls <= state.fail_first
        if mode == "oversize":

            async def oversized():
                try:
                    for _ in range(1024):
                        state.chunks_sent += 1
                        yield b"x" * 1024
                        await asyncio.sleep(0.002)
                finally:
                    state.active -= 1

            return StreamingResponse(oversized(), media_type="application/json")
        try:
            if delay or mode == "timeout":
                await asyncio.sleep((delay or 2000) / 1000)
            if mode == "error" or fail:
                return JSONResponse({"error": "temporarily unavailable"}, 503)
            if mode == "invalid":
                return {"price_minor": "free", "eta_days": 1}
            return {
                "price_minor": 25000 if provider == "north" else 30000,
                "eta_days": 2 if provider == "north" else 1,
            }
        finally:
            state.active -= 1

    return app


app = create_stub()
