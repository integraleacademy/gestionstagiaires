from datetime import date, datetime
import secrets
from types import SimpleNamespace

from flask import Flask
import msgspec

import finance_overview as finance


def environment():
    host = SimpleNamespace(
        app=Flask(__name__), BILLING_START_DATE=date(2026, 6, 1),
        _session_get=lambda row, key: row.get(key),
        _registered_trainees=lambda row: [p for p in row["trainees"] if not p.get("cancelled")],
        _normalize_billing_invoice_status=lambda status: status,
    )
    catalogue = SimpleNamespace(STATE="catalogue", own=lambda _, row: not row.get("partner_id"),
                                local_identity=lambda _, row: {"slug": "aps", "centre": "puget"})
    return host, catalogue


def test_scope_parts_and_credits():
    host, catalogue = environment()
    training = {"id": "ia", "trainees": [{"name": "Private Name"}, {"cancelled": True}],
                "date_start": "2026-10-10", "date_end": "2026-11-03"}
    invoice = {"sessionId": "ia", "amountTTC": "1650.00", "invoiceStatus": "sent", "qontoInvoiceNumber": "F-1",
               "invoiceGeneratedAt": "2026-10-14", "invoicePartCents": 125400}
    lines = [invoice, invoice, dict(invoice, qontoInvoiceNumber="F-2", invoicePartCents=39600),
             dict(invoice, qontoInvoiceNumber="F-3", sessionId="external"),
             dict(invoice, qontoInvoiceNumber="F-4", invoiceStatus="draft"),
             dict(invoice, qontoInvoiceNumber="F-5", invoiceStatus="cancelled"),
             dict(invoice, qontoInvoiceNumber="F-6", qontoCreditNoteId="A1")]
    data = {"sessions": [training, dict(training, id="external", partner_id="other")], "billing_lines": lines}
    source = msgspec.json.decode(msgspec.json.encode(data), type=finance.Source)
    result = finance.project(host, catalogue, source, datetime(2026, 12, 12, tzinfo=finance.PARIS))
    assert len(result["sessions"]) == 1
    assert result["sessions"][0]["count"] == 1
    assert [r["ref"] for r in result["invoices"]] == ["F-1", "F-2"]
    assert sum(r["amount"] for r in result["invoices"]) == 165000
    assert result["excluded"] == 2
    assert "Private Name" not in str(result)


def test_authenticated_local_read(monkeypatch, tmp_path):
    host, catalogue = environment()
    host.DATA_FILE = tmp_path / "fake.json"
    initial = b'{"sessions":[],"billing_lines":[]}'
    host.DATA_FILE.write_bytes(initial)
    finance.register(host, catalogue)
    client = host.app.test_client()
    key = secrets.token_hex(32)
    monkeypatch.delenv("FINANCE_BILLING_READ_KEY", raising=False)
    assert client.get(finance.PATH).status_code == 403
    monkeypatch.setenv("FINANCE_BILLING_READ_KEY", key)
    assert client.get(finance.PATH).status_code == 403
    assert client.post(finance.PATH).status_code == 405
    response = client.get(finance.PATH, headers={"Authorization": "Bearer " + key})
    assert response.status_code == 200 and response.cache_control.no_store
    assert response.get_json()["invoices"] == []
    assert host.DATA_FILE.read_bytes() == initial
