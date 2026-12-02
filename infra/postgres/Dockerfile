# PostgreSQL 16 (same alpine base as before, so existing pg-data volumes keep working) + pgvector (ADR-0005).
# pgvector is compiled from its tagged release; build tools are removed in the same layer.
FROM postgres:16.4-alpine

ARG PGVECTOR_VERSION=0.8.0
RUN apk add --no-cache --virtual .build-deps build-base git \
 && git clone --branch "v${PGVECTOR_VERSION}" --depth 1 https://github.com/pgvector/pgvector.git /tmp/pgvector \
 && make -C /tmp/pgvector OPTFLAGS="" with_llvm=no \
 && make -C /tmp/pgvector install with_llvm=no \
 && rm -rf /tmp/pgvector \
 && apk del .build-deps
