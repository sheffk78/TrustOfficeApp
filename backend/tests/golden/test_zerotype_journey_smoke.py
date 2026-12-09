"""JOURNEY SMOKE — the Jill scenario, end-to-end, in-process (TestClient).
Branch kit/zerotype-p1 vs base 5e250fb behavior assertions.
Run: env -u PYTHONPATH .venv/bin/python -m pytest backend/tests/golden/test_zerotype_journey_smoke.py -q
Rooted at golden/ so golden conftest (self-contained env+boot) loads; NOT the tests/ conftest.
"""
import pytest

pytestmark = [pytest.mark.golden]

TRUST_PAYLOAD = {
    "name": "ZeroType Smoke Trust",
    "trust_type": "revocable_living",
    "jurisdiction": "UT",
    "state_code": "UT",
    "start_date": "2024-01-15",
    "trustees": ["Jill Trustee"],
    "authority_clause": "Sole and absolute",
    "successor_trustee_name": "Smoke Successor",
    "successor_trustee_email": "successor@example.com",
    "grantor_name": "Jill Grantor",
    "review_cadence": "quarterly",
}


def _onboarding(client, headers, trust_id=None):
    url = "/api/onboarding" + (f"?trust_id={trust_id}" if trust_id else "")
    return client.get(url, headers=headers), None


class TestZeroTypeJourney:
    def test_c01_fresh_account_assets_step_not_prechecked(self, client, register_user, auth_headers):
        """THE JILL BUG: fresh member registers, creates a trust (entities auto-create),
        and the 'add trust assets' step MUST NOT auto-complete without actual Schedule A items."""
        user = register_user(plan_type="forever_free")
        h = auth_headers(user["token"])
        # trust creation (entities auto-create internally — the old false-positive source)
        t = client.post("/api/trusts", json=TRUST_PAYLOAD, headers=h)
        assert t.status_code == 200, t.text
        trust_id = t.json()["trust_id"]

        r, _ = _onboarding(client, h, trust_id)
        assert r.status_code == 200, r.text
        state = r.json()
        # The false positive: old code set assets_added via entities presence
        assert state.get("assets_added") in (False, None), (
            f"REGRESSION: assets_added truthy on fresh trust with zero schedule A items: {state}"
        )
        # numbering is a frontend artifact; onboarding contract keys are what backend owns
        assert state.get("beneficiaries_added") in (False, None)

    def test_c02_adding_asset_flips_the_step(self, client, register_user, auth_headers):
        """Once a real Schedule A item exists, the step flips true — event-sourced."""
        user = register_user(plan_type="forever_free")
        h = auth_headers(user["token"])
        t = client.post("/api/trusts", json=TRUST_PAYLOAD, headers=h)
        trust_id = t.json()["trust_id"]

        base_before, _ = _onboarding(client, h, trust_id)
        assert base_before.json().get("assets_added") in (False, None)

        # find the Schedule A create contract
        item_payload = {
            "trust_id": trust_id,
            "description": "Smoke asset — family residence",
            "category": "real_property",
            "date_conveyed": "2024-02-01",
            "estimated_value": 100,
        }
        si = client.post("/api/schedule-a", json=item_payload, headers=h)
        assert si.status_code == 200, si.text

        r, _ = _onboarding(client, h, trust_id)
        state = r.json()
        assert state.get("assets_added") is True, f"schedule A item added but step did not flip: {state}"

    def test_c03_entities_alone_never_flip_assets(self, client, register_user, auth_headers):
        """Guard: the old bug source (auto-created entities) must not satisfy the assets step."""
        user = register_user(plan_type="forever_free")
        h = auth_headers(user["token"])
        t = client.post("/api/trusts", json=TRUST_PAYLOAD, headers=h)
        trust_id = t.json()["trust_id"]
        # no schedule A items at all; onboarding state refreshed twice (idempotency)
        r1, _ = _onboarding(client, h, trust_id)
        r2, _ = _onboarding(client, h, trust_id)
        assert r1.json().get("assets_added") in (False, None)
        assert r2.json().get("assets_added") in (False, None)

    def test_c04_onboarding_route_contract(self, client, register_user, auth_headers):
        """GET /api/onboarding exists and returns the OnboardingState schema without trust_id."""
        user = register_user(plan_type="forever_free")
        h = auth_headers(user["token"])
        r, _ = _onboarding(client, h)
        assert r.status_code == 200, r.text
        state = r.json()
        assert isinstance(state, dict) and "user_id" in state and state.get("assets_added") in (False, None)

    def test_c05_hold_true_no_downgrade(self, client, register_user, auth_headers):
        """Council catch (deleg_3047efbf): members marked assets_added=true by the old
        entity-based bug must NOT see the step un-check after deploy. Auto-detection
        holds true (only a manual override can clear it)."""
        user = register_user(plan_type="forever_free")
        h = auth_headers(user["token"])
        t = client.post("/api/trusts", json=TRUST_PAYLOAD, headers=h)
        assert t.status_code == 200, t.text
        # first GET materializes the onboarding defaults doc for this user
        r0, _ = _onboarding(client, h, t.json()["trust_id"])
        assert r0.status_code == 200
        # simulate the pre-deploy legacy state: falsely auto-completed step
        import conftest as golden_conftest
        _, gdb = golden_conftest._get_db()
        golden_conftest._run_sync(gdb.user_onboarding.update_one(
            {"user_id": user["user_id"]}, {"$set": {"assets_added": True}}
        ))
        # zero schedule A items — old code would downgrade to False here
        r, _ = _onboarding(client, h, t.json()["trust_id"])
        state = r.json()
        assert state.get("assets_added") is True, (
            f"DOWNGRADE REGRESSION: assets_added flipped to {state.get('assets_added')!r} "
            "with zero schedule A items — hold-true guard missing/broken"
        )
        # and the legit path still works: adding an asset keeps/sets true
        si = client.post("/api/schedule-a", json={
            "trust_id": t.json()["trust_id"],
            "description": "Hold-true proof asset",
            "category": "personal_property",
            "date_conveyed": "2024-03-01",
            "estimated_value": 1,
        }, headers=h)
        assert si.status_code == 200, si.text
        r2, _ = _onboarding(client, h, t.json()["trust_id"])
        assert r2.json().get("assets_added") is True
