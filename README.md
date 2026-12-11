<div align="center">

<img src="assets/ledgerquarry-hero.svg" alt="LedgerQuarry: capture, match, protect, code and pay every invoice" width="100%" />

# LedgerQuarry

### AI accounts payable: read every invoice, check it, and decide what gets paid

[![CI](https://github.com/arslanvuzmal/LedgerQuarry/actions/workflows/ci.yml/badge.svg)](https://github.com/arslanvuzmal/LedgerQuarry/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![n8n](https://img.shields.io/badge/n8n-workflow-EA4B71?style=flat-square&logo=n8n&logoColor=white)
![Claude](https://img.shields.io/badge/extraction-Claude%20Sonnet-CD7F32?style=flat-square&logo=anthropic&logoColor=white)
[![MIT](https://img.shields.io/badge/license-MIT-0f172a?style=flat-square)](LICENSE)

</div>

## The problem

Finance teams still type invoices into spreadsheets, approve them by email, and find mistakes after the money has left. The expensive mistakes are always the same:

- **Paying twice.** The same invoice arrives again as `INV-0101` instead of `INV-101`, or is re-sent a week later.
- **Paying a fraudster.** A real-looking invoice from a real supplier, but with *new bank details*. This is the most common business-email-compromise scam.
- **Paying for what never arrived.** You were billed for 6 units at a higher price, but only 4 were delivered at the agreed price.
- **Paying late, or too early.** Late fees on one invoice, while a 2 % early-payment discount on another quietly expires.

## What LedgerQuarry does

| Before | With LedgerQuarry |
|---|---|
| Someone retypes each invoice | Claude reads PDFs, scans and photos into structured data |
| "Looks fine" approval by email | 25+ automatic controls, each with a plain-English reason |
| Duplicates spotted after payment | Exact, reformatted and one-digit-off duplicates blocked before payment |
| Bank-detail changes go unnoticed | Payment held when the IBAN differs from the vendor master |
| Price and quantity checked by eye | Invoice matched line by line to the purchase order and goods receipt |
| Accountant picks the GL account | Account suggested from rules, vendor defaults and coding history |
| Payment day is guesswork | A payment run that pays nothing late and takes the most valuable discounts first |

Every invoice ends with one of three decisions: **AUTO_APPROVE**, **REVIEW** or **BLOCK**, together with the reasons. A real result from [`examples/`](examples):

```json
{
  "decision": "BLOCK",
  "risk_score": 65,
  "reasons": [
    "Invoice asks for payment to GB82WEST12345698765432; vendor master holds a different account. Verify by phone using a number you already have, not one on the invoice.",
    "Sent from 'rheincloud-billing.com', vendor normally uses rheincloud.de"
  ],
  "gl_suggestion": { "account": "5330 Cloud and hosting", "confidence": 95 },
  "due_date": "2026-12-15"
}
```

## How it works

```mermaid
flowchart LR
    A[Gmail / Google Drive] --> B[n8n: detect file, OCR or vision]
    B --> C[Claude: structured invoice JSON]
    C --> D[LedgerQuarry control engine]
    D --> E{Decision}
    E -->|AUTO_APPROVE| F[Ledger sheet + archive]
    E -->|REVIEW| G[Reviewer notified with reasons]
    E -->|BLOCK| H[Payment held + alert]
    F --> I[Weekly payment-run plan]
```

1. **Capture.** The n8n workflow watches an inbox and a Drive folder, reads text PDFs directly and sends scanned ones to Claude's vision model.
2. **Check.** The control engine compares the invoice with your vendor master, purchase orders, goods receipts and payment history.
3. **Decide and pay.** Clean invoices flow straight to the ledger; the rest go to a person with the exact reason. Approved invoices feed a cash-aware payment-run plan.

## What it saves you: work it out with your own numbers

| Your input | Example |
|---|---|
| Invoices per month | 400 |
| Minutes of manual entry and checking per invoice | 6 |
| Manual hours per month today | 400 × 6 ÷ 60 = **40 hours** |
| Hours left for a person: only the invoices routed to REVIEW or BLOCK | your exception rate × 40 hours |
| Early-payment discounts offered (e.g. 2/10 net 30) on monthly spend of €50,000 | up to **€1,000 a month** if all are taken |

A 2/10 net 30 discount is worth about **37 % a year**. The payment-run planner calculates this for every invoice and ranks discounts by that return.

## The controls

<details>
<summary><strong>Full list of controls (click to expand)</strong></summary>

| Area | Control | Outcome |
|---|---|---|
| Document | Line quantity × price = line total | REVIEW |
| Document | Lines sum to subtotal; subtotal + tax − discount = total | BLOCK |
| Document | Invoice number, total, vendor, date and currency present | BLOCK / REVIEW |
| Document | Future-dated, stale (> 1 year) or due-before-issue dates | REVIEW |
| Document | Low extraction confidence on critical fields | REVIEW |
| Document | Credit notes (negative totals) | REVIEW |
| Duplicates | Exact invoice number already paid | BLOCK |
| Duplicates | Same number reformatted (`INV-0101` = `101`) | BLOCK |
| Duplicates | Same amount, same week, number one character off | BLOCK |
| Duplicates | Same vendor and amount within 14 days | REVIEW |
| Fraud | Bank details differ from the vendor master | BLOCK |
| Fraud | IBAN fails the ISO 13616 mod-97 checksum | BLOCK |
| Fraud | Sender domain is not the vendor's usual domain | REVIEW |
| Fraud | Vendor unknown or not approved | REVIEW / BLOCK |
| Fraud | Amount is an outlier for this vendor (robust z-score) | REVIEW |
| Fraud | Invoices split to stay under the approval limit | REVIEW |
| Fraud | Round amounts, weekend or holiday dates | recorded |
| Matching | Line not on the purchase order | BLOCK |
| Matching | Unit price above PO price beyond tolerance | BLOCK |
| Matching | Quantity above ordered or above received (3-way) | BLOCK |
| Matching | Invoice currency differs from PO; PO value exceeded | BLOCK |
| Tax | EU VAT ID format (all member states + Hungarian adószám) | REVIEW |
| Tax | VAT amount vs line rates, or vs your configured country rates | REVIEW |
| Tax | VAT charged on an intra-EU B2B supply (reverse charge expected) | REVIEW |
| Policy | Total at or above the approval limit for its currency | REVIEW |

</details>

---

## For engineers

<details>
<summary><strong>Architecture, API and setup</strong></summary>

### Repository layout

```
ledgerquarry/          control engine (pure Python, no runtime dependencies)
  extraction.py        model output -> typed Invoice; strict money/date parsing
  validation.py        arithmetic, required fields, dates, confidence
  duplicates.py        exact / normalised / near-number duplicate detection
  risk.py              vendor master, IBAN, sender domain, anomalies, split invoices
  matching.py          2-way and 3-way matching with tolerances
  tax.py               VAT ID formats, VAT arithmetic, cross-border treatment
  coding.py            GL account suggestions with reasons
  payments.py          terms parsing, due dates, discounts, ageing, payment runs
  engine.py            runs everything, returns one explainable Decision
  cli.py / api.py      command line and FastAPI service
workflows/workflow.json  n8n capture workflow (Gmail + Drive -> Claude -> Sheets)
examples/              vendor master, PO, receipts, history and four sample invoices
tests/                 92 tests
```

### Design choices

- **The model reads; code decides.** Claude only turns documents into data. Every approval decision is deterministic code that can be tested and audited.
- **No silent guesses.** `1,234` and `03/04/2026` mean different things in different countries, so they are rejected and flagged instead of guessed.
- **Money is `Decimal`.** No floating-point totals.
- **Explainable.** Every finding has a stable `code`, a `severity`, the `field` it concerns and a human-readable message.
- **Rates are configuration.** VAT rates and approval limits come from your context file, because they change.

### Quick start

```bash
pip install -e ".[dev]"
pytest

# evaluate the sample invoices against the sample vendor master, POs and history
ledgerquarry evaluate examples/invoices --context examples/context.json --format csv

# plan this week's payments with EUR 9,000 available, next run on 18 December
ledgerquarry payment-run examples/payables.json --cash 9000 --base-currency EUR \
  --date 2026-12-11 --next-run 2026-12-18
```

### HTTP API

```bash
pip install -e ".[api]"
LEDGERQUARRY_API_TOKEN=change-me uvicorn ledgerquarry.api:app
```

| Method | Path | Body |
|---|---|---|
| `GET` | `/health` | — |
| `POST` | `/v1/invoices/evaluate` | `{"invoice": <extraction JSON>, "context": <context JSON>, "sender_email": "..."}` |
| `POST` | `/v1/payment-runs` | `{"payables": [...], "cash_available": "9000", "base_currency": "EUR", "run_date": "...", "next_run_date": "...", "fx": {...}}` |

To use the engine from n8n, add an **HTTP Request** node after *Parse Claude Response* that posts `extracted_json` to `/v1/invoices/evaluate`, then route on `decision`. See [docs/N8N_INTEGRATION.md](docs/N8N_INTEGRATION.md).

### Context file

[`examples/context.json`](examples/context.json) shows every supported section: `vendors`, `purchase_orders`, `receipts`, `history`, `gl_rules`, `vat_rates`, `approval_limits`, `tolerance` and `holidays`. Every section is optional; controls that need missing data are skipped.

### Limits

- VAT ID validation checks the format, not registration. Use the EU VIES service to confirm a number is live.
- The IBAN check proves the number is well formed, not that the account belongs to the vendor. That is why a changed IBAN is blocked for a call-back check.
- Sample VAT rates in `examples/` are illustrative; configure the rates that apply to you.

### Further docs

- [Installation of the n8n workflow](docs/INSTALLATION.md)
- [n8n integration with the control engine](docs/N8N_INTEGRATION.md)
- [Security hardening checklist](docs/ENTERPRISE_AUDIT.md)
- [Maintenance](docs/MAINTENANCE.md)

</details>

---

<div align="center">

**Want LedgerQuarry connected to your inbox, ERP and approval process?**

[Work with me → arslanvuzmallone.com](https://arslanvuzmallone.com)

</div>
