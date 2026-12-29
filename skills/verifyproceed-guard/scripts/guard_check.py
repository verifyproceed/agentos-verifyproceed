#!/usr/bin/env python3
"""Ask VerifyProceed Guard whether an on-chain action is safe to run right now.

Stdlib only. Prints one JSON object and exits:
  0  verdict proceed       -> the action may continue to AgentOS's own guardrails
  10 verdict wait          -> do not act now; re-check later with a fresh call
  20 verdict block         -> do not act
  30 could not verify      -> do not act (fail closed: timeout, network, auth, bad response)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API = os.environ.get("VERIFYPROCEED_API_URL", "https://api.verifyproceed.com").rstrip("/")
ACTIONS = ["swap", "transfer", "bridge", "yield_deposit", "generic", "approve", "mint", "stake", "add_liquidity", "contract_call"]
EXIT = {"proceed": 0, "wait": 10, "block": 20}


def emit(payload: dict, code: int) -> int:
    print(json.dumps(payload))
    return code


def fail(reason: str) -> int:
    return emit({"verdict": "block", "verified": False, "reason": f"could not verify: {reason}", "act": False}, 30)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--action", required=True, choices=ACTIONS)
    p.add_argument("--chain", default="base")
    p.add_argument("--amount-usd", type=float)
    p.add_argument("--pair-address")
    p.add_argument("--contract-address")
    p.add_argument("--spender")
    p.add_argument("--approval-amount")
    p.add_argument("--timeout", type=float, default=8.0)
    a = p.parse_args(argv)

    key = os.environ.get("VERIFYPROCEED_API_KEY", "")
    if not key:
        return fail("VERIFYPROCEED_API_KEY is not set (free key: https://verifyproceed.com/get-api-key)")

    body = {"action": a.action, "chain": a.chain, "strict_mode": True}
    for k, v in {"amount_usd": a.amount_usd, "pair_address": a.pair_address, "contract_address": a.contract_address,
                 "spender": a.spender, "approval_amount": a.approval_amount}.items():
        if v is not None:
            body[k] = v

    req = urllib.request.Request(
        f"{API}/v1/acp/guard", data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "agentos-verifyproceed-guard/0.1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=a.timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            return fail("monthly free calls used up")
        if e.code == 402:
            return fail("API key missing or invalid")
        return fail(f"http {e.code}")
    except Exception as e:  # timeout, DNS, TLS, connection refused
        return fail(type(e).__name__)

    try:
        data = json.loads(raw)
    except ValueError:
        return fail("response is not JSON")
    verdict = data.get("verdict")
    if verdict not in EXIT:
        return fail("response has no valid verdict")
    return emit({
        "verdict": verdict,
        "verified": True,
        "act": verdict == "proceed",
        "risk": data.get("risk"),
        "expires_in": data.get("expires_in"),
        "failure_modes": data.get("failure_modes", []),
        "reason": (data.get("decision") or {}).get("reason", ""),
    }, EXIT[verdict])


if __name__ == "__main__":
    sys.exit(main())
