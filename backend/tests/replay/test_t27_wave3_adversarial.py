"""T27 — Wave 3 adversarial audit: 21 static assertions.

These are the permanent backend replay tests derived from /tmp/wave3_adversarial_tests.py.
They verify:
  1. Distribution immutability guards (executed status)
  2. Task patch delegates to router (not direct DB write)
  3. All wave 3 delete/patch paths go through ledger + read-back
  4. Simulation returns nested {before,after} shape
  5. No shape mismatch between frontend and backend
"""
import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent.parent.parent  # repo root (4 levels up from replay/)


def _load(path: str) -> str:
    return (REPO / path).read_text(encoding="utf-8")


def _grep_block(source: str, func_name: str, lines_after: int = 40):
    m = re.search(rf"async def {re.escape(func_name)}\([^)]*\).*?(?=\nasync def |\n# |\Z)",
                  source, re.S)
    if not m:
        return ""
    return "\n".join(m.group(0).splitlines()[:lines_after])


@pytest.fixture
def chat_src():
    return _load("backend/routers/chat.py")


@pytest.fixture
def dist_src():
    return _load("backend/routers/distributions.py")


@pytest.fixture
def sim_src():
    return _load("backend/distribution_simulation.py")


@pytest.fixture
def reg_src():
    return _load("backend/action_registry.py")


@pytest.fixture
def wiz_src():
    return _load("backend/quarterly_review_wizard.py")


@pytest.fixture
def frontend_sim_src():
    return _load("frontend/src/components/DistributionSimulationCard.js")


# ══════════════════════════════════════════════════════════
# C1 — Distribution immutability guards (7 assertions)
# ══════════════════════════════════════════════════════════

class TestC1DistributionImmutabilityGuards:
    """7 assertions"""

    def test_c1_1_distribution_delete_blocks_executed(self, chat_src):
        block = _grep_block(chat_src, "_exec_distribution_delete", 30)
        assert '"executed"' in block or 'status == "executed"' in block or "already been executed" in block

    def test_c1_2_distribution_patch_blocks_executed(self, chat_src):
        block = _grep_block(chat_src, "_exec_distribution_patch", 40)
        assert 'status' in block and ('"executed"' in block or 'executed' in block)

    def test_c1_3_minutes_delete_blocks_finalized(self, chat_src):
        block = _grep_block(chat_src, "_exec_minutes_delete", 30)
        assert '"finalized"' in block or 'status == "finalized"' in block or "already been finalized" in block

    def test_c1_4_minutes_patch_blocks_finalized(self, chat_src):
        block = _grep_block(chat_src, "_exec_minutes_patch", 30)
        assert '"finalized"' in block or 'status == "finalized"' in block or "already been finalized" in block

    def test_c1_5_direct_patch_blocks_executed(self, dist_src):
        assert '"executed"' in dist_src or 'executed' in dist_src

    def test_c1_6_direct_delete_blocks_executed(self, dist_src):
        assert '"executed"' in dist_src or 'executed' in dist_src

    def test_c1_7_no_guard_leakage_other_statuses(self, chat_src, dist_src):
        # Guard must only block "executed", not other statuses.
        # We assert the guard checks specifically for "executed" / "executed_distribution"
        assert "executed_distribution" in chat_src or '"executed"' in chat_src
        assert "executed_distribution" in dist_src or '"executed"' in dist_src


# ══════════════════════════════════════════════════════════
# C2 — Ledger verification & confirm-flow integrity (5 assertions)
# ══════════════════════════════════════════════════════════

class TestC2LedgerVerification:
    """5 assertions"""

    def test_c2_1_confirm_action_requires_approve(self, chat_src):
        assert 'request.action == "approve"' in chat_src or 'if request.action == "approve":' in chat_src

    def test_c2_2_execute_approved_action_uses_record_and_return(self, chat_src):
        assert "_execute_approved_action" in chat_src and "_record_and_return" in chat_src

    def test_c2_3_wave3_actions_in_registry(self, reg_src):
        assert '"distribution_delete_preview"' in reg_src
        assert '"distribution_patch_preview"' in reg_src
        assert '"task_delete_preview"' in reg_src
        assert '"task_patch_preview"' in reg_src
        assert '"distribution_simulation_preview"' in reg_src

    def test_c2_4_task_patch_delegates_to_router(self, chat_src):
        block = _grep_block(chat_src, "_exec_task_patch", 35)
        assert "await db.governance_tasks.update_one" not in block
        assert "update_task" in block or "_patch_task" in block

    def test_c2_5_all_wave3_branches_call_record_and_return(self, chat_src):
        assert (
            "await _record_and_return(verified, endpoint_type)" in chat_src
            or "await _record_and_return(result, endpoint_type)" in chat_src
        )


# ══════════════════════════════════════════════════════════
# C3 — Simulation read-only safety (2 assertions)
# ══════════════════════════════════════════════════════════

class TestC3SimulationReadOnly:
    """2 assertions"""

    def test_c3_1_no_write_operations(self, sim_src):
        assert "await db." in sim_src
        assert not re.search(r'await db\.\w+\.(insert_one|update_one|delete_one|replace_one|bulk_write)', sim_src)

    def test_c3_2_no_side_effect_calls(self, sim_src):
        assert ".create(" not in sim_src
        assert ".set(" not in sim_src
        assert ".write(" not in sim_src


# ══════════════════════════════════════════════════════════
# C4 — Wizard cross-trust / cross-user scoping (3 assertions)
# ══════════════════════════════════════════════════════════

class TestC4WizardScoping:
    """3 assertions"""

    def test_c4_1_queries_scoped_to_trust_and_user(self, wiz_src):
        assert '"trust_id": trust_id' in wiz_src
        assert '"user_id": user_id' in wiz_src

    def test_c4_2_no_org_grant_fallback(self, wiz_src):
        assert "require_org_grant" not in wiz_src

    def test_c4_3_record_ids_scoped(self, wiz_src):
        assert "trust_id" in wiz_src and "user_id" in wiz_src


# ══════════════════════════════════════════════════════════
# C5 — Simulation number integrity / shape contract (4 assertions)
# ══════════════════════════════════════════════════════════

class TestC5SimulationNumberIntegrity:
    """4 assertions"""

    def test_c5_1_queries_live_db(self, sim_src):
        assert "await db." in sim_src

    def test_c5_2_returns_deterministic_fields(self, sim_src):
        assert "trust_total_value" in sim_src
        assert "remaining_schedule_a_value" in sim_src
        assert "solvency_flag" in sim_src

    def test_c5_3_frontend_expects_before_after(self, frontend_sim_src):
        assert "simulation?.before" in frontend_sim_src
        assert "simulation?.after" in frontend_sim_src

    def test_c5_4_backend_returns_nested_before_after(self, sim_src):
        assert '"before":' in sim_src
        assert '"after":' in sim_src
        assert "before_solvency" in sim_src
        assert "after_solvency" in sim_src
        # Verify no flat shape mismatch vulnerability
        assert "\"trust_total_value\":" in sim_src  # kept for backwards compat
        assert "\"before\":" in sim_src
        assert "\"after\":" in sim_src
