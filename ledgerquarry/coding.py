"""General-ledger coding suggestions.

Suggests an expense account for each invoice from, in order of authority:
explicit keyword rules, the vendor's default account, and how this vendor's
and similar descriptions were coded in the past. Every suggestion carries the
reason, so an accountant can accept or correct it in one look.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from .models import HistoricalInvoice, Invoice, Vendor
from .vendors import normalize_vendor_name

_STOP = {
    "the",
    "and",
    "for",
    "of",
    "a",
    "an",
    "to",
    "in",
    "on",
    "with",
    "per",
    "fee",
    "fees",
    "service",
    "services",
    "invoice",
    "monthly",
    "month",
}


def _tokens(text: str | None) -> set[str]:
    return {t for t in re.findall(r"[a-z]{3,}", (text or "").lower()) if t not in _STOP}


@dataclass
class GLRule:
    keyword: str
    account: str


@dataclass
class GLSuggestion:
    account: str | None
    confidence: int  # 0..100
    reason: str

    def to_dict(self) -> dict:
        return vars(self).copy()


class GLCoder:
    def __init__(self, history: list[HistoricalInvoice], rules: list[GLRule] | None = None):
        self.rules = rules or []
        self.by_vendor: dict[str, Counter] = defaultdict(Counter)
        self.by_token: dict[str, Counter] = defaultdict(Counter)
        for h in history:
            if not h.gl_account:
                continue
            self.by_vendor[normalize_vendor_name(h.vendor_name)][h.gl_account] += 1
            for tok in _tokens(h.description):
                self.by_token[tok][h.gl_account] += 1

    def suggest(self, inv: Invoice, vendor: Vendor | None = None) -> GLSuggestion:
        text = " ".join(filter(None, [ln.description for ln in inv.line_items]))
        lowered = text.lower()
        for rule in self.rules:
            if rule.keyword.lower() in lowered:
                return GLSuggestion(
                    rule.account, 95, f"rule: description contains '{rule.keyword}'"
                )

        if vendor and vendor.default_gl_account:
            return GLSuggestion(vendor.default_gl_account, 90, "vendor master default account")

        past = self.by_vendor.get(normalize_vendor_name(inv.vendor_name))
        if past:
            account, count = past.most_common(1)[0]
            share = count / sum(past.values())
            return GLSuggestion(
                account,
                round(50 + 40 * share),
                f"{count} of {sum(past.values())} past invoices from this vendor",
            )

        votes: Counter = Counter()
        for tok in _tokens(text):
            votes.update(self.by_token.get(tok, {}))
        if votes:
            account, count = votes.most_common(1)[0]
            share = count / sum(votes.values())
            return GLSuggestion(
                account, round(30 + 40 * share), "similar descriptions in coded history"
            )
        return GLSuggestion(None, 0, "no rule, vendor default or comparable history")
