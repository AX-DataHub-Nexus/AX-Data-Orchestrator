# API and worker image (ADR-0012 §3, ADR-0016 §1·§4·§6). Build context: the repo root (migrations live in database/).
#   docker build -f apps/api-server/Dockerfile -t udcp-api .
# Dev (`make api`, compose.yaml) does not use this image. Render runs it as is.
FROM python:3.13.18-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
RUN pip install --no-cache-dir uv
WORKDIR /srv/apps/api-server
COPY apps/api-server/pyproject.toml apps/api-server/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Runtime: no uv or pip cache, only the venv (same base image, so the venv's python link still resolves).
FROM python:3.13.18-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
# MALLOC_ARENA_MAX: fewer glibc arenas for a threaded Python in 512 MB (ADR-0016 §4).
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MALLOC_ARENA_MAX=2 PATH=/srv/apps/api-server/.venv/bin:$PATH
# GID 1000: Render secret files (/etc/secrets/*) are readable by that group (render.com/docs/docker-secrets).
RUN groupadd --gid 1000 rendersecrets && useradd --create-home --uid 10001 --groups rendersecrets udcp
WORKDIR /srv/apps/api-server
COPY --from=build /srv/apps/api-server/.venv ./.venv
COPY apps/api-server/alembic.ini ./
COPY apps/api-server/udcp ./udcp
COPY database /srv/database
COPY packages /srv/packages
# By name, not uid: Docker then adds the supplementary group 1000 from /etc/group.
USER udcp
EXPOSE 8000
# $PORT: Render sets it (default 8000 elsewhere). --no-proxy-headers: X-Forwarded-For from Render's proxy can be forged;
# the real client IP comes from X-Client-IP, trusted only behind the origin lock in udcp/main.py (ADR-0016 §1).
# No --limit-concurrency: it counts idle keep-alive connections, so slow clients made livez answer 503. The limits live in
# udcp/main.py (BodyLimit READING, InFlight IN_FLIGHT; livez exempt). On SIGTERM drain
# requests for up to 10 s, then main.SHUTDOWN_JOIN 15 s for the worker: inside Render's 30 s grace.
CMD ["sh", "-c", "exec uvicorn udcp.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --no-proxy-headers --timeout-graceful-shutdown 10"]
