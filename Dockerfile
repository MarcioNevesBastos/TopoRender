FROM python:3.13-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TOPORENDER_HOME=/home/studio/.toporender
WORKDIR /app
RUN useradd --create-home --uid 10001 studio \
    && install -d -o studio -g studio "$TOPORENDER_HOME"
COPY requirements-docker.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --only-binary=:all: -r requirements-docker.txt

RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*

FROM base AS test
RUN --mount=type=cache,target=/root/.cache/pip pip install "pytest==8.4.2" "coverage==7.10.7" "radon==6.0.1" "fiona==1.10.1"
COPY toporender/ toporender/
COPY tests/ tests/
USER studio
ENV COVERAGE_FILE=/tmp/.coverage
CMD ["sh", "-ec", "python -c 'from toporender.pipeline import RenderEngine; RenderEngine.warmup()' && coverage run --source=toporender -m pytest -v -p no:cacheprovider && coverage report --include='*/cli.py,*/benchmark.py,*/jobs.py,*/memory.py,*/storage.py,*/pipeline.py,*/server.py,*/projects.py,*/catalog.py,*/config.py' --fail-under=90"]

FROM base AS studio
COPY toporender/ toporender/
USER studio
EXPOSE 8765
CMD ["python", "-m", "toporender", "studio", "--host", "0.0.0.0", "--no-browser"]
