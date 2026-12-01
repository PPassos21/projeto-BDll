#!/usr/bin/env python3
"""Teste de carga + verificação de CONSISTÊNCIA (simula o que o professor vai fazer).

Uso:
    docker compose exec api python scripts/load_test.py --concurrency 200 --duration 30

O que faz:
  1. cria uma competição e N participantes;
  2. dispara C workers simultâneos por D segundos (70% submissões, 30% leituras);
  3. mostra throughput, latências (p50/p95/p99) e erros;
  4. VERIFICA: o ranking devolvido pela API precisa ser igual ao total que o próprio teste
     calculou de forma independente (soma da melhor nota de cada problema). Se houver
     race condition (perda de atualização), os números divergem e o script avisa.
"""
import argparse
import asyncio
import random
import time
from collections import defaultdict

import httpx

PROBLEMS = list("ABCDEFGHIJ")


class Stats:
    def __init__(self) -> None:
        self.lat: dict[str, list[float]] = defaultdict(list)
        self.errors: dict[str, int] = defaultdict(int)

    def add(self, name: str, seconds: float, status) -> None:
        self.lat[name].append(seconds)
        if not (isinstance(status, int) and status < 400):
            self.errors[f"{name}:{status}"] += 1


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    return values[min(len(values) - 1, int(len(values) * p))] * 1000


async def setup(http: httpx.AsyncClient, n: int):
    r = await http.post("/competitions", json={"name": f"Stress {int(time.time())}"})
    r.raise_for_status()
    cid = r.json()["id"]
    sem = asyncio.Semaphore(50)

    async def register(i: int) -> str:
        async with sem:
            rr = await http.post(f"/competitions/{cid}/participants", json={"name": f"Participante {i}", "handle": f"user{i}"})
            rr.raise_for_status()
            return rr.json()["id"]

    return cid, list(await asyncio.gather(*[register(i) for i in range(n)]))


async def worker(http, cid, pids, deadline, stats: Stats, expected: dict):
    while time.perf_counter() < deadline:
        roll = random.random()
        pid = random.choice(pids)
        if roll < 0.70:
            name, method, url = "POST submissão", "POST", f"/competitions/{cid}/participants/{pid}/submissions"
            problem, score = random.choice(PROBLEMS), random.randint(0, 100)
            kwargs = {"json": {"problem_id": problem, "language": "python", "score": score, "code": "print(42)"}}
        elif roll < 0.82:
            name, method, url, kwargs = "GET top 10", "GET", f"/competitions/{cid}/ranking/top?n=10", {}
        elif roll < 0.90:
            name, method, url, kwargs = "GET pontuação", "GET", f"/competitions/{cid}/participants/{pid}/score", {}
        elif roll < 0.95:
            name, method, url, kwargs = "GET recentes", "GET", f"/competitions/{cid}/submissions/recent?limit=20", {}
        else:
            name, method, url, kwargs = "GET subs participante", "GET", f"/competitions/{cid}/participants/{pid}/submissions?limit=20", {}

        t0 = time.perf_counter()
        try:
            resp = await http.request(method, url, **kwargs)
            status = resp.status_code
        except Exception as e:  # timeout, conexão recusada...
            status = type(e).__name__
        stats.add(name, time.perf_counter() - t0, status)

        if method == "POST" and status == 201:
            key = (pid, problem)
            expected[key] = max(expected.get(key, 0), score)


async def verify(http, cid, expected) -> bool:
    want: dict[str, int] = defaultdict(int)
    for (pid, _), best in expected.items():
        want[pid] += best
    got, offset = {}, 0
    while True:
        page = (await http.get(f"/competitions/{cid}/ranking?offset={offset}&limit=500")).json()
        for e in page["entries"]:
            got[e["participant_id"]] = e["points"]
        offset += 500
        if offset >= page["total_participants"]:
            break
    bad = [(p, want.get(p, 0), got.get(p)) for p in got if got.get(p) != want.get(p, 0)]
    print(f"\nVerificação de consistência: {len(got)} participantes conferidos, {len(bad)} divergências")
    for p, w, g in bad[:5]:
        print(f"  DIVERGÊNCIA participante {p}: esperado={w} ranking={g}")
    return not bad


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--participants", type=int, default=200)
    ap.add_argument("--concurrency", type=int, default=100)
    ap.add_argument("--duration", type=int, default=20, help="segundos")
    args = ap.parse_args()

    limits = httpx.Limits(max_connections=args.concurrency + 10, max_keepalive_connections=args.concurrency + 10)
    async with httpx.AsyncClient(base_url=args.base_url, timeout=30, limits=limits) as http:
        cid, pids = await setup(http, args.participants)
        print(f"Competição {cid} com {len(pids)} participantes. Disparando {args.concurrency} workers por {args.duration}s...")
        stats, expected = Stats(), {}
        start = time.perf_counter()
        deadline = start + args.duration
        await asyncio.gather(*[worker(http, cid, pids, deadline, stats, expected) for _ in range(args.concurrency)])
        elapsed = time.perf_counter() - start

        total = sum(len(v) for v in stats.lat.values())
        print(f"\n{total} requisições em {elapsed:.1f}s  =>  {total / elapsed:,.0f} req/s")
        print(f"{'endpoint':<24}{'n':>8}{'p50 ms':>10}{'p95 ms':>10}{'p99 ms':>10}")
        for name, vals in sorted(stats.lat.items()):
            print(f"{name:<24}{len(vals):>8}{pct(vals, .50):>10.1f}{pct(vals, .95):>10.1f}{pct(vals, .99):>10.1f}")
        print(f"\nErros: {sum(stats.errors.values())}  {dict(stats.errors) or ''}")
        ok = await verify(http, cid, expected)
        print("RESULTADO:", "CONSISTENTE ✔" if ok else "INCONSISTENTE ✘")


if __name__ == "__main__":
    asyncio.run(main())
