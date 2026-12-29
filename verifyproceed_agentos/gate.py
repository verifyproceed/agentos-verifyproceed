"""Combine AgentOS's guardrail decision with a VerifyProceed verdict.

Rules (the external check can only tighten, never loosen):
  * AgentOS "blocked_daily_cap" stays blocked. VerifyProceed is not even called.
  * Manual orders are the user's own decision; AgentOS allows them and so do we
    (unless check_manual=True).
  * VerifyProceed "block" -> "blocked_external_risk" (mandatory) or "needs_approval" (advisory).
  * VerifyProceed "wait"  -> retried once after a short delay with a FRESH call; a wait is
    never reused. Still waiting -> "needs_approval".
  * VerifyProceed "proceed" -> AgentOS's own decision stands ("allow" stays allow,
    "needs_approval" still waits for the human).
  * API error / timeout -> "blocked_external_risk" when mandatory (fail closed),
    "needs_approval" when advisory. Never "allow".
  * A cached verdict is only reused while it is fresh (inside its expires_in and max_age_s)
    and only a "proceed" is cached.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Callable, Literal

from .client import GuardResult, VerifyProceedClient, VerifyProceedError

LocalDecision = Literal["allow", "needs_approval", "blocked_daily_cap"]
FinalDecision = Literal["allow", "needs_approval", "blocked_daily_cap", "blocked_external_risk"]


@dataclass(frozen=True)
class GateDecision:
    decision: FinalDecision
    reason: str
    local_decision: str
    external_verdict: str | None
    failure_modes: tuple[str, ...] = ()

    @property
    def may_execute(self) -> bool:
        return self.decision == "allow"


def combine(local: str, external: str | None, *, mandatory: bool, error: str | None = None) -> tuple[FinalDecision, str]:
    """Pure decision table. ``external`` is proceed/wait/block or None (not checked / error)."""
    if local == "blocked_daily_cap":
        return "blocked_daily_cap", "AgentOS daily cap"
    if local not in ("allow", "needs_approval"):
        # Unknown local decision: never execute on something we cannot read.
        return "needs_approval", f"unknown AgentOS decision {local!r}"
    if error is not None:
        if mandatory:
            return "blocked_external_risk", f"external verification unavailable ({error}); failing closed"
        return "needs_approval", f"external verification unavailable ({error}); asking the user"
    if external == "block":
        if mandatory:
            return "blocked_external_risk", "VerifyProceed returned block"
        return "needs_approval", "VerifyProceed returned block; asking the user"
    if external == "wait":
        return "needs_approval", "VerifyProceed still says wait after a fresh re-check"
    if external == "proceed":
        if local == "allow":
            return "allow", "AgentOS limits passed and VerifyProceed returned proceed"
        return "needs_approval", "VerifyProceed returned proceed; AgentOS still requires approval"
    return "needs_approval", "no external verdict"


class ExternalRiskGate:
    def __init__(
        self,
        client: VerifyProceedClient,
        *,
        mandatory: bool = True,
        max_age_s: float = 30.0,
        wait_retry_delay_s: float = 5.0,
        check_manual: bool = False,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], "asyncio.Future"] = asyncio.sleep,
    ):
        self.client = client
        self.mandatory = mandatory
        self.max_age_s = max_age_s
        self.wait_retry_delay_s = wait_retry_delay_s
        self.check_manual = check_manual
        self._clock = clock
        self._sleep = sleep
        self._cache: dict[tuple, GuardResult] = {}

    async def _fresh_guard(self, key: tuple, **kwargs) -> GuardResult:
        cached = self._cache.get(key)
        if cached and cached.verdict == "proceed" and cached.is_fresh(self.max_age_s, now=self._clock()):
            return cached
        self._cache.pop(key, None)
        result = await self.client.guard(**kwargs)
        if result.verdict == "wait":
            await self._sleep(self.wait_retry_delay_s)
            result = await self.client.guard(**kwargs)  # fresh call, never the old wait
        if result.verdict == "proceed":
            self._cache[key] = GuardResult(**{**result.__dict__, "received_at": self._clock()})
        return result

    async def check(
        self,
        *,
        local_decision: str,
        initiator: str,
        action: str,
        chain: str,
        amount_usd: float | None,
        pair_address: str | None = None,
        contract_address: str | None = None,
    ) -> GateDecision:
        if local_decision == "blocked_daily_cap" or (initiator == "manual" and not self.check_manual):
            decision, reason = combine(local_decision, "proceed" if local_decision != "blocked_daily_cap" else None, mandatory=self.mandatory)
            if initiator == "manual" and local_decision != "blocked_daily_cap":
                reason = "manual order: the user's own decision"
            return GateDecision(decision, reason, local_decision, None)

        kwargs = {"action": action, "chain": chain, "amount_usd": amount_usd}
        if pair_address:
            kwargs["pair_address"] = pair_address
        if contract_address:
            kwargs["contract_address"] = contract_address
        key = (action, chain, pair_address, contract_address, round(amount_usd or 0, 2))
        try:
            result = await self._fresh_guard(key, **kwargs)
        except VerifyProceedError as exc:
            decision, reason = combine(local_decision, None, mandatory=self.mandatory, error=exc.reason)
            return GateDecision(decision, reason, local_decision, None, ("verifyproceed_error",))
        decision, reason = combine(local_decision, result.verdict, mandatory=self.mandatory)
        return GateDecision(decision, reason, local_decision, result.verdict, tuple(result.failure_modes))
