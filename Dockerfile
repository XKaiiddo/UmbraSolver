# Umbra Solver — Railway / Docker image
# Chromium runs inside the container; no third-party solver is contacted.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UMBRA_HOST=0.0.0.0 \
    UMBRA_PORT=8787 \
    UMBRA_MAX_CONCURRENCY=1 \
    UMBRA_JAR_DIR=/data/jars \
    UMBRA_PROFILE=/data/profile \
    UMBRA_CHROMIUM_PATH=/usr/bin/chromium \
    UMBRA_HEADLESS=0

# Chromium + Xvfb + audio tooling. fonts-* keeps the fingerprint believable.
RUN apt-get update && apt-get install -y --no-install-recommends \
        chromium \
        xvfb \
        ffmpeg \
        ca-certificates \
        curl \
        fonts-liberation \
        fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml requirements.txt README.md ./
COPY umbra ./umbra
COPY umbra-solver ./

# stealth -> patchright (better Cloudflare pass rate), audio -> vosk
RUN python -m pip install --upgrade pip \
    && pip install ".[stealth,audio]"

# 41 MB English Vosk model for the reCAPTCHA audio fallback. Optional: if the
# download fails the build continues and /v1/solvers reports audio unavailable.
RUN mkdir -p /root/.cache/umbra \
    && (curl -fsSL --retry 3 \
          https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip \
          -o /tmp/vosk.zip \
        && python -c "import zipfile; zipfile.ZipFile('/tmp/vosk.zip').extractall('/root/.cache/umbra')" \
        && rm -f /tmp/vosk.zip) \
    || echo "vosk model download skipped"

COPY docker-entrypoint.sh /usr/local/bin/umbra-entrypoint
RUN chmod +x /usr/local/bin/umbra-entrypoint \
    && mkdir -p /data/jars /data/profile

EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/v1/health' % os.environ.get('PORT','8787'), timeout=3)" || exit 1

ENTRYPOINT ["/usr/local/bin/umbra-entrypoint"]
