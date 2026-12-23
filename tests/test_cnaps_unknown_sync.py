"""Non-regression tests for safe CNAPSV3 -> Gestion Stagiaires reconciliation."""
import copy

import cnaps_unknown_sync as sync


CANDIDATE = {
    "nom": "LE GLEUT", "prenom": "Adrien", "email": "adrien@example.test",
    "date_naissance": "16/08/1995", "formation": "A3P", "session_date": "2027-03-23",
}
REMOTE = {
    "nom": "LE GLEUT", "prenom": "Adrien", "email": "adrien@example.test",
    "date_naissance": "1995-08-16", "statut_cnaps": "TRANSMIS",
    "formation": "A3P", "session_date": "2027-03-23",
}


class FakeLegacy:
    def __init__(self, cnaps="INCONNU"):
        self.state = {"sessions": [{"id": "S1", "trainees": [
            {"id": "T1", "cnaps": cnaps, "email": CANDIDATE["email"],
             "first_name": CANDIDATE["prenom"], "last_name": CANDIDATE["nom"]},
        ]}]}
        self.saves = 0

    def load_data(self):
        return copy.deepcopy(self.state)

    def save_data(self, data):
        self.state = copy.deepcopy(data)
        self.saves += 1

    def _registered_trainees(self, session):
        return session["trainees"]

    def record_cnaps_status_change(self, trainee, new_status):
        trainee.setdefault("cnaps_history", []).append({"status": new_status})

    def update_data(self, mutator):
        current = self.load_data()
        updated = mutator(current)
        self.save_data(current)
        return updated

    def _collect_cnaps_unknown_trainees(self, data):
        trainee = data["sessions"][0]["trainees"][0]
        if trainee["cnaps"] != "INCONNU":
            return []
        return [{"session_id": "S1", "trainee_id": "T1",
                 "last_name": CANDIDATE["nom"], "first_name": CANDIDATE["prenom"],
                 "email": CANDIDATE["email"], "birth_date": CANDIDATE["date_naissance"],
                 "training_type": "A3P", "date_start": "2027-03-23"}]


def test_transmitted_status_updates_only_cnaps_field():
    legacy = FakeLegacy()
    before = copy.deepcopy(legacy.state["sessions"][0]["trainees"][0])
    result = sync.sync_unknown_statuses(legacy, fetcher=lambda person: [REMOTE])
    assert result["updated"] == 1 and result["errors"] == 0
    after = legacy.state["sessions"][0]["trainees"][0]
    assert after == {**before, "cnaps": "TRANSMIS", "cnaps_history": [{"status": "TRANSMIS"}]}
    assert legacy.saves == 1


def test_no_changes_for_conflicting_birthdate_even_if_email_matches():
    different = {**REMOTE, "date_naissance": "1995-08-17"}
    legacy = FakeLegacy()
    assert sync.sync_unknown_statuses(legacy, fetcher=lambda _: [different])["updated"] == 0
    assert legacy.saves == 0


def test_no_match_if_name_only_without_birth_or_email_confirmation():
    legacy = FakeLegacy()
    bare = {"nom": "LE GLEUT", "prenom": "Adrien", "statut_cnaps": "TRANSMIS"}
    assert sync.sync_unknown_statuses(legacy, fetcher=lambda _: [bare])["updated"] == 0
    assert legacy.saves == 0


def test_email_can_confirm_when_source_has_no_birthdate():
    legacy = FakeLegacy()
    no_birth = {**REMOTE, "date_naissance": "", "statut_cnaps": "ACCEPTÉ"}
    assert sync.sync_unknown_statuses(legacy, fetcher=lambda _: [no_birth])["updated"] == 1
    assert legacy.state["sessions"][0]["trainees"][0]["cnaps"] == "ACCEPTÉ"


def test_ambiguous_multiple_sessions_dont_invent_a_status():
    legacy = FakeLegacy()
    conflicts = [{**REMOTE, "statut_cnaps": "TRANSMIS", "session_date": ""},
                 {**REMOTE, "statut_cnaps": "REFUSÉ", "session_date": ""}]
    assert sync.sync_unknown_statuses(legacy, fetcher=lambda _: conflicts)["updated"] == 0
    assert legacy.saves == 0


def test_multiple_requests_select_exact_session():
    legacy = FakeLegacy()
    remote = [{**REMOTE, "statut_cnaps": "REFUSÉ", "session_date": "2026-02-01"},
              {**REMOTE, "statut_cnaps": "TRANSMIS", "session_date": "2027-03-23"}]
    assert sync.sync_unknown_statuses(legacy, fetcher=lambda _: remote)["updated"] == 1
    assert legacy.state["sessions"][0]["trainees"][0]["cnaps"] == "TRANSMIS"


def test_api_error_keeps_unknown_and_doesnt_save():
    legacy = FakeLegacy()
    def failed(_):
        raise TimeoutError("Remote unavailable")
    result = sync.sync_unknown_statuses(legacy, fetcher=failed)
    assert result["errors"] == 1 and result["updated"] == 0
    assert legacy.saves == 0


def test_manually_updated_local_status_is_preserved():
    legacy = FakeLegacy()
    def update_during_request(_):
        legacy.state["sessions"][0]["trainees"][0]["cnaps"] = "ACCEPTÉ"
        return [REMOTE]
    result = sync.sync_unknown_statuses(legacy, fetcher=update_during_request)
    assert result["updated"] == 0
    assert legacy.state["sessions"][0]["trainees"][0]["cnaps"] == "ACCEPTÉ"
    assert legacy.saves == 1


def test_already_known_status_requires_no_network_call():
    legacy = FakeLegacy("ACCEPTÉ")
    def never_called(_):
        raise AssertionError("should not fetch")
    result = sync.sync_unknown_statuses(legacy, fetcher=never_called)
    assert result["checked"] == 0 and result["updated"] == 0
    assert legacy.saves == 0


def test_not_overriding_unknown_with_unrecognized_status():
    legacy = FakeLegacy()
    assert sync.sync_unknown_statuses(legacy, fetcher=lambda _: [{**REMOTE, "statut_cnaps": "STATUT INCERTAIN"}])["updated"] == 0
    assert legacy.saves == 0


def test_different_training_cannot_override_the_trainee_status():
    legacy = FakeLegacy()
    aps_record = {**REMOTE, "formation": "APS"}
    assert sync.sync_unknown_statuses(legacy, fetcher=lambda _: [aps_record])["updated"] == 0
    assert legacy.saves == 0


def test_short_and_compound_first_names_need_independent_confirmation():
    for here, there in [("Jean", "Jean-Louis"), ("Jean Louis", "Jean"),
                        ("Éva", "EVA MARIE"), ("Éva Marie", "Eva-Marie Claire")]:
        local = {**CANDIDATE, "prenom": here}
        row = {**REMOTE, "nom": "Le-Gleut", "prenom": there}
        assert sync.verified_status(local, [{**row, "email": ""}]) == "TRANSMIS"
        assert sync.verified_status(local, [{**row, "email": " ADRIEN@EXAMPLE.TEST ", "date_naissance": ""}]) == "TRANSMIS"
        for changes in ({"date_naissance": "", "email": ""}, {"email": "other@example.test"},
                        {"date_naissance": "1994-08-16"}, {"nom": "Autre"}, {"formation": "APS"}):
            assert sync.verified_status(local, [{**row, **changes}], require_proof=False) is None


def test_partial_word_initial_swapped_and_diverging_given_names_do_not_match():
    for here, there in [("Jean", "Jeanne"), ("Jean", "Jeanpierre"), ("J", "J-Louis"),
                        ("Jean", "Louis Jean"), ("Jean Paul", "Jean Louis"), ("Jean", "")]:
        assert sync.verified_status({**CANDIDATE, "prenom": here}, [{**REMOTE, "prenom": there}]) is None


def test_shared_details_and_duplicates_do_not_select_an_arbitrary_dossier():
    candidate = {**CANDIDATE, "prenom": "Jean"}
    row = {**REMOTE, "prenom": "Jean Paul"}
    for change in ({"prenom": "Jean Louis"}, {"statut_cnaps": "REFUSÉ"},
                   {"statut_cnaps": "INCONNU"}, {"id": 2}):
        assert sync.verified_status(candidate, [row, {**row, **change}]) is None
    assert sync.verified_status({**candidate, "nub": "1234567"}, [{**row, "nub": "7654321"}]) is None
    assert sync.verified_status(candidate, [row, {**row, "date_naissance": "1990-01-02"}]) == "TRANSMIS"


def test_incomplete_or_invalid_evidence_cannot_confirm_a_compound_name():
    local = {**CANDIDATE, "prenom": "Jean", "date_naissance": "", "email": "-"}
    row = {**REMOTE, "prenom": "Jean Louis", "date_naissance": "", "email": "-"}
    assert sync.verified_status(local, [row]) is None
    assert sync.verified_status({**local, "email": "", "date_naissance": "16081995"},
                                [{**row, "date_naissance": "1995-08-16T00:00:00"}]) == "TRANSMIS"


def test_unknown_list_rechecks_identity_under_lock_and_skips_other_tenants():
    legacy = FakeLegacy()
    collect = legacy._collect_cnaps_unknown_trainees
    legacy._collect_cnaps_unknown_trainees = lambda data: [
        {**r, "email": data["sessions"][0]["trainees"][0]["email"]} for r in collect(data)
    ]

    def edited(_):
        legacy.state["sessions"][0]["trainees"][0]["email"] = "new@example.test"
        return [{**REMOTE, "prenom": "Adrien-Luc"}]

    assert sync.sync_unknown_statuses(legacy, fetcher=edited)["updated"] == 0
    assert legacy.state["sessions"][0]["trainees"][0]["cnaps"] == "INCONNU"
    legacy.state["sessions"][0]["partner_id"] = "external"
    assert sync.sync_unknown_statuses(legacy, fetcher=edited)["checked"] == 0


def test_first_unresolved_dossiers_cannot_starve_the_next_batch():
    legacy = FakeLegacy()
    count = sync.MAX_CHECKS_PER_PAGE + 3
    legacy._collect_cnaps_unknown_trainees = lambda _: [
        {"session_id": "S1", "trainee_id": str(i), "first_name": str(i)} for i in range(count)
    ]
    seen = set()
    cursor = {}
    for _ in range(2):
        result = sync.sync_unknown_statuses(legacy, fetcher=lambda p: seen.add(p["prenom"]) or [], cursor=cursor)
        assert result["checked"] == sync.MAX_CHECKS_PER_PAGE
    assert len(seen) == count
