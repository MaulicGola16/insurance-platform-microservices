# PostgreSQL 16 + pgvector (ADR-0005). Minor releases of 16 share the on-disk format, so existing pg-data
# volumes keep working across patch upgrades (16.4 -> 16.16).
# pgvector is compiled from its tagged release; build tools are removed in the same layer.
# Hardening for the CI Trivy gate (ADR-0012): Alpine security updates, and the entrypoint's gosu (a Go binary
# built with an old, CVE-flagged toolchain) is replaced by Alpine's su-exec, which takes the same arguments.
FROM postgres:16.16-alpine

ARG PGVECTOR_VERSION=0.8.0
RUN apk upgrade --no-cache \
 && apk add --no-cache su-exec \
 && rm /usr/local/bin/gosu \
 && mkdir -p /usr/local/sbin && ln -s /sbin/su-exec /usr/local/sbin/gosu \
 && apk add --no-cache --virtual .build-deps build-base git \
 && git clone --branch "v${PGVECTOR_VERSION}" --depth 1 https://github.com/pgvector/pgvector.git /tmp/pgvector \
 && make -C /tmp/pgvector OPTFLAGS="" with_llvm=no \
 && make -C /tmp/pgvector install with_llvm=no \
 && rm -rf /tmp/pgvector \
 && apk del .build-deps
