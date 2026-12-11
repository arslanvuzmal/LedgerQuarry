from datetime import date
from decimal import Decimal

from conftest import make_invoice
from ledgerquarry.models import LineItem, Severity
from ledgerquarry.validation import (
    check_arithmetic,
    check_confidence,
    check_dates,
    check_required_fields,
    check_sign,
    confidence_summary,
)


def codes(findings):
    return {f.code for f in findings}


def test_clean_invoice_has_no_arithmetic_findings(invoice):
    assert check_arithmetic(invoice) == []


def test_line_extension_and_sum_and_total_mismatches():
    inv = make_invoice(
        line_items=[LineItem("A", Decimal("3"), Decimal("10"), Decimal("31"))],
        subtotal=Decimal("30"),
        tax_amount=Decimal("5"),
        total=Decimal("40"),
    )
    found = check_arithmetic(inv)
    assert codes(found) == {"LINE_EXTENSION_MISMATCH", "LINE_ITEM_SUM_MISMATCH", "TOTAL_MISMATCH"}
    assert {f.severity for f in found if f.code != "LINE_EXTENSION_MISMATCH"} == {Severity.BLOCK}


def test_discount_is_respected():
    inv = make_invoice(discount_amount=Decimal("7.00"), total=Decimal("120.00"))
    assert check_arithmetic(inv) == []


def test_tolerance_absorbs_rounding():
    inv = make_invoice(total=Decimal("127.01"))
    assert check_arithmetic(inv) == []


def test_required_fields():
    found = check_required_fields(make_invoice(invoice_number=None, total=None, currency=None))
    assert {"MISSING_INVOICE_NUMBER", "MISSING_TOTAL", "MISSING_CURRENCY"} <= codes(found)


def test_date_checks():
    inv = make_invoice(invoice_date=date(2026, 12, 20), due_date=date(2026, 12, 10))
    assert codes(check_dates(inv, today=date(2026, 12, 11))) == {
        "INVOICE_DATED_IN_FUTURE",
        "DUE_BEFORE_INVOICE_DATE",
    }
    assert codes(check_dates(make_invoice(invoice_date=date(2025, 1, 1)), date(2026, 12, 11))) == {
        "STALE_INVOICE"
    }


def test_credit_note():
    assert codes(check_sign(make_invoice(total=Decimal("-50")))) == {"CREDIT_NOTE"}


def test_confidence():
    inv = make_invoice(field_confidence={"total": 40, "invoice_number": 99, "currency": 98})
    avg, low = confidence_summary(inv)
    assert avg == 79 and low == [{"field": "total", "confidence": 40}]
    assert codes(check_confidence(inv)) == {"LOW_CONFIDENCE_CRITICAL_FIELD"}
    inv = make_invoice(field_confidence={"a": 50, "b": 60, "c": 70})
    assert "LOW_AVERAGE_CONFIDENCE" in codes(check_confidence(inv))
