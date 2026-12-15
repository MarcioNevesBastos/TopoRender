FROM python:3.13-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TOPORENDER_HOME=/home/studio/.toporender
WORKDIR /app
RUN useradd --create-home --uid 10001 studio \
    && install -d -o studio -g studio "$TOPORENDER_HOME"
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --only-binary=:all: -r requirements.txt

FROM base AS test
RUN --mount=type=cache,target=/root/.cache/pip pip install "pytest>=8.0"
COPY toporender/ toporender/
COPY tests/ tests/
USER studio
CMD ["python", "-m", "pytest", "-v", "-o", "cache_dir=/tmp/.pytest_cache"]

FROM base AS studio
COPY toporender/ toporender/
USER studio
EXPOSE 8765
CMD ["python", "-m", "toporender", "studio", "--host", "0.0.0.0", "--no-browser"]
