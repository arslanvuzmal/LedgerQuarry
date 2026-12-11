from datetime import date, timedelta
from decimal import Decimal

import pytest

from conftest import make_invoice
from ledgerquarry.duplicates import find_duplicates, normalize_invoice_number
from ledgerquarry.models import HistoricalInvoice, Severity, Vendor
from ledgerquarry.risk import (
    check_amount_anomaly,
    check_patterns,
    check_split_invoicing,
    check_vendor,
    iban_is_valid,
    risk_score,
)
from ledgerquarry.vendors import find_vendor, normalize_vendor_name


def codes(findings):
    return {f.code for f in findings}


def past(number="INV-100", total="127.00", when=date(2026, 11, 28), vendor="ACME LIMITED"):
    return HistoricalInvoice(vendor, number, when, Decimal(total), "EUR")


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("INV-000123", "123"),
        ("Inv. #000123", "123"),
        ("invoice 0042", "42"),
        ("SZLA-2026/17", "202617"),
        ("RCH-2026-1101", "RCH20261101"),
        (None, ""),
    ],
)
def test_normalize_invoice_number(raw, expected):
    assert normalize_invoice_number(raw) == expected


def test_vendor_name_normalisation_and_lookup():
    assert normalize_vendor_name("Danube Office Supply Kft.") == "danube office supply"
    assert normalize_vendor_name("Müller & Söhne GmbH") == "muller and sohne"
    vendors = [
        Vendor("V1", "Acme Ltd", tax_id="HU12345678"),
        Vendor("V2", "Beta", aliases=["Beta Co"]),
    ]
    assert find_vendor("ACME LIMITED", vendors).vendor_id == "V1"
    assert find_vendor("unknown", vendors, tax_id="hu 1234 5678").vendor_id == "V1"
    assert find_vendor("Beta Co.", vendors).vendor_id == "V2"
    assert find_vendor("Gamma", vendors) is None


def test_exact_normalized_and_near_duplicates(invoice):
    assert codes(find_duplicates(invoice, [past()])) == {"EXACT_DUPLICATE"}
    assert codes(find_duplicates(invoice, [past("INV/0100")])) == {"NORMALIZED_DUPLICATE"}
    assert codes(find_duplicates(invoice, [past("INV-101")])) == {"NEAR_NUMBER_DUPLICATE"}
    assert codes(find_duplicates(invoice, [past("INV-777")])) == {"SAME_AMOUNT_SAME_VENDOR"}


def test_monthly_recurring_invoices_are_not_duplicates(invoice):
    history = [past("INV-099", when=invoice.invoice_date - timedelta(days=30))]
    assert find_duplicates(invoice, history) == []


def test_other_vendor_is_ignored(invoice):
    assert find_duplicates(invoice, [past(vendor="Someone Else")]) == []


def test_iban_checksum():
    assert iban_is_valid("HU42 1177 3016 1111 1018 0000 0000")
    assert iban_is_valid("DE89370400440532013000")
    assert not iban_is_valid("DE89370400440532013001")
    assert not iban_is_valid("not an iban")


def test_bank_detail_change_is_blocked():
    vendor = Vendor("V1", "Acme", iban="DE89370400440532013000", email_domains=["acme.de"])
    inv = make_invoice(vendor_iban="GB82 WEST 1234 5698 7654 32", sender_email="x@acme-pay.com")
    found = check_vendor(inv, vendor)
    assert codes(found) == {"BANK_DETAILS_CHANGED", "SENDER_DOMAIN_MISMATCH"}
    assert next(f for f in found if f.code == "BANK_DETAILS_CHANGED").severity is Severity.BLOCK


def test_subdomain_sender_is_allowed():
    vendor = Vendor("V1", "Acme", email_domains=["acme.de"])
    assert check_vendor(make_invoice(sender_email="billing@mail.acme.de"), vendor) == []


def test_unknown_and_unapproved_vendor():
    assert codes(check_vendor(make_invoice(), None)) == {"UNKNOWN_VENDOR"}
    assert check_vendor(make_invoice(), None, vendor_master_loaded=False) == []
    assert codes(check_vendor(make_invoice(), Vendor("V", "Acme", approved=False))) == {
        "VENDOR_NOT_APPROVED"
    }


def test_amount_anomaly_uses_vendor_history():
    history = [past(f"N{i}", total=str(100 + i), when=date(2026, i, 1)) for i in range(1, 9)]
    assert check_amount_anomaly(make_invoice(total=Decimal("104")), history) == []
    assert codes(check_amount_anomaly(make_invoice(total=Decimal("900")), history)) == {
        "AMOUNT_OUTLIER"
    }
    assert check_amount_anomaly(make_invoice(total=Decimal("900")), history[:3]) == []


def test_split_invoicing():
    history = [past("A1", total="4800", when=date(2026, 11, 29))]
    inv = make_invoice(total=Decimal("4900"))
    assert codes(check_split_invoicing(inv, history, Decimal("5000"))) == {"POSSIBLE_SPLIT_INVOICE"}
    assert check_split_invoicing(inv, history, None) == []


def test_patterns_and_score():
    inv = make_invoice(total=Decimal("5000"), invoice_date=date(2026, 12, 12))  # Saturday
    found = check_patterns(inv)
    assert codes(found) == {"ROUND_AMOUNT", "NON_BUSINESS_DAY_DATE"}
    assert risk_score(found) == 10
    assert risk_score(check_vendor(make_invoice(), Vendor("V", "Acme", approved=False))) == 45
