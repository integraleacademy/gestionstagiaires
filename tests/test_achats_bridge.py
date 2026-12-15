"""Offline regression tests. No live organization, credentials or uploads."""
import base64
import hashlib
import hmac
import io
import json
import os
import secrets
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from flask import Flask
from pypdf import PdfWriter

import achats_bridge
import achats_qonto as q

SIREN = "840899884"
PATH = "/api/internal/achats"


def reply(data=None, code=200):
    response = Mock(status_code=code)
    response.json.return_value = data
    return response


def entry():
    return dict(id=str(uuid.uuid4()), bank_account_id="a", amount_cents=710,
                settled_at=datetime.now(q.PARIS).isoformat(), side="debit",
                status="completed", attachment_ids=[], attachment_required=True,
                label="Fournisseur", currency="EUR", note="privée")


def document():
    stream = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=400, height=800)
    writer.write(stream)
    return base64.b64encode(stream.getvalue()).decode()


class BridgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = tmp.name
        key = self.key = secrets.token_hex(32)
        env = patch.dict(os.environ, {"ACHATS_BRIDGE_KEY": key})
        env.start()
        self.addCleanup(env.stop)
        host = SimpleNamespace(app=Flask(__name__), PERSIST_DIR=tmp.name,
                               _qonto_login=lambda: "test", _qonto_secret_key=lambda: "fake")
        achats_bridge.register(host)
        self.client = host.app.test_client()
        patch_session = patch.object(q.requests, "Session")
        self.api = patch_session.start().return_value.__enter__.return_value
        self.addCleanup(patch_session.stop)
        self.tx = entry()
        self.org = dict(legal_name="École", legal_number=SIREN + "00026",
                        bank_accounts=[{"id": "a", "status": "active"},
                                       {"id": "z", "status": "closed"}])
        self.dto = dict(action="attach", id=self.tx["id"], cents=710,
                        day=self.tx["settled_at"][:10], pdf=document())
        self.api.get.side_effect = self.get
        self.api.post.return_value = reply()

    def get(self, url, **kwargs):
        self.assertFalse(kwargs["allow_redirects"])
        if url == q.BASE + "/organization":
            return reply({"organization": self.org})
        if url == q.BASE + "/transactions":
            return reply({"transactions": [self.tx], "meta": {"next_page": None}})
        self.assertEqual(url, q.BASE + "/transactions/" + self.tx["id"])
        return reply({"transaction": self.tx})

    def call(self, body, age=0, tls=True, signed=True):
        raw = json.dumps(body).encode()
        stamp = str(int(time.time()) - age)
        signed_data = stamp.encode() + b"." + raw
        sig = hmac.new(self.key.encode(), signed_data, hashlib.sha256).hexdigest()
        return self.client.post(PATH, data=raw, content_type="application/json",
                                headers={"X-Achats-Time": stamp,
                                         "X-Achats-Signature": sig if signed else "0" * 64},
                                base_url=("https" if tls else "http") + "://example.invalid")

    def test_authentication(self):
        for options in ({"age": 120}, {"age": -120}, {"tls": False}, {"signed": False}):
            self.assertEqual(403, self.call(self.dto, **options).status_code)
        with patch.dict(os.environ, {"ACHATS_BRIDGE_KEY": ""}):
            self.assertEqual(403, self.call(self.dto).status_code)
        self.assertEqual(400, self.call({"action": "transfer"}).status_code)
        self.assertEqual(400, self.call({"action": "list", "page": 101}).status_code)
        self.api.get.assert_not_called()
        self.api.post.assert_not_called()

    def test_organization(self):
        self.org["legal_number"] = "123456789"
        self.assertEqual("organization_mismatch", self.call(self.dto).json["error"])
        self.assertEqual(1, self.api.get.call_count)
        self.api.post.assert_not_called()

    def test_list_accounts_paging_and_privacy(self):
        self.org["bank_accounts"].append({"id": "b", "status": "active"})
        self.api.get.side_effect = [
            reply({"organization": self.org}),
            reply({"transactions": [self.tx, dict(entry(), side="credit"),
                                     dict(entry(), status="reversed"),
                                     dict(entry(), settled_at=(datetime.now(q.PARIS) - timedelta(days=93)).isoformat())],
                   "meta": {"current_page": 2, "next_page": None}}),
            reply({"transactions": [dict(entry(), bank_account_id="b", attachment_ids=["doc"]),
                                     dict(entry(), bank_account_id="b", attachment_required=False)],
                   "meta": {"current_page": 2, "next_page": 3}}),
        ]
        res = self.call(dict(action="list", page=2))
        self.assertEqual(200, res.status_code)
        self.assertEqual("no-store", res.headers["Cache-Control"])
        self.assertEqual(SIREN, res.json["registration"])
        self.assertTrue(res.json["more"])
        a, b, c = res.json["transactions"]
        self.assertEqual(710, a["cents"])
        self.assertNotIn("note", a)
        self.assertNotIn("bank_account_id", a)
        self.assertTrue(b["attached"])
        self.assertTrue(c["excluded"])
        for request, account in zip(self.api.get.call_args_list[1:], ["a", "b"]):
            params = request.kwargs["params"]
            self.assertEqual(account, params["bank_account_id"])
            self.assertEqual(2, params["page"])
            self.assertEqual("debit", params["side"])
            self.assertEqual("completed", params["status[]"])
        self.api.post.assert_not_called()

    def test_mutated_or_ineligible_transaction(self):
        original = self.tx
        for changes in ({"amount_cents": 711}, {"currency": "USD"}, {"side": "credit"},
                        {"attachment_ids": ["proof"]}, {"attachments": [{"id": "proof"}]},
                        {"status": "pending"}, {"attachment_lost": True},
                        {"attachment_required": False}, {"bank_account_id": "z"},
                        {"settled_at": (datetime.now(q.PARIS) - timedelta(days=2)).isoformat()}):
            self.tx = dict(original, **changes)
            self.assertEqual(409, self.call(self.dto).status_code, changes)
        self.api.post.assert_not_called()

    def test_invalid_pdf(self):
        for value in ("hello", base64.b64encode(b"%PDF-1.6\nxyz%%EOF").decode()):
            self.assertEqual(400, self.call(dict(self.dto, pdf=value)).status_code)
        self.api.post.assert_not_called()

    def test_upload_and_duplicates(self):
        self.assertEqual({"ok": True}, self.call(self.dto).json)
        post = self.api.post.call_args
        self.assertEqual(q.BASE + "/transactions/" + self.tx["id"] + "/attachments", post.args[0])
        self.assertEqual("application/pdf", post.kwargs["files"]["file"][2])
        self.assertFalse(post.kwargs["allow_redirects"])
        self.assertTrue(uuid.UUID(post.kwargs["headers"]["X-Qonto-Idempotency-Key"]))
        self.assertEqual("already_submitted", self.call(self.dto).json["error"])
        self.tx["id"] = str(uuid.uuid4())
        self.assertEqual("already_submitted", self.call(dict(self.dto, id=self.tx["id"])).json["error"])
        self.api.post.assert_called_once()

    def test_timeout_never_replayed(self):
        self.api.post.side_effect = requests.Timeout("private detail")
        self.assertEqual({"error": "upload_uncertain"}, self.call(self.dto).json)
        self.assertEqual("already_submitted", self.call(self.dto).json["error"])
        self.api.post.assert_called_once()

    def test_refused_then_authorized(self):
        self.api.post.side_effect = [reply(code=403), reply()]
        self.assertEqual("qonto_access", self.call(self.dto).json["error"])
        self.assertEqual({"ok": True}, self.call(self.dto).json)

    def test_detail_without_account_id(self):
        del self.tx["bank_account_id"]
        self.assertEqual({"ok": True}, self.call(self.dto).json)
        self.assertEqual(3, self.api.get.call_count)
        self.assertIn("settled_at_to", self.api.get.call_args.kwargs["params"])


if __name__ == "__main__":
    unittest.main()
