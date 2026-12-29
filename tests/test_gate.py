import asyncio
import importlib.util
import json
import os
from pathlib import Path

import httpx
import pytest

from verifyproceed_agentos import ExternalRiskGate, VerifyProceedClient, combine


def guard_response(verdict="proceed", expires_in=300, status=200, body=None):
    payload = body if body is not None else {
        "verdict": verdict, "confidence": 0.95, "risk": "low", "expires_in": expires_in,
        "decision": {"action": "execute", "reason": "x"}, "evidence": [], "failure_modes": [],
    }
    return httpx.Response(status, json=payload)


class Api:
    """Fake VerifyProceed: returns queued responses and records requests."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def handler(self, request: httpx.Request):
        self.requests.append(json.loads(request.content or b"{}"))
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item

    def client(self):
        return VerifyProceedClient("vp_test", transport=httpx.MockTransport(self.handler))


def gate(api, **kw):
    async def no_sleep(_):
        return None
    return ExternalRiskGate(api.client(), sleep=no_sleep, **kw)


def run(coro):
    return asyncio.run(coro)


SWAP = dict(initiator="agent", action="swap", chain="base", amount_usd=50.0, pair_address="0xpair")


# ── decision table ────────────────────────────────────────────────────────────
def test_external_can_only_tighten():
    assert combine("allow", "proceed", mandatory=True)[0] == "allow"
    assert combine("needs_approval", "proceed", mandatory=True)[0] == "needs_approval"
    assert combine("blocked_daily_cap", "proceed", mandatory=True)[0] == "blocked_daily_cap"
    assert combine("allow", "block", mandatory=True)[0] == "blocked_external_risk"
    assert combine("allow", "block", mandatory=False)[0] == "needs_approval"
    assert combine("allow", "wait", mandatory=True)[0] == "needs_approval"
    assert combine("allow", None, mandatory=True, error="timeout")[0] == "blocked_external_risk"
    assert combine("allow", None, mandatory=False, error="timeout")[0] == "needs_approval"
    assert combine("something_new", "proceed", mandatory=True)[0] == "needs_approval"


# ── scenarios against the fake API ────────────────────────────────────────────
def test_success_scenario_allows_and_sends_correct_request():
    api = Api(guard_response("proceed"))
    d = run(gate(api).check(local_decision="allow", **SWAP))
    assert d.decision == "allow" and d.may_execute
    assert api.requests[0] == {"action": "swap", "chain": "base", "strict_mode": True, "amount_usd": 50.0, "pair_address": "0xpair"}


def test_blocked_scenario():
    api = Api(guard_response("block"))
    d = run(gate(api).check(local_decision="allow", **SWAP))
    assert d.decision == "blocked_external_risk" and not d.may_execute


def test_api_unavailable_fails_closed():
    api = Api(httpx.ConnectError("down"))
    d = run(gate(api).check(local_decision="allow", **SWAP))
    assert d.decision == "blocked_external_risk" and not d.may_execute


def test_timeout_fails_closed():
    api = Api(httpx.ReadTimeout("slow"))
    assert run(gate(api).check(local_decision="allow", **SWAP)).decision == "blocked_external_risk"


@pytest.mark.parametrize("resp", [
    httpx.Response(500, text="oops"),
    httpx.Response(402, json={"status": "payment_required"}),
    httpx.Response(429, json={"error": "monthly_limit_reached"}),
    httpx.Response(200, text="not json"),
    httpx.Response(200, json={"verdict": "maybe"}),
])
def test_bad_responses_never_allow(resp):
    api = Api(resp)
    d = run(gate(api).check(local_decision="allow", **SWAP))
    assert not d.may_execute


def test_advisory_mode_asks_the_user_instead_of_blocking():
    api = Api(httpx.ConnectError("down"))
    assert run(gate(api, mandatory=False).check(local_decision="allow", **SWAP)).decision == "needs_approval"


def test_wait_triggers_a_fresh_recheck():
    api = Api(guard_response("wait", expires_in=60), guard_response("proceed"))
    d = run(gate(api).check(local_decision="allow", **SWAP))
    assert d.decision == "allow" and len(api.requests) == 2


def test_wait_twice_goes_to_human():
    api = Api(guard_response("wait"), guard_response("wait"))
    assert run(gate(api).check(local_decision="allow", **SWAP)).decision == "needs_approval"


def test_daily_cap_is_never_overridden_and_api_not_called():
    api = Api(guard_response("proceed"))
    d = run(gate(api).check(local_decision="blocked_daily_cap", **SWAP))
    assert d.decision == "blocked_daily_cap" and api.requests == []


def test_approval_requirement_survives_proceed():
    api = Api(guard_response("proceed"))
    assert run(gate(api).check(local_decision="needs_approval", **SWAP)).decision == "needs_approval"


def test_manual_orders_untouched_by_default():
    api = Api(guard_response("block"))
    d = run(gate(api).check(local_decision="allow", **{**SWAP, "initiator": "manual"}))
    assert d.decision == "allow" and api.requests == []


def test_no_stale_verdicts():
    now = [1000.0]
    api = Api(guard_response("proceed", expires_in=300))

    async def no_sleep(_):
        return None
    g = ExternalRiskGate(api.client(), sleep=no_sleep, max_age_s=30, clock=lambda: now[0])
    run(g.check(local_decision="allow", **SWAP))
    now[0] += 10
    run(g.check(local_decision="allow", **SWAP))
    assert len(api.requests) == 1          # reused while fresh
    now[0] += 25                            # 35 s old > max_age 30
    run(g.check(local_decision="allow", **SWAP))
    assert len(api.requests) == 2          # re-verified


def test_short_expires_in_beats_max_age():
    now = [0.0]
    api = Api(guard_response("proceed", expires_in=5))

    async def no_sleep(_):
        return None
    g = ExternalRiskGate(api.client(), sleep=no_sleep, max_age_s=30, clock=lambda: now[0])
    run(g.check(local_decision="allow", **SWAP))
    now[0] += 6
    run(g.check(local_decision="allow", **SWAP))
    assert len(api.requests) == 2


def test_block_is_never_cached():
    api = Api(guard_response("block"), guard_response("proceed"))
    g = gate(api)
    assert run(g.check(local_decision="allow", **SWAP)).decision == "blocked_external_risk"
    assert run(g.check(local_decision="allow", **SWAP)).decision == "allow"


# ── end to end with AgentOS's real guardrails module ─────────────────────────
GUARDRAILS = Path(os.environ.get("AGENTOS_GUARDRAILS", Path(__file__).resolve().parents[2] / "agent-os/src/agentos/trading/guardrails.py"))


@pytest.fixture(scope="module")
def agentos_guardrails():
    if not GUARDRAILS.exists():
        pytest.skip("AgentOS checkout not found; set AGENTOS_GUARDRAILS")
    spec = importlib.util.spec_from_file_location("agentos_guardrails", GUARDRAILS)
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = mod  # dataclasses need the module registered
    spec.loader.exec_module(mod)  # stdlib-only module (math, dataclasses, typing)
    return mod


def local(g, value, spent=0.0, impact=1.0):
    return g.evaluate(initiator="agent", value_usd=value, threshold_usd=100, daily_cap_usd=1000,
                      spent_today_usd=spent, price_impact_pct=impact).decision


def test_agentos_small_swap_with_proceed_executes(agentos_guardrails):
    api = Api(guard_response("proceed"))
    d = run(gate(api).check(local_decision=local(agentos_guardrails, 50), **SWAP))
    assert d.local_decision == "allow" and d.decision == "allow"


def test_agentos_small_swap_with_depeg_block_is_stopped(agentos_guardrails):
    api = Api(guard_response("block"))
    d = run(gate(api).check(local_decision=local(agentos_guardrails, 50), **SWAP))
    assert d.local_decision == "allow" and d.decision == "blocked_external_risk"


def test_agentos_large_swap_still_waits_for_user(agentos_guardrails):
    api = Api(guard_response("proceed"))
    d = run(gate(api).check(local_decision=local(agentos_guardrails, 250), **{**SWAP, "amount_usd": 250.0}))
    assert d.local_decision == "needs_approval" and d.decision == "needs_approval"


def test_agentos_over_cap_stays_blocked(agentos_guardrails):
    api = Api(guard_response("proceed"))
    d = run(gate(api).check(local_decision=local(agentos_guardrails, 50, spent=990), **SWAP))
    assert d.decision == "blocked_daily_cap" and api.requests == []
