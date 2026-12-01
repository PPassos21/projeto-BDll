"""MongoDB: conexão, acesso às collections e criação dos índices.

MongoDB é a FONTE DA VERDADE: tudo que precisa ser durável e auditável mora aqui.
"""
from pymongo import ASCENDING, DESCENDING, AsyncMongoClient

from .config import settings

_client: AsyncMongoClient | None = None


async def connect() -> None:
    global _client
    _client = AsyncMongoClient(
        settings.mongo_uri,
        maxPoolSize=settings.mongo_max_pool,  # limita conexões simultâneas por processo
        serverSelectionTimeoutMS=5000,        # falha rápido se o Mongo estiver fora
        tz_aware=True,                        # datetimes voltam com fuso UTC (e não "naive")
    )
    await _client.admin.command("ping")
    await create_indexes()


async def close() -> None:
    if _client is not None:
        await _client.close()


async def ping() -> None:
    await _client.admin.command("ping")


def get_db():
    return _client[settings.mongo_db]


def competitions():
    return get_db()["competitions"]


def participants():
    return get_db()["participants"]


def submissions():
    return get_db()["submissions"]


async def create_indexes() -> None:
    """create_index é idempotente: se o índice já existe, nada acontece.
    Isso permite que os N workers executem isto ao subir, sem conflito.

    Mantemos poucos índices DE PROPÓSITO: cada índice extra torna cada INSERT mais lento
    (o Mongo atualiza todos eles). Como submissões são o caminho de maior escrita, só criamos
    os índices que sustentam as consultas exigidas pelo enunciado.
    """
    # Cadastro: impede dois participantes com o mesmo handle na mesma competição
    # e também atende "listar participantes da competição" (prefixo competition_id).
    await participants().create_index(
        [("competition_id", ASCENDING), ("handle", ASCENDING)],
        unique=True,
        name="uniq_competition_handle",
    )

    # "Submissões de um participante" (mais recentes primeiro, paginação por cursor).
    # _id (ObjectId) começa com um timestamp -> ordenar por _id desc ~ ordenar por data desc.
    await submissions().create_index(
        [("participant_id", ASCENDING), ("_id", DESCENDING)],
        name="by_participant_recent",
    )

    # "Submissões mais recentes da competição" (fallback do cache) e auditoria por competição.
    await submissions().create_index(
        [("competition_id", ASCENDING), ("_id", DESCENDING)],
        name="by_competition_recent",
    )
