"""Payment-fraud and anomaly controls.

Business-email-compromise fraud typically works by sending a genuine-looking
invoice with *changed bank details*. These controls compare every invoice with
the vendor master and the vendor's own history, and produce an explainable
0-100 risk score.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from .models import Finding, HistoricalInvoice, Invoice, Severity, Vendor
from .vendors import normalize_vendor_name

CONTROL = "risk"
_WEIGHTS = {Severity.INFO: 5, Severity.WARN: 20, Severity.BLOCK: 45}


def normalize_iban(iban: str | None) -> str:
    return re.sub(r"\s", "", iban or "").upper()


def iban_is_valid(iban: str | None) -> bool:
    """ISO 13616 structure and mod-97 checksum (does not prove the account exists)."""
    value = normalize_iban(iban)
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", value):
        return False
    rearranged = value[4:] + value[:4]
    digits = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(digits) % 97 == 1


def _domain(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    return email.rsplit("@", 1)[1].strip().lower().rstrip(">")


def check_vendor(
    inv: Invoice, vendor: Vendor | None, vendor_master_loaded: bool = True
) -> list[Finding]:
    out: list[Finding] = []
    if vendor is None and vendor_master_loaded:
        out.append(
            Finding(
                "UNKNOWN_VENDOR",
                Severity.WARN,
                f"'{inv.vendor_name}' is not in the vendor master",
                CONTROL,
                "vendor.name",
            )
        )
    elif vendor is not None and not vendor.approved:
        out.append(
            Finding(
                "VENDOR_NOT_APPROVED",
                Severity.BLOCK,
                f"Vendor '{vendor.name}' is not approved for payment",
                CONTROL,
                "vendor.name",
            )
        )

    if inv.vendor_iban:
        if not iban_is_valid(inv.vendor_iban):
            out.append(
                Finding(
                    "INVALID_IBAN",
                    Severity.BLOCK,
                    "Bank account number fails the IBAN checksum",
                    CONTROL,
                    "vendor.iban",
                )
            )
        elif (
            vendor
            and vendor.iban
            and normalize_iban(vendor.iban) != normalize_iban(inv.vendor_iban)
        ):
            out.append(
                Finding(
                    "BANK_DETAILS_CHANGED",
                    Severity.BLOCK,
                    f"Invoice asks for payment to {normalize_iban(inv.vendor_iban)}; "
                    f"vendor master holds a different account. Verify by phone "
                    f"using a number you already have, not one on the invoice.",
                    CONTROL,
                    "vendor.iban",
                )
            )

    sender = _domain(inv.sender_email) or _domain(inv.vendor_email)
    if vendor and vendor.email_domains and sender:
        allowed = {d.lower() for d in vendor.email_domains}
        if sender not in allowed and not any(sender.endswith("." + d) for d in allowed):
            out.append(
                Finding(
                    "SENDER_DOMAIN_MISMATCH",
                    Severity.WARN,
                    f"Sent from '{sender}', vendor normally uses {', '.join(sorted(allowed))}",
                    CONTROL,
                    "vendor.email",
                )
            )
    return out


def check_amount_anomaly(
    inv: Invoice, history: list[HistoricalInvoice], min_history: int = 5, threshold: float = 3.5
) -> list[Finding]:
    """Robust z-score (median / MAD) of the total against the vendor's own invoices."""
    if inv.total is None:
        return []
    key = normalize_vendor_name(inv.vendor_name)
    amounts = [
        float(h.total)
        for h in history
        if normalize_vendor_name(h.vendor_name) == key and h.currency == inv.currency
    ]
    if len(amounts) < min_history:
        return []
    med = median(amounts)
    mad = median(abs(a - med) for a in amounts)
    if mad == 0:
        if float(inv.total) != med and float(inv.total) > med * 1.5:
            return [
                Finding(
                    "AMOUNT_OUTLIER",
                    Severity.WARN,
                    f"Total {inv.total} breaks this vendor's constant amount of {med:.2f}",
                    CONTROL,
                    "total",
                )
            ]
        return []
    score = 0.6745 * (float(inv.total) - med) / mad
    if abs(score) >= threshold:
        return [
            Finding(
                "AMOUNT_OUTLIER",
                Severity.WARN,
                f"Total {inv.total} is unusual for this vendor (median {med:.2f}, "
                f"robust z = {score:.1f})",
                CONTROL,
                "total",
            )
        ]
    return []


def check_split_invoicing(
    inv: Invoice,
    history: list[HistoricalInvoice],
    approval_limit: Decimal | None,
    window_days: int = 7,
) -> list[Finding]:
    """Several invoices each just under the approval limit that together exceed it."""
    if approval_limit is None or inv.total is None or inv.invoice_date is None:
        return []
    if not (approval_limit * Decimal("0.5") <= inv.total < approval_limit):
        return []
    key = normalize_vendor_name(inv.vendor_name)
    window = [
        h
        for h in history
        if normalize_vendor_name(h.vendor_name) == key
        and h.currency == inv.currency
        and abs(h.invoice_date - inv.invoice_date) <= timedelta(days=window_days)
        and h.total < approval_limit
    ]
    combined = inv.total + sum((h.total for h in window), Decimal("0"))
    if window and combined >= approval_limit:
        return [
            Finding(
                "POSSIBLE_SPLIT_INVOICE",
                Severity.WARN,
                f"{len(window) + 1} invoices from this vendor within {window_days} days "
                f"each stay under the {approval_limit} approval limit but total "
                f"{combined}",
                CONTROL,
                "total",
            )
        ]
    return []


def check_patterns(inv: Invoice, holidays: set[date] | None = None) -> list[Finding]:
    out = []
    if inv.total is not None and inv.total >= 1000 and inv.total % 1000 == 0:
        out.append(
            Finding(
                "ROUND_AMOUNT",
                Severity.INFO,
                f"Total {inv.total} is a round number",
                CONTROL,
                "total",
            )
        )
    if inv.invoice_date and (
        inv.invoice_date.weekday() >= 5 or inv.invoice_date in (holidays or set())
    ):
        out.append(
            Finding(
                "NON_BUSINESS_DAY_DATE",
                Severity.INFO,
                f"Invoice dated on a non-business day ({inv.invoice_date})",
                CONTROL,
                "invoice_date",
            )
        )
    return out


def risk_score(findings: list[Finding]) -> int:
    """0 (clean) to 100 (stop), from all ``risk`` and ``duplicates`` findings."""
    relevant = [f for f in findings if f.control in {CONTROL, "duplicates"}]
    return min(100, sum(_WEIGHTS[f.severity] for f in relevant))
