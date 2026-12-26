# Invoice AI

Reads invoices (PDF, images, Excel, CSV), extracts the data with AI, checks it, and makes it searchable.

> Work in progress. Done so far: database, login, file upload, background queue, and reading
> PDF, JPG, PNG, TIFF, XLSX, XLS and CSV files (with OCR for scans), extracting invoices with AI,
> validation, duplicate detection, and comparing two documents.

## Run it

You need [Docker](https://www.docker.com/products/docker-desktop/).

1. Copy `.env.example` to `.env` and replace every `change-me` value.
2. Put a [Google Gemini key](https://aistudio.google.com/apikey) in `GEMINI_API_KEY`.
   The text of uploaded documents is sent to Google. On the free plan Google may use it to improve
   its products, so use a paid plan for real invoices.
3. Start everything:

   ```
   docker compose up -d --build
   ```

4. Open the API page: http://localhost:8000/docs

If the build fails with `CERTIFICATE_VERIFY_FAILED`, an antivirus or company proxy is scanning HTTPS.
Export its root certificate (PEM format) as a `.crt` file into `backend/certs/` and build again.

## Run the tests

```
docker compose exec api pytest
```

Tests use a separate database, so your data is not touched. To run two groups at the same time,
give each its own number: `docker compose exec -e TEST_RUN=1 api pytest tests/test_readers.py`
