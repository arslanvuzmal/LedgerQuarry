from datetime import date
from decimal import Decimal

import pytest

from ledgerquarry.extraction import invoice_from_extraction, parse_date, parse_money


@pytest.mark.parametrize(
    "raw,expected",
    [
        (1234.5, "1234.5"),
        ("1,234.50", "1234.50"),
        ("1.234,50", "1234.50"),
        ("€1.234,50", "1234.50"),
        ("12,50", "12.50"),
        ("12.345.678", "12345678"),
        ("12,345,678", "12345678"),
        ("1 234 567 Ft", "1234567"),
        ("(120.00)", "-120.00"),
        ("-45", "-45"),
        ("$ 99.99", "99.99"),
        ("1'250.00", "1250.00"),
    ],
)
def test_parse_money(raw, expected):
    assert parse_money(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["1,234", "1.234", "abc", "12,34,5", True])
def test_parse_money_rejects_ambiguous_or_garbage(raw):
    with pytest.raises(ValueError):
        parse_money(raw)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2026-12-11", date(2026, 12, 11)),
        ("2026.12.11.", date(2026, 12, 11)),
        ("11.12.2026", date(2026, 12, 11)),
    ],
)
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


def test_parse_date_rejects_slash_dates():
    with pytest.raises(ValueError):
        parse_date("03/04/2026")


def test_wrapped_schema_and_confidence():
    inv = invoice_from_extraction(
        {
            "invoice_number": {"value": "A-1", "confidence": 99},
            "invoice_date": {"value": "2026-12-01", "confidence": 90},
            "vendor": {"name": {"value": "Acme", "confidence": 60}, "country": {"value": "hu"}},
            "currency": {"value": "€", "confidence": 95},
            "total": {"value": "1.190,00", "confidence": 97},
            "line_items": [
                {
                    "description": {"value": "Thing"},
                    "quantity": {"value": 2},
                    "unit_price": {"value": "10"},
                    "line_total": {"value": 20},
                }
            ],
        }
    )
    assert inv.invoice_number == "A-1"
    assert inv.currency == "EUR"
    assert inv.total == Decimal("1190.00")
    assert inv.vendor_country == "HU"
    assert inv.line_items[0].quantity == 2
    assert inv.field_confidence["vendor.name"] == 60
    assert inv.parse_issues == []


def test_plain_values_and_parse_issues_are_recorded():
    inv = invoice_from_extraction(
        {
            "invoice_number": "X",
            "invoice_date": "04/05/2026",
            "total": "1,234",
            "currency": "dollars",
        }
    )
    assert inv.invoice_date is None and inv.total is None and inv.currency is None
    assert len(inv.parse_issues) == 3
