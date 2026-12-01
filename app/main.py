import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from . import cache, db
from .routers import competitions, participants, ranking, submissions

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Executa uma vez POR PROCESSO (worker): abre os pools de conexão e garante os índices.
    await db.connect()
    await cache.connect()
    yield
    await cache.close()
    await db.close()


app = FastAPI(
    title="ArenaCode API",
    version="1.0.0",
    description=(
        "Plataforma de competições de programação.\n\n"
        "**MongoDB** = fonte da verdade (competições, participantes, submissões para auditoria).\n"
        "**Redis** = estado derivado e rápido (ranking, pontuação, submissões recentes)."
    ),
    lifespan=lifespan,
)

app.include_router(competitions.router)
app.include_router(participants.router)
app.include_router(submissions.router)
app.include_router(ranking.router)


@app.get("/health", tags=["Infra"], summary="Saúde da API e dependências")
async def health():
    status = {"mongo": "ok", "redis": "ok"}
    try:
        await db.ping()
    except Exception:
        status["mongo"] = "down"
    try:
        await cache.client.ping()
    except Exception:
        status["redis"] = "down"
    # Mongo fora = API não serve. Redis fora = degradada (fallback para o Mongo), mas ainda funciona.
    code = 200 if status["mongo"] == "ok" else 503
    return JSONResponse({"status": "ok" if all(v == "ok" for v in status.values()) else "degraded", **status}, status_code=code)
