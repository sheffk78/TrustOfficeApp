"""WingPoint-specific pricing and entitlement regression checks."""
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test")
os.environ.setdefault("JWT_SECRET", "test-secret-wingpoint-pricing")

from dependencies import Feature, PLAN_FEATURES, get_trust_limit
from routers import subscriptions


def test_wingpoint_trustee_has_exact_public_trustee_features():
    assert PLAN_FEATURES["wingpoint_trustee"] == PLAN_FEATURES["trustee"]
    assert Feature.MULTIPLE_TRUSTS not in PLAN_FEATURES["wingpoint_trustee"]
    assert Feature.CLIENT_ACCESS_GRANTS not in PLAN_FEATURES["wingpoint_trustee"]
    assert Feature.WHITE_LABEL_BINDER not in PLAN_FEATURES["wingpoint_trustee"]


def test_wingpoint_trustee_limit_and_prices_are_distinct_from_public():
    assert get_trust_limit("wingpoint_trustee") == 1
    assert get_trust_limit("trustee") == 1
    assert get_trust_limit("wingpoint") == float("inf")
    assert subscriptions.PLAN_AMOUNTS[("wingpoint_trustee", "monthly")] == 79.00
    assert subscriptions.PLAN_AMOUNTS[("wingpoint_trustee", "annual")] == 758.00
    assert subscriptions.PLAN_AMOUNTS[("trustee", "monthly")] == 99.00
    assert subscriptions.PLAN_AMOUNTS[("trustee", "annual")] == 948.00
    assert subscriptions.PLAN_AMOUNTS[("wingpoint", "monthly")] == 99.00
    assert subscriptions.PLAN_AMOUNTS[("wingpoint", "annual")] == 948.00
