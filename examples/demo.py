"""Runs the AgentOS + VerifyProceed decision flow against a fake API. No keys, no network.

    python examples/demo.py
"""

import asyncio
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from verifyproceed_agentos import ExternalRiskGate, VerifyProceedClient  # noqa: E402


def fake_api(verdict):
    def handler(request):
        if verdict == "down":
            raise httpx.ConnectError("unreachable")
        return httpx.Response(200, json={"verdict": verdict, "confidence": 0.9, "risk": "low",
                                         "expires_in": 300, "evidence": [], "failure_modes": []})
    return httpx.MockTransport(handler)


async def main():
    async def no_sleep(_):
        return None
    scenarios = [
        ("$50 agent swap, markets healthy", "allow", "proceed"),
        ("$50 agent swap, USDC depegging", "allow", "block"),
        ("$50 agent swap, VerifyProceed down", "allow", "down"),
        ("$250 agent swap (over AgentOS threshold)", "needs_approval", "proceed"),
        ("agent swap over the daily cap", "blocked_daily_cap", "proceed"),
    ]
    for label, local, external in scenarios:
        gate = ExternalRiskGate(VerifyProceedClient("vp_demo", transport=fake_api(external)), sleep=no_sleep)
        d = await gate.check(local_decision=local, initiator="agent", action="swap",
                             chain="base", amount_usd=50.0, pair_address="0xpair")
        print(f"{label:45} AgentOS={local:18} VerifyProceed={external:8} -> {d.decision:22} {'EXECUTES' if d.may_execute else 'does not execute'}")


asyncio.run(main())
