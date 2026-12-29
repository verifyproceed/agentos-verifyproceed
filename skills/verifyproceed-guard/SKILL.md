---
name: verifyproceed-guard
description: "Check external market and network risk with VerifyProceed before an on-chain swap, bridge, approval, transfer or liquidity change: stablecoin peg, pool liquidity and age, rug-pull signals, RPC freshness. Use right before executing any such trade on Base, Ethereum, Arbitrum, Optimism, Polygon or BNB Smart Chain. Returns proceed, wait or block. NOT a replacement for AgentOS's guardrails, approvals or daily cap: it runs before them and can only stop a trade."
homepage: https://verifyproceed.com
triggers: [before swap, before bridge, pre-trade check, depeg check, is it safe to trade, verifyproceed]
provenance:
  origin: third-party
  license: MIT
  maintained_by: VerifyProceed
metadata:
  agentos:
    category: crypto
    risk: low
    capabilities: [network-read]
    requires:
      anyBins: ["python3", "python"]
      env:
        - name: VERIFYPROCEED_API_KEY
          description: VerifyProceed API key (100 free calls/month). Get one at https://verifyproceed.com/get-api-key
          url: https://verifyproceed.com/get-api-key
          secret: true
---

# VerifyProceed Guard: external risk check before a trade

One script, Python 3 stdlib only, no install step. It never signs, never sees a key
other than the VerifyProceed API key, and never sends a transaction.

## When to use it

Right before executing a swap, bridge, approval, transfer or liquidity change, run:

```sh
python3 {baseDir}/scripts/guard_check.py --action swap --chain base --amount-usd 50 --pair-address 0x...
```

`--action` is one of swap, transfer, bridge, yield_deposit, generic, approve, mint, stake,
add_liquidity, contract_call. Add `--pair-address` for swaps and liquidity changes (it unlocks the
liquidity, pool-age and rug-pull checks), `--contract-address` for mint, stake or contract_call, and
`--spender` with `--approval-amount` for approvals.

## How to act on the result

The script prints one JSON line and exits with:

| Exit | verdict | What to do |
| --- | --- | --- |
| 0 | proceed | Continue with the trade. AgentOS's own guardrails, approvals and daily cap still apply. |
| 10 | wait | Don't trade now. Tell the user, and check again later with a fresh call. Never reuse an old result. |
| 20 | block | Don't trade. Tell the user the reason and `failure_modes`. |
| 30 | could not verify | Don't trade. Fail closed: a timeout, network error, missing key or bad response is never a green light. |

Never treat anything other than exit 0 as permission to trade, and never use this result to skip an
AgentOS approval or limit.

## Notes

- Each check is one API call (100 free per month with a key).
- Coverage per action and chain: `GET https://api.verifyproceed.com/v1/coverage`.
- Robinhood Chain has no default network check in VerifyProceed yet.
