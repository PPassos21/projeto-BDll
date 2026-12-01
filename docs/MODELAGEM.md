# Modelagem de dados — MongoDB + Redis

## 1. Princípio central

> **MongoDB guarda os FATOS. Redis guarda as RESPOSTAS PRONTAS.**

Uma submissão é um fato histórico (quem, quando, qual problema, qual nota). O ranking é uma *consequência* desses fatos. Por isso:

- se o Redis for apagado, **nada se perde** — o ranking é recalculado das submissões (`rebuild`);
- se fizéssemos o contrário (ranking só no Redis), um reinício mal configurado destruiria o resultado da competição.

## 2. Collections do MongoDB

### 2.1 `competitions`
```json
{ "_id": ObjectId, "name": "Maratona 2026", "description": "...",
  "start_at": ISODate, "end_at": ISODate|null, "created_at": ISODate }
```
Poucas e raramente alteradas → só o índice padrão de `_id`.

### 2.2 `participants`
```json
{ "_id": ObjectId, "competition_id": ObjectId, "name": "Ana Souza",
  "handle": "ana", "created_at": ISODate }
```
Decisão: **o participante pertence a uma competição** (`competition_id` dentro do documento). Simples e suficiente para o enunciado ("cada competição possui participantes"). Trade-off: a mesma pessoa em duas competições vira dois documentos. A alternativa (collection `users` + collection `enrollments`) é mais normalizada, mas adiciona um `join` sem benefício para os requisitos.

### 2.3 `submissions` (a collection crítica)
```json
{ "_id": ObjectId, "competition_id": ObjectId, "participant_id": ObjectId,
  "problem_id": "A", "language": "python", "code": "print(1)",
  "score": 80, "verdict": "partial", "submitted_at": ISODate }
```

**Por que NÃO embutir as submissões dentro do documento do participante?**
O enunciado diz que um participante pode fazer *milhares* de submissões. Um array que cresce sem limite:

1. estoura o limite de **16 MB por documento** (código-fonte pesa);
2. faz cada `$push` reescrever/crescer um documento cada vez maior;
3. impede paginar eficientemente e carrega tudo para ler o início.

Regra de bolso: **relação 1-para-muitos ilimitada → referência (documento separado), não embutir.**

Por que existe `verdict`? É derivado da nota (`accepted` = nota máxima, `partial` > 0, `rejected` = 0). Guardado para facilitar auditoria/filtros futuros sem recalcular.

Por que as submissões são **imutáveis**? Auditoria: não existe endpoint de alteração/remoção; o histórico não pode ser reescrito.

## 3. Índices do MongoDB

| Collection | Índice | Consulta que atende | Por quê |
|---|---|---|---|
| `participants` | `{competition_id:1, handle:1}` **único** | cadastro; listar participantes de uma competição | Unicidade garantida **pelo banco** (atômica). Um `if` na aplicação teria race condition. O prefixo `competition_id` serve a listagem. |
| `submissions` | `{participant_id:1, _id:-1}` | "submissões de um participante", mais novas primeiro, com cursor | Filtro **e** ordenação satisfeitos só pelo índice (sem sort em memória). |
| `submissions` | `{competition_id:1, _id:-1}` | "mais recentes da competição" (fallback do cache) e auditoria | Idem. |

**Por que ordenar por `_id` e não por `submitted_at`?** O `ObjectId` começa com um timestamp (segundos), então `_id` decrescente ≈ data decrescente, e já é único — perfeito como cursor de paginação (`_id < último_visto`). Evita um terceiro índice.

**Por que só 3 índices?** Cada índice extra é atualizado em **todo** `insert`. Submissões são o caminho com mais escrita; criamos apenas os que sustentam consultas do enunciado.

**Paginação por cursor (`before=`) e não `skip`:** `skip(5000)` obriga o Mongo a percorrer 5000 entradas; o cursor tem custo constante em qualquer página.

**Projection `{code: 0}`** nas listagens: o código-fonte pode ter até 100 KB por submissão; listas não precisam dele.

## 4. Redis — o que é mantido e por quê

Prefixo das chaves: `arena:comp:{competition_id}:`

| Chave | Tipo | Conteúdo | Operações (custo) | Consulta que atende |
|---|---|---|---|---|
| `ranking` | **ZSET** | membro = `participant_id`; score = pontos compostos | `ZADD` O(log N), `ZREVRANGE` O(log N + M), `ZREVRANK` O(log N) | ranking, top N, posição |
| `best:{pid}` | **HASH** | `problema → melhor nota`, `__total`, `__subs` | `HGET/HSET` O(1), `HGETALL` O(P) | pontuação, melhor nota por problema |
| `names` | **HASH** | `participant_id → nome` | `HMGET` O(k) | montar ranking sem tocar no Mongo; validar vínculo participante↔competição |
| `recent` | **LIST** | JSON das últimas 100 submissões (sem código) | `LPUSH+LTRIM` O(1), `LRANGE` O(k) | submissões recentes |
| `ready` | STRING | `"1"` | `EXISTS` O(1) | indica "estado derivado completo e confiável" |
| `lock:rebuild` | STRING (TTL 60s) | trava | `SET NX EX` | só um processo reconstrói por vez |

### Por que ZSET para o ranking?
É uma estrutura ordenada mantida **incrementalmente**: atualizar um participante custa O(log N) e ler o top 10 também. A alternativa — `SELECT/aggregate ... ORDER BY` no Mongo a cada leitura — é O(submissões) e destruiria o banco com leituras frequentes.

### Score composto (desempate)
Um ZSET ordena por um único número. Codificamos pontos **e** desempate:

```
score = pontos × 10¹⁰ + (10¹⁰ − timestamp_em_segundos)
```
Mais pontos → maior. Mesmos pontos → timestamp menor (mais cedo) gera parte final maior → fica à frente. Cabe exatamente em `float64` (< 2⁵³) para até ~900 mil pontos; o limite real da prova é ordens de grandeza menor.

### Por que um script Lua?
Regra: vale a **melhor** nota de cada problema. Atualizar exige *ler → comparar → escrever*. Com comandos separados, duas submissões simultâneas do mesmo participante podem ler o mesmo valor antigo e uma sobrescrever a outra (**lost update**). Redis executa um script Lua **sem intercalar outros comandos** → atômico. O mesmo script atualiza o contador de submissões e a lista de recentes, em **1 round-trip**. É o ponto mais forte contra o teste de carga: sem locks, sem transações otimistas, sem retry.

### Por que `noeviction` + AOF?
`maxmemory-policy noeviction`: o Redis nunca apaga o ranking silenciosamente para liberar memória (em vez disso devolve erro e a API usa o fallback). `appendonly yes`: o ranking sobrevive a reinício do contêiner.

## 5. Fluxo das operações

**Registrar submissão** (caminho quente)
1. valida entrada (Pydantic);
2. `HGET names` → participante pertence à competição? (Mongo só se faltar no cache);
3. `insert_one` no **Mongo** (fonte da verdade, com horário do servidor);
4. **1 script Lua** no Redis: melhor nota, total, ranking, contador e lista de recentes;
5. responde 201 com `improved_best`, `current_points`, `ranking_synced`.

> Ordem Mongo → Redis é intencional: se o processo morrer entre 3 e 4, a submissão existe (auditável) e o Redis se corrige via rebuild. Na ordem inversa, o ranking mostraria pontos de uma submissão que não existe.

**Ranking / top N**: 1 pipeline (`EXISTS ready`, `ZCARD`, `ZREVRANGE`) + 1 `HMGET` de nomes. **Zero acessos ao Mongo.**

**Pontuação**: `HGET names` + 1 pipeline (`EXISTS`, `HGETALL`, `ZREVRANK`, `ZCARD`).

## 6. Consistência e falhas

| Situação | Comportamento |
|---|---|
| Requisições simultâneas do mesmo participante | Lua é atômico → sem perda de atualização (verificado por `scripts/load_test.py`) |
| Dois cadastros do mesmo handle ao mesmo tempo | Índice único → um recebe `201`, o outro `409` |
| Redis fora do ar | Leituras: fallback por agregação no Mongo (correto, mais lento). Escritas: submissão salva; resposta `ranking_synced:false` |
| Redis perdeu dados (sem `ready`) | A primeira leitura dispara `rebuild` automaticamente (com trava) |
| Falha ao atualizar Redis após gravar no Mongo | Apaga `ready` (reconstrução automática na próxima leitura) e/ou `POST /ranking/rebuild` |
| Muitas requisições durante o rebuild | Quem não pega a trava usa o fallback do Mongo (correto, sem derrubar nada) |

**Limitação assumida:** submissões que chegam *durante* um rebuild podem não ser refletidas; é operação de reparo, fora do fluxo normal.

## 7. Decisões de desempenho (visando o teste de carga)

- **Tudo assíncrono** (FastAPI + driver assíncrono do PyMongo + `redis.asyncio`): 1 processo atende milhares de requisições em espera de I/O.
- **4 processos (workers)** do Uvicorn: usa vários núcleos (o Python tem GIL).
- **Pools de conexão limitados** (`MONGO_MAX_POOL`, `REDIS_MAX_CONN`): sob avalanche de requisições, o excedente *espera na fila* em vez de abrir conexões sem limite e derrubar os bancos.
- **Timeouts** em Mongo (5s para seleção de servidor) e Redis (5s): nada fica pendurado para sempre.
- **Leitura do ranking não toca no Mongo**: o banco durável fica livre para as escritas.
- **Paginação com limites máximos** (`limit` ≤ 500/200/100): ninguém consegue pedir "tudo".
