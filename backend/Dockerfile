FROM python:3.12-slim
# OMP_THREAD_LIMIT: we already run several OCR pages at once, so one thread each is faster
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OMP_THREAD_LIMIT=1
WORKDIR /app

# OCR program: reads text from images
# (retries and cache: a slow or unstable internet connection does not start from zero)
RUN --mount=type=cache,target=/var/cache/apt --mount=type=cache,target=/var/lib/apt/lists \
    apt-get -o Acquire::Retries=8 update \
    && apt-get -o Acquire::Retries=8 install -y --no-install-recommends tesseract-ocr tesseract-ocr-osd

# Optional: antivirus or company proxies that scan HTTPS use their own certificate.
# Put its .crt file in certs/ (see README). With no file there, this changes nothing.
COPY certs/ /usr/local/share/ca-certificates/local/
RUN update-ca-certificates
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    PIP_CERT=/etc/ssl/certs/ca-certificates.crt

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --retries 10 --timeout 60 -r requirements.txt

# Do not run as root inside the container
RUN useradd --create-home appuser && mkdir /storage && chown appuser /app /storage
COPY --chown=appuser . .
USER appuser

# Update the tables, create the admin, then start the API
CMD ["sh", "-c", "alembic upgrade head && python -m app.seed && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
