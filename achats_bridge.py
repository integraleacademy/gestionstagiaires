"""Signed service endpoint. No user session, account selector or configurable URL."""
import hashlib
import hmac
import json
import os
import re
import time

from flask import jsonify, request
from achats_qonto import MAX_PDF, perform

_MAX_BODY = ((MAX_PDF + 2) // 3) * 4 + 4096


def _execute(host):
    key = os.getenv("ACHATS_BRIDGE_KEY", "").strip()
    stamp = request.headers.get("X-Achats-Time", "")
    signature = request.headers.get("X-Achats-Signature", "")
    if (len(key) < 32 or not re.fullmatch(r"[0-9]{10}", stamp)
            or abs(int(time.time()) - int(stamp)) > 90
            or not re.fullmatch(r"[a-f0-9]{64}", signature)
            or not (request.is_secure or request.headers.get("X-Forwarded-Proto") == "https")):
        return {"error": "forbidden"}, 403
    if request.mimetype != "application/json" or not 0 < (request.content_length or 0) <= _MAX_BODY:
        return {"error": "invalid_body"}, 400
    raw = request.get_data(cache=False)
    signed = hmac.new(key.encode(), stamp.encode("ascii") + b"." + raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signed, signature):
        return {"error": "forbidden"}, 403
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        return {"error": "invalid_json"}, 400
    return perform(payload, host._qonto_login(), host._qonto_secret_key(), "840899884", host.PERSIST_DIR)


def register(host):
    @host.app.post("/api/internal/achats")
    def internal_achats():
        result, status = _execute(host)
        return jsonify(result), status, {"Cache-Control": "no-store"}
