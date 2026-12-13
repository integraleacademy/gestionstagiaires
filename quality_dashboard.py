"""Internal quality monitor. No database writes or communications to learners."""
from collections import Counter
import json
import logging
import os
import threading
import time
from datetime import timedelta
from flask import abort, jsonify, render_template, session

import quality_controls as controls
import quality_sources as sources
import quality_sepa


def allowed(host):
    return bool(session.get("admin_logged_in") and session.get("admin_role") in ("admin", "super_admin")
                and not session.get("assist_partner_id") and not host._is_partner_data_scope_session()
                and host._current_partner_id() in ("", host.INTEGRALE_PARTNER_ID)
                and host._financing_partner_module_enabled() and host.partner_has_module("billing"))


def business_day(now):
    # Local time, including the two changes of European daylight saving time.
    return (now - timedelta(hours=6, minutes=30)).date()


def counters(report):
    """Aggregates only, for the operations log. Never log any source or error payload."""
    rows = report["rows"]
    summary = {**report["stats"], "qonto": report["bank"], "chorus": report["chorus"],
               "invoices_read": report["bank_size"], "chorus_read": report["chorus_size"],
               "priority": sum(r["priority"] == 1 for r in rows),
               "sepa": report.get("sepa"), "explained": len(report.get("explained", [])),
               "levels": dict(Counter(r["priority"] for r in rows)),
               "categories": dict(Counter(r["domain"] for r in rows))}
    for kind in ("activity", "calendar", "excluded", "unknown"):
        items = [r for r in rows if r["kind"] == kind]
        summary[kind] = len(items)
        # No individual amounts or references in production logs.
        if kind in ("activity", "calendar") and len(items) >= 5:
            summary[kind + "_cents"] = sum(r["amount"] for r in items)
    return summary


def build(host, stop, bank, sepa=None, bank_at=None):
    data = sources.read_snapshot(host)
    now = sources.clock()
    report = controls.analyze(host, data, now, bank, sources.chorus_snapshot(host.PERSIST_DIR),
                              sources.backup_age(host, now), sepa=sepa, bank_at=bank_at)
    return report


class Monitor:
    """One reader in the existing one-worker service. Publish only complete snapshots."""
    def __init__(self, host):
        self.host = host
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = threading.Thread(target=self.loop, name="quality-daily", daemon=True)
        self.report = None
        self.bank = ({}, "en attente")
        self.sepa = (None, "en attente")
        self.bank_at = None
        self.full_try = None
        self.last_day = None
        self.last_try = None
        self.failed = False
        self.busy = False
        self.attempts = 0

    def stale(self):
        return self.failed or self.last_day != business_day(sources.clock()) or not self.thread.is_alive()

    def scan(self, full):
        self.busy = True
        self.last_try = time.monotonic()
        try:
            if full:
                self.full_try = self.last_try
                at = sources.clock()
                invoices = sources.qonto_snapshot(self.host, self.stop)
                if self.stop.is_set():
                    return
                debits = quality_sepa.snapshot(self.host, sources.read_snapshot(self.host), self.stop)
                self.bank, self.sepa, self.bank_at = invoices, debits, at
            if self.stop.is_set():
                return
            report = build(self.host, self.stop, self.bank, self.sepa, self.bank_at)
            report["bank_at"] = self.bank_at.isoformat(timespec="seconds") if self.bank_at else None
            report["priority"] = sum(r["priority"] == 1 for r in report["rows"])
            self.report = report
            if full:
                self.last_day = business_day(sources.clock())
                retry = self.bank[1] in ("indisponible", "partiel") or self.sepa[1] in ("session expirée", "lecture incomplète")
                self.attempts = self.attempts + 1 if retry else 0
            self.failed = False
            logging.getLogger("gunicorn.error").info("QUALITY_SUMMARY %s", json.dumps(counters(report), ensure_ascii=False))
        except Exception as exc:
            self.failed = True
            self.host.app.logger.error("QUALITY_FAILED %s", type(exc).__name__)
        finally:
            self.busy = False

    def refresh_local(self):
        # A dashboard visit only rechecks the local snapshot; it never calls Qonto.
        if not self.busy and self.report and time.monotonic() - self.last_try >= 60:
            self.wake.set()

    def loop(self):
        if self.stop.wait(18):
            return
        while not self.stop.is_set():
            now = sources.clock()
            elapsed = time.monotonic() - self.last_try if self.last_try is not None else float("inf")
            if self.last_day != business_day(now):
                self.attempts = 0
                if not self.failed or elapsed >= 300:
                    self.scan(True)
            elif self.failed and elapsed >= 300:
                self.scan(True)
            elif 0 < self.attempts < 3 and time.monotonic() - self.full_try >= 900:
                self.scan(True)
            elif self.wake.is_set() and elapsed >= 60:
                self.scan(False)
            self.wake.clear()
            self.wake.wait(30)


def start_worker(host):
    # The same image also runs unrelated services and test instances.
    if os.environ.get("RENDER_SERVICE_ID") != "srv-d5oss66id0rc73avvne0":
        return
    if "quality_monitor" not in host.app.extensions:
        monitor = Monitor(host)
        host.app.extensions["quality_monitor"] = dict(monitor=monitor, thread=monitor.thread,
                                                      stop=monitor.stop, wake=monitor.wake)
        monitor.thread.start()


def register(host):
    app = host.app

    def monitor():
        return app.extensions.get("quality_monitor", {}).get("monitor")

    def badge():
        state = monitor()
        if not state or not allowed(host):
            return ""
        if state.stale():
            return "!" if state.report or state.failed else ""
        return state.report.get("priority") or ""

    app.jinja_env.globals.update(quality_visible=lambda: allowed(host), quality_badge=badge)

    @app.get("/admin/controle-qualite")
    @host.admin_login_required
    def admin_quality():
        if not allowed(host):
            abort(403)
        state = monitor()
        if state:
            state.refresh_local()
        return render_template("admin_quality.html")

    @app.get("/api/admin/controle-qualite")
    @host.admin_login_required
    def api_admin_quality():
        if not allowed(host):
            abort(403)
        state = monitor()
        if not state or not state.thread.is_alive():
            return jsonify(ok=False, status="stopped"), 503
        if not state.report:
            if state.failed:
                return jsonify(ok=False, status="error"), 503
            return jsonify(ok=False, status="pending"), 202
        return jsonify(ok=True, stale=state.stale(), busy=state.busy or state.wake.is_set(),
                       report=state.report)
