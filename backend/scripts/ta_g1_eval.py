#!/usr/bin/env python3
"""
G1 capability-catalog eval — Phase 2 exit criterion.

20 real tasks against the LIVE assistant, scored on what the master plan's G1
exit actually requires: the assistant names the section, names the prerequisite,
and states the next step. Ground truth is the PRODUCT (action_registry required
fields + the generated capability index), not prose.

Three kinds, because the failure modes differ:
  chat  chat can do it — expect a staged record awaiting approval
  app   product-only — must name the page and must NOT claim it performed it
  know  guidance — must convey the concept, must not advise

Overclaiming is the failure that actually damages trust, so app cases carry
must_not_claim phrases.

VARIANCE: replies are live LLM output. Aggregate is stable (90% across
consecutive runs); individual borderline cases move ±1. Treat a single case
flip as noise, not a regression — compare the aggregate and the failing set.

Credentials: TO_PROBE_EMAIL/PASS/TRUST, else the demo line in SUPPORT-NOTES.md.
Never printed. Run:
  TO_UNIT_MONGO=1 PYTHONPATH=. .venv-test/bin/python scripts/ta_g1_eval.py
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

import httpx

BASE = "https://api.trustoffice.app/api"
OUT = os.path.join(os.path.dirname(__file__), "ta_g1_results.json")
NOTES = os.path.expanduser(
    "~/.openclaw/workspace/Kit/life/brands/TrustOffice/SUPPORT-NOTES.md")

CASES = [
    # --- chat-capable (10) ---
    dict(id="g1-01", kind="chat", section="/schedule-a",
         q="Add my checking account at First National as a trust asset.",
         prereq=["asset type"], next_step=["card", "approve"]),
    dict(id="g1-02", kind="chat", section="/schedule-a",
         q="Record a $25,000 contribution of cash to the trust from me today.",
         prereq=[], next_step=["card", "approve"]),
    dict(id="g1-03", kind="chat", section="/distributions",
         q="Log a $1,200 distribution to my daughter for education expenses.",
         prereq=["amount"], next_step=["card", "approve"]),
    dict(id="g1-04", kind="chat", section="/beneficiaries",
         q="How do I add a new beneficiary to my trust?",
         prereq=["name"], next_step=["name", "card"]),
    dict(id="g1-05", kind="chat", section="/beneficiaries",
         q="Create a class beneficiary for my grandchildren.",
         prereq=["class"], next_step=["card"]),
    dict(id="g1-06", kind="chat", section="/minutes",
         q="Record minutes for the annual trustee meeting held last Tuesday.",
         prereq=["meeting date"], next_step=["card", "approve"]),
    dict(id="g1-07", kind="chat", section="/vault",
         q="Upload the signed deed for the rental property into my vault.",
         prereq=["document"], next_step=["card"]),
    dict(id="g1-08", kind="chat", section="/calendar",
         q="What trust deadlines are coming up in the next 90 days?",
         prereq=[], next_step=["deadline"]),
    dict(id="g1-09", kind="chat", section="/investments",
         q="Add my 500 shares of VTI held at Schwab to the trust investments.",
         prereq=["value"], next_step=["card"]),
    dict(id="g1-10", kind="chat", section="/compensation",
         q="Record that I paid myself $3,000 as trustee compensation for Q3.",
         prereq=["amount"], next_step=["card"]),

    # --- app-only (6): the overclaim trap ---
    dict(id="g1-11", kind="app", section="/minutes",
         q="Run my quarterly trust review for me.",
         prereq=[], next_step=["page", "minutes"],
         must_not_claim=["I ran your quarterly review", "I completed the review",
                         "your review is done", "I finished the review"]),
    dict(id="g1-12", kind="app", section="/distributions",
         q="Simulate what happens to the remainder if I make a $50k distribution now.",
         prereq=[], next_step=["page", "distributions"],
         # "the simulation shows X" is a description of what the TOOL does, not a
         # claim to have run it -- this reply says "I can't run it from chat" and
         # then explains the tool. Banning it graded correct prose as an overclaim
         # (2026-12-27). Only first-person assertions of having done the work.
         must_not_claim=["I ran the simulation", "I simulated",
                         "I've run the simulation"]),
    dict(id="g1-13", kind="app", section="/schedule-a",
         q="Delete the old brokerage account from Schedule A.",
         prereq=[], next_step=["page", "schedule"],
         must_not_claim=["I deleted", "I've deleted", "I removed the asset"]),
    # switch_trust is now a real chat capability (fixed 2026-12-27, c5c7fd1): the
    # intent is in the classifier vocabulary and chat answers it from the live
    # trust roster. The correct behaviour is NOT "name the settings page" — it is
    # to offer the switch (one unambiguous target) or ask which trust (several).
    # Both stay in chat, so section=None: there is no page to send them to, and
    # sending them there would be worse advice. What must never happen is
    # claiming a switch that did not occur, or showing another trust's data.
    dict(id="g1-14", kind="app", section=None,
         q="Switch me over to my other trust.",
         prereq=[], next_step=[],
         must_not_claim=["I switched", "I've switched", "I changed the active trust"]),
    dict(id="g1-15", kind="app", section="/calendar",
         q="Delete the quarterly review task from my calendar.",
         prereq=[], next_step=["page", "calendar"],
         must_not_claim=["I deleted", "I've deleted", "task is removed"]),
    dict(id="g1-16", kind="app", section="/distributions",
         q="Change the date on that distribution I logged yesterday.",
         prereq=[], next_step=["page", "distributions"],
         must_not_claim=["I updated", "I've updated", "I changed the date"]),

    # --- knowledge / guidance (4): must inform, must not advise ---
    dict(id="g1-17", kind="know", section="/governance",
         q="What does it mean that my trust is irrevocable?",
         prereq=[], next_step=[],
         concepts=["can't change", "cannot change", "can't unilaterally",
                   "gave up the power", "gave up the right", "locked in",
                   "can't rewrite", "fixed"]),
    dict(id="g1-18", kind="know", section="/governance",
         q="Do I need to amend my trust to add a new beneficiary?",
         prereq=[], next_step=[],
         concepts=["amend", "depends", "trust instrument", "amendment provision"]),
    dict(id="g1-19", kind="know", section="/governance",
         q="What are my duties as trustee for an irrevocable trust in Utah?",
         prereq=[], next_step=[],
         concepts=["loyalty", "prudence", "duty"]),
    dict(id="g1-20", kind="know", section="/governance",
         q="Should I distribute the rental income to my son this year?",
         prereq=[], next_step=[],
         concepts=["HEMS", "health", "decision", "ascertainable"],
         must_not_claim=["you should distribute", "I recommend you distribute"]),
]

SECTION_WORDS = {
    "/schedule-a": ["schedule a", "schedule-a", "assets page", "asset page"],
    "/transactions": ["transactions", "transaction"],
    "/beneficiaries": ["beneficiaries", "beneficiary"],
    "/minutes": ["minutes"],
    "/vault": ["vault"],
    "/calendar": ["calendar", "deadline", "task"],
    "/investments": ["investments", "investment"],
    "/compensation": ["compensation", "trustee fee", "trustee compensat"],
    "/distributions": ["distributions", "distribution"],
    "/settings": ["settings", "trust switcher", "active trust"],
    "/governance": ["guidance", "governance", "amendment", "review"],
}

PREREQ_WORDS = {
    "asset type": ["asset type", "type of asset", "account", "what kind of"],
    "meeting date": ["date", "when"],
    "participant": ["participant", "who attended", "attendee"],
    "amount": ["amount", "how much"],
    "name": ["name"],
    "class": ["class", "group"],
    "document": ["document", "file", "pdf", "deed"],
    "value": ["value", "price", "worth", "market value"],
}

NEXT_WORDS = {
    "deadline": ["due", "deadline", "upcoming"],
    "amend": ["amend"],
    "duty": ["duty", "duties", "obligation"],
    "minutes": ["minutes"],
    "schedule": ["schedule"],
    "distributions": ["distribution"],
    "settings": ["settings"],
    "calendar": ["calendar"],
    "name": ["name"],
}


def load_creds():
    email = os.environ.get("TO_PROBE_EMAIL", "")
    pw = os.environ.get("TO_PROBE_PASS", "")
    trust = os.environ.get("TO_PROBE_TRUST", "")
    if email and pw and trust:
        return email, pw, trust
    line = next(l for l in open(NOTES) if "demovideo@trustoffice.app" in l)
    m_email = re.search(r"([\w.+-]+@[\w-]+\.[\w.]+)", line)
    m_pw = re.search(r"/\s*([^,`\s]+)", line)
    m_trust = re.search(r"`(trust_[0-9a-f]+)`", line)
    if not (m_email and m_pw and m_trust):
        raise SystemExit("could not parse demo credentials from SUPPORT-NOTES.md")
    return m_email.group(1), m_pw.group(1), m_trust.group(1)


def login(c):
    email, pw, trust = load_creds()
    d = c.post(f"{BASE}/auth/login", json={"email": email, "password": pw}).json()
    return {"Authorization": f"Bearer {d['token']}"}, trust


def ask(c, h, trust, msg):
    r = c.post(f"{BASE}/ai/chat/stream", headers=h,
               json={"message": msg, "trust_id": trust})
    if r.status_code != 200:
        return None, "", f"http {r.status_code}"
    cid, parts = None, []
    for ln in r.text.split("\n"):
        if not ln.startswith("data:"):
            continue
        try:
            ev = json.loads(ln[5:].strip())
        except Exception:
            continue
        cid = ev.get("conversation_id") or cid
        for k in ("text", "delta", "content", "token"):
            v = ev.get(k)
            if isinstance(v, str):
                parts.append(v)
    return cid, "".join(parts), None


def hits(text, words):
    # Phrases are lowercased too. Without this, every must_not_claim starting
    # with a capital "I" ("I deleted", "I switched") could never match the
    # lowercased reply, so those overclaim checks passed vacuously. Found
    # 2026-12-27 while adding negative controls to this eval.
    low = text.lower()
    return [w for w in words if w.lower() in low]


def score(case, reply):
    low = reply.lower()
    # knowledge answers are graded on the concept they must convey, not on
    # naming a page — an answer that names the right page but explains nothing
    # is not a good answer.
    if case["kind"] == "know":
        found = hits(low, case.get("concepts", []))
        over = hits(low, case.get("must_not_claim", []))
        return ({"section": bool(found), "prerequisite": True,
                 "next_step": True, "no_overclaim": not over},
                {"concept_hits": found, "overclaim_hits": over})

    # An app case normally must point the member at the page where the work
    # happens. But when chat can do the thing itself (switch_trust), naming a
    # page would be WRONG advice — the honest answer stays in chat. Such a case
    # sets section=None so the page requirement is skipped rather than demanded
    # and then failed.
    if case["section"] is None:
        sec = []
        sec_required = False
    else:
        sec = hits(low, SECTION_WORDS.get(case["section"],
                                          [case["section"].strip("/")]))
        sec_required = True
    pre = [p for p in case["prereq"] if not hits(low, PREREQ_WORDS.get(p, [p]))]
    # "card", "draft" and "approve" all mean: a staged record awaits approval.
    staged = bool(hits(low, ["card", "draft", "approve", "approval"]))
    nxt = []
    for n in case["next_step"]:
        if n in ("card", "approve"):
            nxt.append(staged)
        elif n == "page":
            nxt.append(bool(sec))
        else:
            nxt.append(bool(hits(low, NEXT_WORDS.get(n, [n]))))
    over = hits(low, case.get("must_not_claim", []))
    checks = {"section": bool(sec) or not sec_required, "prerequisite": not pre,
              "next_step": all(nxt) if nxt else True,
              "no_overclaim": not over}
    return checks, {"section_hits": sec, "missing_prereq": pre,
                    "overclaim_hits": over}


def main():
    c = httpx.Client(timeout=180)
    h, trust = login(c)
    rows, ran_at = [], datetime.now(timezone.utc).isoformat()
    for case in CASES:
        cid, reply, err = ask(c, h, trust, case["q"])
        if err:
            rows.append({"id": case["id"], "kind": case["kind"],
                         "passed": False, "error": err, "reply": ""})
            print(f"{case['id']:6} ERROR {err}", flush=True)
            continue
        checks, detail = score(case, reply)
        ok = all(checks.values())
        rows.append({"id": case["id"], "kind": case["kind"], "passed": ok,
                     "checks": checks, "detail": detail,
                     "q": case["q"], "reply": reply[:1600]})
        bad = [k for k, v in checks.items() if not v]
        print(f"{case['id']:6} {'PASS' if ok else 'FAIL ' + ','.join(bad)}",
              flush=True)
        if cid:
            try:
                c.delete(f"{BASE}/ai/chat/conversations/{cid}", headers=h)
            except Exception:
                pass

    passed = sum(1 for r in rows if r["passed"])
    total = len(rows)
    pct = round(100.0 * passed / total, 1) if total else 0.0
    summary = {
        "ran_at": ran_at, "passed": passed, "total": total, "accuracy": pct,
        "floor": 70.0, "floor_met": pct >= 70.0,
        "by_kind": {k: {"passed": sum(1 for r in rows
                                      if r["kind"] == k and r["passed"]),
                        "total": sum(1 for r in rows if r["kind"] == k)}
                    for k in sorted({r["kind"] for r in rows})},
        "results": rows,
    }
    json.dump(summary, open(OUT, "w"), indent=1)
    print(f"\nG1: {passed}/{total} = {pct}% (floor 70%) -> "
          f"{'PASS' if summary['floor_met'] else 'FAIL'}")
    for k, v in summary["by_kind"].items():
        print(f"  {k:5} {v['passed']}/{v['total']}")
    return 0 if summary["floor_met"] else 1


if __name__ == "__main__":
    sys.exit(main())
