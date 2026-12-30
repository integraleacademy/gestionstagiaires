"""Exercise the same individual calendar builder used to render the PDF."""
import re
import pytest
from lxml import html

import app
from training_reminder_email import build_email


def calendar_rows(body):
    page = html.fromstring(body)
    rows = page.xpath("//h2[normalize-space(.)='Votre calendrier de formation']/following-sibling::table[1]//tr")
    assert not re.search(r"\bau centre\b(?! de formation)", page.text_content(), re.I)
    assert "Avant votre formation, pensez à lire votre convocation" in page.text_content()
    assert "Avant votre premier rendez-vous" not in body
    return [" ".join(" ".join(row.itertext()).split()) for row in rows]


@pytest.fixture
def person():
    return dict(id="T00", first_name="Élise", last_name="TEST", email="test@example.test")


@pytest.fixture
def aps():
    return dict(id="A01", training_type="APS", name="APS JANVIER 2027",
                date_start="2027-01-04", date_end="2027-02-08", exam_date="2027-02-09",
                aps_remote_start="2027-01-04", aps_remote_end="2027-01-13",
                aps_in_person_start="2027-01-14", aps_in_person_end="2027-02-08",
                convocation_time="09h15", exam_time="08h10")


def test_aps_meeting_is_in_person_even_when_the_first_period_is_remote(aps, person):
    subject, body, invitation = build_email(app, aps, person)
    page = html.fromstring(body)
    assert invitation is None and "APS" in subject and "Rappel" in subject
    assert page.xpath("//h1/text()") == ["Nous vous attendons dans quelques jours"]
    assert "Bonjour Élise" in body and "pièce jointe" in body
    assert "Réunion de démarrage au centre de formation" in body
    assert "Votre présence au centre de formation est obligatoire" in body
    rows = calendar_rows(body)
    assert len(rows) == 4
    assert rows[0] == "01 Réunion de démarrage Lundi 4 janvier 2027 à 09h15 En présentiel au centre de formation"
    assert rows[1].startswith("02 Formation à distance")
    assert rows[2].startswith("03 Au centre de formation")
    assert rows[3].startswith("04 Examen")
    assert "Lundi 4 janvier 2027 à 09h15" in body and "Puget-sur-Argens" in body
    assert "Du 4 au 13 janvier 2027" in body and "Du 14 janvier au 8 février 2027" in body
    assert "Le 9 février 2027" in body and "08h10" in body
    assert "Zoom" not in body and "reçu votre Convention" not in body
    assert app.training_convocations.PORTAL_URL in page.xpath("//a/@href")


def test_desp_paris_opens_on_zoom_and_shows_only_its_actual_site(person):
    session = dict(training_type="DIRIGEANT INITIAL", name="DESP Paris", crm_center="Paris",
                   date_start="2027-01-04", date_end="2027-02-18", exam_date="2027-02-19",
                   dirigeant_remote_start="2027-01-04", dirigeant_remote_end="2027-02-05",
                   dirigeant_in_person_start="2027-02-08", dirigeant_in_person_end="2027-02-18")
    _, body, _ = build_email(app, session, person)
    assert "Réunion de démarrage sur Zoom" in body
    rows = calendar_rows(body)
    assert len(rows) == 4
    assert rows[0] == "01 Réunion de démarrage Lundi 4 janvier 2027 à 09h00 En visioconférence sur Zoom"
    assert rows[1].startswith("02 Formation à distance")
    assert "Lundi 4 janvier 2027 à 09h00" in body
    assert "Du 4 janvier au 5 février 2027" in body and "Du 8 au 18 février 2027" in body
    assert "Le 19 février 2027" in body
    assert "34 rue Poissonnière" in body and "Puget" not in body and "Rivoli" not in body


def test_desp_puget_uses_the_modality_and_time_on_the_invitation(person):
    session = dict(training_type="DESP", name="DESP Puget", crm_center="Puget-sur-Argens",
                   date_start="2027-01-04", date_end="2027-02-18", exam_date="2027-02-19",
                   convocation_time="10h15")
    _, body, _ = build_email(app, session, person)
    rows = calendar_rows(body)
    assert rows[0] == "01 Réunion de démarrage Lundi 4 janvier 2027 à 10h15 En visioconférence sur Zoom"
    assert sum("Réunion de démarrage" in line for line in rows) == 1
    assert "Réunion de démarrage sur Zoom" in body
    assert "Puget" in body.split("Lieu du présentiel")[1]
    assert "Votre présence au centre de formation" not in body


def test_generic_hour_and_venue_are_never_assumed(person):
    session = dict(training_type="Formation <A>", name="Initiation",
                   date_start="2027-01-04", date_end="2027-01-05")
    _, body, _ = build_email(app, session, {**person, "first_name":"Élise <img src=x>"})
    assert "Élise &lt;img" in body and "Formation &lt;A&gt;" in body
    assert "Du 4 au 5 janvier 2027" in body
    assert "08h30" not in body and "Puget" not in body and "Examen" not in body
    assert "Réunion de démarrage" not in body


def test_vtc_uses_the_personal_slot_and_has_a_working_reply_action(monkeypatch, person):
    monkeypatch.setattr(app, "_public_base_url", lambda: "https://school.example")
    session = dict(id="V01", training_type="VTC", name="Chauffeur VTC", trainees=[person],
                   date_start="2027-01-04", date_end="2027-01-25", practice_training_date="2027-02-16",
                   exam_practice_date="2027-02-25",
                   vtc_practice_groups={"slots":[{"date":"2027-02-16","start":"08:30","end":"12:00"},
                                                 {"date":"2027-02-17","start":"13:30","end":"17:00"}],
                                        "members":{"T00":2}})
    _, body, invitation = build_email(app, session, person)
    assert invitation and "Groupe 2" in body and "17 février 2027" in body and "13h30" in body
    assert "25 février" not in body and "attestation de prêt" in body
    assert "https://school.example/presence-vtc?cle=" in body
    assert "/presence-vtc" not in app.vtc_presence.history_html(body)
    assert app.vtc_presence.INVITATION not in person


def test_afc_uses_personal_start_and_both_exam_dates(person):
    session = dict(training_type="APS", name="AFC APS", afc_enabled=True,
                   date_start="2027-01-04", date_end="2027-02-26",
                   exam_date="2027-02-09", ssiap_exam_date="2027-03-01")
    _, body, _ = build_email(app, session, {**person, "training_date_start":"2027-01-06"})
    assert "Mercredi 6 janvier 2027" in body and "4 janvier" not in body
    assert calendar_rows(body)[0].startswith("01 Accueil au centre de formation Le 6 janvier 2027")
    assert "Réunion de démarrage" not in body
    assert "Examen APS" in body and "Le 9 février 2027" in body
    assert "Examen SSIAP 1" in body and "Le 1er mars 2027" in body


def test_ssiap_recycling_does_not_show_initial_training_or_exam(person):
    session = dict(training_type="SSIAP 1", name="SSIAP 1", date_start="2027-02-15",
                   date_end="2027-02-26", exam_date="2027-03-01",
                   ssiap_pathways={"recyclage_dates":["2027-02-24", "2027-02-26"]})
    _, body, _ = build_email(app, session, {**person, "ssiap_pathway":"recyclage"})
    assert "Recyclage SSIAP 1" in body
    assert "Les 24 et 26 février 2027" in body and "15 février" not in body
    assert "1er mars" not in body and "Examen" not in body
    assert "Réunion de démarrage" not in body


def test_individual_aps_access_does_not_create_a_group_meeting(aps, person):
    _, body, _ = build_email(app, {**aps, "individual_aps_access": True}, person)
    assert "Réunion de démarrage" not in body and "présence au centre" not in body
