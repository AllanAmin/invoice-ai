# Architecture

```mermaid
flowchart LR
    B[Browser<br/>React] -->|port 3000| W[web<br/>nginx]
    W -->|/api| A[api<br/>FastAPI]
    A -->|save file| F[(uploads<br/>volume)]
    A -->|new job| R[(redis<br/>queue)]
    A <--> D[(db<br/>PostgreSQL + pgvector)]
    R --> C[worker<br/>Celery]
    F --> C
    C <--> D
    C -->|page text| G[Google Gemini]
    A -->|search text| G
```

An upload only saves the file and puts a job in the queue, so it answers at once. The worker does the slow work:

```mermaid
flowchart TD
    U[Queued] --> K{Type?}
    K -->|digital PDF| T[Read the text]
    K -->|scan or photo| O[OCR with Tesseract<br/>straighten, remove shadows and specks if unsure]
    K -->|Excel, CSV| S[Read the cells]
    T --> E[Gemini: up to 15 pages per request<br/>4 requests at a time]
    O --> E
    S -->|clear column names| N[Read the columns, no AI]
    S -->|anything else| E
    E --> P[Is every value printed in the document?<br/>If not: leave empty and add a note]
    N --> V
    P --> V[Check sums, missing values, dates, duplicates]
    V -->|all fits| OK[Checked]
    V -->|problem| H[Needs review by a person]
    O -->|nothing readable| X[Failed, with a reason]
```

## Database

```mermaid
erDiagram
    users ||--o{ documents : uploads
    documents ||--o{ document_pages : has
    documents ||--o{ invoices : contains
    documents ||--o{ processing_events : history
    invoices ||--o{ line_items : has
    invoices ||--o{ validation_issues : has
    invoices ||--o{ corrections : has
    users ||--o{ corrections : makes

    users { int id PK
            string email UK
            string password_hash
            string role
            bool is_active }
    documents { int id PK
                int uploaded_by FK
                string file_name
                string sha256 "same file = same hash"
                string status "queued, processing, completed, needs_review, failed"
                int page_count
                int pages_done
                int pages_extracted
                string error }
    document_pages { int id PK
                     int document_id FK
                     int page_number
                     string method "digital, ocr, spreadsheet, failed"
                     float ocr_confidence
                     string text
                     bool extracted }
    invoices { int id PK
               int document_id FK
               int page_from
               int page_to
               string invoice_number
               date invoice_date
               string supplier_name
               string customer_name
               string currency
               numeric subtotal
               numeric tax
               numeric total
               string number_key "simplified, to find duplicates"
               vector embedding "384 numbers, search by meaning"
               json ai_result "untouched AI answer"
               bool needs_review
               int reviewed_by FK }
    line_items { int id PK
                 int invoice_id FK
                 int position
                 string description
                 numeric quantity
                 numeric unit_price
                 numeric amount }
    validation_issues { int id PK
                        int invoice_id FK
                        string rule
                        string field
                        string severity "error or warning"
                        string message }
    corrections { int id PK
                  int invoice_id FK
                  int user_id FK
                  string field
                  string old_value
                  string new_value
                  datetime created_at }
    processing_events { int id PK
                        int document_id FK
                        string stage
                        string message
                        int duration_ms
                        datetime created_at }
```

## Decisions

| Decision | Why |
|---|---|
| The AI copies text, the program does the rest | The AI returns amounts and dates exactly as printed. Python turns them into numbers and checks that each one really is in the document. This is what stops invented values. |
| Text goes to the AI, not pictures | Cheaper and faster for long files, and the check above needs the text. The price: a page that OCR cannot read is lost for the AI too. |
| Spreadsheets with clear column names skip the AI | Exact, free and instant. |
| Money is stored as exact decimals | `0.1 + 0.2` is not `0.3` with floating-point numbers. |
| Problems are errors or warnings | Only errors ask for a person. Too many alarms would be ignored. |
| Embedding per invoice, not per page | People search for an invoice. A page can hold several. |
| No vector index | PostgreSQL compares all vectors, which is exact and works well together with filters. From some hundred thousand invoices on, an HNSW index would be needed. |

## Reliability

- Pages are saved one by one. After a crash or a used-up AI limit, processing continues where it stopped.
- A lock in Redis makes sure that only one worker handles a document. If the worker dies, the lock ends, and a
  job that runs every 2 minutes puts the document back in the queue, at most twice.
- If the AI is busy, a second model is asked, then the program waits as long as Google says.
- If an AI answer is too long or broken, the pages are split in half and asked again.
- If embeddings fail, the document is still finished. They are made later.

## Security

- Passwords are hashed with argon2. After 5 failed logins, that email is blocked for 15 minutes.
- The session cookie is HttpOnly and SameSite=strict, so scripts and other websites cannot use it.
- Every endpoint except login, logout and health needs a login.
- Files are checked by content, not by name, limited in size, and stored under a random name.
- Text in a document is data: the AI is told to ignore instructions in it, its answer has a fixed shape, and values
  that are not in the document are refused.
- Secrets are only in `.env`, which Git ignores. Containers do not run the backend as root, and the ports are open
  on this computer only.

## Growing

Run more workers with `docker compose up -d --scale worker=3`, but move the `--beat` timer into a service of its own
first, so timed jobs are not started three times. After that the limits are the AI plan, then shared file storage
(S3 instead of a Docker volume).

## Known limits

- OCR is set up for English. Bengali and other scripts work in digital PDFs, not in scans.
- Handwriting is not supported.
- All users see all documents. There are two roles in the database, but no different rights yet.
- For use on the internet it needs HTTPS in front, and `COOKIE_SECURE=true`.
