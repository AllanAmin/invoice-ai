from datetime import date
from decimal import Decimal

import pytest

from app.values import parse_date, parse_number, uses_decimal_comma


@pytest.mark.parametrize(
    "text,comma,expected",
    [
        ("$1,725.00", False, "1725.00"),
        ("1,25,000.50", False, "125000.50"),  # South Asian grouping
        ("1.725,00 €", True, "1725.00"),
        ("1 725,00", True, "1725.00"),
        ("৳১,৫০০.০০", False, "1500.00"),
        ("(50.00)", False, "-50.00"),
        ("-50.00", False, "-50.00"),
        ("Tk. 500/-", False, "500"),
        ("12 - 15", False, None),  # two numbers: do not choose
        ("free", False, None),
        ("", False, None),
        (None, False, None),
    ],
)
def test_parse_number(text, comma, expected):
    assert parse_number(text, comma) == (None if expected is None else Decimal(expected))


def test_decimal_comma_is_detected():
    assert uses_decimal_comma(["1.500,00", None])
    assert not uses_decimal_comma(["1,500.00", "1,500"])


@pytest.mark.parametrize(
    "text,expected,certain",
    [
        ("2026-01-05", date(2026, 1, 5), True),
        ("25/01/2026", date(2026, 1, 25), True),
        ("01/25/26", date(2026, 1, 25), True),
        ("5 January 2026", date(2026, 1, 5), True),
        ("Jan 5th, 2026", date(2026, 1, 5), True),
        ("05-Jan-2026", date(2026, 1, 5), True),
        ("03/04/2026", date(2026, 4, 3), False),
        ("31/02/2026", None, False),
        ("soon", None, False),
        (None, None, True),
        ("06.04.2026", date(2026, 4, 6), True),
    ],
)
def test_parse_date(text, expected, certain):
    assert parse_date(text) == (expected, certain)
