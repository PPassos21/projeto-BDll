"""Consultas auxiliares: existência de competição/participante, nomes e resumo de submissão.

Padrão usado aqui (cache-aside): tenta o Redis; se não achar (ou se o Redis cair),
vai ao Mongo (fonte da verdade) e repovoa o Redis. O Redis NUNCA é obrigatório.
"""
import logging

from bson import ObjectId
from fastapi import HTTPException
from redis.exceptions import RedisError

from .. import cache, db

log = logging.getLogger("arenacode.lookup")


async def require_competition(cid: ObjectId) -> None:
    if await db.competitions().find_one({"_id": cid}, {"_id": 1}) is None:
        raise HTTPException(status_code=404, detail="Competição não encontrada")


async def get_name(cid: ObjectId, pid: ObjectId) -> str:
    """Devolve o nome do participante OU 404 se ele não pertence à competição.

    Serve a dois propósitos num só round-trip: validar o vínculo participante<->competição
    (checagem feita em TODA submissão) e obter o nome para o resumo das submissões recentes.
    """
    c, p = str(cid), str(pid)
    try:
        name = await cache.client.hget(cache.k_names(c), p)
        if name is not None:
            return name
    except RedisError as e:
        log.warning("Redis indisponível em get_name; usando Mongo: %s", e)

    doc = await db.participants().find_one({"_id": pid, "competition_id": cid}, {"name": 1})
    if doc is None:
        raise HTTPException(status_code=404, detail="Participante não encontrado nesta competição")
    try:
        await cache.client.hset(cache.k_names(c), p, doc["name"])
    except RedisError:
        pass
    return doc["name"]


async def names_for(cid: ObjectId, pids: list[str]) -> dict[str, str]:
    """Nomes de vários participantes: 1 HMGET no Redis; só o que faltar vai ao Mongo."""
    out: dict[str, str] = {}
    if not pids:
        return out
    c = str(cid)
    try:
        values = await cache.client.hmget(cache.k_names(c), pids)
        out = {p: v for p, v in zip(pids, values) if v is not None}
    except RedisError as e:
        log.warning("Redis indisponível em names_for; usando Mongo: %s", e)

    missing = [p for p in pids if p not in out]
    if missing:
        cursor = db.participants().find(
            {"_id": {"$in": [ObjectId(p) for p in missing]}, "competition_id": cid}, {"name": 1}
        )
        docs = await cursor.to_list(length=len(missing))
        found = {str(d["_id"]): d["name"] for d in docs}
        out.update(found)
        if found:
            try:
                await cache.client.hset(cache.k_names(c), mapping=found)
            except RedisError:
                pass
    return out


def submission_summary(doc: dict, participant_name: str | None) -> dict:
    """Versão enxuta da submissão (SEM o código-fonte) usada na lista de recentes.
    Mantém a lista do Redis pequena: ~200 bytes por item em vez de até 100 KB."""
    return {
        "id": str(doc["_id"]),
        "participant_id": str(doc["participant_id"]),
        "participant_name": participant_name,
        "problem_id": doc["problem_id"],
        "language": doc["language"],
        "score": doc["score"],
        "verdict": doc["verdict"],
        "submitted_at": doc["submitted_at"].isoformat(),
    }
