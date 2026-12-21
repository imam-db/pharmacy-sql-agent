# The demo service (docs/specs/live-demo.md, ADR 0005): the agent, its dependencies, and the marts file.
# Built by Wrangler or Workers Builds for the front door's container; see wrangler.jsonc.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
WORKDIR /app

# The warehouse, marts only: a release asset of pharmacy-warehouse, pinned by checksum.
# A new warehouse means a new URL and checksum here, and so a new image.
ARG MARTS_URL=https://github.com/imam-db/pharmacy-warehouse/releases/download/marts-v1/pharmacy-marts.duckdb
ARG MARTS_SHA256=6c0cb740efc4abd50dc3eb19733ef37b6e78fea8d65b1471f5ce7a3d23726303
ADD --checksum=sha256:${MARTS_SHA256} --chmod=444 ${MARTS_URL} /data/pharmacy-marts.duckdb

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache

COPY agent ./agent
COPY service ./service
COPY schema ./schema

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PHARMACY_DUCKDB_PATH=/data/pharmacy-marts.duckdb \
    PORT=8080

RUN useradd --system --no-create-home demo
USER demo
EXPOSE 8080

# LLM_BASE_URL, LLM_API_KEY, LLM_MODEL and DEMO_SHARED_SECRET arrive when the container is started.
CMD ["python", "-m", "service"]
