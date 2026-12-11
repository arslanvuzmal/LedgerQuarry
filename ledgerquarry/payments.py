"""Payment terms, early-payment discounts, ageing and payment-run planning.

``plan_payment_run`` answers the treasury question every week: *with the cash
we have today, what do we pay now so nothing goes late and we capture the
early-payment discounts worth the most?*
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


@dataclass(frozen=True)
class Terms:
    net_days: int
    discount_pct: Decimal = Decimal("0")
    discount_days: int = 0
    end_of_month: bool = False

    @property
    def annualized_discount_return(self) -> Decimal | None:
        """Annual return of paying early: d/(1-d) x 365/(net - discount days)."""
        if self.discount_pct <= 0 or self.net_days <= self.discount_days:
            return None
        d = self.discount_pct / 100
        rate = d / (1 - d) * Decimal(365) / Decimal(self.net_days - self.discount_days)
        return (rate * 100).quantize(Decimal("0.1"))


def parse_terms(text: str | None) -> Terms | None:
    """Parse ``Net 30``, ``2/10 Net 30``, ``Net 30 EOM``, ``Due on receipt``, ``8 nap``."""
    if not text:
        return None
    t = text.strip().lower()
    if re.search(r"due (up)?on receipt|immediate|cash on delivery|\bcod\b", t):
        return Terms(net_days=0)
    eom = bool(re.search(r"\beom\b|end of month", t))
    disc = re.search(r"(\d+(?:\.\d+)?)\s*%?\s*/\s*(\d+)", t) or re.search(
        r"(\d+(?:\.\d+)?)\s*%\s*(?:discount\s*)?(?:if paid\s*)?(?:within\s*)?(\d+)\s*days", t
    )
    net = re.search(r"\b(?:net|n)\s*/?\s*(\d+)", t) or re.search(r"(\d+)\s*(?:days|nap)", t)
    if disc:
        rest = t[disc.end() :]
        net = re.search(r"\b(?:net|n)\s*/?\s*(\d+)", rest) or re.search(
            r"(\d+)\s*(?:days|nap)", rest
        )
    if not net:
        return Terms(net_days=0, end_of_month=True) if eom else None
    net_days = int(net.group(1))
    if disc:
        return Terms(net_days, Decimal(disc.group(1)), int(disc.group(2)), eom)
    return Terms(net_days, end_of_month=eom)


def _month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def due_date(invoice_date: date, terms: Terms) -> date:
    start = _month_end(invoice_date) if terms.end_of_month else invoice_date
    return start + timedelta(days=terms.net_days)


def discount_deadline(invoice_date: date, terms: Terms) -> date | None:
    if terms.discount_pct <= 0:
        return None
    return invoice_date + timedelta(days=terms.discount_days)


@dataclass
class Payable:
    invoice_id: str
    vendor: str
    amount: Decimal
    currency: str
    invoice_date: date
    terms: Terms | None = None
    due: date | None = None  # explicit due date wins over terms

    def resolved_due(self) -> date:
        if self.due:
            return self.due
        if self.terms:
            return due_date(self.invoice_date, self.terms)
        return self.invoice_date


@dataclass
class PaymentInstruction:
    invoice_id: str
    vendor: str
    pay_amount: Decimal
    currency: str
    base_amount: Decimal
    reason: str
    discount_taken: Decimal = Decimal("0")  # in the invoice currency
    discount_taken_base: Decimal = Decimal("0")  # in the run's base currency

    def to_dict(self) -> dict:
        return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in vars(self).items()}


@dataclass
class PaymentRun:
    run_date: date
    base_currency: str
    cash_available: Decimal
    pay: list[PaymentInstruction] = field(default_factory=list)
    deferred: list[str] = field(default_factory=list)
    shortfall: list[str] = field(default_factory=list)

    @property
    def cash_used(self) -> Decimal:
        return sum((p.base_amount for p in self.pay), Decimal("0"))

    @property
    def discounts_captured(self) -> Decimal:
        """Total early-payment discounts taken, in the base currency."""
        return sum((p.discount_taken_base for p in self.pay), Decimal("0"))

    def to_dict(self) -> dict:
        return {
            "run_date": self.run_date.isoformat(),
            "base_currency": self.base_currency,
            "cash_available": str(self.cash_available),
            "cash_used": str(self.cash_used),
            "discounts_captured": str(self.discounts_captured),
            "pay": [p.to_dict() for p in self.pay],
            "deferred": self.deferred,
            "shortfall": self.shortfall,
        }


def _to_base(amount: Decimal, currency: str, base: str, fx: dict[str, Decimal]) -> Decimal:
    if currency == base:
        return amount
    if currency not in fx:
        raise ValueError(f"no FX rate for {currency}->{base}")
    return (amount * Decimal(str(fx[currency]))).quantize(CENT, ROUND_HALF_UP)


def plan_payment_run(
    payables: list[Payable],
    run_date: date,
    next_run_date: date,
    cash_available: Decimal,
    base_currency: str,
    fx: dict[str, Decimal] | None = None,
) -> PaymentRun:
    """Pay what would otherwise go late, then the most valuable discounts, within cash.

    ``fx`` maps a currency to the number of ``base_currency`` units per one unit.
    """
    fx = fx or {}
    run = PaymentRun(run_date, base_currency, cash_available)
    remaining = cash_available

    must_pay, discounts, later = [], [], []
    for p in payables:
        due = p.resolved_due()
        deadline = discount_deadline(p.invoice_date, p.terms) if p.terms else None
        if deadline and run_date <= deadline < next_run_date:
            discounts.append(p)
        elif due < next_run_date:
            must_pay.append(p)
        else:
            later.append(p)

    for p in sorted(must_pay, key=lambda x: x.resolved_due()):
        base = _to_base(p.amount, p.currency, base_currency, fx)
        late = p.resolved_due() < run_date
        if base <= remaining:
            remaining -= base
            run.pay.append(
                PaymentInstruction(
                    p.invoice_id,
                    p.vendor,
                    p.amount,
                    p.currency,
                    base,
                    f"{'overdue since' if late else 'due'} {p.resolved_due()}",
                )
            )
        else:
            run.shortfall.append(p.invoice_id)

    ranked = sorted(discounts, key=lambda x: x.terms.annualized_discount_return or 0, reverse=True)
    for p in ranked:
        saving = (p.amount * p.terms.discount_pct / 100).quantize(CENT, ROUND_HALF_UP)
        pay_amount = p.amount - saving
        base = _to_base(pay_amount, p.currency, base_currency, fx)
        if base <= remaining:
            remaining -= base
            run.pay.append(
                PaymentInstruction(
                    p.invoice_id,
                    p.vendor,
                    pay_amount,
                    p.currency,
                    base,
                    f"{p.terms.discount_pct}% discount worth "
                    f"{p.terms.annualized_discount_return}% a year if paid by "
                    f"{discount_deadline(p.invoice_date, p.terms)}",
                    saving,
                    _to_base(saving, p.currency, base_currency, fx),
                )
            )
        elif p.resolved_due() < next_run_date:
            run.shortfall.append(p.invoice_id)
        else:
            run.deferred.append(p.invoice_id)

    run.deferred.extend(p.invoice_id for p in later)
    return run


AGEING_BUCKETS = ("not_due", "1_30", "31_60", "61_90", "over_90")


def ageing(
    payables: list[Payable], as_of: date, base_currency: str, fx: dict[str, Decimal] | None = None
) -> dict[str, Decimal]:
    """Unpaid balance by days past due, in the base currency."""
    out = {b: Decimal("0") for b in AGEING_BUCKETS}
    for p in payables:
        late = (as_of - p.resolved_due()).days
        bucket = (
            "not_due"
            if late <= 0
            else "1_30"
            if late <= 30
            else "31_60"
            if late <= 60
            else "61_90"
            if late <= 90
            else "over_90"
        )
        out[bucket] += _to_base(p.amount, p.currency, base_currency, fx or {})
    return out
