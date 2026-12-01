"""Ranking e pontuação.

REGRA DE PONTUAÇÃO: a pontuação de um participante é a SOMA da MELHOR nota de cada problema.
(Reenviar uma solução pior não prejudica; melhorar uma solução só soma a diferença.)
DESEMPATE: quem alcançou a pontuação primeiro fica à frente.

Três caminhos de leitura, do mais rápido ao mais lento:
  1. Redis (caminho normal): O(log N), não toca no Mongo.
  2. Redis "não pronto" -> reconstrói a partir do Mongo e lê de novo.
  3. Redis fora do ar -> calcula direto do Mongo por agregação (lento, mas correto).
"""
import json
import logging
from typing import Optional

from bson import ObjectId
from fastapi import HTTPException
from redis.exceptions import RedisError

from .. import cache, db
from ..config import settings
from . import lookup

log = logging.getLogger("arenacode.ranking")


# ============================================================================
# ESCRITA: registrar submissão no estado derivado (Redis)
# ============================================================================
async def record_submission(cid: ObjectId, pid: ObjectId, doc: dict, name: str) -> Optional[dict]:
    """Chama o script Lua. Devolve None se o Redis falhar (o Mongo já tem a submissão)."""
    c, p = str(cid), str(pid)
    summary = json.dumps(lookup.submission_summary(doc, name))
    try:
        improved, total = await cache.submit_script(
            keys=[cache.k_best(c, p), cache.k_ranking(c), cache.k_recent(c)],
            args=[
                doc["problem_id"],
                doc["score"],
                int(doc["submitted_at"].timestamp()),
                p,
                summary,
                settings.recent_cache_size,
                cache.SCORE_MULT,
            ],
        )
        return {"improved_best": bool(improved), "current_points": int(total)}
    except RedisError as e:
        log.error("Falha ao atualizar Redis (submissão %s já está no Mongo): %s", doc["_id"], e)
        # Marca o estado derivado como "não confiável": a próxima leitura reconstrói sozinha
        # (se o Redis estiver acessível de novo). Se nem isso funcionar, resta o endpoint de rebuild.
        try:
            await cache.client.delete(cache.k_ready(c))
        except RedisError:
            pass
        return None


# ============================================================================
# FONTE DA VERDADE: calcula o ranking a partir do Mongo
# ============================================================================
async def standings_from_mongo(cid: ObjectId) -> list[dict]:
    """Calcula a classificação completa direto das submissões (usado no rebuild e no fallback).

    1) ordena por nota desc e data asc; agrupa por (participante, problema) pegando $first
       => melhor nota do problema e QUANDO ela foi atingida pela primeira vez;
    2) agrupa por participante somando as melhores notas; "last" = momento da última melhora.
    """
    pipeline = [
        {"$match": {"competition_id": cid}},
        {"$sort": {"score": -1, "submitted_at": 1}},
        {"$group": {
            "_id": {"p": "$participant_id", "problem": "$problem_id"},
            "best": {"$first": "$score"},
            "at": {"$first": "$submitted_at"},
            "n": {"$sum": 1},
        }},
        {"$group": {
            "_id": "$_id.p",
            "problems": {"$push": {"k": "$_id.problem", "v": "$best"}},
            "total": {"$sum": "$best"},
            "last": {"$max": "$at"},
            "subs": {"$sum": "$n"},
        }},
    ]
    cursor = await db.submissions().aggregate(pipeline, allowDiskUse=True)
    by_participant = {}
    async for d in cursor:
        by_participant[str(d["_id"])] = d

    rows = []
    async for p in db.participants().find({"competition_id": cid}, {"name": 1, "created_at": 1}):
        pid = str(p["_id"])
        agg = by_participant.get(pid)
        if agg:
            total, ts = agg["total"], int(agg["last"].timestamp())
            problems = {x["k"]: x["v"] for x in agg["problems"]}
            subs = agg["subs"]
        else:  # participante sem submissões: aparece com 0 pontos
            total, ts = 0, int(p["created_at"].timestamp())
            problems, subs = {}, 0
        rows.append({
            "participant_id": pid, "name": p["name"], "total": total, "problems": problems,
            "subs": subs, "composite": cache.composite(total, ts),
        })
    # Mesma ordem do ZREVRANGE do Redis: score desc e, se idêntico, membro em ordem lexicográfica desc.
    rows.sort(key=lambda r: (r["composite"], r["participant_id"]), reverse=True)
    return rows


# ============================================================================
# RECONSTRUÇÃO do Redis a partir do Mongo
# ============================================================================
async def rebuild(cid: ObjectId) -> Optional[int]:
    """Apaga e recria todo o estado derivado da competição. Devolve nº de participantes,
    ou None se outro processo já está reconstruindo.

    LIMITAÇÃO CONHECIDA: submissões que chegarem DURANTE a reconstrução podem não entrar
    (é uma operação de reparo/cold start, não faz parte do fluxo normal).
    """
    await lookup.require_competition(cid)
    r, c = cache.client, str(cid)

    # SET NX EX = trava distribuída simples; expira sozinha em 60s se o processo morrer.
    if not await r.set(cache.k_lock(c), "1", nx=True, ex=60):
        return None
    try:
        # 1o passo: marcar como "não pronto". Leituras concorrentes passam a usar o fallback do Mongo.
        await r.delete(cache.k_ready(c))
        rows = await standings_from_mongo(cid)
        await r.delete(cache.k_ranking(c), cache.k_names(c), cache.k_recent(c))

        for i in range(0, len(rows), 500):  # lotes: pipelines gigantes travam o Redis
            chunk = rows[i:i + 500]
            async with r.pipeline(transaction=False) as pipe:
                pipe.hset(cache.k_names(c), mapping={x["participant_id"]: x["name"] for x in chunk})
                pipe.zadd(cache.k_ranking(c), {x["participant_id"]: x["composite"] for x in chunk})
                for x in chunk:
                    key = cache.k_best(c, x["participant_id"])
                    pipe.delete(key)
                    pipe.hset(key, mapping={**x["problems"], "__total": x["total"], "__subs": x["subs"]})
                await pipe.execute()

        # Lista de recentes: as N últimas do Mongo (mais nova primeiro).
        names = {x["participant_id"]: x["name"] for x in rows}
        cursor = db.submissions().find({"competition_id": cid}, {"code": 0}).sort("_id", -1).limit(settings.recent_cache_size)
        docs = await cursor.to_list(length=settings.recent_cache_size)
        if docs:
            await r.rpush(
                cache.k_recent(c),
                *[json.dumps(lookup.submission_summary(d, names.get(str(d["participant_id"])))) for d in docs],
            )

        await r.set(cache.k_ready(c), "1")  # só agora o estado é confiável
        return len(rows)
    finally:
        try:
            await r.delete(cache.k_lock(c))
        except RedisError:
            pass


# ============================================================================
# LEITURA: ranking paginado / top N
# ============================================================================
async def _redis_page(cid: ObjectId, offset: int, limit: int) -> Optional[dict]:
    c = str(cid)
    async with cache.client.pipeline(transaction=False) as pipe:  # 3 comandos, 1 round-trip
        pipe.exists(cache.k_ready(c))
        pipe.zcard(cache.k_ranking(c))
        pipe.zrevrange(cache.k_ranking(c), offset, offset + limit - 1, withscores=True)
        ready, total, items = await pipe.execute()
    if not ready:
        return None
    names = await lookup.names_for(cid, [m for m, _ in items])
    return {
        "competition_id": c,
        "total_participants": total,
        "offset": offset,
        "limit": limit,
        "entries": [
            {"rank": offset + i + 1, "participant_id": m, "name": names.get(m), "points": cache.total_from_composite(s)}
            for i, (m, s) in enumerate(items)
        ],
    }


async def ranking_page(cid: ObjectId, offset: int, limit: int) -> dict:
    try:
        page = await _redis_page(cid, offset, limit)
        if page is None and (await rebuild(cid)) is not None:
            page = await _redis_page(cid, offset, limit)
        if page is not None:
            return page
    except RedisError as e:
        log.warning("Redis indisponível no ranking; usando fallback do Mongo: %s", e)

    # Fallback: correto, porém O(n submissões).
    await lookup.require_competition(cid)
    rows = await standings_from_mongo(cid)
    return {
        "competition_id": str(cid),
        "total_participants": len(rows),
        "offset": offset,
        "limit": limit,
        "entries": [
            {"rank": offset + i + 1, "participant_id": x["participant_id"], "name": x["name"], "points": x["total"]}
            for i, x in enumerate(rows[offset:offset + limit])
        ],
    }


# ============================================================================
# LEITURA: pontuação de um participante
# ============================================================================
async def _redis_score(c: str, p: str) -> Optional[dict]:
    async with cache.client.pipeline(transaction=False) as pipe:
        pipe.exists(cache.k_ready(c))
        pipe.hgetall(cache.k_best(c, p))
        pipe.zrevrank(cache.k_ranking(c), p)
        pipe.zcard(cache.k_ranking(c))
        ready, best, rank, total_participants = await pipe.execute()
    if not ready:
        return None
    subs = int(best.pop("__subs", 0))
    total = int(best.pop("__total", 0))
    return {
        "participant_id": p,
        "points": total,
        "rank": None if rank is None else rank + 1,
        "total_participants": total_participants,
        "problems": {k: int(v) for k, v in best.items()},
        "submissions_count": subs,
    }


async def participant_score(cid: ObjectId, pid: ObjectId) -> dict:
    name = await lookup.get_name(cid, pid)  # 404 se o participante não for desta competição
    c, p = str(cid), str(pid)
    try:
        data = await _redis_score(c, p)
        if data is None and (await rebuild(cid)) is not None:
            data = await _redis_score(c, p)
        if data is not None:
            data["name"] = name
            return data
    except RedisError as e:
        log.warning("Redis indisponível na pontuação; usando fallback do Mongo: %s", e)

    rows = await standings_from_mongo(cid)
    for i, x in enumerate(rows):
        if x["participant_id"] == p:
            return {
                "participant_id": p, "name": name, "points": x["total"], "rank": i + 1,
                "total_participants": len(rows), "problems": x["problems"], "submissions_count": x["subs"],
            }
    raise HTTPException(status_code=404, detail="Participante não encontrado nesta competição")
