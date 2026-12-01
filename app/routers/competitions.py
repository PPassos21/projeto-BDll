import logging

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query
from redis.exceptions import RedisError

from .. import cache, db
from ..schemas import CompetitionIn, CompetitionOut
from ..utils import oid, to_public, utcnow

log = logging.getLogger("arenacode.competitions")
router = APIRouter(prefix="/competitions", tags=["Competições"])


@router.post("", response_model=CompetitionOut, status_code=201, summary="Cadastrar competição")
async def create_competition(body: CompetitionIn):
    now = utcnow()
    doc = {
        "_id": ObjectId(),
        "name": body.name,
        "description": body.description,
        "start_at": body.start_at or now,
        "end_at": body.end_at,
        "created_at": now,
    }
    await db.competitions().insert_one(doc)  # 1) fonte da verdade
    try:
        # 2) Competição nova não tem participantes: seu estado derivado (vazio) já está "pronto".
        await cache.client.set(cache.k_ready(str(doc["_id"])), "1")
    except RedisError as e:
        log.warning("Redis indisponível ao criar competição (será reconstruído sob demanda): %s", e)
    return to_public(doc)


@router.get("", response_model=list[CompetitionOut], summary="Listar competições (mais novas primeiro)")
async def list_competitions(limit: int = Query(50, ge=1, le=200)):
    docs = await db.competitions().find().sort("_id", -1).limit(limit).to_list(length=limit)
    return [to_public(d) for d in docs]


@router.get("/{competition_id}", response_model=CompetitionOut, summary="Consultar competição")
async def get_competition(competition_id: str):
    doc = await db.competitions().find_one({"_id": oid(competition_id, "competition_id")})
    if doc is None:
        raise HTTPException(status_code=404, detail="Competição não encontrada")
    return to_public(doc)
