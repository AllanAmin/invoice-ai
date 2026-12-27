# Invoice AI

Reads invoices from PDF files, scans, photos and spreadsheets, extracts the data with AI, checks it,
and shows a person only what needs a second look.

- **Reads** PDF, JPG, PNG, TIFF, XLSX, XLS and CSV, with OCR for scans. One PDF can hold hundreds of invoices.
- **Extracts** number, date, supplier, customer, currency, subtotal, tax, total and line items.
  A value that is not printed in the document is left empty, never invented.
- **Checks** the sums, missing values, odd dates and duplicates.
- **Compares** two files, PDF with PDF or PDF with Excel, invoice by invoice.
- **Searches** by number, name, product, date and amount, and by meaning ("office stationery" finds paper).
- **Website** to upload, follow the progress, correct values next to the original page, and approve.

**Measured:** 99.5% of fields right on 138 labeled invoices, 93.8% on poor scans, 1000 pages in 3 minutes.
The invoices are invented, see [how it was measured](docs/EVALUATION.md).

**Video walkthrough (6 min):** https://youtu.be/WhgWQ2yDKL0

**Review:** the original page next to the extracted values. The printed total is wrong, and the note says why.

![Review page](docs/images/review.png)

**Compare:** a PDF against an Excel list, invoice by invoice.

![Compare page](docs/images/compare.png)

**Overview:** upload files and see what needs attention.

![Overview page](docs/images/overview.png)

## Run it

You need [Docker](https://www.docker.com/products/docker-desktop/) and a free
[Google Gemini key](https://aistudio.google.com/apikey).

1. Copy `.env.example` to `.env`. Replace every `change-me` value and put your key in `GEMINI_API_KEY`.
   `JWT_SECRET` needs at least 32 characters, `ADMIN_PASSWORD` at least 12.
2. Start everything:

   ```
   docker compose up -d --build
   ```

3. Open http://localhost:3000 and log in with `ADMIN_EMAIL` and `ADMIN_PASSWORD`.
4. Upload the three files in `samples/`. One invoice in the PDF has a wrong total on purpose.
   Then compare `1-invoices.pdf` with `3-ledger.xlsx` on the Compare page.

The API is documented at http://localhost:8000/docs.

**Privacy:** the text of uploaded documents is sent to Google. On the free plan Google may use it to improve
its products, so use a paid plan for real invoices.

If the build fails with `CERTIFICATE_VERIFY_FAILED`, an antivirus or company proxy is scanning HTTPS.
Export its root certificate (PEM format) as a `.crt` file into `backend/certs/` and build again.

## Documents

| | |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | Diagram, database schema, decisions, security, limits |
| [Evaluation](docs/EVALUATION.md) | How accuracy was measured, and the results |
| [Use of AI](docs/AI_USE.md) | The prompt sent to Gemini, and how AI helped to build this |

## API

| | |
|---|---|
| `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me` | Session in an HttpOnly cookie |
| `POST /api/documents` | Upload up to 50 files. Answers at once, the work happens in the background |
| `GET /api/documents`, `GET /api/documents/{id}` | Status, progress and history |
| `GET /api/documents/{id}/invoices`, `/pages`, `/file` | Results, text and the original |
| `POST /api/documents/{id}/reprocess` | Try a failed document again. Pages that were already read are kept |
| `DELETE /api/documents/{id}` | Remove a file and everything read from it |
| `GET /api/invoices` | Search: `q`, `by=text` or `by=meaning`, `date_from`, `date_to`, `total_from`, `total_to`, `currency`, `needs_review` |
| `PATCH /api/invoices/{id}` | Correct values or approve. Every change is kept with user and time |
| `POST /api/invoices/{id}/check` | Check typed values without saving them |
| `POST /api/cross-check` | Compare two documents |
| `GET /api/stats` | Numbers for the overview page |

## Tests

```
docker compose exec api pytest
```

**Result on 2026-12-27: 157 passed, 0 failed.**

| Tests | Passed |
|---|---|
| Reading PDF, scans (OCR) and spreadsheets, damaged files | 27 of 27 |
| AI extraction, with a fake AI | 22 of 22 |
| Upload, processing status, reprocessing, login | 25 of 25 |
| Validation, duplicates, comparing files, amounts and dates | 54 of 54 |
| Invoice list, corrections, search, AI errors and limits | 29 of 29 |

The tests use their own database and never call the real AI, so they cost nothing
and your data is not touched. To run two groups at the same time, give each its own number:
`docker compose exec -e TEST_RUN=1 api pytest tests/test_readers.py`

To work on the website with instant updates, run `npm install` and `npm run dev` in `frontend/`.

## Folders

```
backend/app/          API (routers/), background worker, reading, OCR, AI, validation, search
backend/alembic/      database changes, one file per step
backend/tests/        automated tests
backend/evaluation/   labeled dataset and the script that measures accuracy
frontend/src/         website (React)
samples/              files to try
```
