# eip3529-refund-sim

A small, dependency-free Python simulator of **EIP-3529**, the London
hard-fork change that slashed EVM gas refunds.

## What EIP-3529 changed

| Refund | Pre-London | London (EIP-3529) |
| --- | ---: | ---: |
| Clearing a storage slot (SSTORE → 0) | 15,000 | 4,800 |
| SELFDESTRUCT | 24,000 | 0 |
| Max refund cap | 1/2 of gas used | 1/5 of gas used |

Generous refunds made "gas tokens" (GST2, CHI) profitable — create
state when gas is cheap, destroy it for a refund when gas is
expensive — while bloating state and making block gas usage hard to
predict. EIP-3529 removed the SELFDESTRUCT refund, cut the
slot-clearing refund, and tightened the cap from quotient 2 to 5.

The 4,800 figure is derived: SSTORE reset cost (5,000, EIP-2200)
minus a cold SLOAD (2,100, EIP-2929) plus the access-list storage-key
cost (1,900, EIP-2930).

## What's inside

`eip3529.py` models both schedules (`LEGACY` and `LONDON`) with:

- `RefundRules` — per-era refund amounts and the cap quotient,
  with `max_refund(gas_used)` and `max_refund_share()`;
- `RefundLedger` — accrue slot clears and SELFDESTRUCTs during a
  transaction, then settle with `refund_for()`, `unused_refund()`
  and `net_gas()`;
- `clears_needed_to_hit_cap()` — how many clears it takes before
  extra refunds are thrown away by the cap;
- `compare()` — settle the same transaction under both schedules;
- `gas_token_saving()` — the gas-token arbitrage, before and after.

## Run it

```bash
python3 eip3529.py            # demo: same tx under both schedules
python3 -m doctest eip3529.py  # run the embedded tests
```

Example — a 200,000-gas transaction clearing 4 slots and
self-destructing once:

```text
pre-London {'accrued': 84000, 'refund': 84000, 'net_gas': 116000}
London (EIP-3529) {'accrued': 19200, 'refund': 19200, 'net_gas': 180800}
refund_lost 64800
```

## License

MIT
