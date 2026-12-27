"""Turns printed text into numbers and dates, without guessing."""
import re
from collections.abc import Iterable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
NUMBER = re.compile(r"\d(?:[\d.,']*\d)?")
MAX_AMOUNT = Decimal(10) ** 14


def uses_decimal_comma(texts: Iterable[str | None]) -> bool:
    """1.500,00 is European style. One clear amount tells the style of the whole invoice."""
    return any(re.search(r"\d,\d{1,2}(?!\d)", t.translate(BANGLA_DIGITS)) and "." not in t.rsplit(",", 1)[-1]
               for t in texts if t)


def parse_number(text: str | None, decimal_comma: bool = False) -> Decimal | None:
    """'$1,725.00' -> 1725.00, '(50.00)' -> -50.00, unreadable -> None"""
    if not text:
        return None
    text = text.translate(BANGLA_DIGITS).strip().removesuffix("/-")  # Tk. 500/-
    compact = re.sub(r"(?<=\d)[\s\u00a0\u202f](?=\d{3})", "", text)  # 1 725,00
    found = NUMBER.findall(compact)
    if len(found) != 1:
        return None  # nothing, or several numbers: do not pick one
    digits = found[0].replace("'", "")
    if decimal_comma:
        digits = digits.replace(".", "").replace(",", ".")
    else:
        digits = digits.replace(",", "")
    try:
        value = Decimal(digits)
    except InvalidOperation:
        return None
    if value >= MAX_AMOUNT:
        return None
    before = compact[: compact.index(found[0])]
    negative = "-" in before or "−" in before or (compact.startswith("(") and compact.endswith(")"))
    return -value if negative or compact.endswith("-") else value


def numbers_in(text: str) -> set[Decimal]:
    """Every number printed in the text, read in both styles."""
    numbers = set()
    text = re.sub(r"(?<=\d)[\u00a0\u202f](?=\d{3})", "", text.translate(BANGLA_DIGITS))
    for token in NUMBER.findall(text):
        for style in (False, True):
            value = parse_number(token, style)
            if value is not None:
                numbers.add(value)
    return numbers


def parse_date(text: str | None, day_first: bool | None = None) -> tuple[date | None, bool]:
    """Returns the date and whether it is certain. 03/04/2026 can be March or April."""
    if not text:
        return None, True
    text = " ".join(text.translate(BANGLA_DIGITS).replace(",", " ").split())
    iso = re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", text)
    short = re.match(r"(\d{1,2})[-/. ](\d{1,2})[-/. ](\d{4}|\d{2})(?!\d)", text)
    try:
        if iso:
            return date(*map(int, iso.groups())), True
        if short:
            first, second, year = map(int, short.groups())
            year += 2000 if year < 100 else 0
            if first > 12 or second > 12 or first == second:
                day, month = (first, second) if first > 12 or first == second else (second, first)
                return date(year, month, day), True
            if re.match(r"\d+\.\d+\.", text):  # 06.04.2026: with dots, the day is always first
                day_first = True
            day, month = (second, first) if day_first is False else (first, second)
            return date(year, month, day), day_first is not None
    except ValueError:  # such as 31 February
        return None, False
    words = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text.replace("-", " ").replace(".", " "), flags=re.I)
    words = " ".join(words.split())
    for pattern in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%d %b %y", "%d %B %y"):
        try:
            return datetime.strptime(words, pattern).date(), True
        except ValueError:
            continue
    return None, False


COMPANY_ENDINGS = {"ltd", "limited", "inc", "incorporated", "llc", "co", "corp", "corporation", "company", "pvt", "plc", "gmbh"}


def name_key(name: str | None) -> str | None:
    """'Dhaka Paper (Pvt.) Ltd.' and 'DHAKA PAPER LIMITED' -> 'dhakapaper'"""
    words = re.findall(r"\w+", (name or "").casefold().replace("'", ""))
    while len(words) > 1 and words[-1] in COMPANY_ENDINGS:
        words.pop()
    return "".join(words)[:255] or None


def letters_only(text: str) -> str:
    """For comparing names: 'Dhaka Paper, Ltd.' and 'DHAKA PAPER LTD' are the same."""
    return "".join(c for c in text.casefold() if c.isalnum())
