from fastapi import FastAPI

app = FastAPI(title="Stockroom")


@app.get("/health", summary="Проверка API")
async def health() -> dict[str, str]:
    return {"status": "ok"}

