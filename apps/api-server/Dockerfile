# API and worker image (ADR-0012 §3). Build context: the repo root (migrations live in database/).
#   docker build -f apps/api-server/Dockerfile -t udcp-api .
FROM python:3.13.18-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
RUN pip install --no-cache-dir uv && useradd --create-home --uid 10001 udcp
WORKDIR /srv/apps/api-server
COPY apps/api-server/pyproject.toml apps/api-server/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY apps/api-server/alembic.ini ./
COPY apps/api-server/udcp ./udcp
COPY database /srv/database
COPY packages /srv/packages
USER udcp
ENV PATH=/srv/apps/api-server/.venv/bin:$PATH
EXPOSE 8000
# --proxy-headers: client IPs (rate limits, audit) come from X-Forwarded-For, trusted only from FORWARDED_ALLOW_IPS
# (compose.prod.yaml: Caddy's fixed address). Unset, uvicorn trusts 127.0.0.1 only.
CMD ["uvicorn", "udcp.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
