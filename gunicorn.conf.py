"""Gunicorn settings for Render and local container runs."""

import os

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1
worker_class = "gthread"
threads = 4
timeout = 300
graceful_timeout = 30
# Render may reuse an idle upstream HTTP/1.1 connection for up to 75 seconds.
# Let the proxy close it first on the trainee service.
default_keepalive = 90 if os.environ.get("RENDER_SERVICE_ID") == "srv-d5oss66id0rc73avvne0" else 2
keepalive = int(os.environ.get("GUNICORN_KEEPALIVE") or default_keepalive)

accesslog = "-"
# Expose actual application request time for subsequent performance checks.
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s" duration_us=%(D)s'
if os.environ.get("RENDER_SERVICE_ID") in {"srv-d5oss66id0rc73avvne0", "srv-d928tc19rddc7388qie0"}:
    # OAuth callbacks carry short-lived authorization codes in their query.
    # Log only the path on the EDOF service; omit referrers as well.
    access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(b)s "-" "%(a)s" duration_us=%(D)s'
if os.environ.get("RENDER_SERVICE_ID") == "srv-d5oss66id0rc73avvne0":
    # Render sends the same ID to the browser and to Gunicorn.
    access_log_format += ' rndr_id=%({rndr-id}i)s'
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOG_LEVEL", "info")
capture_output = True

# Do not periodically recycle the only worker. Keep a single process because
# the application persists state in a shared data.json file, and use threads so
# liveness probes are not starved by a long synchronous job.
max_requests = 0
max_requests_jitter = 0


def post_worker_init(worker):
    # Start after the fork, including after a deploy/restart without any visit.
    import app as legacy_app
    import session_catalogue
    session_catalogue.start_worker(legacy_app)
    from vtc_elearning_activation import start_worker
    start_worker(legacy_app)
    import room_rental
    room_rental.retry_worker(legacy_app)
    import parcours_alternance
    parcours_alternance.start_worker(legacy_app)
    import exam_retakes
    exam_retakes.start_worker(legacy_app)
    legacy_app.afc_training_mail.start_worker(legacy_app)
    legacy_app.qonto_webhook_inbox.start_worker(legacy_app)
    legacy_app.convocation_jobs.start_worker(legacy_app)
    import quality_dashboard
    quality_dashboard.start_worker(legacy_app)
    import chorus_sync
    chorus_sync.start_worker(legacy_app)


def worker_exit(server, worker):
    import app as legacy_app
    for name in ("chorus_portal_worker", "quality_monitor", "session_catalogue_worker", "campus_directory", "qonto_webhook_worker", "vtc_elearning_worker", "parcours_alternance_worker", "room_rental_worker", "exam_retakes_worker", "afc_training_mail_worker", "convocation_jobs"):
        state = legacy_app.app.extensions.get(name)
        if state:
            state["stop"].set()
            if state.get("wake"):
                state["wake"].set()
            state["thread"].join(timeout=15)
