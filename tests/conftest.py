import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from ledgerquarry.models import Invoice, LineItem

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def make_invoice(**overrides) -> Invoice:
    base = dict(
        invoice_number="INV-100",
        invoice_date=date(2026, 12, 1),
        vendor_name="Acme Ltd",
        currency="EUR",
        subtotal=Decimal("100.00"),
        tax_amount=Decimal("27.00"),
        total=Decimal("127.00"),
        line_items=[LineItem("Widgets", Decimal("10"), Decimal("10.00"), Decimal("100.00"))],
    )
    base.update(overrides)
    return Invoice(**base)


@pytest.fixture
def invoice():
    return make_invoice()


@pytest.fixture
def example_context():
    return json.loads((EXAMPLES / "context.json").read_text())


def load_example_invoice(name: str) -> dict:
    return json.loads((EXAMPLES / "invoices" / name).read_text())
