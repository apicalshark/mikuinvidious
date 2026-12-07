FROM astral/uv:0.13.12-python3.15-alpine@sha256:b377fc23f364233c687ba23cb13cd0606724705f15b93891dc4713fff0c30250 AS builder

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 UV_NO_DEV=1 UV_LINK_MODE=copy

# Toolchain for dependencies without prebuilt musl wheels for this Python
# (e.g. zstandard, pulled in via httpx[zstd]); kept out of the runtime image.
RUN apk add --no-cache build-base

# Install dependencies using the lockfile
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

FROM python:3.15-alpine@sha256:0f9552bb28711333da16915ec146f5e6bb44a7fdac9ced15dc17c2e0206346dd
LABEL org.opencontainers.image.source=https://github.com/apicalshark/mikuinvidious

WORKDIR /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

# Install ffmpeg (for DASH video+audio muxing) and create non-root user
RUN apk add --no-cache ffmpeg \
    && addgroup -g 1000 appgroup \
    && adduser -D -u 1000 -G appgroup appuser \
    && mkdir -p /app/data/img_cache \
    && chown -R appuser:appgroup /app

COPY --from=builder --chown=appuser:appgroup /app/.venv /app/.venv
USER appuser

# Copy runtime application files and precompile bytecode
COPY --chown=appuser:appgroup python ./python
COPY --chown=appuser:appgroup templates ./templates
COPY --chown=appuser:appgroup static ./static
COPY --chown=appuser:appgroup locales ./locales
RUN python -m compileall -q /app/python

ARG APP_VERSION="dev"
ARG GIT_COMMIT=""
ENV APP_VERSION=${APP_VERSION} \
    GIT_COMMIT=${GIT_COMMIT}

# Run the app from /app
CMD ["python", "python/main.py"]
