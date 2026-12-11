# Connecting the n8n workflow to the control engine

The workflow in `workflows/workflow.json` captures invoices and extracts their data with Claude. Its built-in code nodes run the basic checks (arithmetic, required fields, confidence). To apply the full control set — vendor master, purchase-order matching, duplicate and fraud controls, VAT and GL coding — call the LedgerQuarry API from the workflow.

## 1. Run the API

```bash
pip install "ledgerquarry[api] @ git+https://github.com/arslanvuzmal/LedgerQuarry"
export LEDGERQUARRY_API_TOKEN="a-long-random-string"
uvicorn ledgerquarry.api:app --host 0.0.0.0 --port 8080
```

Put it behind the same reverse proxy and TLS as n8n (see `ENTERPRISE_AUDIT.md`).

## 2. Keep a context file

Export your vendor master, open purchase orders, goods receipts and the last 12 months of paid invoices into the JSON shape shown in `examples/context.json`. Refresh it on a schedule (for example, a nightly n8n workflow reading your ERP), and store it where the workflow can read it.

## 3. Add an HTTP Request node

Insert it after **Parse Claude Response**:

| Setting | Value |
|---|---|
| Method | `POST` |
| URL | `https://<your-host>/v1/invoices/evaluate` |
| Authentication | Header `Authorization: Bearer <LEDGERQUARRY_API_TOKEN>` (store it as an n8n credential) |
| Body (JSON) | `{"invoice": {{ $json.extracted_json }}, "context": <your context>, "sender_email": {{ $json.sender_email }}}` |

## 4. Route on the decision

Replace the **IF Auto-Approved** condition with a **Switch** on `{{ $json.decision }}`:

- `AUTO_APPROVE` → append to the ledger sheet and archive.
- `REVIEW` → notify the reviewer and include `{{ $json.reasons.join('\n') }}`.
- `BLOCK` → hold the invoice, alert finance and include the reasons.

The response also carries `legacy_status` (`AUTO_APPROVED`, `REVIEW_RECOMMENDED`, `REVIEW_REQUIRED`), so the existing Google Sheet colouring script keeps working unchanged.
