"""Redis: conexão, nomes das chaves e o script Lua que atualiza o ranking.

Redis guarda apenas DADOS DERIVADOS (podem ser reconstruídos a partir do Mongo).
Ele existe para responder rápido às consultas mais frequentes: ranking e pontuação.

Mapa de chaves (todas prefixadas com 'arena:comp:{competition_id}:'):

  ranking        ZSET  membro = participant_id, score = pontos "compostos" (ver composite())
  best:{pid}     HASH  problema -> melhor pontuação | __total | __subs (nº de submissões)
  names          HASH  participant_id -> nome (evita ir ao Mongo para montar o ranking)
  recent         LIST  JSON das últimas N submissões (sem o código-fonte)
  ready          STRING "1" = o estado derivado desta competição está completo/confiável
  lock:rebuild   STRING trava para só um processo reconstruir por vez
"""
import redis.asyncio as aioredis

from .config import settings

client: aioredis.Redis | None = None
submit_script = None  # script Lua registrado (ver LUA_SUBMIT)

# ---------------------------------------------------------------------------
# Fórmula do score composto (pontos + desempate por tempo)
# ---------------------------------------------------------------------------
# Um ZSET ordena por UM número. Queremos: mais pontos primeiro; em empate, quem
# alcançou a pontuação ANTES vence. Codificamos os dois no mesmo número:
#
#     composite = pontos * MULT + (MULT - timestamp_em_segundos)
#
# Quanto mais cedo o timestamp, MAIOR a parte final, logo melhor posição no empate.
# Limites: timestamp (~1,8e9) < MULT (1e10) e pontos*MULT < 2^53 (~9e15) => pontos <= ~900.000.
# Folga enorme: 100 problemas x 100 pontos = 10.000. Inteiros até 2^53 são exatos em float64.
SCORE_MULT = 10_000_000_000


def composite(total: int, ts: int) -> int:
    return total * SCORE_MULT + (SCORE_MULT - ts)


def total_from_composite(score: float) -> int:
    return int(score) // SCORE_MULT


# ---------------------------------------------------------------------------
# Nomes das chaves
# ---------------------------------------------------------------------------
def _p(c: str) -> str:
    return f"arena:comp:{c}"


def k_ranking(c: str) -> str:
    return f"{_p(c)}:ranking"


def k_best(c: str, p: str) -> str:
    return f"{_p(c)}:best:{p}"


def k_names(c: str) -> str:
    return f"{_p(c)}:names"


def k_recent(c: str) -> str:
    return f"{_p(c)}:recent"


def k_ready(c: str) -> str:
    return f"{_p(c)}:ready"


def k_lock(c: str) -> str:
    return f"{_p(c)}:lock:rebuild"


# ---------------------------------------------------------------------------
# Script Lua: registra uma submissão no estado derivado, de forma ATÔMICA
# ---------------------------------------------------------------------------
# POR QUÊ Lua? Regra de pontuação: vale a MELHOR nota de cada problema (soma dos melhores).
# Isso exige "ler a melhor nota atual -> comparar -> atualizar total -> atualizar ranking".
# Se fizéssemos isso com vários comandos separados, duas requisições simultâneas do MESMO
# participante poderiam ler o mesmo valor antigo e uma sobrescrever a outra (race condition).
# O Redis executa um script Lua inteiro sem intercalar outros comandos: é atômico.
# Bônus: tudo vai em UM único round-trip de rede (rápido sob carga).
#
# KEYS[1] = best:{pid}   KEYS[2] = ranking   KEYS[3] = recent
# ARGV    = problema, pontos, timestamp(s), participant_id, resumo_json, tamanho_recent, MULT
LUA_SUBMIT = """
local mult   = tonumber(ARGV[7])
local points = tonumber(ARGV[2])
local ts     = tonumber(ARGV[3])

-- contador de submissões do participante
redis.call('HINCRBY', KEYS[1], '__subs', 1)

-- lista das submissões recentes da competição (mais nova na cabeça, corta no limite)
redis.call('LPUSH', KEYS[3], ARGV[5])
redis.call('LTRIM', KEYS[3], 0, tonumber(ARGV[6]) - 1)

-- melhor nota anterior neste problema (HGET devolve 'false' no Lua quando não existe)
local cur = redis.call('HGET', KEYS[1], ARGV[1])
if cur == false then cur = nil else cur = tonumber(cur) end
local total = tonumber(redis.call('HGET', KEYS[1], '__total') or '0')

-- não melhorou: nada muda no ranking
if cur ~= nil and points <= cur then
  return {0, total}
end

-- melhorou (ou é a 1a submissão do problema): soma apenas a diferença
total = total + points - (cur or 0)
redis.call('HSET', KEYS[1], ARGV[1], points)
redis.call('HSET', KEYS[1], '__total', total)
redis.call('ZADD', KEYS[2], total * mult + (mult - ts), ARGV[4])
return {1, total}
"""


async def connect() -> None:
    global client, submit_script
    client = aioredis.from_url(
        settings.redis_url,
        decode_responses=True,                  # strings Python em vez de bytes
        max_connections=settings.redis_max_conn,
        socket_timeout=5,                       # nunca ficar pendurado para sempre
        socket_connect_timeout=5,
        health_check_interval=30,
    )
    await client.ping()
    # register_script envia o Lua uma vez e depois chama por SHA (EVALSHA): payload minúsculo.
    submit_script = client.register_script(LUA_SUBMIT)


async def close() -> None:
    if client is not None:
        await client.aclose()
