FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /code

# Copiamos requirements primeiro: o Docker reaproveita essa camada em cache
# enquanto as dependências não mudarem (builds muito mais rápidos).
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY scripts ./scripts

EXPOSE 8000

# Número de processos (workers) do Uvicorn. O Uvicorn lê WEB_CONCURRENCY sozinho.
# Vários processos = uso de vários núcleos de CPU (o Python tem o GIL).
ENV WEB_CONCURRENCY=4

# --backlog: fila de conexões aceitas pelo SO enquanto os workers estão ocupados
# (ajuda quando o teste de carga abre milhares de conexões de uma vez).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--backlog", "2048"]
