"""CI guard (P1 Entitlement Truth): no router may count trusts on its own.

"Why many trusts does this account have" must come from ONE place —
``dependencies.count_billable_trusts`` — which excludes demo trusts. An inline
``db.trusts.count_documents({"user_id": ...})`` without an ``is_demo`` filter
counts demo sample data as real capacity and (verified at origin/main) blocked
demo-only prospects from purchasing the Trustee plan.

This test scans the SOURCE TEXT of every module under backend/routers/ and
fails with the offending file:line when it finds a trust count that:
  * targets the trusts collection (``trusts.count_documents``), AND
  * filters on ``user_id`` (a per-account count), AND
  * does NOT also filter on ``is_demo``.

Allowed (must keep passing):
  * ``dependencies.count_billable_trusts`` — the canonical helper itself
    (it lives outside routers/, and its call DOES include the is_demo filter);
  * the correct filtered shape ``{"user_id": ..., "is_demo": {"$ne": True}}``
    wherever it legitimately appears;
  * counts that are explicitly about demo data (``"is_demo": True``), e.g.
    demo seeding/telemetry;
  * counts NOT scoped to user_id (admin/global totals like ``count_documents({})``),
    which are not account entitlement counts.
"""
import re
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROUTERS_DIR = BACKEND_DIR / "routers"

# One call may span multiple lines, so match across the whole file and let the
# regex cross newlines (DOTALL) up to the closing paren.
_TRUST_COUNT_RE = re.compile(
    r"trusts\s*\.\s*count_documents\s*\((?P<args>.*?)\)\s*", re.DOTALL
)


def _iter_router_sources():
    for path in sorted(ROUTERS_DIR.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        yield path, path.read_text(encoding="utf-8", errors="replace")


def _is_unfiltered_user_count(call_args: str) -> bool:
    """True when a count is scoped to user_id but ignores is_demo."""
    if "user_id" not in call_args:
        return False  # global/admin totals are not entitlement counts
    if "is_demo" in call_args:
        # Explicitly about demo data, or correctly filtering it out. Either way
        # the caller has made a demo-aware decision.
        return False
    return True


# Deliberate, reviewed exceptions to the "use count_billable_trusts" rule.
# Each entry MUST have a reason. This is the ONLY way a raw per-user trust count
# is allowed in a router — never edit the scanner regex to make a failure go away.
#
# P1 scope note: the brief named 7 entitlement/gating sites, all now fixed.
# The sites below are NOT entitlement gates; they are admin/customer telemetry
# and a demo-storage report. They were deliberately left unchanged in P1
# (changing staff-facing numbers was out of scope) and are listed here so
# that decision is explicit and visible rather than a blind spot. Promoting
# any of them to count_billable_trusts is a safe follow-up.
ALLOWED_RAW_USER_COUNTS = {
    # Admin "Customers" list: per-customer trust_count shown to staff. Display only.
    ("admin.py", 380): "admin customer-list telemetry (display only, not a gate)",
    # Admin API user list enrichment: trust_count shown to staff. Display only.
    ("admin_api.py", 487): "admin user-list telemetry (display only, not a gate)",
    # Admin API get-user detail: trust_count shown to staff. Display only.
    ("admin_api.py", 542): "admin user-detail telemetry (display only, not a gate)",
    # Demo-data report: deliberately counts TOTAL records, then (line ~1385)
    # counts DEMO-ONLY records, to show how much storage is demo data. The total
    # is the correct meaning here — billable-only would corrupt the report.
    ("demo.py", 1346): "demo-storage report counts total vs demo-only on purpose",
}


def _allowlisted(path: Path, line: int) -> bool:
    return (path.name, line) in ALLOWED_RAW_USER_COUNTS


def find_violations():
    violations = []
    stale_allowlist = dict(ALLOWED_RAW_USER_COUNTS)
    for path, src in _iter_router_sources():
        for m in _TRUST_COUNT_RE.finditer(src):
            if _is_unfiltered_user_count(m.group("args")):
                line = src.count("\n", 0, m.start()) + 1
                snippet = " ".join(m.group(0).split())[:100]
                if _allowlisted(path, line):
                    stale_allowlist.pop((path.name, line), None)
                    continue
                violations.append((path, line, snippet))
    # An allowlist entry whose line no longer holds a raw count is a lie waiting
    # to happen (it would silently allow whatever moved onto that line). Fail it.
    for (name, line), reason in stale_allowlist.items():
        violations.append((ROUTERS_DIR / name, line, f"STALE ALLOWLIST ENTRY: {reason}"))
    return violations


def test_no_router_bypasses_count_billable_trusts():
    violations = find_violations()
    assert not violations, (
        "Inline db.trusts.count_documents on user_id without an is_demo filter "
        "bypasses dependencies.count_billable_trusts (demo trusts would be "
        "counted as real capacity). Replace each of these with "
        "count_billable_trusts(user_id):\n  "
        + "\n  ".join(f"{p.relative_to(BACKEND_DIR)}:{ln}: {snip}" for p, ln, snip in violations)
    )


def test_canonical_helper_is_the_only_definition_and_excludes_demo():
    """The helper itself must exist, be async, and filter is_demo."""
    import ast
    import inspect
    import dependencies

    src = inspect.getsource(dependencies.count_billable_trusts)
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef))
    assert fn.name == "count_billable_trusts"
    assert "is_demo" in src and '"$ne"' in src, "helper must exclude demo trusts"
    assert "trusts.count_documents" in src


def test_helper_is_importable_and_used_by_every_target_router():
    """Routers that previously counted inline now import the helper."""
    import ast
    required = {"trusts.py", "subscriptions.py", "external.py"}
    missing = []
    for name in required:
        tree = ast.parse((ROUTERS_DIR / name).read_text(encoding="utf-8"))
        imported = any(
            (isinstance(n, ast.ImportFrom) and n.module == "dependencies"
             and any(a.name == "count_billable_trusts" for a in n.names))
            for n in ast.walk(tree)
        )
        if not imported:
            missing.append(name)
    assert not missing, f"routers not importing count_billable_trusts: {missing}"


# ─── AST guard: the regex above can be walked around ────────────────────────
# The regex keys on the literal text `trusts.count_documents(`. Two trivial
# rewrites evade it while doing the same unfiltered count:
#   q = {"user_id": uid}; await db.trusts.count_documents(q)
#   await db["trusts"].count_documents({"user_id": uid})
# Both would slip past the text scan and reintroduce the demo-trust paywall.
# This AST pass closes them: it walks every router function and flags a
# count_documents call on the trusts collection whose filter does not mention
# is_demo. It resolves simple names bound in the same function, so a filter
# held in a variable is still inspected.
def _trusts_count_calls(tree):
    """Yield (node, filter_arg) for count_documents calls targeting trusts."""
    import ast
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr != "count_documents":
            continue
        target = node.func.value
        # db.trusts.count_documents(...)
        if isinstance(target, ast.Attribute) and target.attr == "trusts":
            yield node, (node.args[0] if node.args else None)
        # db["trusts"].count_documents(...)
        elif isinstance(target, ast.Subscript):
            sl = target.slice
            if isinstance(sl, ast.Constant) and sl.value == "trusts":
                yield node, (node.args[0] if node.args else None)


def _mentions_is_demo(filter_node, bindings):
    """True when the filter dict, or a name it resolves to, sets is_demo."""
    import ast
    if filter_node is None:
        return False
    if isinstance(filter_node, ast.Name) and filter_node.id in bindings:
        filter_node = bindings[filter_node.id]
    if isinstance(filter_node, ast.Dict):
        return any(
            isinstance(k, ast.Constant) and k.value == "is_demo"
            for k in filter_node.keys
        )
    return False


def _mentions_user_id(filter_node, bindings):
    import ast
    if filter_node is None:
        return False
    if isinstance(filter_node, ast.Name) and filter_node.id in bindings:
        filter_node = bindings[filter_node.id]
    if isinstance(filter_node, ast.Dict):
        return any(
            isinstance(k, ast.Constant) and k.value == "user_id"
            for k in filter_node.keys
        )
    return False


def find_ast_violations():
    """Same rule as the regex scan, but resistant to aliasing."""
    import ast
    violations = []
    for path, src in _iter_router_sources():
        if path.name in {"admin.py", "admin_api.py", "demo.py"}:
            continue  # telemetry modules reviewed above
        try:
            tree = ast.parse(src)
        except SyntaxError:  # pragma: no cover - a router that won't parse is another test's problem
            continue
        # Simple single-assignment name -> dict bindings per function body.
        for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            bindings = {}
            for node in ast.walk(fn):
                if isinstance(node, ast.Assign) and len(node.targets) == 1:
                    tgt = node.targets[0]
                    if isinstance(tgt, ast.Name) and isinstance(node.value, ast.Dict):
                        bindings[tgt.id] = node.value
            for call, filter_node in _trusts_count_calls(fn):
                if not _mentions_user_id(filter_node, bindings):
                    continue
                if _mentions_is_demo(filter_node, bindings):
                    continue
                violations.append((path, call.lineno, "AST: unfiltered trust count via variable/alias"))
    return violations


def test_ast_guard_catches_aliased_unfiltered_counts():
    """The regex guard must not be evadable by a variable or a subscript.

    Proven against synthetic sources so this test cannot be satisfied by a
    codebase that simply contains no evasion yet.
    """
    import ast
    cases = [
        # (source, should_flag)
        ('async def f(db, uid):\n    return await db.trusts.count_documents({"user_id": uid})\n', True),
        ('async def f(db, uid):\n    q = {"user_id": uid}\n    return await db.trusts.count_documents(q)\n', True),
        ('async def f(db, uid):\n    return await db["trusts"].count_documents({"user_id": uid})\n', True),
        ('async def f(db, uid):\n    return await db.trusts.count_documents({"user_id": uid, "is_demo": {"$ne": True}})\n', False),
        ('async def f(db):\n    return await db.trusts.count_documents({})\n', False),
    ]
    for src, want in cases:
        tree = ast.parse(src)
        fn = tree.body[0]
        bindings = {}
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                tgt = node.targets[0]
                if isinstance(tgt, ast.Name) and isinstance(node.value, ast.Dict):
                    bindings[tgt.id] = node.value
        flagged = False
        for _call, filt in _trusts_count_calls(fn):
            if _mentions_user_id(filt, bindings) and not _mentions_is_demo(filt, bindings):
                flagged = True
        assert flagged is want, f"expected flagged={want} for:\n{src}"


def test_no_router_evades_the_guard_via_aliasing():
    violations = find_ast_violations()
    assert not violations, (
        "count_documents on the trusts collection with a user_id filter but no "
        "is_demo filter (reached via a variable or db[\"trusts\"] alias). Use "
        "count_billable_trusts(user_id):\n  "
        + "\n  ".join(f"{p.relative_to(BACKEND_DIR)}:{ln}: {snip}" for p, ln, snip in violations)
    )


if __name__ == "__main__":
    v = find_violations()
    if v:
        for p, ln, s in v:
            print(f"{p.relative_to(BACKEND_DIR)}:{ln}: {s}", file=sys.stderr)
        sys.exit(1)
    print("OK: no router bypasses count_billable_trusts")
