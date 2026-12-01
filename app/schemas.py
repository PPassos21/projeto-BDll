"""Modelos Pydantic: validam a ENTRADA e definem o formato da SAÍDA.

POR QUÊ validar na borda: dado inválido nunca chega ao banco, e a documentação
automática (/docs) já mostra exatamente o que cada endpoint aceita e devolve.
"""
from datetime import datetime
from typing import Optional

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from .config import settings

# Id de problema: curto, sem espaços e nunca começando com "__" (reservado ao Redis: __total/__subs).
PROBLEM_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,19}$"


# ----------------------------- Competições -----------------------------
class CompetitionIn(BaseModel):
    name: str = Field(min_length=3, max_length=120, examples=["Maratona ArenaCode 2026"])
    description: Optional[str] = Field(default=None, max_length=2000)
    start_at: Optional[AwareDatetime] = None  # exige fuso, ex.: 2026-12-01T13:00:00Z
    end_at: Optional[AwareDatetime] = None

    @model_validator(mode="after")
    def check_dates(self):
        if self.start_at and self.end_at and self.end_at <= self.start_at:
            raise ValueError("end_at deve ser posterior a start_at")
        return self


class CompetitionOut(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    start_at: datetime
    end_at: Optional[datetime] = None
    created_at: datetime


# ----------------------------- Participantes -----------------------------
class ParticipantIn(BaseModel):
    name: str = Field(min_length=1, max_length=100, examples=["Ana Souza"])
    handle: str = Field(pattern=r"^[A-Za-z0-9_.-]{3,30}$", examples=["ana_souza"])


class ParticipantOut(BaseModel):
    id: str
    competition_id: str
    name: str
    handle: str
    created_at: datetime


# ----------------------------- Submissões -----------------------------
class SubmissionIn(BaseModel):
    problem_id: str = Field(pattern=PROBLEM_PATTERN, examples=["A"])
    language: str = Field(min_length=1, max_length=30, examples=["python"])
    code: Optional[str] = Field(default=None, max_length=100_000)
    # Em um sistema real, a nota viria de um "juiz" automático (worker). Aqui a API a recebe pronta.
    score: int = Field(ge=0, le=settings.max_score_per_problem, examples=[100])


class SubmissionOut(BaseModel):
    id: str
    competition_id: str
    participant_id: str
    problem_id: str
    language: str
    score: int
    verdict: str
    submitted_at: datetime


class SubmissionDetail(SubmissionOut):
    code: Optional[str] = None


class SubmissionCreated(SubmissionOut):
    improved_best: Optional[bool] = None   # esta nota superou a melhor anterior do problema?
    current_points: Optional[int] = None   # total do participante após esta submissão
    ranking_synced: bool = True            # False = Redis falhou; use POST .../ranking/rebuild


class SubmissionPage(BaseModel):
    items: list[SubmissionOut]
    next_before: Optional[str] = None      # passe em ?before= para a próxima página


class SubmissionSummary(BaseModel):
    id: str
    participant_id: str
    participant_name: Optional[str] = None
    problem_id: str
    language: str
    score: int
    verdict: str
    submitted_at: datetime


# ----------------------------- Ranking -----------------------------
class RankingEntry(BaseModel):
    rank: int
    participant_id: str
    name: Optional[str] = None
    points: int


class RankingPage(BaseModel):
    competition_id: str
    total_participants: int
    offset: int
    limit: int
    entries: list[RankingEntry]


class ParticipantScore(BaseModel):
    participant_id: str
    name: Optional[str] = None
    points: int
    rank: Optional[int] = None
    total_participants: int
    problems: dict[str, int]               # melhor nota por problema
    submissions_count: int
