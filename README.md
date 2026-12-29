# AgentOS × VerifyProceed: external risk check before agent trades

Adds an independent pre-trade check from [VerifyProceed Guard](https://verifyproceed.com) to
[AgentOS](https://github.com/use-agent-os/agent-os): stablecoin peg, pool liquidity and age,
rug-pull signals and RPC freshness, checked right before a swap, bridge or approval. It never
replaces AgentOS's guardrails, approvals or daily cap, and it can only stop a trade.

Two parts:

1. **`skills/verifyproceed-guard`**: an AgentOS skill you can install today, the route AgentOS supports
   for third-party services. No change to AgentOS.
2. **`verifyproceed_agentos`**: a Python package showing how the same check could be enforced in code,
   after AgentOS's guardrails decide, for anyone running a fork.

## Install the skill

```sh
agentos skills install https://github.com/verifyproceed/agentos-verifyproceed/tree/main/skills/verifyproceed-guard
```

Set `VERIFYPROCEED_API_KEY` (100 free calls a month at https://verifyproceed.com/get-api-key). Before a
trade, the agent runs `guard_check.py` and continues only on exit code 0 (`proceed`). A wait, a block,
a timeout or any error means no trade. See `skills/verifyproceed-guard/SKILL.md`.

A skill is something the agent chooses to run, so it can't force a check. Part 2 shows what enforcement in
code looks like.

## Part 2: enforcing the check in code

### What it does

AgentOS already decides every agent order with code-enforced limits
(`src/agentos/trading/guardrails.py`): per-order approval threshold, daily cap, price impact.
Those answer "is this order within the user's limits?". They don't look at the outside world:
a stablecoin losing its peg, a thin or brand-new pool, a lagging RPC. VerifyProceed checks those.

| AgentOS decision | VerifyProceed | Result |
| --- | --- | --- |
| `blocked_daily_cap` | (not called) | `blocked_daily_cap` |
| `allow` | `proceed` | `allow`: executes |
| `allow` | `block` | `blocked_external_risk` (or `needs_approval` in advisory mode) |
| `allow` | `wait` | fresh re-check after 5 s; still `wait` → `needs_approval` |
| `allow` | error / timeout / bad response | `blocked_external_risk` (fail closed; `needs_approval` in advisory mode) |
| `needs_approval` | anything | `needs_approval` or stricter: the human still decides |
| manual order | (not called by default) | AgentOS's decision |

A `proceed` is reused only while it is fresh: inside its own `expires_in` **and** `max_age_s` (default 30 s).
A `wait` or `block` is never cached.

### Where it plugs into AgentOS

`TradingService` in `src/agentos/trading/service.py` computes the swap verdict in its async order
path, right after:

```python
verdict = self._verdict(initiator=..., value=value, record=record, quote=quote, ...)
```

Because that path is async, the gate can be awaited there:

```python
gate_result = await self.external_gate.check(
    local_decision=verdict.decision, initiator=str(row["initiator"]),
    action="swap", chain=chain_name, amount_usd=value, pair_address=pool_address,
)
# then treat gate_result.decision exactly like verdict.decision,
# with "blocked_external_risk" handled like "blocked_daily_cap" (order rejected)
```

Bridges (`evaluate_bridge`) work the same way with `action="bridge"`. AgentOS doesn't take vendor
integrations into its own repo, so this is for forks and for reference; the skill above is the supported route.

### Run it

```powershell
pip install httpx pytest
python -m pytest -q tests          # 33 tests, no network
python examples/demo.py            # prints the decision for 5 scenarios
```

The last 4 tests run against AgentOS's real `guardrails.py`. They look for a checkout at
`../agent-os`, or set `AGENTOS_GUARDRAILS` to the file's path. Without it they're skipped.

To call the live API, get a free key (100 calls/month) at https://verifyproceed.com/get-api-key and use
`VerifyProceedClient(api_key)`. It calls `POST https://api.verifyproceed.com/v1/acp/guard`.

### What it doesn't do

- It doesn't sign, submit or simulate transactions, and never sees a private key.
- It doesn't replace AgentOS's limits, approvals or vault. It adds one more reason to stop.
- VerifyProceed's contract-verification check covers Base only, and Chainlink-verified prices
  exist only for some assets (see https://api.verifyproceed.com/v1/coverage).
