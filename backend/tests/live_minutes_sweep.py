"""Live walkthrough sweep for Trust Assistant minutes templates.

Runs real requests through the production streaming chat endpoint, approves the
card, and inspects the rendered document for the failure modes found by hand:

  * no card generated (the fabricated-card path)
  * card missing a declared field the request clearly supplied
  * rendered document containing an empty slot ("in ;", "  ,", "to .")
  * gap list asking for facts the trust record holds
  * distribution copy leaking onto a non-distribution template

Usage: python tests/live_minutes_sweep.py [start] [count]
Appends one JSON line per template to $SWEEP_OUT.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import httpx

API = "https://api.trustoffice.app"
SCRATCH = Path(os.path.expanduser("~/.hermes/cache/scratch"))
OUT = Path(os.environ.get("SWEEP_OUT", SCRATCH / "walkthrough_results.jsonl"))


def load_auth() -> tuple[str, str]:
    token = (SCRATCH / "to_token.txt").read_text().strip()
    trust = (SCRATCH / "to_trust.txt").read_text().strip()
    return token, trust


def chat(client: httpx.Client, msg: str, trust: str, token: str) -> dict:
    """One streaming turn. Returns the parsed `done` payload."""
    raw = ""
    with client.stream(
        "POST",
        f"{API}/api/ai/chat/stream",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": msg, "trust_id": trust},
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if line:
                raw += line + "\n"
    i = raw.find("event: done")
    if i < 0:
        return {"_error": "no done event", "_raw": raw[:500]}
    payload = raw[i:].split("data: ", 1)[1].split("\n", 1)[0]
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return {"_error": "bad done payload", "_raw": payload[:500]}


def latest_card(client: httpx.Client, token: str) -> tuple[str, int] | None:
    h = {"Authorization": f"Bearer {token}"}
    convs = client.get(f"{API}/api/ai/chat/conversations?limit=1", headers=h).json()
    if isinstance(convs, dict):
        convs = convs.get("conversations", [])
    if not convs:
        return None
    conv = convs[0]["conversation_id"]
    msgs = client.get(f"{API}/api/ai/chat/conversations/{conv}", headers=h).json()["messages"]
    idx = [i for i, m in enumerate(msgs) if m.get("action_card")]
    return (conv, idx[-1]) if idx else None


def approve(client: httpx.Client, token: str, conv: str, idx: int) -> dict:
    r = client.post(
        f"{API}/api/ai/chat/actions/{conv}/{idx}/confirm",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"action": "approve"},
    )
    if r.status_code != 200:
        return {"success": False, "error": f"HTTP {r.status_code}: {r.text[:200]}"}
    return r.json().get("execution_result", {})


EMPTY_SLOTS = [
    (r"\(situs\) in ;", "empty situs"),
    (r"\bin ;", "empty slot before semicolon"),
    (r"\bto \.", "empty slot before period"),
    (r"\s,\s*,", "double comma / missing value"),
    (r"\bTrustee: \[", "placeholder trustee"),
    (r"\[Trustee Name\]", "placeholder trustee name"),
    (r"\[State\]", "placeholder state"),
    (r"\[Date of Trust Formation\]", "placeholder formation date"),
    (r"\[New Trustee Name\]", "placeholder new trustee"),
]


def inspect_doc(client: httpx.Client, token: str, rid: str, expect: list[str]) -> dict:
    h = {"Authorization": f"Bearer {token}"}
    d = client.get(f"{API}/api/minutes/{rid}", headers=h).json()
    body = d.get("decisions_text") or ""
    td = d.get("template_data") or {}

    empties = [label for pat, label in EMPTY_SLOTS if re.search(pat, body, re.I)]
    missing = [e for e in expect if e.lower() not in body.lower()]
    dist_leak = (
        "distribution record authorizes money" in body.lower()
        and "distribution" not in (d.get("minutes_type") or "")
    )
    return {
        "chars": len(body),
        "empty_slots": empties,
        "expected_absent": missing,
        "gap_list": "WHAT THIS DRAFT STILL NEEDS" in body,
        "distribution_copy_leak": dist_leak,
        "template_data_keys": len(td),
        "body_head": body[:120].replace("\n", " "),
    }


def main() -> int:
    start = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 6

    cases = json.loads((SCRATCH / "walkthrough_cases.json").read_text())[start : start + count]
    token, trust = load_auth()
    OUT.parent.mkdir(parents=True, exist_ok=True)

    with httpx.Client(timeout=180) as client:
        for case in cases:
            rec = {"template": case["template"], "message": case["message"][:70]}
            try:
                done = chat(client, case["message"], trust, token)
                rec["intent"] = done.get("intent")
                rec["card_present"] = done.get("action_card") is not None
                rec["fake_prose_card"] = "## Action Card" in str(done.get("content", ""))
                rec["minutes_type"] = (done.get("action_card") or {}).get("data", {}).get("minutes_type")
                rec["type_ok"] = rec["minutes_type"] == case["template"]

                card = latest_card(client, token)
                if not card:
                    rec["verdict"] = "NO CARD"
                    print(json.dumps(rec), flush=True)
                    continue
                conv, idx = card
                card_data = {}
                try:
                    msgs = client.get(
                        f"{API}/api/ai/chat/conversations/{conv}",
                        headers={"Authorization": f"Bearer {token}"},
                    ).json()["messages"]
                    card_data = (msgs[idx].get("action_card") or {}).get("data", {}) or {}
                except Exception:
                    pass
                rec["card_fields"] = {k: card_data[k] for k in list(card_data)[:8]}

                ex = approve(client, token, conv, idx)
                rec["approved"] = bool(ex.get("success"))
                rid = ex.get("record_id")
                rec["record_id"] = rid
                if rid:
                    rec.update(inspect_doc(client, token, rid, case.get("expect", [])))

                bad = (
                    not rec.get("approved")
                    or rec.get("empty_slots")
                    or rec.get("expected_absent")
                    or rec.get("distribution_copy_leak")
                    or rec.get("fake_prose_card")
                    or not rec.get("type_ok")
                )
                rec["verdict"] = "DEFECT" if bad else "OK"
            except Exception as e:  # noqa: BLE001
                rec["verdict"] = "ERROR"
                rec["error"] = f"{type(e).__name__}: {e}"
            with OUT.open("a") as f:
                f.write(json.dumps(rec) + "\n")
            print(json.dumps(rec), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
