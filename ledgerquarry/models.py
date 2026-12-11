"""Core domain types for the LedgerQuarry accounts-payable control engine.

Money is always ``Decimal``. Dates are ``datetime.date``. Nothing in this module
performs I/O, so every control built on it is deterministic and testable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum


class Severity(str, Enum):
    """How a finding affects the approval decision."""

    INFO = "INFO"  # recorded, never blocks
    WARN = "WARN"  # routes the invoice to human review
    BLOCK = "BLOCK"  # payment must not proceed until resolved

    @property
    def rank(self) -> int:
        return {"INFO": 0, "WARN": 1, "BLOCK": 2}[self.value]


@dataclass(frozen=True)
class Finding:
    """One control result. ``code`` is stable and machine-readable."""

    code: str
    severity: Severity
    message: str
    control: str
    field: str | None = None

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "message": self.message,
            "control": self.control,
            "field": self.field,
        }


@dataclass
class LineItem:
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    line_total: Decimal | None = None
    tax_rate: Decimal | None = None  # percent, e.g. Decimal("27")
    sku: str | None = None
    po_line_ref: str | None = None


@dataclass
class Invoice:
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    vendor_name: str | None = None
    vendor_tax_id: str | None = None
    vendor_iban: str | None = None
    vendor_email: str | None = None
    vendor_country: str | None = None
    client_name: str | None = None
    client_country: str | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    tax_amount: Decimal | None = None
    discount_amount: Decimal | None = None
    total: Decimal | None = None
    payment_terms: str | None = None
    po_number: str | None = None
    line_items: list[LineItem] = field(default_factory=list)
    # dotted field path -> 0..100 confidence reported by the extraction model
    field_confidence: dict[str, int] = field(default_factory=dict)
    # problems found while parsing the extraction output (bad dates, numbers...)
    parse_issues: list[str] = field(default_factory=list)
    sender_email: str | None = None
    source_id: str | None = None


@dataclass
class PurchaseOrderLine:
    line_ref: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    sku: str | None = None


@dataclass
class PurchaseOrder:
    po_number: str
    vendor_name: str
    currency: str
    lines: list[PurchaseOrderLine]
    already_invoiced: Decimal = Decimal("0")


@dataclass
class GoodsReceipt:
    po_number: str
    receipt_id: str
    received_on: date | None
    # PO line_ref -> quantity received on this receipt
    quantities: dict[str, Decimal]


@dataclass
class Vendor:
    vendor_id: str
    name: str
    aliases: list[str] = field(default_factory=list)
    approved: bool = True
    tax_id: str | None = None
    iban: str | None = None
    email_domains: list[str] = field(default_factory=list)
    country: str | None = None
    default_gl_account: str | None = None


@dataclass(frozen=True)
class HistoricalInvoice:
    """A previously processed invoice, used for duplicate and anomaly checks."""

    vendor_name: str
    invoice_number: str
    invoice_date: date
    total: Decimal
    currency: str
    gl_account: str | None = None
    description: str | None = None
