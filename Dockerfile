FROM python:3.13-slim

# OCR (Polish + English) and video decoding used by the extractor
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-pol tesseract-ocr-eng ffmpeg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY ftf ./ftf
COPY config ./config
COPY scripts ./scripts
COPY tests ./tests
RUN pip install --no-cache-dir ".[dev]"

# Mount the organizer materials read-only at /materials and keep runs in a volume:
#   docker run -p 8000:8000 -v /path/to/materials:/materials:ro -v ftf-runs:/app/runs follow-the-fake
ENV FTF_RUNS_DIR=/app/runs \
    FTF_ALLOWED_ROOTS=/materials:/app/tests/fixtures
EXPOSE 8000
CMD ["uvicorn", "ftf.api:app", "--host", "0.0.0.0", "--port", "8000"]
