"""Duplicate-payment prevention.

The original workflow caught only exact invoice-number repeats. Real duplicate
payments usually slip through as *near* duplicates: ``INV-00123`` vs ``123``,
a re-sent invoice with a new number, or a typo in one digit. This module
catches all three against the payment history.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from .models import Finding, HistoricalInvoice, Invoice, Severity
from .vendors import normalize_vendor_name

CONTROL = "duplicates"
_PREFIXES = ("INVOICE", "INVNO", "INV", "BILL", "NO", "NR", "SZLA", "SZAMLA")


def normalize_invoice_number(number: str | None) -> str:
    """``"Inv. #000123"`` -> ``"123"``; ``"INV-2026/0042"`` -> ``"20260042"``."""
    if not number:
        return ""
    text = re.sub(r"[^A-Z0-9]", "", number.upper())
    for prefix in _PREFIXES:
        if text.startswith(prefix) and len(text) > len(prefix):
            text = text[len(prefix) :]
            break
    if text.isdigit():
        text = text.lstrip("0") or "0"
    return text


def _edit_distance(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def find_duplicates(
    inv: Invoice, history: list[HistoricalInvoice], window_days: int = 14
) -> list[Finding]:
    vendor = normalize_vendor_name(inv.vendor_name)
    number = normalize_invoice_number(inv.invoice_number)
    out: list[Finding] = []
    for past in history:
        if normalize_vendor_name(past.vendor_name) != vendor or not vendor:
            continue
        past_number = normalize_invoice_number(past.invoice_number)
        same_amount = (
            inv.total is not None
            and past.total == inv.total
            and (inv.currency or past.currency) == past.currency
        )
        label = f"{past.invoice_number} ({past.invoice_date}, {past.total} {past.currency})"
        if number and past_number == number:
            if inv.invoice_number == past.invoice_number:
                out.append(
                    Finding(
                        "EXACT_DUPLICATE",
                        Severity.BLOCK,
                        f"Invoice number already paid: {label}",
                        CONTROL,
                        "invoice_number",
                    )
                )
            else:
                out.append(
                    Finding(
                        "NORMALIZED_DUPLICATE",
                        Severity.BLOCK,
                        f"'{inv.invoice_number}' is the same number as {label}",
                        CONTROL,
                        "invoice_number",
                    )
                )
        elif (
            same_amount
            and number
            and past_number
            and inv.invoice_date
            and abs(inv.invoice_date - past.invoice_date) <= timedelta(days=7)
            and _edit_distance(number, past_number) == 1
        ):
            out.append(
                Finding(
                    "NEAR_NUMBER_DUPLICATE",
                    Severity.BLOCK,
                    f"Same amount, same week, and invoice number differs by one "
                    f"character from {label}",
                    CONTROL,
                    "invoice_number",
                )
            )
        elif (
            same_amount
            and inv.invoice_date
            and abs(inv.invoice_date - past.invoice_date) <= timedelta(days=window_days)
            and inv.total != Decimal("0")
        ):
            out.append(
                Finding(
                    "SAME_AMOUNT_SAME_VENDOR",
                    Severity.WARN,
                    f"Same vendor and amount within {window_days} days: {label}",
                    CONTROL,
                    "total",
                )
            )
    return out
