"""VAT controls: tax-ID format, VAT arithmetic and EU cross-border treatment.

Tax-ID validation here is a *format* check against the published VIES number
formats. It does not prove a number is registered; for that, query the EU VIES
service. VAT rates change, so rates are supplied by the caller (see
``examples/context.json``) rather than hard-coded.
"""

from __future__ import annotations

import re
from decimal import Decimal

from .models import Finding, Invoice, Severity

CONTROL = "tax"

EU_COUNTRIES = {
    "AT",
    "BE",
    "BG",
    "CY",
    "CZ",
    "DE",
    "DK",
    "EE",
    "EL",
    "GR",
    "ES",
    "FI",
    "FR",
    "HR",
    "HU",
    "IE",
    "IT",
    "LT",
    "LU",
    "LV",
    "MT",
    "NL",
    "PL",
    "PT",
    "RO",
    "SE",
    "SI",
    "SK",
}

_VAT_FORMATS = {
    "AT": r"U\d{8}",
    "BE": r"[01]\d{9}",
    "BG": r"\d{9,10}",
    "CY": r"\d{8}[A-Z]",
    "CZ": r"\d{8,10}",
    "DE": r"\d{9}",
    "DK": r"\d{8}",
    "EE": r"\d{9}",
    "EL": r"\d{9}",
    "ES": r"[A-Z0-9]\d{7}[A-Z0-9]",
    "FI": r"\d{8}",
    "FR": r"[A-HJ-NP-Z0-9]{2}\d{9}",
    "HR": r"\d{11}",
    "HU": r"\d{8}",
    "IE": r"\d{7}[A-W][A-I]?|\d[A-Z+*]\d{5}[A-W]",
    "IT": r"\d{11}",
    "LT": r"\d{9}|\d{12}",
    "LU": r"\d{8}",
    "LV": r"\d{11}",
    "MT": r"\d{8}",
    "NL": r"\d{9}B\d{2}",
    "PL": r"\d{10}",
    "PT": r"\d{9}",
    "RO": r"\d{2,10}",
    "SE": r"\d{10}01",
    "SI": r"\d{8}",
    "SK": r"\d{10}",
    "XI": r"\d{9}|\d{12}|GD\d{3}|HA\d{3}",
}


def vat_id_format_ok(vat_id: str | None) -> bool | None:
    """True/False for EU-style IDs; None when the ID is not an EU VAT number at all.

    Hungarian domestic tax numbers (``12345678-1-42``) are accepted for ``HU``.
    """
    if not vat_id:
        return None
    raw = vat_id.strip().upper()
    if re.fullmatch(r"\d{8}-\d-\d{2}", raw):  # Hungarian adószám
        return True
    value = re.sub(r"[\s.\-]", "", raw)
    prefix = value[:2]
    if prefix == "GR":
        prefix = "EL"
    pattern = _VAT_FORMATS.get(prefix)
    if pattern is None:
        return None
    return re.fullmatch(pattern, value[2:]) is not None


def check_tax(
    inv: Invoice,
    vat_rates: dict[str, list[Decimal]] | None = None,
    tolerance: Decimal = Decimal("0.05"),
) -> list[Finding]:
    out: list[Finding] = []
    fmt = vat_id_format_ok(inv.vendor_tax_id)
    if fmt is False:
        out.append(
            Finding(
                "VAT_ID_FORMAT_INVALID",
                Severity.WARN,
                f"Vendor VAT ID '{inv.vendor_tax_id}' does not match its country's format",
                CONTROL,
                "vendor.tax_id",
            )
        )

    rated = [ln for ln in inv.line_items if ln.tax_rate is not None and ln.line_total is not None]
    if rated and inv.tax_amount is not None and len(rated) == len(inv.line_items):
        expected = sum((ln.line_total * ln.tax_rate / 100 for ln in rated), Decimal("0"))
        allowed = max(tolerance, Decimal("0.01") * len(rated))
        if abs(expected - inv.tax_amount) > allowed:
            out.append(
                Finding(
                    "VAT_AMOUNT_MISMATCH",
                    Severity.WARN,
                    f"Line VAT rates give {expected:.2f} tax, invoice states {inv.tax_amount:.2f}",
                    CONTROL,
                    "tax_amount",
                )
            )
    elif (
        vat_rates
        and inv.vendor_country in vat_rates
        and inv.subtotal
        and inv.tax_amount
        and inv.tax_amount > 0
    ):
        implied = (inv.tax_amount / inv.subtotal * 100).quantize(Decimal("0.1"))
        rates = [Decimal(str(r)) for r in vat_rates[inv.vendor_country]]
        if not any(abs(implied - r) <= Decimal("0.5") for r in rates):
            out.append(
                Finding(
                    "VAT_RATE_UNEXPECTED",
                    Severity.WARN,
                    f"Implied VAT rate {implied}% is not a configured "
                    f"{inv.vendor_country} rate ({', '.join(map(str, rates))})",
                    CONTROL,
                    "tax_amount",
                )
            )

    seller, buyer = inv.vendor_country, inv.client_country
    if seller and buyer and inv.subtotal and inv.subtotal > 0:
        if seller in EU_COUNTRIES and buyer in EU_COUNTRIES and seller != buyer:
            if inv.tax_amount and inv.tax_amount > 0:
                out.append(
                    Finding(
                        "CROSS_BORDER_VAT_CHARGED",
                        Severity.WARN,
                        f"{seller}->{buyer} B2B supply with VAT charged; intra-EU B2B "
                        f"supplies are normally reverse-charged",
                        CONTROL,
                        "tax_amount",
                    )
                )
        elif seller == buyer and (inv.tax_amount or 0) == 0:
            out.append(
                Finding(
                    "DOMESTIC_ZERO_VAT",
                    Severity.INFO,
                    "Domestic invoice with no VAT: confirm the exemption reason",
                    CONTROL,
                    "tax_amount",
                )
            )
    return out
