"""Document-level controls: arithmetic, required fields, dates and extraction confidence.

These are the checks the original n8n workflow ran in its ``validateMath``,
``validateFields`` and ``classifyConfidence`` nodes, ported to tested code and
extended with line-level arithmetic and date sanity checks.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from .models import Finding, Invoice, Severity

CONTROL = "document"
DEFAULT_TOLERANCE = Decimal("0.02")
LOW_CONFIDENCE = 75


def _f(code: str, severity: Severity, message: str, field: str | None = None) -> Finding:
    return Finding(code, severity, message, CONTROL, field)


def check_arithmetic(inv: Invoice, tolerance: Decimal = DEFAULT_TOLERANCE) -> list[Finding]:
    out: list[Finding] = []
    for i, line in enumerate(inv.line_items):
        if None not in (line.quantity, line.unit_price, line.line_total):
            expected = line.quantity * line.unit_price
            if abs(expected - line.line_total) > tolerance:
                out.append(
                    _f(
                        "LINE_EXTENSION_MISMATCH",
                        Severity.WARN,
                        f"Line {i + 1}: {line.quantity} x {line.unit_price} = {expected:.2f}, "
                        f"invoice states {line.line_total:.2f}",
                        f"line_items[{i}].line_total",
                    )
                )

    totals = [ln.line_total for ln in inv.line_items if ln.line_total is not None]
    if totals and inv.subtotal is not None:
        line_sum = sum(totals, Decimal("0"))
        if abs(line_sum - inv.subtotal) > tolerance:
            out.append(
                _f(
                    "LINE_ITEM_SUM_MISMATCH",
                    Severity.BLOCK,
                    f"Line items sum to {line_sum:.2f} but subtotal is {inv.subtotal:.2f}",
                    "subtotal",
                )
            )

    if inv.subtotal is not None and inv.total is not None:
        expected = inv.subtotal + (inv.tax_amount or 0) - (inv.discount_amount or 0)
        if abs(expected - inv.total) > tolerance:
            out.append(
                _f(
                    "TOTAL_MISMATCH",
                    Severity.BLOCK,
                    f"Subtotal + tax - discount = {expected:.2f} but total is {inv.total:.2f}",
                    "total",
                )
            )
    return out


def check_required_fields(inv: Invoice) -> list[Finding]:
    out = []
    required = {
        "invoice_number": (inv.invoice_number, Severity.BLOCK),
        "invoice_date": (inv.invoice_date, Severity.WARN),
        "total": (inv.total, Severity.BLOCK),
        "vendor.name": (inv.vendor_name, Severity.WARN),
        "currency": (inv.currency, Severity.WARN),
    }
    for path, (value, severity) in required.items():
        if value is None:
            code = "MISSING_" + path.upper().replace(".", "_")
            out.append(_f(code, severity, f"Required field '{path}' is missing", path))
    for issue in inv.parse_issues:
        out.append(_f("UNPARSEABLE_FIELD", Severity.WARN, issue, issue.split(":", 1)[0]))
    return out


def check_dates(inv: Invoice, today: date) -> list[Finding]:
    out = []
    if inv.invoice_date and inv.invoice_date > today:
        out.append(
            _f(
                "INVOICE_DATED_IN_FUTURE",
                Severity.WARN,
                f"Invoice date {inv.invoice_date} is after today ({today})",
                "invoice_date",
            )
        )
    if inv.invoice_date and inv.due_date and inv.due_date < inv.invoice_date:
        out.append(
            _f(
                "DUE_BEFORE_INVOICE_DATE",
                Severity.WARN,
                f"Due date {inv.due_date} is before invoice date {inv.invoice_date}",
                "due_date",
            )
        )
    if inv.invoice_date and (today - inv.invoice_date).days > 365:
        out.append(
            _f(
                "STALE_INVOICE",
                Severity.WARN,
                f"Invoice is {(today - inv.invoice_date).days} days old",
                "invoice_date",
            )
        )
    return out


def check_sign(inv: Invoice) -> list[Finding]:
    if inv.total is not None and inv.total < 0:
        return [
            _f(
                "CREDIT_NOTE",
                Severity.WARN,
                "Negative total: treat as a credit note and match it to the original invoice",
                "total",
            )
        ]
    return []


def confidence_summary(
    inv: Invoice, threshold: int = LOW_CONFIDENCE
) -> tuple[int | None, list[dict]]:
    """Average extraction confidence and the fields below ``threshold``."""
    if not inv.field_confidence:
        return None, []
    scores = list(inv.field_confidence.values())
    low = [{"field": k, "confidence": v} for k, v in inv.field_confidence.items() if v < threshold]
    return round(sum(scores) / len(scores)), low


def check_confidence(inv: Invoice, threshold: int = LOW_CONFIDENCE) -> list[Finding]:
    avg, low = confidence_summary(inv, threshold)
    out = []
    if avg is not None and avg < threshold:
        out.append(
            _f(
                "LOW_AVERAGE_CONFIDENCE",
                Severity.WARN,
                f"Average extraction confidence {avg} is below {threshold}",
            )
        )
    critical = {"invoice_number", "total", "vendor.name", "vendor.iban"}
    for item in low:
        if item["field"] in critical:
            out.append(
                _f(
                    "LOW_CONFIDENCE_CRITICAL_FIELD",
                    Severity.WARN,
                    f"'{item['field']}' was read with only {item['confidence']}% confidence",
                    item["field"],
                )
            )
    if len(low) > 2 and not any(f.code == "LOW_AVERAGE_CONFIDENCE" for f in out):
        out.append(
            _f(
                "MANY_LOW_CONFIDENCE_FIELDS",
                Severity.WARN,
                f"{len(low)} fields were read with low confidence",
            )
        )
    return out


def run_document_controls(
    inv: Invoice, today: date, tolerance: Decimal = DEFAULT_TOLERANCE
) -> list[Finding]:
    return [
        *check_required_fields(inv),
        *check_arithmetic(inv, tolerance),
        *check_dates(inv, today),
        *check_sign(inv),
        *check_confidence(inv),
    ]
