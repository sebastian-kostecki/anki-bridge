# MCP server. Same base image as the sync server: the anki wheels need glibc.
FROM python:3.13-slim-trixie

# Pinned in docker-compose.yml; deliberately no default here.
ARG ANKI_VERSION

ENV PYTHONUNBUFFERED=1 \
    MCP_DATA_DIR=/data/collection \
    FASTMCP_HOME=/data/auth \
    FASTMCP_CHECK_FOR_UPDATES=off

RUN test -n "${ANKI_VERSION}" || { echo "ANKI_VERSION build arg is required" >&2; exit 1; }

WORKDIR /app
COPY pyproject.toml ./
COPY anki_bridge ./anki_bridge
RUN pip install --no-cache-dir "anki==${ANKI_VERSION}" .

# The data directories are created before VOLUME so new named volumes inherit
# their owner. The working copy is disposable; OAuth state lives apart so that
# deleting the copy does not log clients out.
RUN groupadd --system --gid 1000 anki \
    && useradd --system --uid 1000 --gid anki --no-create-home anki \
    && mkdir -p /data/collection /data/auth \
    && chown anki:anki /data/collection /data/auth

USER anki
VOLUME ["/data/collection", "/data/auth"]
EXPOSE 8000

CMD ["python", "-m", "anki_bridge.server"]
