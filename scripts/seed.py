#!/usr/bin/env python3
"""Dados mínimos para validar a API (determinísticos, para conferir o resultado esperado).

Uso (com a stack no ar):
    docker compose exec api python scripts/seed.py
ou, do seu computador:
    pip install httpx && python scripts/seed.py --base-url http://localhost:8000

Ranking esperado ao final (soma da MELHOR nota de cada problema):
    1. carla   300   (A=100, B=100, C=100)
    2. bruno   230   (A=100, B=100, C=30)
    3. ana     220   (A=100, B=80,  C=40)
    4. diego    20   (A=20)
    5. elisa     0   (sem submissões)
"""
import argparse

import httpx

PARTICIPANTS = [("ana", "Ana Souza"), ("bruno", "Bruno Lima"), ("carla", "Carla Dias"),
                ("diego", "Diego Alves"), ("elisa", "Elisa Rocha")]

# (handle, problema, nota) em ordem cronológica
SUBMISSIONS = [
    ("ana", "A", 100), ("ana", "B", 60), ("ana", "B", 80), ("ana", "C", 40), ("ana", "B", 50),
    ("bruno", "A", 100), ("bruno", "B", 100), ("bruno", "C", 0), ("bruno", "C", 30),
    ("carla", "A", 50), ("carla", "A", 100), ("carla", "B", 100), ("carla", "C", 100),
    ("diego", "A", 20),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8000")
    args = ap.parse_args()

    with httpx.Client(base_url=args.base_url, timeout=15) as http:
        comp = http.post("/competitions", json={
            "name": "ArenaCode Demo", "description": "Competição de exemplo para validação"}).raise_for_status().json()
        cid = comp["id"]
        ids = {}
        for handle, name in PARTICIPANTS:
            r = http.post(f"/competitions/{cid}/participants", json={"name": name, "handle": handle})
            ids[handle] = r.raise_for_status().json()["id"]
        for handle, problem, score in SUBMISSIONS:
            http.post(
                f"/competitions/{cid}/participants/{ids[handle]}/submissions",
                json={"problem_id": problem, "language": "python", "score": score,
                      "code": f"# solução do problema {problem} por {handle}"},
            ).raise_for_status()

        print(f"competition_id = {cid}")
        for handle, pid in ids.items():
            print(f"participant {handle:<6} = {pid}")
        print("\nRanking:")
        for e in http.get(f"/competitions/{cid}/ranking").json()["entries"]:
            print(f"  {e['rank']}. {e['name']:<12} {e['points']:>4} pts")
        print(f"\nExplore: {args.base_url}/competitions/{cid}/ranking/top?n=3  |  {args.base_url}/docs")


if __name__ == "__main__":
    main()
