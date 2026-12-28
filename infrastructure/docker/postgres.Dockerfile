# Production Postgres: the official image plus the WAL-G binary from its upstream GitHub release (checksum pinned), for
# continuous WAL archiving to the offsite S3 target (deploy.md §6b). Same Postgres as compose.yaml; only WAL-G is added.
FROM scratch AS walg
ADD --checksum=sha256:481204eec9ca4418be345eea39da8dc6ff9cbcb16c7c259294b50477dc62f377 \
    https://github.com/wal-g/wal-g/releases/download/v3.0.10/wal-g-pg-24.04-amd64 /amd64
ADD --checksum=sha256:165c22724471127d2a08cbd3ff33503454f5252f5c5a8ab4aa0116895b880a40 \
    https://github.com/wal-g/wal-g/releases/download/v3.0.10/wal-g-pg-24.04-aarch64 /arm64

FROM postgres:17.12@sha256:2c8b5bd9fc09bfde001dd6a6f7cd19294a20be098d555b64c945a1de8a233a49
ARG TARGETARCH
COPY --from=walg --chmod=0755 /${TARGETARCH} /usr/local/bin/wal-g
COPY --chmod=0755 infrastructure/postgres/walg/walg-archive infrastructure/postgres/walg/walg-pitr-check /usr/local/bin/
RUN wal-g --version
