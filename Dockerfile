# The app's image: one for every process, which Compose tells apart by the command (spec-operations.md section 2).
FROM ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 AS uv

FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS base

FROM base AS build
COPY --from=uv /uv /usr/local/bin/uv
# The environment keeps its path in the final image, and runs on the base's own Python.
ENV UV_PROJECT_ENVIRONMENT=/app/.venv UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
# A checkout made with a strict umask: the app runs as another user than the files' owner.
RUN chmod -R a+rX src
RUN uv sync --locked --no-dev --no-editable

FROM base
RUN apt-get update \
    && apt-get install -y --no-install-recommends age postgresql-client-17 rclone \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /app/.venv /app/.venv
COPY *.example.toml /app/examples/
RUN chmod -R a+rX /app/examples
# A `HOME` that any user can write to: Compose runs the app as yours, which the image does not know.
ENV PATH=/app/.venv/bin:$PATH HOME=/tmp
WORKDIR /app
USER 10001:10001
ENTRYPOINT ["python", "-m", "brain"]
