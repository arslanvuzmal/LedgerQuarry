import json

import pytest

from conftest import EXAMPLES, load_example_invoice
from ledgerquarry import cli
from ledgerquarry.engine import Context, evaluate
from ledgerquarry.extraction import invoice_from_extraction


@pytest.mark.parametrize(
    "name,decision,must_include",
    [
        ("01-clean-three-way-match.json", "AUTO_APPROVE", set()),
        ("02-overbilled-not-received.json", "BLOCK", {"PRICE_ABOVE_PO", "QUANTITY_NOT_RECEIVED"}),
        (
            "03-changed-bank-details.json",
            "BLOCK",
            {"BANK_DETAILS_CHANGED", "SENDER_DOMAIN_MISMATCH"},
        ),
        ("04-resent-duplicate.json", "BLOCK", {"NEAR_NUMBER_DUPLICATE"}),
    ],
)
def test_example_invoices(example_context, name, decision, must_include):
    inv = invoice_from_extraction(load_example_invoice(name))
    result = evaluate(inv, Context.from_dict(example_context))
    found = {f.code for f in result.findings}
    assert result.decision == decision
    assert must_include <= found
    if decision == "AUTO_APPROVE":
        assert result.match.status == "MATCHED"
        assert str(result.due_date) == "2027-01-02"
        assert result.gl.account == "5210 Office supplies"


def test_legacy_status_mapping(example_context):
    inv = invoice_from_extraction(load_example_invoice("03-changed-bank-details.json"))
    out = evaluate(inv, Context.from_dict(example_context)).to_dict()
    assert out["legacy_status"] == "REVIEW_REQUIRED"
    assert out["findings"][0]["severity"] == "BLOCK"  # most severe first


def test_works_without_context():
    inv = invoice_from_extraction(load_example_invoice("01-clean-three-way-match.json"))
    result = evaluate(inv)
    # the PO is referenced but unknown without context, so payment is held
    assert result.decision == "BLOCK"
    assert {f.code for f in result.findings} == {"PO_NOT_FOUND"}


def test_cli_evaluate_json_and_csv(capsys):
    folder = str(EXAMPLES / "invoices")
    code = cli.main(
        ["evaluate", folder, "--context", str(EXAMPLES / "context.json"), "--fail-on-block"]
    )
    rows = json.loads(capsys.readouterr().out)
    assert code == 1 and [r["decision"] for r in rows] == [
        "AUTO_APPROVE",
        "BLOCK",
        "BLOCK",
        "BLOCK",
    ]
    cli.main(["evaluate", folder, "--context", str(EXAMPLES / "context.json"), "--format", "csv"])
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0].startswith("file,invoice_number") and len(lines) == 5


def test_cli_payment_run(capsys):
    cli.main(
        [
            "payment-run",
            str(EXAMPLES / "payables.json"),
            "--cash",
            "9000",
            "--date",
            "2026-12-11",
            "--next-run",
            "2026-12-18",
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert [p["invoice_id"] for p in out["pay"]] == ["LIC-7781", "RCH-2026-1201", "DOS-2026-1187"]
    assert out["deferred"] == ["FAC-1203"]


def test_api(monkeypatch, example_context):
    fastapi = pytest.importorskip("fastapi")  # noqa: F841
    from fastapi.testclient import TestClient

    from ledgerquarry.api import app

    client = TestClient(app)
    assert client.get("/health").json()["status"] == "ok"
    body = {
        "invoice": load_example_invoice("03-changed-bank-details.json"),
        "context": example_context,
    }
    assert client.post("/v1/invoices/evaluate", json=body).json()["decision"] == "BLOCK"
    assert (
        client.post(
            "/v1/invoices/evaluate", json={"invoice": {}, "context": {"vendors": [{"bad": 1}]}}
        ).status_code
        == 422
    )

    monkeypatch.setenv("LEDGERQUARRY_API_TOKEN", "s3cret")
    assert client.post("/v1/invoices/evaluate", json=body).status_code == 401
    ok = client.post("/v1/invoices/evaluate", json=body, headers={"Authorization": "Bearer s3cret"})
    assert ok.status_code == 200

    pay = json.loads((EXAMPLES / "payables.json").read_text())
    run = client.post(
        "/v1/payment-runs",
        headers={"Authorization": "Bearer s3cret"},
        json={
            "payables": pay["payables"],
            "fx": pay["fx"],
            "cash_available": "9000",
            "run_date": "2026-12-11",
            "next_run_date": "2026-12-18",
        },
    ).json()
    assert run["cash_used"] == "7065.92"
