"""One recorded sale per stable registration and valuation, including recaps."""
from copy import deepcopy
from datetime import date
import pytest
import app


@pytest.fixture
def sample(monkeypatch):
    day = date(2027, 1, 4)
    monkeypatch.setattr(app, "_sales_today", lambda: day)
    monkeypatch.setattr(app, "fetch_cnapsv3_tracking_requests", lambda *a, **k: ([], None))
    s = dict(id="S1", training_type="APS", date_start=day.isoformat(),
             trainees=[dict(id="T", first_name="Test", created_at=day.isoformat(), training_price=1700)])
    with app.app.test_request_context("/admin/suivi-ventes"):
        yield {"sessions": [s]}, s, day


@pytest.mark.parametrize("case", ["seat", "session", "both"])
def test_repeat_cannot_double_revenue_across_reports(sample, case):
    data, s, day = sample
    if case != "session":
        s["trainees"].append(deepcopy(s["trainees"][0]))
    if case != "seat":
        data["sessions"].append(deepcopy(s))
    before = deepcopy(data)
    metrics = app._build_sales_tracking_metrics(data, day.year, today=day)
    for period in ("annual", "current_month", "week", "today"):
        assert metrics[period + "_revenue"] == 1700
    assert metrics["sales_count"] == app._sales_today_count(data) == 1
    assert metrics["repeated_sales"] == (3 if case == "both" else 1)
    assert metrics["conflicting_sales"] == 0
    assert data == before
    report = app.build_daily_recap_data(data, day)
    assert report["sales"]["revenue"] == report["month_kpi"]["revenue"] == 1700
    assert report["sales"]["count"] == 1


@pytest.mark.parametrize("case", ["different_session", "different_person", "missing_id", "other_partner"])
def test_legitimate_similar_enrolments_remain_separate(sample, case):
    data, s, day = sample
    other = deepcopy(s)
    data["sessions"].append(other)
    if case == "different_session":
        other["id"] = "S2"
    elif case == "different_person":
        other["trainees"][0]["id"] = "T2"
    elif case == "missing_id":
        for session in data["sessions"]:
            session["trainees"][0].pop("id")
    else:
        other["partner_id"] = "second"
    metrics = app._build_sales_tracking_metrics(data, day.year, today=day)
    assert metrics["annual_revenue"] == 3400
    assert metrics["sales_count"] == app._sales_today_count(data) == 2


def test_conflicting_prices_require_review_not_arbitrary_choice(sample):
    data, s, day = sample
    s["trainees"].append(dict(s["trainees"][0], training_price=1400))
    metrics = app._build_sales_tracking_metrics(data, day.year, today=day)
    assert metrics["conflicting_sales"] == 1 and metrics["repeated_sales"] == 0
    assert metrics["annual_revenue"] == 3100
