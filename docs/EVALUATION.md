# Evaluation

**99.5% of the fields were right** (1098 of 1104). Digital PDFs and spreadsheets: 100%. Poor scans: 93.8%.
All 10 planted mistakes were found, no value was invented, and every readable file was processed.
A PDF with 1000 pages took 3 minutes.

## How it was measured

[`backend/evaluation/dataset.py`](../backend/evaluation/dataset.py) makes 73 labeled files with 138 invoices, and
[`run.py`](../backend/evaluation/run.py) sends them through the real system: upload API, queue, OCR, Gemini,
validation. Then it compares every value with the label.

| Group | Files | What it tests |
|---|---|---|
| Digital PDF | 24 | Four layouts: BDT, USD, German with decimal comma, letter with discount. Four invoices lack the number or customer |
| PDF with 10 invoices | 3 | Finding where each invoice starts |
| Invoice over several pages | 3 | 60 lines each |
| Clean scan | 12 | JPG, PNG, TIFF and PDF at 200 dpi, slightly crooked |
| Poor scan | 12 | 125 dpi, crooked up to 1.8°, shadow, specks, out of focus |
| Spreadsheet | 3 | XLSX with two sheets, XLS, CSV, 15 invoices each |
| Planted mistakes | 10 | 8 wrong totals, 2 invoices sent a second time |
| Broken files | 6 | Cut off, password, empty, wrong content, wrong type |

A field counts as right only if it is equal to the label: amounts to the cent, dates to the day. For names and numbers,
capitals, spaces and signs are ignored. If nothing is printed, only an empty answer is right.

Repeat it (about 5 minutes on the free Gemini plan; the files are deleted afterwards):

```
docker compose exec -T api python -m evaluation.run
docker compose exec -T api python -m evaluation.run --big 1000
```

## What the numbers do not say

- **The invoices are invented.** That makes the labels exact and avoids private data, but real invoices have logos,
  stamps, handwriting and more layouts. Expect lower accuracy there. The next step would be a set of real, labeled
  invoices from the company.
- **The files also helped to improve the system.** The first run showed two weak points, described below. They were
  fixed, so this is not a blind test any more.
- Time depends mostly on the Gemini plan. On the free plan the program often has to wait for the limit per minute.

## What the first run showed

| Found | Cause | Fix |
|---|---|---|
| Poor scans: only 83.3% of fields right, most mistakes in scans inside PDFs | Pages were enlarged to 300 dpi before cleaning, so the specks became too big for the filter | Clean at a smaller size. On six other invoices, not from this set, the values found rose from 32 to 47 of 56 |
| 7 correct invoices were sent to review | `06.04.2026` was treated as unclear: day or month first? | With dots, the day always comes first. `06/04/2026` still asks a person |

## One PDF with 1000 pages

1000 invoices, one per page, in the same four layouts. Reading, AI and validation together took **182 seconds**.

| Measure | Result |
|---|---|
| Field accuracy | 99.9% (7992/8000) |
| Invoices with all 8 fields right | 99.2% (992/1000) |
| Line items right (text, quantity, price and amount) | 100.0% (3008/3008) |
| Invoices that do not exist, reported anyway | 0 |
| Correct invoices sent to review for nothing | 8.3% (82/992) |

All 82 needless reviews were the unclear dates described above. This file was measured before that fix.
The eight wrong fields were two kinds: `To: Corner Bakery` instead of `Corner Bakery`, and a missing currency.

## Results in full

Measured on 2026-12-26 with `gemini-3.5-flash-lite` (backup `gemini-3.1-flash-lite`), 8 CPU cores, 2 workers.

| Measure | Result |
|---|---|
| Field accuracy | 99.5% (1098/1104) |
| Invoices with all 8 fields right | 97.1% (134/138) |
| Line items right (text, quantity, price and amount) | 95.2% (434/456) |
| Readable files processed (success rate) | 100.0% (67/67) |
| Readable files that failed (failure rate) | 0.0% (0/67) |
| Broken files refused with a message | 100.0% (6/6) |
| Values invented where nothing is printed | 0 of 4 |
| Invoices that do not exist, reported anyway | 0 |
| Planted mistakes sent to review | 100.0% (10/10) |
| Correct invoices sent to review for nothing | 0.9% (1/115) |
| Invoices with a wrong value that were not sent to review | 2 of 138 |
| Processing time per file | median 2.0 s, longest 8.7 s |
| Everything: 73 files, 103 pages, 138 invoices | 114 s (54 pages per minute) |

### By kind of file

| Kind | Files | Invoices | Field accuracy | All fields right | Line items | Median time |
|---|---|---|---|---|---|---|
| Digital PDF | 24/24 | 24/24 | 100.0% (192/192) | 100.0% (24/24) | 100.0% (75/75) | 1.6 s |
| PDF with 10 invoices | 3/3 | 30/30 | 100.0% (240/240) | 100.0% (30/30) | 100.0% (86/86) | 6.9 s |
| Invoice over several pages | 3/3 | 3/3 | 100.0% (24/24) | 100.0% (3/3) | 98.3% (177/180) | 7.8 s |
| Clean scan | 12/12 | 12/12 | 100.0% (96/96) | 100.0% (12/12) | 94.4% (34/36) | 2.2 s |
| Poor scan | 12/12 | 12/12 | 93.8% (90/96) | 66.7% (8/12) | 57.5% (23/40) | 3.4 s |
| Spreadsheet | 3/3 | 45/45 | 100.0% (360/360) | 100.0% (45/45) | – | 0.1 s |
| Planted mistakes | 10/10 | 12/12 | 100.0% (96/96) | 100.0% (12/12) | 100.0% (39/39) | 1.6 s |

### By field

| Field | Accuracy |
|---|---|
| invoice_number | 100.0% (138/138) |
| invoice_date | 100.0% (138/138) |
| supplier_name | 98.6% (136/138) |
| customer_name | 100.0% (138/138) |
| currency | 98.6% (136/138) |
| subtotal | 100.0% (138/138) |
| tax | 99.3% (137/138) |
| total | 99.3% (137/138) |

### Broken files

| File | Refused | Message |
|---|---|---|
| cut-off.pdf | yes | The PDF is damaged and cannot be opened. |
| password.pdf | yes | The PDF is protected with a password. |
| empty.pdf | yes | The file is empty. |
| text-as-image.png | yes | The content is not a valid PNG file. |
| cut-off.jpg | yes | The image is damaged and cannot be opened. |
| program.exe | yes | File type not supported. Use PDF, JPG, PNG, TIFF, XLSX, XLS or CSV. |

### Wrong, but not sent to review

| File | What |
|---|---|
| long-1.pdf | a line item |
| scan-07.tiff | a line item |

### Every wrong field

| File | Field | Right | Read |
|---|---|---|---|
| poor-02.png | supplier_name | Meghna Steel Works | Meghna Stee! Works |
| poor-02.png | tax | 11906.33 | empty |
| poor-04.pdf | currency | BDT | empty |
| poor-04.pdf | total | 19368.96 | empty |
| poor-08.pdf | currency | BDT | empty |
| poor-10.png | supplier_name | Vantage Freight Lines | empty |
