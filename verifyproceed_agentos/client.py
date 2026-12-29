"""Minimal async client for VerifyProceed Guard.

Endpoint and schema match the deployed API (https://api.verifyproceed.com):
  POST /v1/acp/guard   with  Authorization: Bearer vp_...   (100 free calls/month)
  body: {"action": ..., "chain": ..., "amount_usd": ..., "pair_address": ..., "strict_mode": true}
  200:  {"verdict": "proceed"|"wait"|"block", "confidence", "risk", "expires_in",
         "decision": {...}, "evidence": [...], "failure_modes": [...]}
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

Verdict = Literal["proceed", "wait", "block"]
DEFAULT_BASE_URL = "https://api.verifyproceed.com"
VALID_ACTIONS = {
    "swap", "transfer", "bridge", "yield_deposit", "generic",
    "approve", "mint", "stake", "add_liquidity", "contract_call",
}


class VerifyProceedError(Exception):
    """The API could not give a usable verdict (network, HTTP, auth, schema)."""

    def __init__(self, reason: str, status: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.status = status


@dataclass(frozen=True)
class GuardResult:
    verdict: Verdict
    confidence: float
    risk: str
    expires_in: int
    failure_modes: list[str] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    received_at: float = field(default_factory=time.monotonic)

    def is_fresh(self, max_age_s: float, now: float | None = None) -> bool:
        """A verdict is usable only inside both its own expires_in and our max age."""
        age = (now if now is not None else time.monotonic()) - self.received_at
        return age < min(float(self.expires_in), float(max_age_s))


class VerifyProceedClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout_s: float = 8.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not api_key:
            raise ValueError("VerifyProceed api_key is required (get one at https://verifyproceed.com/get-api-key)")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_s
        self._transport = transport

    async def guard(
        self,
        *,
        action: str,
        chain: str = "base",
        amount_usd: float | None = None,
        pair_address: str | None = None,
        contract_address: str | None = None,
        spender: str | None = None,
        approval_amount: str | None = None,
    ) -> GuardResult:
        if action not in VALID_ACTIONS:
            raise ValueError(f"unsupported action {action!r}")
        body: dict[str, Any] = {"action": action, "chain": chain, "strict_mode": True}
        for key, value in {
            "amount_usd": amount_usd,
            "pair_address": pair_address,
            "contract_address": contract_address,
            "spender": spender,
            "approval_amount": approval_amount,
        }.items():
            if value is not None:
                body[key] = value

        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as http:
                resp = await http.post(
                    f"{self._base_url}/v1/acp/guard",
                    json=body,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                )
        except httpx.TimeoutException:
            raise VerifyProceedError("timeout")
        except httpx.HTTPError as exc:
            raise VerifyProceedError(f"unreachable: {type(exc).__name__}")

        if resp.status_code == 402:
            raise VerifyProceedError("api key missing or invalid", 402)
        if resp.status_code == 429:
            raise VerifyProceedError("monthly free calls used up", 429)
        if resp.status_code != 200:
            raise VerifyProceedError(f"http {resp.status_code}", resp.status_code)
        try:
            data = resp.json()
        except ValueError:
            raise VerifyProceedError("response is not JSON", 200)

        verdict = data.get("verdict")
        if verdict not in ("proceed", "wait", "block"):
            raise VerifyProceedError("response has no valid verdict", 200)
        try:
            return GuardResult(
                verdict=verdict,
                confidence=float(data.get("confidence", 0.0)),
                risk=str(data.get("risk", "high")),
                expires_in=max(0, int(data.get("expires_in", 0))),
                failure_modes=[str(m) for m in data.get("failure_modes", [])],
                evidence=list(data.get("evidence", [])),
            )
        except (TypeError, ValueError):
            raise VerifyProceedError("response fields have the wrong types", 200)
