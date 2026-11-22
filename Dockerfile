FROM python:3.13-slim

# OCR (Polish + English) and video decoding used by the extractor; g++ builds py-tlsh (no aarch64 wheel)
# Some networks cannot reach the default Fastly mirror: docker compose build --build-arg DEBIAN_MIRROR=ftp.de.debian.org
ARG DEBIAN_MIRROR=deb.debian.org
RUN sed -i "s#deb.debian.org#${DEBIAN_MIRROR}#g" /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y -o Acquire::Retries=5 --no-install-recommends tesseract-ocr tesseract-ocr-pol tesseract-ocr-eng ffmpeg g++ \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY ftf ./ftf
COPY config ./config
COPY scripts ./scripts
COPY tests ./tests
# PIP_INDEX_URL: a PyPI mirror for networks that cannot reach pypi.org (empty = pypi.org)
ARG PIP_INDEX_URL=
RUN PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.org/simple}" PIP_DEFAULT_TIMEOUT=60 \
    pip install --no-cache-dir ".[dev,discover]"
# Headless Chromium for the Meta Ad Library search (ftf.discover); landing pages are never opened with it
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN python -m playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*

# Mount the organizer materials read-only at /materials and keep runs and data in volumes:
#   docker run -p 8000:8000 -v /path/to/materials:/materials:ro -v ftf-runs:/app/runs -v ftf-data:/app/data follow-the-fake
ENV FTF_RUNS_DIR=/app/runs \
    FTF_ALLOWED_ROOTS=/materials:/app/tests/fixtures:/app/data/discover
EXPOSE 8000
CMD ["uvicorn", "ftf.api:app", "--host", "0.0.0.0", "--port", "8000"]
