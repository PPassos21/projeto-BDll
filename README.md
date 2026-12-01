# ArenaCode — Plataforma de Competições de Programação

API em **FastAPI** com **MongoDB** (fonte da verdade) e **Redis** (ranking em tempo real), executável com um único comando via Docker Compose.

```
                   ┌──────────────────────── API FastAPI (4 workers) ────────────────────────┐
 clientes ───────► │  routers  ─►  services  ─┬─►  MongoDB   (durável, auditável)            │
                   │                          └─►  Redis     (derivado, rápido, reconstruível)│
                   └─────────────────────────────────────────────────────────────────────────┘
```

| Dado | Onde fica | Por quê |
|---|---|---|
| Competições, participantes, **todas** as submissões | **MongoDB** | Precisam sobreviver a tudo e ficar disponíveis para auditoria/histórico |
| Ranking, pontuação, melhor nota por problema, nº de submissões, submissões recentes, nomes | **Redis** | São *derivados* das submissões, muito lidos e precisam refletir mudanças em milissegundos |

> Detalhes completos (collections, índices, chaves do Redis, decisões e trade-offs): [`docs/MODELAGEM.md`](docs/MODELAGEM.md)

## Como executar

Pré-requisito: apenas **Docker** + **Docker Compose**. Nada mais precisa estar instalado.

```bash
git clone <url-do-repositorio> arenacode
cd arenacode
docker compose up --build
```

Quando os 3 serviços estiverem saudáveis:

- Documentação interativa (Swagger): http://localhost:8000/docs
- Saúde: http://localhost:8000/health

Parar: `Ctrl+C`. Apagar também os dados: `docker compose down -v`.

### Dados de exemplo (validação rápida)

```bash
docker compose exec api python scripts/seed.py
```

Cria 1 competição, 5 participantes e 14 submissões. Ranking esperado:

| # | Participante | Pontos | Melhor nota por problema |
|---|---|---|---|
| 1 | Carla | 300 | A=100, B=100, C=100 |
| 2 | Bruno | 230 | A=100, B=100, C=30 |
| 3 | Ana | 220 | A=100, B=80, C=40 |
| 4 | Diego | 20 | A=20 |
| 5 | Elisa | 0 | — |

### Teste de carga e consistência

```bash
docker compose exec api python scripts/load_test.py --concurrency 200 --duration 30
```

Dispara requisições simultâneas (70% submissões / 30% leituras), mostra req/s e latências p50/p95/p99 e, no final, **confere se o ranking bate com o total calculado de forma independente pelo teste**. A resposta deve ser `CONSISTENTE ✔`.
(Obs.: se ocorrer timeout numa submissão, o servidor pode tê-la processado mesmo assim; nesse caso uma divergência pode ser falso positivo. Reduza a concorrência e repita.)

## Regras de negócio

- **Pontuação** = soma da **melhor nota de cada problema**. Reenviar uma solução pior não tira pontos; melhorar soma apenas a diferença.
- **Desempate**: quem atingiu a pontuação primeiro fica à frente.
- Submissões são **imutáveis** (não há PUT/DELETE): são o registro de auditoria.
- A nota (0–100) chega no corpo da submissão (simula o resultado de um "juiz" automático).
- O horário da submissão é definido pelo **servidor**.

## Endpoints

| Método | Rota | Descrição |
|---|---|---|
| POST | `/competitions` | Cadastrar competição |
| GET | `/competitions`, `/competitions/{id}` | Listar / consultar |
| POST | `/competitions/{cid}/participants` | Cadastrar participante |
| GET | `/competitions/{cid}/participants`, `/{pid}` | Listar / consultar |
| POST | `/competitions/{cid}/participants/{pid}/submissions` | **Registrar submissão** |
| GET | `/competitions/{cid}/participants/{pid}/submissions?limit=&before=` | **Submissões de um participante** (paginação por cursor) |
| GET | `/competitions/{cid}/submissions/recent?limit=` | **Submissões mais recentes** da competição |
| GET | `/submissions/{id}` | Uma submissão completa (com código) — auditoria |
| GET | `/competitions/{cid}/participants/{pid}/score` | **Pontuação**, posição e melhor nota por problema |
| GET | `/competitions/{cid}/ranking?offset=&limit=` | **Ranking** paginado |
| GET | `/competitions/{cid}/ranking/top?n=10` | **Primeiros colocados** |
| POST | `/competitions/{cid}/ranking/rebuild` | Reconstrói o Redis a partir do Mongo (reparo) |

## Exemplos com curl

```bash
BASE=http://localhost:8000

CID=$(curl -s -X POST $BASE/competitions -H 'Content-Type: application/json' \
  -d '{"name":"Maratona 2026","description":"Teste"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")

PID=$(curl -s -X POST $BASE/competitions/$CID/participants -H 'Content-Type: application/json' \
  -d '{"name":"Ana Souza","handle":"ana"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")

curl -s -X POST $BASE/competitions/$CID/participants/$PID/submissions -H 'Content-Type: application/json' \
  -d '{"problem_id":"A","language":"python","score":80,"code":"print(1)"}'

curl -s $BASE/competitions/$CID/participants/$PID/score
curl -s $BASE/competitions/$CID/ranking/top?n=3
curl -s "$BASE/competitions/$CID/submissions/recent?limit=5"
curl -s "$BASE/competitions/$CID/participants/$PID/submissions?limit=10"
```

## Inspecionar os bancos

```bash
docker compose exec mongo mongosh arenacode --eval 'db.submissions.getIndexes()'
docker compose exec redis redis-cli --scan --pattern 'arena:comp:*'
docker compose exec redis redis-cli ZREVRANGE arena:comp:<CID>:ranking 0 4 WITHSCORES
```

## Resiliência (para demonstrar)

- `docker compose stop redis` → a API continua respondendo (ranking calculado direto do Mongo, mais lento). Submissões continuam sendo gravadas; a resposta traz `ranking_synced: false`.
- Depois de religar o Redis (ou se ele perder dados): `POST /competitions/{cid}/ranking/rebuild`. Se o Redis perdeu os dados, a primeira leitura reconstrói sozinha.

## Estrutura

```
app/
  main.py            # criação da API, lifespan (abre/fecha conexões), /health
  config.py          # variáveis de ambiente
  db.py              # MongoDB: conexão, collections e ÍNDICES
  cache.py           # Redis: conexão, nomes das chaves, script Lua atômico, fórmula do score
  schemas.py         # validação de entrada/saída (Pydantic)
  routers/           # camada HTTP (um arquivo por assunto)
  services/          # regras: ranking, rebuild, fallback, recentes, lookups
scripts/             # seed.py (dados de exemplo) e load_test.py (carga + consistência)
docs/                # modelagem de dados e decisões MongoDB/Redis
```

## Limitações conhecidas / próximos passos

- Sem autenticação e sem TLS (ambiente acadêmico). Em produção: autenticação no Mongo/Redis, JWT na API.
- Mongo e Redis em instância única (sem replica set/cluster). Em produção: replica set + Redis Sentinel/Cluster.
- A janela de tempo da competição (`start_at`/`end_at`) é armazenada mas não é imposta nas submissões.
- A nota vem pronta na requisição; num sistema real haveria uma fila + workers de correção.
- A reconstrução do Redis pode perder submissões que cheguem *durante* ela (operação de reparo).
