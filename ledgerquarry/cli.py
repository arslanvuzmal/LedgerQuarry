"""Command line: ``ledgerquarry evaluate`` and ``ledgerquarry payment-run``."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from .engine import Context, evaluate
from .extraction import invoice_from_extraction, parse_date
from .payments import Payable, ageing, parse_terms, plan_payment_run


def _load_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _invoice_files(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for p in map(Path, paths):
        files.extend(sorted(p.glob("*.json")) if p.is_dir() else [p])
    return files


def cmd_evaluate(args: argparse.Namespace) -> int:
    ctx = Context.from_dict(_load_json(args.context)) if args.context else Context()
    results = []
    for f in _invoice_files(args.invoices):
        inv = invoice_from_extraction(_load_json(str(f)), source_id=f.name)
        results.append(
            {
                "file": f.name,
                "invoice_number": inv.invoice_number,
                "vendor": inv.vendor_name,
                "total": str(inv.total) if inv.total else None,
                "currency": inv.currency,
                **evaluate(inv, ctx).to_dict(),
            }
        )
    if args.format == "csv":
        writer = csv.writer(sys.stdout)
        writer.writerow(
            [
                "file",
                "invoice_number",
                "vendor",
                "total",
                "currency",
                "decision",
                "risk_score",
                "match",
                "gl_account",
                "due_date",
                "reasons",
            ]
        )
        for r in results:
            writer.writerow(
                [
                    r["file"],
                    r["invoice_number"],
                    r["vendor"],
                    r["total"],
                    r["currency"],
                    r["decision"],
                    r["risk_score"],
                    r["match"]["status"],
                    r["gl_suggestion"]["account"],
                    r["due_date"],
                    " | ".join(r["reasons"]),
                ]
            )
    else:
        json.dump(results, sys.stdout, indent=2)
        sys.stdout.write("\n")
    return 1 if args.fail_on_block and any(r["decision"] == "BLOCK" for r in results) else 0


def cmd_payment_run(args: argparse.Namespace) -> int:
    data = _load_json(args.payables)
    payables = [
        Payable(
            p["invoice_id"],
            p["vendor"],
            Decimal(str(p["amount"])),
            p["currency"],
            parse_date(p["invoice_date"]),
            parse_terms(p.get("terms")),
            parse_date(p.get("due_date")),
        )
        for p in data["payables"]
    ]
    fx = {k: Decimal(str(v)) for k, v in data.get("fx", {}).items()}
    run_date = parse_date(args.date) if args.date else date.today()
    run = plan_payment_run(
        payables, run_date, parse_date(args.next_run), Decimal(args.cash), args.base_currency, fx
    )
    out = run.to_dict()
    out["ageing_before_run"] = {
        k: str(v) for k, v in ageing(payables, run_date, args.base_currency, fx).items()
    }
    json.dump(out, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ledgerquarry", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    ev = sub.add_parser("evaluate", help="run every AP control on extracted invoices")
    ev.add_argument("invoices", nargs="+", help="extraction JSON files or folders")
    ev.add_argument("--context", help="vendors, POs, receipts, history, rules (JSON)")
    ev.add_argument("--format", choices=["json", "csv"], default="json")
    ev.add_argument("--fail-on-block", action="store_true", help="exit 1 if any invoice is blocked")
    ev.set_defaults(func=cmd_evaluate)

    pr = sub.add_parser("payment-run", help="plan which approved invoices to pay now")
    pr.add_argument("payables", help="JSON with 'payables' and optional 'fx'")
    pr.add_argument("--cash", required=True, help="cash available, in the base currency")
    pr.add_argument("--base-currency", default="EUR")
    pr.add_argument("--date", help="run date (default today)")
    pr.add_argument("--next-run", required=True, help="date of the next payment run")
    pr.set_defaults(func=cmd_payment_run)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
