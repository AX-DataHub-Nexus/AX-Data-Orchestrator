# FreeLLMAPI router (github.com/tashfeenahmed/freellmapi, MIT) on a Hugging Face Docker Space, free CPU basic.
# Official image only, pinned by release tag and digest (v0.16.90, 2026-12-28). Secrets come from Space secrets, never here.
FROM ghcr.io/tashfeenahmed/freellmapi:v0.16.90@sha256:79a7cfd5c9b78359171711daf0261bc03f635837b1134a44d7e9af7e30497e8b

# Spaces run the container as uid 1000 (node), not root, so the entrypoint cannot chown the data dir at start.
USER root
RUN chown -R node:node /app/server/data
USER node

# The Space README's app_port. The disk is ephemeral: the DB comes back from FREEAPI_DB_BACKUP_URL at every start.
ENV PORT=7860 \
    FREEAPI_DB_BACKUP_INTERVAL_MS=1800000
EXPOSE 7860
