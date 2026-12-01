from fastapi import APIRouter, HTTPException, Query
from redis.exceptions import RedisError

from ..schemas import ParticipantScore, RankingPage
from ..services import ranking as ranking_service
from ..utils import oid

router = APIRouter(prefix="/competitions/{competition_id}", tags=["Ranking e pontuação"])


@router.get("/ranking", response_model=RankingPage, summary="Ranking da competição (paginado)")
async def get_ranking(competition_id: str, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500)):
    return await ranking_service.ranking_page(oid(competition_id, "competition_id"), offset, limit)


@router.get("/ranking/top", response_model=RankingPage, summary="Primeiros colocados")
async def get_top(competition_id: str, n: int = Query(10, ge=1, le=100)):
    return await ranking_service.ranking_page(oid(competition_id, "competition_id"), 0, n)


@router.get(
    "/participants/{participant_id}/score",
    response_model=ParticipantScore,
    summary="Pontuação, posição e melhor nota por problema de um participante",
)
async def get_score(competition_id: str, participant_id: str):
    return await ranking_service.participant_score(
        oid(competition_id, "competition_id"), oid(participant_id, "participant_id")
    )


@router.post("/ranking/rebuild", summary="Reconstruir ranking no Redis a partir do Mongo (reparo)")
async def rebuild_ranking(competition_id: str):
    cid = oid(competition_id, "competition_id")
    try:
        n = await ranking_service.rebuild(cid)
    except RedisError as e:
        raise HTTPException(status_code=503, detail=f"Redis indisponível: {e}")
    if n is None:
        raise HTTPException(status_code=409, detail="Já existe uma reconstrução em andamento")
    return {"competition_id": str(cid), "participants_rebuilt": n}
