# syntax=docker/dockerfile:1
FROM python:3.13-slim

# System tools used by the extractor:
#   tesseract (OCR, Polish + English), ffmpeg (video frames, audio), fpcalc (libchromaprint-tools: audio
#   fingerprints), rsvg-convert (librsvg2-bin: SVG to PNG); g++ builds py-tlsh (no aarch64 wheel)
# Some networks cannot reach the default Fastly mirror: docker compose build --build-arg DEBIAN_MIRROR=ftp.de.debian.org
ARG DEBIAN_MIRROR=deb.debian.org
RUN sed -i "s#deb.debian.org#${DEBIAN_MIRROR}#g" /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y -o Acquire::Retries=5 --no-install-recommends \
      tesseract-ocr tesseract-ocr-pol tesseract-ocr-eng ffmpeg libchromaprint-tools librsvg2-bin g++ \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md requirements.lock ./
COPY ftf ./ftf
COPY config ./config
COPY scripts ./scripts
COPY tests ./tests
COPY app ./app

# Python dependencies: core + dev (tests) + discover (Playwright) + vision (opencv-contrib-python-headless)
# + demo (Streamlit).
#   PIP_INDEX_URL: a PyPI mirror for networks that cannot reach pypi.org (empty = pypi.org)
#   OFFLINE_WHEELS=1: install only from ./wheelhouse (no network), see scripts/build_wheelhouse.sh
ARG PIP_INDEX_URL=
ARG OFFLINE_WHEELS=0
ARG EXTRAS=dev,discover,vision,demo
RUN --mount=type=bind,source=wheelhouse,target=/wheelhouse \
    if [ "$OFFLINE_WHEELS" = "1" ]; then \
      pip install --no-cache-dir --no-index --find-links /wheelhouse -c requirements.lock ".[${EXTRAS}]"; \
    else \
      PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.org/simple}" PIP_DEFAULT_TIMEOUT=60 \
      pip install --no-cache-dir -c requirements.lock ".[${EXTRAS}]"; \
    fi

# Headless Chromium for the Meta Ad Library search (ftf.discover); landing pages are never opened with it.
# INSTALL_CHROMIUM=0 skips the download (cdn.playwright.dev); everything except discovery still works.
ARG INSTALL_CHROMIUM=1
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN if [ "$INSTALL_CHROMIUM" = "1" ]; then \
      python -m playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*; \
    fi

# face and logo reference base (Wikimedia Commons, licences in reference/ATTRIBUTION.md); after pip so
# a change to the base does not reinstall the packages
COPY reference ./reference

# import-linter contracts (tests/architecture checks them)
COPY .importlinter ./

# Mount the organizer materials read-only at /materials and keep runs and data in volumes:
#   docker run -p 8000:8000 -v /path/to/materials:/materials:ro -v ftf-runs:/app/runs -v ftf-data:/app/data follow-the-fake
ENV FTF_RUNS_DIR=/app/runs \
    FTF_ALLOWED_ROOTS=/materials:/app/tests/fixtures:/app/data/discover
EXPOSE 8000
CMD ["uvicorn", "ftf.api:app", "--host", "0.0.0.0", "--port", "8000"]
