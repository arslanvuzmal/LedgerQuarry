"""Run every control on an invoice and return one explainable decision."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from . import duplicates, matching, risk, tax, validation
from .coding import GLCoder, GLRule, GLSuggestion
from .extraction import parse_date
from .matching import MatchResult, MatchTolerance
from .models import (
    Finding,
    GoodsReceipt,
    HistoricalInvoice,
    Invoice,
    PurchaseOrder,
    PurchaseOrderLine,
    Severity,
    Vendor,
)
from .payments import discount_deadline, due_date, parse_terms
from .vendors import find_vendor

DECISIONS = ("AUTO_APPROVE", "REVIEW", "BLOCK")
# statuses written by the original n8n workflow into the Google Sheet
LEGACY_STATUS = {
    "AUTO_APPROVE": "AUTO_APPROVED",
    "REVIEW": "REVIEW_RECOMMENDED",
    "BLOCK": "REVIEW_REQUIRED",
}


@dataclass
class Context:
    """Everything the controls compare an invoice against. All parts are optional."""

    today: date = field(default_factory=date.today)
    vendors: list[Vendor] = field(default_factory=list)
    purchase_orders: list[PurchaseOrder] = field(default_factory=list)
    receipts: list[GoodsReceipt] = field(default_factory=list)
    history: list[HistoricalInvoice] = field(default_factory=list)
    gl_rules: list[GLRule] = field(default_factory=list)
    vat_rates: dict[str, list[Decimal]] = field(default_factory=dict)
    # currency -> amount at or above which an invoice needs a named approver
    approval_limits: dict[str, Decimal] = field(default_factory=dict)
    tolerance: MatchTolerance = field(default_factory=MatchTolerance)
    holidays: set[date] = field(default_factory=set)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Context":
        D = lambda v: Decimal(str(v))  # noqa: E731
        tol = data.get("tolerance", {})
        return cls(
            today=parse_date(data["today"]) if data.get("today") else date.today(),
            vendors=[Vendor(**v) for v in data.get("vendors", [])],
            purchase_orders=[
                PurchaseOrder(
                    po_number=po["po_number"],
                    vendor_name=po["vendor_name"],
                    currency=po["currency"],
                    already_invoiced=D(po.get("already_invoiced", 0)),
                    lines=[
                        PurchaseOrderLine(
                            ln["line_ref"],
                            ln["description"],
                            D(ln["quantity"]),
                            D(ln["unit_price"]),
                            ln.get("sku"),
                        )
                        for ln in po["lines"]
                    ],
                )
                for po in data.get("purchase_orders", [])
            ],
            receipts=[
                GoodsReceipt(
                    r["po_number"],
                    r["receipt_id"],
                    parse_date(r.get("received_on")),
                    {k: D(v) for k, v in r["quantities"].items()},
                )
                for r in data.get("receipts", [])
            ],
            history=[
                HistoricalInvoice(
                    h["vendor_name"],
                    h["invoice_number"],
                    parse_date(h["invoice_date"]),
                    D(h["total"]),
                    h["currency"],
                    h.get("gl_account"),
                    h.get("description"),
                )
                for h in data.get("history", [])
            ],
            gl_rules=[GLRule(**r) for r in data.get("gl_rules", [])],
            vat_rates={k: [D(x) for x in v] for k, v in data.get("vat_rates", {}).items()},
            approval_limits={k.upper(): D(v) for k, v in data.get("approval_limits", {}).items()},
            tolerance=MatchTolerance(
                price_pct=D(tol.get("price_pct", "2")),
                quantity_abs=D(tol.get("quantity_abs", "0")),
                description_similarity=float(tol.get("description_similarity", 0.6)),
            ),
            holidays={parse_date(d) for d in data.get("holidays", [])},
        )


@dataclass
class Decision:
    decision: str
    findings: list[Finding]
    risk_score: int
    match: MatchResult
    gl: GLSuggestion
    vendor_id: str | None
    due_date: date | None
    discount_deadline: date | None
    discount_annual_return_pct: Decimal | None
    average_confidence: int | None

    @property
    def legacy_status(self) -> str:
        return LEGACY_STATUS[self.decision]

    def to_dict(self) -> dict:
        order = sorted(self.findings, key=lambda f: -f.severity.rank)
        return {
            "decision": self.decision,
            "legacy_status": self.legacy_status,
            "risk_score": self.risk_score,
            "reasons": [f.message for f in order if f.severity is not Severity.INFO],
            "findings": [f.to_dict() for f in order],
            "match": self.match.to_dict(),
            "gl_suggestion": self.gl.to_dict(),
            "vendor_id": self.vendor_id,
            "due_date": self.due_date.isoformat() if self.due_date else None,
            "discount_deadline": (
                self.discount_deadline.isoformat() if self.discount_deadline else None
            ),
            "discount_annual_return_pct": (
                str(self.discount_annual_return_pct) if self.discount_annual_return_pct else None
            ),
            "average_confidence": self.average_confidence,
        }


def evaluate(inv: Invoice, ctx: Context | None = None) -> Decision:
    ctx = ctx or Context()
    vendor = find_vendor(inv.vendor_name, ctx.vendors, inv.vendor_tax_id)
    if vendor and not inv.vendor_country and vendor.country:
        inv.vendor_country = vendor.country

    limit = ctx.approval_limits.get(inv.currency or "")
    findings: list[Finding] = [
        *validation.run_document_controls(inv, ctx.today),
        *duplicates.find_duplicates(inv, ctx.history),
        *risk.check_vendor(inv, vendor, vendor_master_loaded=bool(ctx.vendors)),
        *risk.check_amount_anomaly(inv, ctx.history),
        *risk.check_split_invoicing(inv, ctx.history, limit),
        *risk.check_patterns(inv, ctx.holidays),
        *tax.check_tax(inv, ctx.vat_rates),
    ]

    po = next((p for p in ctx.purchase_orders if p.po_number == inv.po_number), None)
    match = matching.match_invoice(inv, po, ctx.receipts, ctx.tolerance)
    findings.extend(match.findings)

    if limit is not None and inv.total is not None and inv.total >= limit:
        findings.append(
            Finding(
                "ABOVE_APPROVAL_LIMIT",
                Severity.WARN,
                f"Total {inv.total} {inv.currency} is at or above the "
                f"{limit} {inv.currency} approval limit",
                "policy",
                "total",
            )
        )

    terms = parse_terms(inv.payment_terms)
    due = inv.due_date or (
        due_date(inv.invoice_date, terms) if terms and inv.invoice_date else None
    )
    deadline = discount_deadline(inv.invoice_date, terms) if terms and inv.invoice_date else None

    worst = max((f.severity.rank for f in findings), default=0)
    decision = DECISIONS[worst]
    avg_conf, _ = validation.confidence_summary(inv)
    return Decision(
        decision=decision,
        findings=findings,
        risk_score=risk.risk_score(findings),
        match=match,
        gl=GLCoder(ctx.history, ctx.gl_rules).suggest(inv, vendor),
        vendor_id=vendor.vendor_id if vendor else None,
        due_date=due,
        discount_deadline=deadline,
        discount_annual_return_pct=terms.annualized_discount_return if terms else None,
        average_confidence=avg_conf,
    )
