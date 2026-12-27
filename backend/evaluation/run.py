"""Measures the running system with labeled files, and prints a report in Markdown.

    docker compose exec -T api python -m evaluation.run > docs/evaluation-results.md
    docker compose exec -T api python -m evaluation.run --big 1000

Every file goes through the real API, queue, OCR and AI. The files are deleted afterwards."""
import argparse
import os
import statistics
import sys
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal

import httpx

from app.config import settings
from app.values import letters_only
from evaluation.dataset import Label, Sample, big_file, build

TEXT = ("invoice_number", "supplier_name", "customer_name", "currency")
AMOUNTS = ("subtotal", "tax", "total")
FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", *AMOUNTS)


def same(name: str, right, answer) -> bool:
    if right is None or answer is None:
        return right is None and answer is None
    if name == "invoice_date":
        return date.fromisoformat(answer) == right
    if name in AMOUNTS:
        return Decimal(answer) == right
    return letters_only(answer) == letters_only(right)  # capitals, spaces and signs do not matter


def percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}% ({part}/{whole})" if whole else "–"


class Score:
    def __init__(self):
        self.fields = defaultdict(lambda: [0, 0])  # name -> right, all
        self.files = self.finished = self.invoices = self.found = self.perfect = self.extra = 0
        self.lines = [0, 0]
        self.seconds, self.pages = [], 0

    def right(self) -> tuple[int, int]:
        return sum(v[0] for v in self.fields.values()), sum(v[1] for v in self.fields.values())


def match(labels: list[Label], answers: list[dict], by_page: bool) -> list[tuple[Label, dict | None]]:
    left, pairs = list(answers), []
    for n, label in enumerate(labels):
        found = next((a for a in left if by_page and a["page_from"] == label.page
                      or not by_page and letters_only(a["invoice_number"] or "") == letters_only(label.invoice_number)), None)
        if found:
            left.remove(found)
        pairs.append((label, found))
    return pairs


def main() -> None:
    options = argparse.ArgumentParser()
    options.add_argument("--big", type=int, help="only one PDF with this many pages")
    big = options.parse_args().big
    samples = [big_file(big)] if big else build()
    api = httpx.Client(base_url="http://localhost:8000/api", timeout=120)
    api.post("/auth/login", json={"email": settings.admin_email, "password": settings.admin_password}).raise_for_status()

    ids: dict[int, Sample] = {}
    refused: dict[str, str] = {}
    try:
        started = time.monotonic()
        for start in range(0, len(samples), 40):
            files = [("files", (s.name, s.content)) for s in samples[start:start + 40]]
            answer = api.post("/documents", files=files)
            answer.raise_for_status()
            for sample, result in zip(samples[start:start + 40], answer.json()):
                if result["result"] == "accepted":
                    ids[result["document_id"]] = sample
                else:
                    refused[sample.name] = result["message"]
        documents, last = {}, time.monotonic()
        while len(documents) < len(ids) and time.monotonic() - started < 3000:
            time.sleep(1)
            for i in ids.keys() - documents.keys():
                document = api.get(f"/documents/{i}").json()
                if document["status"] not in ("queued", "processing"):
                    documents[i] = document
            if time.monotonic() - last > 15:
                last = time.monotonic()
                print(f"{len(documents)} of {len(ids)} files, {last - started:.0f} s", file=sys.stderr)
        took = time.monotonic() - started
        answers = {i: every_invoice(api, i) for i in ids}
        report(samples, ids, documents, answers, refused, took)
    finally:
        for i in ids:
            for _ in range(60):
                if api.delete(f"/documents/{i}").status_code != 409:
                    break
                time.sleep(2)


def every_invoice(api: httpx.Client, document_id: int) -> list[dict]:
    result: list[dict] = []
    while True:
        part = api.get(f"/documents/{document_id}/invoices", params={"limit": 200, "offset": len(result)}).json()
        result += part
        if len(part) < 200:
            return result


def report(samples, ids, documents, answers, refused, took) -> None:
    groups: dict[str, Score] = defaultdict(Score)
    invented = [0, 0]
    planted, alarms = [0, 0], [0, 0]
    silent = []
    misses, broken = [], []
    by_name = {sample.name: i for i, sample in ids.items()}

    for sample in samples:
        i = by_name.get(sample.name)
        document = documents.get(i)
        if sample.broken:
            message = refused.get(sample.name) or (document or {}).get("error")
            ok = sample.name in refused or bool(document) and document["status"] == "failed"
            broken.append((sample.name, ok, message))
            continue
        score = groups[sample.group]
        score.files += 1
        if document and document["status"] != "failed":
            score.finished += 1
            score.seconds.append(document["events"][-1]["duration_ms"] / 1000)
            score.pages += document["page_count"]
        found = answers.get(i, [])
        pairs = match(sample.labels, found, sample.group != "Spreadsheet")
        score.extra += len(found) - sum(a is not None for _, a in pairs)
        for label, answer in pairs:
            score.invoices += 1
            score.found += answer is not None
            wrong, wrong_lines = [], False
            for name in FIELDS:
                right = getattr(label, name)
                value = answer[name] if answer else None
                good = answer is not None and same(name, right, value)
                score.fields[name][0] += good
                score.fields[name][1] += 1
                if right is None:
                    invented[1] += 1
                    invented[0] += value is not None
                if not good:
                    wrong.append(name)
                    misses.append((sample.name, name, right, value))
            score.perfect += not wrong
            if sample.group != "Spreadsheet":
                read = [(letters_only(x["description"] or ""), *(None if x[k] is None else Decimal(x[k])
                         for k in ("quantity", "unit_price", "amount"))) for x in (answer or {}).get("line_items", [])]
                for name, quantity, price, amount in label.items:
                    line = (letters_only(name), quantity, price, amount)
                    score.lines[1] += 1
                    if line in read:
                        read.remove(line)
                        score.lines[0] += 1
                    else:
                        wrong_lines = True
            if answer:
                missing = label.invoice_number is None or label.customer_name is None
                if label.wrong:
                    planted[1] += 1
                    planted[0] += answer["needs_review"]
                elif not wrong and not wrong_lines and not missing:
                    alarms[1] += 1
                    alarms[0] += answer["needs_review"]
                if (wrong or wrong_lines) and not answer["needs_review"]:
                    silent.append((sample.name, ", ".join(wrong) or "a line item"))

    every = groups.values()
    good, whole = map(sum, zip(*(s.right() for s in every)))
    files, finished = sum(s.files for s in every), sum(s.finished for s in every)
    invoices = sum(s.invoices for s in every)
    seconds = [x for s in every for x in s.seconds]
    pages = sum(s.pages for s in every)
    lines = [sum(s.lines[k] for s in every) for k in (0, 1)]
    show = print
    show(f"Measured on {date.today()} with `{settings.gemini_model}` (backup `{settings.gemini_backup_model}`), "
         f"{os.cpu_count()} CPU cores, 2 workers.\n")
    show("| Measure | Result |\n|---|---|")
    show(f"| Field accuracy | {percent(good, whole)} |")
    show(f"| Invoices with all 8 fields right | {percent(sum(s.perfect for s in every), invoices)} |")
    show(f"| Line items right (text, quantity, price and amount) | {percent(*lines)} |")
    show(f"| Readable files processed (success rate) | {percent(finished, files)} |")
    show(f"| Readable files that failed (failure rate) | {percent(files - finished, files)} |")
    if broken:
        show(f"| Broken files refused with a message | {percent(sum(ok for _, ok, _ in broken), len(broken))} |")
    show(f"| Values invented where nothing is printed | {invented[0]} of {invented[1]} |")
    show(f"| Invoices that do not exist, reported anyway | {sum(s.extra for s in every)} |")
    if planted[1]:
        show(f"| Planted mistakes sent to review | {percent(*planted)} |")
    show(f"| Correct invoices sent to review for nothing | {percent(*alarms)} |")
    show(f"| Invoices with a wrong value that were not sent to review | {len(silent)} of {invoices} |")
    if seconds:
        show(f"| Processing time per file | median {statistics.median(seconds):.1f} s, longest {max(seconds):.1f} s |")
    show(f"| Everything: {files + len(broken)} files, {pages} pages, {invoices} invoices | {took:.0f} s "
         f"({60 * pages / took:.0f} pages per minute) |\n")
    show("### By kind of file\n\n| Kind | Files | Invoices | Field accuracy | All fields right | Line items | Median time |\n|---|---|---|---|---|---|---|")
    for name, s in groups.items():
        median = f"{statistics.median(s.seconds):.1f} s" if s.seconds else "–"
        show(f"| {name} | {s.finished}/{s.files} | {s.found}/{s.invoices} | {percent(*s.right())} | "
             f"{percent(s.perfect, s.invoices)} | {percent(*s.lines)} | {median} |")
    show("\n### By field\n\n| Field | Accuracy |\n|---|---|")
    for name in FIELDS:
        show(f"| {name} | {percent(*(sum(s.fields[name][k] for s in every) for k in (0, 1)))} |")
    if broken:
        show("\n### Broken files\n\n| File | Refused | Message |\n|---|---|---|")
        for name, ok, message in broken:
            show(f"| {name} | {'yes' if ok else '**no**'} | {message} |")
    if silent:
        show("\n### Wrong, but not sent to review\n\n| File | What |\n|---|---|")
        for name, what in silent:
            show(f"| {name} | {what} |")
    show("\n### Every wrong field\n")
    if misses:
        show("| File | Field | Right | Read |\n|---|---|---|---|")
        for name, field, right, value in misses[:60]:
            show(f"| {name} | {field} | {right if right is not None else 'empty'} | {value if value is not None else 'empty'} |")
        if len(misses) > 60:
            show(f"\nand {len(misses) - 60} more")
    else:
        show("None.")


if __name__ == "__main__":
    main()
