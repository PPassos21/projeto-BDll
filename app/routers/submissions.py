from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query

from .. import db
from ..config import settings
from ..schemas import (SubmissionCreated, SubmissionDetail, SubmissionIn, SubmissionPage, SubmissionSummary)
from ..services import lookup, ranking, recent
from ..utils import oid, to_public, utcnow

router = APIRouter(tags=["Submissões"])


def _verdict(score: int) -> str:
    if score >= settings.max_score_per_problem:
        return "accepted"
    return "partial" if score > 0 else "rejected"


@router.post(
    "/competitions/{competition_id}/participants/{participant_id}/submissions",
    response_model=SubmissionCreated,
    status_code=201,
    summary="Registrar submissão",
)
async def create_submission(competition_id: str, participant_id: str, body: SubmissionIn):
    cid = oid(competition_id, "competition_id")
    pid = oid(participant_id, "participant_id")

    # 1) Valida o vínculo participante<->competição (Redis, ~0,1 ms; Mongo só se faltar no cache).
    name = await lookup.get_name(cid, pid)

    # 2) Grava no Mongo PRIMEIRO. Submissão é registro de auditoria: só existe "de verdade" se o
    #    banco durável confirmou. O horário é do SERVIDOR (o cliente não pode forjar a data).
    doc = {
        "_id": ObjectId(),
        "competition_id": cid,
        "participant_id": pid,
        "problem_id": body.problem_id,
        "language": body.language,
        "code": body.code,
        "score": body.score,
        "verdict": _verdict(body.score),
        "submitted_at": utcnow(),
    }
    await db.submissions().insert_one(doc)

    # 3) Só depois atualiza o estado derivado. Se o Redis falhar, a submissão NÃO se perde:
    #    avisamos em ranking_synced=false e o ranking pode ser reconstruído a partir do Mongo.
    result = await ranking.record_submission(cid, pid, doc, name)
    payload = to_public(doc)
    payload["ranking_synced"] = result is not None
    if result:
        payload.update(result)
    return payload


@router.get(
    "/competitions/{competition_id}/participants/{participant_id}/submissions",
    response_model=SubmissionPage,
    summary="Submissões de um participante (mais recentes primeiro)",
)
async def list_participant_submissions(
    competition_id: str,
    participant_id: str,
    limit: int = Query(50, ge=1, le=200),
    before: str | None = Query(None, description="Cursor: id da última submissão da página anterior"),
):
    cid = oid(competition_id, "competition_id")
    pid = oid(participant_id, "participant_id")
    await lookup.get_name(cid, pid)  # 404 se o participante não for desta competição

    query: dict = {"participant_id": pid}
    if before:
        # Paginação por CURSOR (keyset): custo constante mesmo na página 100.
        # Com skip(N) o Mongo precisa percorrer N documentos a cada página.
        query["_id"] = {"$lt": oid(before, "before")}
    # projection {"code": 0}: listagens não carregam o código-fonte (pode ter 100 KB por item).
    docs = await db.submissions().find(query, {"code": 0}).sort("_id", -1).limit(limit).to_list(length=limit)
    items = [to_public(d) for d in docs]
    return {"items": items, "next_before": items[-1]["id"] if len(items) == limit else None}


@router.get(
    "/competitions/{competition_id}/submissions/recent",
    response_model=list[SubmissionSummary],
    summary="Submissões mais recentes da competição",
)
async def recent_submissions(competition_id: str, limit: int = Query(20, ge=1, le=100)):
    return await recent.recent_submissions(oid(competition_id, "competition_id"), limit)


@router.get("/submissions/{submission_id}", response_model=SubmissionDetail, summary="Consultar uma submissão (auditoria, com código)")
async def get_submission(submission_id: str):
    doc = await db.submissions().find_one({"_id": oid(submission_id, "submission_id")})
    if doc is None:
        raise HTTPException(status_code=404, detail="Submissão não encontrada")
    return to_public(doc)
