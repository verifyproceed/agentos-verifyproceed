"""External risk verification for AgentOS trading, using VerifyProceed Guard.

AgentOS's own guardrails (per-order threshold, daily cap, price impact, approvals)
stay in charge. This layer runs after them and can only make a decision stricter:
it never turns "needs_approval" or "blocked_daily_cap" into "allow".
"""

from .client import GuardResult, VerifyProceedClient, VerifyProceedError
from .gate import ExternalRiskGate, GateDecision, combine

__all__ = [
    "VerifyProceedClient",
    "VerifyProceedError",
    "GuardResult",
    "ExternalRiskGate",
    "GateDecision",
    "combine",
]
