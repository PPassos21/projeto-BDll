"""Configuração lida de variáveis de ambiente.

POR QUÊ: o enunciado exige que o projeto rode "sem depender de configurações do
computador". Tudo que muda de ambiente para ambiente (hosts, tamanhos de pool)
vem de variáveis de ambiente com padrões sensatos, definidos no docker-compose.
"""
import os


class Settings:
    mongo_uri: str = os.getenv("MONGO_URI", "mongodb://localhost:27017")
    mongo_db: str = os.getenv("MONGO_DB", "arenacode")
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    # Tamanho dos pools de conexão POR PROCESSO (worker). Com 4 workers: 4 x 50 conexões no Mongo.
    mongo_max_pool: int = int(os.getenv("MONGO_MAX_POOL", "50"))
    redis_max_conn: int = int(os.getenv("REDIS_MAX_CONN", "100"))

    # Regra de negócio: pontuação máxima de uma submissão (por problema).
    max_score_per_problem: int = int(os.getenv("MAX_SCORE_PER_PROBLEM", "100"))

    # Quantas submissões recentes de cada competição ficam na lista do Redis.
    recent_cache_size: int = int(os.getenv("RECENT_CACHE_SIZE", "100"))


settings = Settings()
