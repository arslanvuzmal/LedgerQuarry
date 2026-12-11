from datetime import date
from decimal import Decimal

import pytest

from ledgerquarry.payments import (
    Payable,
    Terms,
    ageing,
    discount_deadline,
    due_date,
    parse_terms,
    plan_payment_run,
)

D = Decimal


@pytest.mark.parametrize(
    "text,terms",
    [
        ("Net 30", Terms(30)),
        ("n/45", Terms(45)),
        ("2/10 Net 30", Terms(30, D("2"), 10)),
        ("2/10 n/30", Terms(30, D("2"), 10)),
        ("1.5% 10 days, net 60", Terms(60, D("1.5"), 10)),
        ("Net 30 EOM", Terms(30, end_of_month=True)),
        ("EOM", Terms(0, end_of_month=True)),
        ("Due on receipt", Terms(0)),
        ("Payment within 15 days", Terms(15)),
        ("8 nap", Terms(8)),
    ],
)
def test_parse_terms(text, terms):
    assert parse_terms(text) == terms


def test_unparseable_terms():
    assert parse_terms("see contract") is None
    assert parse_terms(None) is None


def test_due_dates_and_discount():
    terms = parse_terms("2/10 Net 30")
    assert due_date(date(2026, 12, 3), terms) == date(2027, 1, 2)
    assert discount_deadline(date(2026, 12, 3), terms) == date(2026, 12, 13)
    assert terms.annualized_discount_return == D("37.2")
    assert due_date(date(2026, 2, 10), parse_terms("Net 30 EOM")) == date(2026, 3, 30)
    assert Terms(30).annualized_discount_return is None


def payable(pid, amount, invoice_date, terms, currency="EUR"):
    return Payable(pid, "V", D(amount), currency, invoice_date, parse_terms(terms))


def test_payment_run_pays_late_first_then_best_discounts():
    run_date, next_run = date(2026, 12, 11), date(2026, 12, 18)
    payables = [
        payable("overdue", "1000", date(2026, 11, 1), "Net 30"),
        payable("due-soon", "500", date(2026, 11, 15), "Net 30"),
        payable("disc-2pct", "1000", date(2026, 12, 5), "2/10 Net 30"),
        payable("disc-1pct", "1000", date(2026, 12, 5), "1/10 Net 60"),
        payable("later", "800", date(2026, 12, 10), "Net 30"),
    ]
    run = plan_payment_run(payables, run_date, next_run, D("2600"), "EUR")
    assert [p.invoice_id for p in run.pay] == ["overdue", "due-soon", "disc-2pct"]
    assert run.pay[2].pay_amount == D("980.00") and run.discounts_captured == D("20.00")
    assert run.deferred == ["disc-1pct", "later"]
    assert run.shortfall == []


def test_shortfall_and_fx():
    payables = [
        payable("usd", "1000", date(2026, 11, 1), "Net 30", currency="USD"),
        payable("eur", "500", date(2026, 11, 1), "Net 30"),
    ]
    run = plan_payment_run(
        payables, date(2026, 12, 11), date(2026, 12, 18), D("1000"), "EUR", {"USD": D("0.92")}
    )
    assert [p.invoice_id for p in run.pay] == ["usd"]
    assert run.pay[0].base_amount == D("920.00")
    assert run.shortfall == ["eur"]
    with pytest.raises(ValueError):
        plan_payment_run(payables, date(2026, 12, 11), date(2026, 12, 18), D("1"), "GBP")


def test_ageing_buckets():
    payables = [
        payable("a", "100", date(2026, 12, 1), "Net 30"),
        payable("b", "200", date(2026, 10, 1), "Net 30"),
        payable("c", "300", date(2026, 7, 1), "Net 30"),
    ]
    buckets = ageing(payables, date(2026, 12, 11), "EUR")
    assert buckets == {
        "not_due": D("100"),
        "1_30": D("0"),
        "31_60": D("200"),
        "61_90": D("0"),
        "over_90": D("300"),
    }
