# Anki's built-in sync server (python -m anki.syncserver).
# The anki wheels need glibc 2.35+ and have no musl build, so no Alpine.
FROM python:3.13-slim-trixie

# Pinned in docker-compose.yml; deliberately no default here.
ARG ANKI_VERSION

ENV PYTHONUNBUFFERED=1 \
    SYNC_BASE=/data \
    SYNC_HOST=0.0.0.0 \
    SYNC_PORT=8080

RUN test -n "${ANKI_VERSION}" || { echo "ANKI_VERSION build arg is required" >&2; exit 1; }
RUN pip install --no-cache-dir "anki==${ANKI_VERSION}"

# /data is created before VOLUME so a new named volume inherits its owner.
RUN groupadd --system --gid 1000 anki \
    && useradd --system --uid 1000 --gid anki --no-create-home anki \
    && mkdir /data \
    && chown anki:anki /data

COPY check_users.py /usr/local/lib/anki-bridge/check_users.py

USER anki
VOLUME /data
EXPOSE 8080

# Fails fast on a bad password hash, then execs CMD (which stays PID 1).
ENTRYPOINT ["python", "/usr/local/lib/anki-bridge/check_users.py"]
CMD ["python", "-m", "anki.syncserver"]
