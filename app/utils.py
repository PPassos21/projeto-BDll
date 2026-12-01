from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException


def utcnow() -> datetime:
    """Sempre UTC e com fuso explícito (evita bugs de horário de verão/fuso)."""
    return datetime.now(timezone.utc)


def oid(value: str, field: str = "id") -> ObjectId:
    """Converte string -> ObjectId, devolvendo 422 (e não 500) se for inválido."""
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=422, detail=f"{field} inválido (esperado ObjectId com 24 caracteres hex)")


def to_public(doc: dict) -> dict:
    """Documento do Mongo -> dict de resposta (_id vira 'id'; ObjectId vira str)."""
    out = {}
    for key, value in doc.items():
        if key == "_id":
            out["id"] = str(value)
        elif isinstance(value, ObjectId):
            out[key] = str(value)
        else:
            out[key] = value
    return out
