# Public entry (ADR-0012 §3): the built console served by Caddy, which also terminates TLS (Let's Encrypt) and
# proxies /api to the API and auth.<host> to Keycloak. Build context: the repo root.
FROM node:22-slim AS build
WORKDIR /src/apps/control-center
COPY apps/control-center/package.json apps/control-center/package-lock.json ./
RUN npm ci
COPY apps/control-center ./
COPY packages /src/packages
RUN npm run build

FROM caddy:2
COPY infrastructure/caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /src/apps/control-center/dist /srv
