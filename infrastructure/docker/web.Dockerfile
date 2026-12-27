# Public entry (ADR-0012 §3): the built console served by Caddy, which also terminates TLS (Let's Encrypt) and
# proxies /api to the API and auth.<host> to Keycloak. Build context: the repo root.
FROM node:22.24.0-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS build
WORKDIR /src/apps/control-center
COPY apps/control-center/package.json apps/control-center/package-lock.json ./
RUN npm ci
COPY apps/control-center ./
COPY packages /src/packages
ARG VITE_OIDC_AUTHORITY
RUN test -n "$VITE_OIDC_AUTHORITY" || (echo "VITE_OIDC_AUTHORITY is required (compose.prod.yaml sets it)" && exit 1)
ENV VITE_OIDC_AUTHORITY=$VITE_OIDC_AUTHORITY
RUN npm run build

FROM caddy:2.11.9@sha256:ba5419d52b77fc3e52d78418342ed27f009d9d36dbae790d12a5dfbbde1b4ab7
COPY infrastructure/caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /src/apps/control-center/dist /srv
