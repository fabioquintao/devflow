# ---------------------------------------------------------------------------
# DevFlow - imagem em dois estagios.
#
# builder : instala as dependencias num venv isolado, em /opt/venv.
# runtime : copia so o venv pronto + o codigo. Sem toolchain, sem cache de build.
#
# Duas ideias importantes aqui:
#   1. O que e LEITURA (data/) entra na imagem; o que e ESCRITA (estado, saidas)
#      fica em volume. Sem isso, a pausa humana nao sobrevive ao fim do container.
#   2. Nada de chave de API na imagem. Ela entra em tempo de execucao.
# ---------------------------------------------------------------------------

FROM python:3.13-slim AS builder

WORKDIR /app

# ? Uma unica imagem base, um unico registry. Versoes anteriores deste Dockerfile
#   usavam a diretiva `# syntax=` e copiavam o uv de ghcr.io - cada uma dessas
#   e mais um pull que pode falhar em rede restrita. pip basta.
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir --upgrade pip

# Camada de dependencias, separada do codigo: mudar um .py nao reinstala tudo.
RUN /opt/venv/bin/pip install --no-cache-dir \
        "langgraph>=0.2.60" "langgraph-checkpoint-sqlite>=2.0.0" \
        "langchain-anthropic>=0.3.0" "langchain-core>=0.3.0" \
        "pydantic>=2.7" "python-dotenv>=1.0" \
        "langgraph-cli[inmem]>=0.1.55" "grandalf>=0.8" "pytest>=8.0"

COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN /opt/venv/bin/pip install --no-cache-dir --no-deps -e .


FROM python:3.13-slim AS runtime

# Usuario sem privilegio: se o agente executar algo indevido, nao e root.
RUN useradd --create-home --uid 1000 devflow

COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY --chown=devflow:devflow pyproject.toml README.md langgraph.json ./
COPY --chown=devflow:devflow src/   ./src/
COPY --chown=devflow:devflow tests/ ./tests/
COPY --chown=devflow:devflow data/  ./data/

# Os tres caminhos que o refactor tornou configuraveis.
# DADOS entra na imagem; ESTADO e SAIDAS sao pontos de montagem.
ENV DEVFLOW_RAIZ=/app \
    DEVFLOW_DIR_DADOS=/app/data \
    DEVFLOW_DIR_ESTADO=/estado \
    DEVFLOW_DIR_SAIDAS=/saidas \
    PYTHONPATH=/app/src

RUN mkdir -p /estado /saidas && chown devflow:devflow /estado /saidas
VOLUME ["/estado", "/saidas"]

USER devflow

# `docker run devflow <subcomando>` chama o CLI direto.
ENTRYPOINT ["devflow"]
CMD ["--help"]
