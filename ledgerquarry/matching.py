"""Two-way and three-way matching: invoice vs purchase order vs goods receipt.

Three-way matching is the core accounts-payable control: pay only for what was
ordered (PO), at the agreed price, and only for quantities actually received
(goods receipt). Each invoice line is paired with a PO line by explicit
reference, then SKU, then description similarity.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher

from .models import (
    Finding,
    GoodsReceipt,
    Invoice,
    LineItem,
    PurchaseOrder,
    PurchaseOrderLine,
    Severity,
)

CONTROL = "matching"


@dataclass
class MatchTolerance:
    price_pct: Decimal = Decimal("2")  # unit price may differ by up to 2 %
    quantity_abs: Decimal = Decimal("0")  # billed qty may exceed received qty by this much
    description_similarity: float = 0.6  # minimum ratio to pair lines by description


@dataclass
class LineMatch:
    invoice_line: int
    po_line_ref: str | None
    paired_by: str | None
    billed_qty: Decimal | None
    ordered_qty: Decimal | None
    received_qty: Decimal | None
    invoice_unit_price: Decimal | None
    po_unit_price: Decimal | None
    price_variance_pct: Decimal | None

    def to_dict(self) -> dict:
        return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in vars(self).items()}


@dataclass
class MatchResult:
    mode: str  # "2-way" | "3-way" | "none"
    status: str  # "MATCHED" | "MATCHED_WITHIN_TOLERANCE" | "EXCEPTION" | "NO_PO"
    lines: list[LineMatch] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "status": self.status,
            "lines": [ln.to_dict() for ln in self.lines],
        }


def _similar(a: str | None, b: str | None) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _pair(
    line: LineItem, candidates: list[PurchaseOrderLine], tol: MatchTolerance
) -> tuple[PurchaseOrderLine | None, str | None]:
    if line.po_line_ref:
        for c in candidates:
            if c.line_ref == line.po_line_ref:
                return c, "reference"
    if line.sku:
        for c in candidates:
            if c.sku and c.sku.upper() == line.sku.upper():
                return c, "sku"
    best = max(candidates, key=lambda c: _similar(line.description, c.description), default=None)
    if best and _similar(line.description, best.description) >= tol.description_similarity:
        return best, "description"
    return None, None


def match_invoice(
    inv: Invoice,
    po: PurchaseOrder | None,
    receipts: list[GoodsReceipt] | None = None,
    tol: MatchTolerance | None = None,
) -> MatchResult:
    tol = tol or MatchTolerance()
    if po is None:
        if inv.po_number:
            f = Finding(
                "PO_NOT_FOUND",
                Severity.BLOCK,
                f"Invoice references PO {inv.po_number}, which does not exist",
                CONTROL,
                "po_number",
            )
            return MatchResult("none", "EXCEPTION", findings=[f])
        return MatchResult("none", "NO_PO")

    receipts = [r for r in (receipts or []) if r.po_number == po.po_number]
    mode = "3-way" if receipts else "2-way"
    received: dict[str, Decimal] = {}
    for r in receipts:
        for ref, qty in r.quantities.items():
            received[ref] = received.get(ref, Decimal("0")) + qty

    result = MatchResult(mode, "MATCHED")
    findings = result.findings
    within_tolerance = False

    if inv.currency and po.currency and inv.currency != po.currency:
        findings.append(
            Finding(
                "CURRENCY_MISMATCH",
                Severity.BLOCK,
                f"Invoice is in {inv.currency}, PO {po.po_number} is in {po.currency}",
                CONTROL,
                "currency",
            )
        )

    available = list(po.lines)
    for i, line in enumerate(inv.line_items):
        po_line, how = _pair(line, available, tol)
        if po_line is None:
            findings.append(
                Finding(
                    "UNORDERED_ITEM",
                    Severity.BLOCK,
                    f"Line {i + 1} ('{line.description}') is not on PO {po.po_number}",
                    CONTROL,
                    f"line_items[{i}]",
                )
            )
            result.lines.append(
                LineMatch(i, None, None, line.quantity, None, None, line.unit_price, None, None)
            )
            continue
        available.remove(po_line)
        variance = None
        if line.unit_price is not None and po_line.unit_price:
            variance = ((line.unit_price - po_line.unit_price) / po_line.unit_price * 100).quantize(
                Decimal("0.01")
            )
            if variance > tol.price_pct:
                findings.append(
                    Finding(
                        "PRICE_ABOVE_PO",
                        Severity.BLOCK,
                        f"Line {i + 1}: billed {line.unit_price} vs PO price "
                        f"{po_line.unit_price} (+{variance}%)",
                        CONTROL,
                        f"line_items[{i}].unit_price",
                    )
                )
            elif variance != 0:
                within_tolerance = True
        rec_qty = received.get(po_line.line_ref) if mode == "3-way" else None
        if line.quantity is not None:
            if line.quantity > po_line.quantity:
                findings.append(
                    Finding(
                        "QUANTITY_ABOVE_ORDERED",
                        Severity.BLOCK,
                        f"Line {i + 1}: billed {line.quantity}, ordered {po_line.quantity}",
                        CONTROL,
                        f"line_items[{i}].quantity",
                    )
                )
            if mode == "3-way":
                got = rec_qty or Decimal("0")
                if line.quantity > got + tol.quantity_abs:
                    findings.append(
                        Finding(
                            "QUANTITY_NOT_RECEIVED",
                            Severity.BLOCK,
                            f"Line {i + 1}: billed {line.quantity}, received {got}",
                            CONTROL,
                            f"line_items[{i}].quantity",
                        )
                    )
                elif line.quantity > got:
                    within_tolerance = True
        result.lines.append(
            LineMatch(
                i,
                po_line.line_ref,
                how,
                line.quantity,
                po_line.quantity,
                rec_qty,
                line.unit_price,
                po_line.unit_price,
                variance,
            )
        )

    po_value = sum((ln.quantity * ln.unit_price for ln in po.lines), Decimal("0"))
    if inv.subtotal is not None and inv.subtotal + po.already_invoiced > po_value * (
        1 + tol.price_pct / 100
    ):
        findings.append(
            Finding(
                "PO_VALUE_EXCEEDED",
                Severity.BLOCK,
                f"Invoiced to date would be {inv.subtotal + po.already_invoiced} "
                f"against PO value {po_value}",
                CONTROL,
                "subtotal",
            )
        )

    if any(f.severity is Severity.BLOCK for f in findings):
        result.status = "EXCEPTION"
    elif within_tolerance:
        result.status = "MATCHED_WITHIN_TOLERANCE"
    return result
