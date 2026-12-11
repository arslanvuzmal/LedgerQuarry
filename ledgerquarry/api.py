"""HTTP API, so the n8n workflow (or any ERP) can call the controls.

Run with ``uvicorn ledgerquarry.api:app``. Requires the ``api`` extra.
Set ``LEDGERQUARRY_API_TOKEN`` to require ``Authorization: Bearer <token>``.
"""

from __future__ import annotations

import hmac
import os
from decimal import Decimal
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import __version__
from .engine import Context, evaluate
from .extraction import invoice_from_extraction, parse_date
from .payments import Payable, parse_terms, plan_payment_run

app = FastAPI(
    title="LedgerQuarry",
    version=__version__,
    description="Accounts-payable controls for AI-extracted invoices",
)


def _auth(authorization: str | None = Header(default=None)) -> None:
    token = os.environ.get("LEDGERQUARRY_API_TOKEN")
    if not token:
        return
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(supplied, token):
        raise HTTPException(status_code=401, detail="invalid or missing bearer token")


class EvaluateRequest(BaseModel):
    invoice: dict[str, Any] = Field(description="extraction output, as produced by the workflow")
    context: dict[str, Any] = Field(default_factory=dict)
    sender_email: str | None = None


class PaymentRunRequest(BaseModel):
    payables: list[dict[str, Any]]
    cash_available: str
    base_currency: str = "EUR"
    run_date: str
    next_run_date: str
    fx: dict[str, str] = Field(default_factory=dict)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@app.post("/v1/invoices/evaluate", dependencies=[Depends(_auth)])
def evaluate_invoice(req: EvaluateRequest) -> dict:
    try:
        ctx = Context.from_dict(req.context)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"invalid context: {exc}") from exc
    inv = invoice_from_extraction(req.invoice, sender_email=req.sender_email)
    return evaluate(inv, ctx).to_dict()


@app.post("/v1/payment-runs", dependencies=[Depends(_auth)])
def payment_run(req: PaymentRunRequest) -> dict:
    try:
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
            for p in req.payables
        ]
        run = plan_payment_run(
            payables,
            parse_date(req.run_date),
            parse_date(req.next_run_date),
            Decimal(req.cash_available),
            req.base_currency,
            {k: Decimal(v) for k, v in req.fx.items()},
        )
    except (KeyError, ValueError, ArithmeticError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return run.to_dict()
