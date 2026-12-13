"""Preparing a future course must never open the signed PDF."""
from datetime import datetime, timedelta
from io import BytesIO
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from pypdf import PdfReader
import pytest
import app


@pytest.fixture
def prepare(monkeypatch):
    today = datetime.now(ZoneInfo("Europe/Paris")).date()
    person = dict(id="P1", first_name="Exemple", last_name="Test")
    training = dict(id="S1", training_type="APS", trainees=[person],
                    date_start=(today + timedelta(days=1)).isoformat(),
                    date_end=(today + timedelta(days=30)).isoformat())
    monkeypatch.setattr(app, "load_data", lambda **kw: {"sessions": [training]})
    monkeypatch.setattr(app, "save_data", Mock(side_effect=AssertionError("no mutation")))
    builder = Mock(return_value=BytesIO(b"existing-pdf-path"))
    monkeypatch.setattr(app, "_build_certificate_realization_pdf", builder)
    c = app.app.test_client()
    with c.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role="admin")
    return c, "/admin/sessions/S1/stagiaires/P1/certificat-realisation", training, person, builder, today


@pytest.mark.parametrize("company", [None, "", "Entreprise & Exemple"])
def test_future_course_never_reads_the_signed_template(prepare, company):
    c, url, training, person, builder, today = prepare
    if company is None:
        person["company_name"] = "Entreprise Test"
        response = c.get(url)
    else:
        response = c.post(url, data={"company_name": company})
        assert "company_name" not in person
    assert response.status_code == 200 and response.mimetype == "application/pdf"
    builder.assert_not_called()
    assert "brouillon-" in response.headers["Content-Disposition"]
    reader = PdfReader(BytesIO(response.data))
    assert len(reader.pages) == 1
    page = reader.pages[0]
    assert not list(page.images)
    text = page.extract_text()
    assert "BROUILLON" in text and "Exemple TEST" in text
    assert "175 heures" in text and "ne vaut pas certificat" in text
    assert app.CERTIFICATE_REALIZATION_SIGNATORY not in text
    if company:
        assert company in text
    if company == "":
        assert "Entreprise" not in text


@pytest.mark.parametrize("offset", [0, -30])
def test_actual_personal_start_date_takes_precedence(prepare, offset):
    c, url, training, person, builder, today = prepare
    person["actual_training_start_date"] = (today + timedelta(days=offset)).isoformat()
    response = c.post(url)
    assert response.status_code == 200 and response.data == b"existing-pdf-path"
    builder.assert_called_once()


def test_reversed_dates_do_not_generate_certificate(prepare):
    c, url, training, person, builder, today = prepare
    training.update(date_start=today.isoformat(), date_end=(today - timedelta(days=1)).isoformat())
    response = c.post(url)
    assert response.status_code == 400
    builder.assert_not_called()
