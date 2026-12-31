"""Mutation harness: prove the trust-auto-pick regression tests catch their bugs.

Same contract as mutation_check_minutes.py — for each mutation we revert one
specific fix, run the suite, and assert the expected test(s) fail. Restores the
original file afterwards.

Why this file exists
--------------------
An adversarial review found that ``test_auto_draft_minutes_requires_trust_id``
stayed GREEN with the auto-pick bug reintroduced. The handler does
``from database import db as _db`` inside the function body, but the test
patched ``routers.ai.db`` — a handle the handler never reads. The assertion was
really just "the guard fires before any DB access", which is true with or
without the fix.

A test that cannot fail when the bug returns is worse than no test: it reports
safety it does not provide. Every mutation below exists to prove the paired
tests die when the fix is reverted. If you add a test to
tests/test_trust_autopick.py, add its mutation here.
"""
import os
import pathlib
import subprocess
import sys

BACKEND = pathlib.Path(__file__).resolve().parent.parent
BASE = BACKEND.parent  # repo root
TESTS = ["tests/test_trust_autopick.py", "tests/test_multitrust_be.py"]


def run_suite():
    r = subprocess.run(
        [sys.executable, "-m", "pytest", *TESTS, "-q", "-p", "no:cacheprovider"],
        cwd=str(BACKEND), capture_output=True, text=True, env=os.environ.copy(),
    )
    out = r.stdout + r.stderr
    failed = {l.split("::")[-1].split("[")[0] for l in out.splitlines() if l.startswith("FAILED")}
    tail = [l for l in out.splitlines() if " passed" in l or " failed" in l]
    return failed, (tail[-1] if tail else out[-400:])


MUTATIONS = [
    (
        "M1 external delivery falls back to ANY trust the user owns",
        "backend/routers/external_trust_docs.py",
        '''    raise HTTPException(
        status_code=404,
        detail=(
            f"No trust named '{payload.trust_name}' found for this account"
            + (f" (trust_id '{payload.trust_id}' is not yours)" if payload.trust_id else "")
            + ". Documents were not delivered. Send an exact trust_name or trust_id."
        ),
    )''',
        '    return await db.trusts.find_one({"user_id": user_id})',
        {"test_external_delivery_never_writes_into_an_arbitrary_trust",
         "test_external_delivery_rejects_another_accounts_trust_id"},
    ),
    (
        "M2 chat write-path gate removed (ambiguous account auto-picks newest)",
        "backend/routers/chat.py",
        '''        if write_path:
            others = await db.trusts.find(
                {"user_id": user_id}, {"_id": 0, "trust_id": 1}
            ).to_list(2)
            if len(others) > 1:
                raise HTTPException(
                    status_code=400,
                    detail="trust_id is required: this account has more than one trust.",
                )''',
        "        if False:\n            pass",
        {"test_missing_trust_id_refuses_on_write_path_when_multiple_trusts",
         "test_chat_endpoint_refuses_when_trust_ambiguous"},
    ),
    (
        "M3 auto-draft minutes auto-picks the newest trust again",
        "backend/routers/ai.py",
        """    if not trust_id:
        # This endpoint CREATES a minutes draft. Auto-picking the newest trust
        # would file that record into a trust the user may not be looking at,
        # so require an explicit selection instead of guessing.
        raise HTTPException(
            status_code=400,
            detail="trust_id is required to draft minutes.",
        )
    else:""",
        """    if not trust_id:
        _newest = await _db.trusts.find_one(
            {"user_id": user_id}, {"_id": 0}, sort=[("created_at", -1)]
        )
        if not _newest:
            raise HTTPException(status_code=404, detail="Trust not found")
        trust_doc = _newest
        trust_id = _newest["trust_id"]
    else:""",
        {"test_auto_draft_minutes_requires_trust_id"},
    ),
    (
        "M4 explicit trust_id ignored, newest trust used instead",
        "backend/routers/ai.py",
        """        trust_doc = await _db.trusts.find_one(
            {"trust_id": trust_id, "user_id": user_id}, {"_id": 0}
        )
        if not trust_doc:
            raise HTTPException(status_code=404, detail="Trust not found")""",
        """        trust_doc = await _db.trusts.find_one(
            {"user_id": user_id}, {"_id": 0}, sort=[("created_at", -1)]
        )
        if not trust_doc:
            raise HTTPException(status_code=404, detail="Trust not found")
        trust_id = trust_doc["trust_id"]""",
        {"test_auto_draft_minutes_writes_into_the_selected_trust_not_the_newest",
         "test_auto_draft_minutes_rejects_a_foreign_trust"},
    ),
    (
        "M5 chat stops requiring an explicit trust on write (falls back always)",
        "backend/routers/chat.py",
        """    trust_id, trust_name = await _get_active_trust(
        user_id, request.trust_id, raise_on_explicit_missing=True, write_path=True
    )""",
        """    trust_id, trust_name = await _get_active_trust(
        user_id, request.trust_id, raise_on_explicit_missing=True, write_path=False
    )""",
        {"test_chat_endpoint_refuses_when_trust_ambiguous"},
    ),
    (
        "M6 attention/dismiss writes into an auto-picked trust again",
        "backend/routers/attention.py",
        """        if write_path:
            owned = await db.trusts.find(
                {"user_id": user_id}, {"_id": 0, "trust_id": 1}
            ).to_list(2)
            if len(owned) > 1:
                raise HTTPException(
                    status_code=400,
                    detail="trust_id is required: this account has more than one trust.",
                )""",
        "        if False:\n            pass",
        {"test_attention_dismiss_write_path_refuses_when_trust_is_ambiguous"},
    ),
    (
        "M7 binder cover sheet picks an arbitrary trust again",
        "backend/routers/binder.py",
        """        owned = await db.trusts.find(
            {"user_id": user["user_id"]}, {"_id": 0}
        ).to_list(2)
        if not owned:
            return BinderCoverSheetResponse()
        if len(owned) > 1:
            raise HTTPException(
                status_code=400,
                detail=(
                    "trust_id is required: this account has more than one trust. "
                    f"Pass one of: {', '.join(t['trust_id'] for t in owned)}"
                ),
            )
        trust = owned[0]""",
        """        trust = await db.trusts.find_one(
            {"user_id": user["user_id"]}, {"_id": 0}
        )
        if not trust:
            return BinderCoverSheetResponse()""",
        {"test_binder_cover_sheet_refuses_when_trust_is_ambiguous"},
    ),
    (
        "M8 governance activity timeline picks an arbitrary trust again",
        "backend/routers/governance.py",
        """        owned = await db.trusts.find(
            {"user_id": user["user_id"]}, {"_id": 0, "trust_id": 1}
        ).to_list(2)
        if not owned:
            return {"activities": []}
        if len(owned) > 1:
            raise HTTPException(
                status_code=400,
                detail=(
                    "trust_id is required: this account has more than one trust. "
                    f"Pass one of: {', '.join(t['trust_id'] for t in owned)}"
                ),
            )
        trust_id = owned[0]["trust_id"]""",
        """        trust = await db.trusts.find_one({"user_id": user["user_id"]}, {"_id": 0})
        if not trust:
            return {"activities": []}
        trust_id = trust["trust_id"]""",
        {"test_governance_activity_refuses_when_trust_is_ambiguous"},
    ),
]


def main():
    baseline_failed, baseline_tail = run_suite()
    print(f"BASELINE: {baseline_tail}  failed={sorted(baseline_failed)}")
    if baseline_failed:
        print("!! baseline is not green — aborting mutation run")
        return 2

    all_ok = True
    for label, relpath, old, new, expect_fail in MUTATIONS:
        f = BASE / relpath
        orig = f.read_text()
        if old not in orig:
            print(f"!! {label}: pattern not found in {relpath} — SKIPPED (fix drift?)")
            all_ok = False
            continue
        f.write_text(orig.replace(old, new, 1))
        try:
            failed, tail = run_suite()
        finally:
            f.write_text(orig)
        caught = expect_fail & failed
        ok = bool(caught)
        all_ok = all_ok and ok
        print(f"\n{'CAUGHT' if ok else 'NOT CAUGHT'}: {label}")
        print(f"   result: {tail}")
        print(f"   expected failures caught: {sorted(caught)}")
        if not ok:
            print(f"   MISSED: {sorted(expect_fail - failed)}")

    # restore check
    base_failed, base_tail = run_suite()
    print(f"\nRESTORED BASELINE: {base_tail}")
    if base_failed:
        print(f"!! restore left the tree red: {sorted(base_failed)}")
        all_ok = False

    print("\nRESULT:", "ALL MUTATIONS CAUGHT" if all_ok else "SOME MUTATIONS NOT CAUGHT")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
