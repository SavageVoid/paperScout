# The search API as a self-contained image: source and server command inside, no
# bind mounts, non-root. It runs anywhere that can reach Postgres:
#
#   docker build -f docker/search/Dockerfile -t docpulse-search .
#   docker run -p 8090:8080 --env-file .env -e DOCPULSE_PG_HOST=<host> \
#       -v docpulse-model-cache:/models/hf docpulse-search
#
# The embedding model is NOT baked in by default (~130 MB). On first start the API
# downloads the pinned EMBED_MODEL_ID@EMBED_MODEL_REVISION into HF_HOME (/models/hf);
# mount a volume there so that happens once. To bake it in for a cluster with no
# volume or no internet, build with:
#
#   --build-arg BAKE_MODEL=1 --build-arg EMBED_MODEL_ID=... --build-arg EMBED_MODEL_REVISION=...
#
# (a volume mounted on /models/hf would then hide the baked copy).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/models/hf \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false \
    PYTHONPATH=/opt/docpulse/src \
    SEARCH_HOST=0.0.0.0 \
    SEARCH_PORT=8080

# CPU-only torch first, from the PyTorch CPU index, so pip resolves
# sentence-transformers against it instead of pulling the CUDA build (~2.5 GB).
# Same torch as docker/embed/Dockerfile: queries must encode like the stored vectors.
COPY docker/search/requirements.txt /tmp/requirements-search-image.txt
RUN pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.15.0" \
 && pip install -r /tmp/requirements-search-image.txt \
 && rm /tmp/requirements-search-image.txt

# Same uid as the embedder, so the shared model-cache volume keeps one owner.
RUN useradd --uid 50100 --create-home --shell /usr/sbin/nologin docpulse \
 && mkdir -p /models/hf /opt/docpulse \
 && chown -R 50100:50100 /models/hf

ARG BAKE_MODEL=0
ARG EMBED_MODEL_ID=""
ARG EMBED_MODEL_REVISION=""
USER 50100
RUN if [ "$BAKE_MODEL" = "1" ]; then \
      test -n "$EMBED_MODEL_ID" && test -n "$EMBED_MODEL_REVISION" \
        || { echo "BAKE_MODEL=1 needs EMBED_MODEL_ID and EMBED_MODEL_REVISION" >&2; exit 1; }; \
      python -c "from huggingface_hub import snapshot_download as d; d('$EMBED_MODEL_ID', revision='$EMBED_MODEL_REVISION')"; \
    fi

# Source last: a code change rebuilds only this layer, not torch.
COPY --chown=50100:50100 src/ /opt/docpulse/src/
WORKDIR /opt/docpulse

EXPOSE 8080
# Liveness only: a database outage must not mark the process unhealthy (/readyz is
# for that). start-period covers the model warm-up.
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/livez', timeout=5)"]

CMD ["python", "-m", "docpulse.search"]
