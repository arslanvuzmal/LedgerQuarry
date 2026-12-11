"""Turn raw extraction output into a typed :class:`Invoice`.

Accepts the JSON schema the n8n workflow asks the model for (every leaf is
``{"value": ..., "confidence": ...}``) and also plain values, so output from
other extractors (OCR vendors, manual entry, CSV) can use the same controls.

Parsing never guesses silently: anything that cannot be read unambiguously is
left as ``None`` and recorded in ``Invoice.parse_issues``.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .models import Invoice, LineItem

_CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₨": "PKR", "¥": "JPY", "Ft": "HUF"}


def _leaf(node: Any) -> tuple[Any, int | None]:
    """Return (value, confidence) for a wrapped or plain leaf."""
    if isinstance(node, dict) and "value" in node:
        conf = node.get("confidence")
        try:
            conf = int(conf) if conf is not None else None
        except (TypeError, ValueError):
            conf = None
        return node.get("value"), conf
    return node, None


def parse_money(raw: Any) -> Decimal | None:
    """Parse amounts such as ``1234.5``, ``"1,234.50"``, ``"€1.234,50"`` or ``"(120.00)"``.

    Raises ``ValueError`` when the text is not a single unambiguous number.
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError(f"not an amount: {raw!r}")
    if isinstance(raw, (int, float, Decimal)):
        return Decimal(str(raw))
    text = str(raw).strip()
    for sym in sorted(
        list(_CURRENCY_SYMBOLS) + ["USD", "EUR", "GBP", "HUF", "PKR"], key=len, reverse=True
    ):
        text = text.replace(sym, "")
    text = text.strip()
    negative = (text.startswith("(") and text.endswith(")")) or text.startswith("-")
    text = re.sub(r"[\s()\-+]", "", text)
    if not re.fullmatch(r"[\d.,']+", text or "x"):
        raise ValueError(f"not an amount: {raw!r}")
    text = text.replace("'", "")
    if "," in text and "." in text:
        # the right-most separator is the decimal separator
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    else:
        sep = "," if "," in text else "." if "." in text else None
        if sep:
            head, _, tail = text.rpartition(sep)
            if sep in head:
                # several separators of one kind can only be thousands separators
                groups = head.split(sep)[1:] + [tail]
                if any(len(g) != 3 for g in groups):
                    raise ValueError(f"not an amount: {raw!r}")
                text = text.replace(sep, "")
            elif len(tail) == 3 and len(head) <= 3:
                # "1,234" / "1.234": thousands in one locale, decimals in another
                raise ValueError(f"ambiguous amount: {raw!r}")
            else:
                text = f"{head}.{tail}"
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"not an amount: {raw!r}") from exc
    return -value if negative else value


def parse_date(raw: Any) -> date | None:
    """Parse ISO ``2026-12-11``, Hungarian ``2026.12.11.`` or European ``11.12.2026``.

    Slash dates (``03/04/2026``) are rejected: day/month order cannot be known.
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, date):
        return raw
    text = str(raw).strip().rstrip(".")
    m = re.fullmatch(r"(\d{4})[-.](\d{1,2})[-.](\d{1,2})", text)
    if m:
        y, mo, d = (int(g) for g in m.groups())
        return date(y, mo, d)
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if m:
        d, mo, y = (int(g) for g in m.groups())
        return date(y, mo, d)
    raise ValueError(f"unrecognised or ambiguous date: {raw!r}")


def _currency(raw: Any) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if text in _CURRENCY_SYMBOLS:
        return _CURRENCY_SYMBOLS[text]
    text = text.upper()
    return text if re.fullmatch(r"[A-Z]{3}", text) else None


def invoice_from_extraction(
    payload: dict, *, sender_email: str | None = None, source_id: str | None = None
) -> Invoice:
    """Build an :class:`Invoice` from an extraction payload."""
    inv = Invoice(sender_email=sender_email, source_id=source_id)
    conf: dict[str, int] = {}

    def take(path: str, node: Any, kind: str = "str"):
        value, c = _leaf(node)
        if c is not None and value is not None:
            conf[path] = c
        if value is None:
            return None
        try:
            if kind == "money":
                return parse_money(value)
            if kind == "date":
                return parse_date(value)
            if kind == "currency":
                cur = _currency(value)
                if cur is None:
                    raise ValueError(f"unknown currency: {value!r}")
                return cur
        except ValueError as exc:
            inv.parse_issues.append(f"{path}: {exc}")
            return None
        return str(value).strip() or None

    vendor = payload.get("vendor") or {}
    client = payload.get("client") or {}
    inv.invoice_number = take("invoice_number", payload.get("invoice_number"))
    inv.invoice_date = take("invoice_date", payload.get("invoice_date"), "date")
    inv.due_date = take("due_date", payload.get("due_date"), "date")
    inv.vendor_name = take("vendor.name", vendor.get("name"))
    inv.vendor_email = take("vendor.email", vendor.get("email"))
    inv.vendor_tax_id = take("vendor.tax_id", vendor.get("tax_id"))
    inv.vendor_iban = take("vendor.iban", vendor.get("iban"))
    inv.vendor_country = take("vendor.country", vendor.get("country"))
    inv.client_name = take("client.name", client.get("name"))
    inv.client_country = take("client.country", client.get("country"))
    inv.currency = take("currency", payload.get("currency"), "currency")
    inv.subtotal = take("subtotal", payload.get("subtotal"), "money")
    inv.tax_amount = take("tax_amount", payload.get("tax_amount"), "money")
    inv.discount_amount = take("discount_amount", payload.get("discount_amount"), "money")
    inv.total = take("total", payload.get("total"), "money")
    inv.payment_terms = take("payment_terms", payload.get("payment_terms"))
    inv.po_number = take("po_number", payload.get("po_number"))

    for i, raw_line in enumerate(payload.get("line_items") or []):
        if not isinstance(raw_line, dict):
            inv.parse_issues.append(f"line_items[{i}]: not an object")
            continue
        p = f"line_items[{i}]"
        line = LineItem(
            description=take(f"{p}.description", raw_line.get("description")),
            quantity=take(f"{p}.quantity", raw_line.get("quantity"), "money"),
            unit_price=take(f"{p}.unit_price", raw_line.get("unit_price"), "money"),
            line_total=take(f"{p}.line_total", raw_line.get("line_total"), "money"),
            tax_rate=take(f"{p}.tax_rate", raw_line.get("tax_rate"), "money"),
            sku=take(f"{p}.sku", raw_line.get("sku")),
            po_line_ref=take(f"{p}.po_line_ref", raw_line.get("po_line_ref")),
        )
        if any(v is not None for v in vars(line).values()):
            inv.line_items.append(line)

    for code in ("vendor_country", "client_country"):
        val = getattr(inv, code)
        if val is not None:
            setattr(inv, code, val.upper()[:2])
    inv.field_confidence = conf
    return inv
