from datetime import date
from decimal import Decimal

import pytest

from conftest import make_invoice
from ledgerquarry.coding import GLCoder, GLRule
from ledgerquarry.matching import MatchTolerance, match_invoice
from ledgerquarry.models import (
    GoodsReceipt,
    HistoricalInvoice,
    LineItem,
    PurchaseOrder,
    PurchaseOrderLine,
    Vendor,
)
from ledgerquarry.tax import check_tax, vat_id_format_ok

D = Decimal


def codes(findings):
    return {f.code for f in findings}


@pytest.fixture
def po():
    return PurchaseOrder(
        "PO-1",
        "Acme",
        "EUR",
        [
            PurchaseOrderLine("1", "Blue widgets, large", D("10"), D("10.00"), sku="W-L"),
            PurchaseOrderLine("2", "Installation labour", D("5"), D("50.00")),
        ],
    )


def receipt(q1="10", q2="5"):
    return GoodsReceipt("PO-1", "GRN-1", date(2026, 11, 30), {"1": D(q1), "2": D(q2)})


def inv_lines(*lines, po_number="PO-1"):
    subtotal = sum((ln.line_total for ln in lines), D("0"))
    return make_invoice(
        po_number=po_number,
        line_items=list(lines),
        subtotal=subtotal,
        tax_amount=D("0"),
        total=subtotal,
    )


def test_three_way_match_pairs_by_sku_and_description(po):
    inv = inv_lines(
        LineItem("Large blue widget", D("10"), D("10.00"), D("100"), sku="w-l"),
        LineItem("Installation labor", D("5"), D("50.00"), D("250")),
    )
    result = match_invoice(inv, po, [receipt()])
    assert (result.mode, result.status) == ("3-way", "MATCHED")
    assert [ln.paired_by for ln in result.lines] == ["sku", "description"]


def test_two_way_when_no_receipt(po):
    inv = inv_lines(LineItem("Blue widgets, large", D("10"), D("10.00"), D("100")))
    assert match_invoice(inv, po).mode == "2-way"


def test_price_quantity_and_unordered_exceptions(po):
    inv = inv_lines(
        LineItem("Blue widgets, large", D("10"), D("11.00"), D("110")),
        LineItem("Installation labour", D("5"), D("50"), D("250")),
        LineItem("Rush delivery fee", D("1"), D("40"), D("40")),
    )
    result = match_invoice(inv, po, [receipt(q2="3")])
    assert result.status == "EXCEPTION"
    assert codes(result.findings) == {
        "PRICE_ABOVE_PO",
        "QUANTITY_NOT_RECEIVED",
        "UNORDERED_ITEM",
        "PO_VALUE_EXCEEDED",
    }


def test_within_tolerance(po):
    inv = inv_lines(LineItem("Blue widgets, large", D("10"), D("10.15"), D("101.50")))
    assert match_invoice(inv, po, [receipt()]).status == "MATCHED_WITHIN_TOLERANCE"
    strict = MatchTolerance(price_pct=D("1"))
    assert match_invoice(inv, po, [receipt()], strict).status == "EXCEPTION"


def test_missing_po_and_currency(po):
    assert match_invoice(make_invoice(), None).status == "NO_PO"
    assert codes(match_invoice(make_invoice(po_number="PO-9"), None).findings) == {"PO_NOT_FOUND"}
    inv = inv_lines(LineItem("Blue widgets, large", D("10"), D("10"), D("100")))
    inv.currency = "HUF"
    assert "CURRENCY_MISMATCH" in codes(match_invoice(inv, po).findings)


def test_po_value_counts_previous_invoices(po):
    po.already_invoiced = D("300")
    inv = inv_lines(LineItem("Installation labour", D("5"), D("50"), D("250")))
    assert "PO_VALUE_EXCEEDED" in codes(match_invoice(inv, po).findings)


@pytest.mark.parametrize(
    "vat_id,ok",
    [
        ("HU12345678", True),
        ("12345678-2-41", True),
        ("DE123456789", True),
        ("DE12345", False),
        ("ATU12345678", True),
        ("NL123456789B01", True),
        ("FRXX123456789", True),
        ("EL123456789", True),
        ("GR123456789", True),
        ("US123", None),
        (None, None),
    ],
)
def test_vat_id_format(vat_id, ok):
    assert vat_id_format_ok(vat_id) is ok


def test_line_vat_math():
    inv = make_invoice(line_items=[LineItem("A", D("1"), D("100"), D("100"), tax_rate=D("27"))])
    assert check_tax(inv) == []
    inv.tax_amount = D("20")
    assert codes(check_tax(inv)) == {"VAT_AMOUNT_MISMATCH"}


def test_configured_rate_and_cross_border():
    rates = {"HU": [D("27"), D("5")]}
    inv = make_invoice(vendor_country="HU", tax_amount=D("19"), total=D("119"))
    assert codes(check_tax(inv, rates)) == {"VAT_RATE_UNEXPECTED"}
    cross = make_invoice(vendor_country="DE", client_country="HU")
    assert codes(check_tax(cross)) == {"CROSS_BORDER_VAT_CHARGED"}
    domestic = make_invoice(
        vendor_country="HU", client_country="HU", tax_amount=D("0"), total=D("100")
    )
    assert codes(check_tax(domestic)) == {"DOMESTIC_ZERO_VAT"}


def test_gl_coding_priority():
    history = [
        HistoricalInvoice(
            "Acme",
            f"N{i}",
            date(2026, 1, i + 1),
            D("1"),
            "EUR",
            "6100 Repairs",
            "machine repair parts",
        )
        for i in range(3)
    ]
    coder = GLCoder(history, [GLRule("software", "5400 Software")])
    sw = make_invoice(line_items=[LineItem("Annual software licence")])
    assert coder.suggest(sw).account == "5400 Software"
    assert (
        coder.suggest(make_invoice(), Vendor("V", "Acme", default_gl_account="5000")).account
        == "5000"
    )
    by_vendor = coder.suggest(make_invoice(vendor_name="ACME"))
    assert by_vendor.account == "6100 Repairs" and by_vendor.confidence == 90
    by_text = coder.suggest(
        make_invoice(vendor_name="New Co", line_items=[LineItem("Pump repair")])
    )
    assert by_text.account == "6100 Repairs" and by_text.confidence < 90
    assert (
        coder.suggest(make_invoice(vendor_name="New Co", line_items=[LineItem("Catering")])).account
        is None
    )
