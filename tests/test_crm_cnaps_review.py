from flask import Flask

from crm_cnaps_tracking_api import register_crm_cnaps_tracking_api


def test_crm_review_uses_the_targeted_reader_and_resolves_homonyms(monkeypatch):
    monkeypatch.setenv("CRM_INTEGRATION_TOKEN", "test-token")
    app = Flask(__name__)
    row = {"last_name": "Martin", "first_name": "Lou", "cnaps_status": "TRANSMIS",
           "email": "lou@example.test", "review": {"status_history": [], "documents": []}}
    other = {**row, "email": "other@example.test", "cnaps_status": "REFUSÉ"}
    calls = []

    def targeted(last, first):
        calls.append((last, first))
        return [other, row], None

    def no_bulk_request():
        raise AssertionError("A candidate review must not use the reminders endpoint")

    register_crm_cnaps_tracking_api(app, fetch_tracking_requests=no_bulk_request, fetch_review_rows=targeted)
    path = "/api/integrations/crm/cnaps-tracking?nom=Martin&prenom=Lou&include=review"
    client = app.test_client()
    assert client.get(path).status_code == 401
    assert not calls
    headers = {"Authorization": "Bearer test-token"}
    assert client.get(path, headers=headers).status_code == 409
    headers["X-CRM-Contact-Email"] = "LOU@example.test"
    result = client.get(path, headers=headers)
    assert result.status_code == 200
    assert result.json["cnaps"]["cnaps_status"] == "TRANSMIS"
    assert result.json["cnaps"]["review"] == row["review"]
    assert "example.test" not in result.text
    assert calls == [("Martin", "Lou"), ("Martin", "Lou")]
