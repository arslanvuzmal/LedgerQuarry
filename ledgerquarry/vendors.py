"""Vendor identity: name normalisation and vendor-master lookup."""

from __future__ import annotations

import re
import unicodedata

from .models import Vendor

# legal-form suffixes that differ between documents for the same company
_LEGAL_FORMS = {
    "ltd",
    "limited",
    "llc",
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "co",
    "company",
    "plc",
    "gmbh",
    "ag",
    "kg",
    "sa",
    "sas",
    "sarl",
    "srl",
    "spa",
    "bv",
    "nv",
    "oy",
    "ab",
    "as",
    "kft",
    "zrt",
    "nyrt",
    "bt",
    "pvt",
    "private",
    "pte",
    "sp",
    "zoo",
    "sro",
}


def normalize_vendor_name(name: str | None) -> str:
    """``"ACME Trading Kft."`` and ``"Acme Trading"`` both become ``"acme trading"``."""
    if not name:
        return ""
    text = unicodedata.normalize("NFKD", name)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = text.replace("&", " and ")
    words = re.findall(r"[a-z0-9]+", text)
    while words and words[-1] in _LEGAL_FORMS:
        words.pop()
    return " ".join(words)


def find_vendor(
    name: str | None, vendors: list[Vendor], tax_id: str | None = None
) -> Vendor | None:
    """Match by tax ID first (strongest identifier), then by normalised name or alias."""
    if tax_id:
        key = re.sub(r"[^A-Z0-9]", "", tax_id.upper())
        for v in vendors:
            if v.tax_id and re.sub(r"[^A-Z0-9]", "", v.tax_id.upper()) == key:
                return v
    target = normalize_vendor_name(name)
    if not target:
        return None
    for v in vendors:
        if target in {normalize_vendor_name(n) for n in [v.name, *v.aliases]}:
            return v
    return None
