"""Submissões mais recentes de uma competição (lista no Redis, com fallback no Mongo)."""
import json
import logging

from bson import ObjectId
from redis.exceptions import RedisError

from .. import cache, db
from ..config import settings
from . import lookup, ranking

log = logging.getLogger("arenacode.recent")


async def _redis_recent(c: str, limit: int):
    async with cache.client.pipeline(transaction=False) as pipe:
        pipe.exists(cache.k_ready(c))
        pipe.lrange(cache.k_recent(c), 0, limit - 1)
        ready, raw = await pipe.execute()
    if not ready:
        return None
    return [json.loads(x) for x in raw]


async def recent_submissions(cid: ObjectId, limit: int) -> list[dict]:
    c = str(cid)
    # A lista só guarda as últimas N; pedidos maiores vão direto ao Mongo.
    if limit <= settings.recent_cache_size:
        try:
            items = await _redis_recent(c, limit)
            if items is None and (await ranking.rebuild(cid)) is not None:
                items = await _redis_recent(c, limit)
            if items is not None:
                return items
        except RedisError as e:
            log.warning("Redis indisponível em recentes; usando Mongo: %s", e)

    await lookup.require_competition(cid)
    cursor = db.submissions().find({"competition_id": cid}, {"code": 0}).sort("_id", -1).limit(limit)
    docs = await cursor.to_list(length=limit)
    names = await lookup.names_for(cid, list({str(d["participant_id"]) for d in docs}))
    return [lookup.submission_summary(d, names.get(str(d["participant_id"]))) for d in docs]
