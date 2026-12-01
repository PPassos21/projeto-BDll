import logging

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query
from pymongo.errors import DuplicateKeyError
from redis.exceptions import RedisError

from .. import cache, db
from ..schemas import ParticipantIn, ParticipantOut
from ..services import lookup
from ..utils import oid, to_public, utcnow

log = logging.getLogger("arenacode.participants")
router = APIRouter(prefix="/competitions/{competition_id}/participants", tags=["Participantes"])


@router.post("", response_model=ParticipantOut, status_code=201, summary="Cadastrar participante na competição")
async def register_participant(competition_id: str, body: ParticipantIn):
    cid = oid(competition_id, "competition_id")
    await lookup.require_competition(cid)

    now = utcnow()
    doc = {"_id": ObjectId(), "competition_id": cid, "name": body.name, "handle": body.handle, "created_at": now}
    try:
        await db.participants().insert_one(doc)
    except DuplicateKeyError:
        # Quem garante a unicidade é o ÍNDICE ÚNICO do Mongo (atômico), não um "if" na aplicação:
        # dois cadastros simultâneos do mesmo handle nunca passam os dois.
        raise HTTPException(status_code=409, detail="Já existe participante com este handle na competição")

    c, p = str(cid), str(doc["_id"])
    try:
        async with cache.client.pipeline(transaction=False) as pipe:
            pipe.hset(cache.k_names(c), p, body.name)
            # Já entra no ranking com 0 ponto. NX = só adiciona se ainda não existir.
            pipe.zadd(cache.k_ranking(c), {p: cache.composite(0, int(now.timestamp()))}, nx=True)
            await pipe.execute()
    except RedisError as e:
        log.warning("Redis indisponível ao cadastrar participante (reconstruído sob demanda): %s", e)
    return to_public(doc)


@router.get("", response_model=list[ParticipantOut], summary="Listar participantes da competição")
async def list_participants(competition_id: str, limit: int = Query(100, ge=1, le=500), after: str | None = None):
    cid = oid(competition_id, "competition_id")
    query: dict = {"competition_id": cid}
    if after:
        query["_id"] = {"$gt": oid(after, "after")}  # paginação por cursor (não usa skip)
    docs = await db.participants().find(query).sort("_id", 1).limit(limit).to_list(length=limit)
    return [to_public(d) for d in docs]


@router.get("/{participant_id}", response_model=ParticipantOut, summary="Consultar participante")
async def get_participant(competition_id: str, participant_id: str):
    doc = await db.participants().find_one(
        {"_id": oid(participant_id, "participant_id"), "competition_id": oid(competition_id, "competition_id")}
    )
    if doc is None:
        raise HTTPException(status_code=404, detail="Participante não encontrado nesta competição")
    return to_public(doc)
