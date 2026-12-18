"""EIP-3529 gas-refund reduction simulator (London hard fork).

Before London, a transaction could earn large gas refunds:

* clearing a storage slot (SSTORE to zero): 15,000 gas refund;
* SELFDESTRUCT: 24,000 gas refund;
* total refund capped at half the gas used (quotient 2).

That made "gas tokens" (GST2, CHI) profitable: mint/clear state when gas
was cheap, burn it for a refund when gas was expensive, which also
bloated state and made block gas usage hard to predict.

EIP-3529 (London, August 2021) cut refunds hard:

* SELFDESTRUCT refund removed entirely (24,000 -> 0);
* SSTORE-clear refund cut to 4,800 gas;
* max refund capped at one fifth of gas used (quotient 2 -> 5).

The 4,800 figure is derived, not arbitrary: it is the SSTORE reset
cost minus a cold SLOAD plus the access-list storage-key cost
(5,000 - 2,100 + 1,900), so clearing a slot can no longer refund more
than re-creating it would plausibly cost.

Pure Python, no dependencies. Run the doctests with:

    python3 -m doctest eip3529.py -v
"""

from dataclasses import dataclass
from math import ceil

# --- EIP-3529 derivation constants -------------------------------------------
SSTORE_RESET_GAS = 5_000          # EIP-2200: resetting a dirty slot
COLD_SLOAD_COST = 2_100           # EIP-2929: cold storage access
ACCESS_LIST_STORAGE_KEY_COST = 1_900  # EIP-2930: per storage key


def sstore_clear_refund_derivation() -> int:
    """The London SSTORE-clear refund, from its three components.

    >>> sstore_clear_refund_derivation()
    4800
    """
    return SSTORE_RESET_GAS - COLD_SLOAD_COST + ACCESS_LIST_STORAGE_KEY_COST


@dataclass(frozen=True)
class RefundRules:
    """Refund schedule for one era of the EVM."""

    name: str
    sstore_clear_refund: int
    selfdestruct_refund: int
    max_refund_quotient: int  # refund <= gas_used // quotient

    def max_refund(self, gas_used: int) -> int:
        """Largest refund allowed for a transaction using ``gas_used``.

        >>> LEGACY.max_refund(100_000)
        50000
        >>> LONDON.max_refund(100_000)
        20000
        >>> LONDON.max_refund(0)
        0
        """
        if gas_used < 0:
            raise ValueError("gas_used cannot be negative")
        return gas_used // self.max_refund_quotient

    def max_refund_share(self) -> float:
        """Refund cap as a fraction of gas used.

        >>> LEGACY.max_refund_share()
        0.5
        >>> LONDON.max_refund_share()
        0.2
        """
        return 1 / self.max_refund_quotient


LEGACY = RefundRules(
    name="pre-London",
    sstore_clear_refund=15_000,
    selfdestruct_refund=24_000,
    max_refund_quotient=2,
)

LONDON = RefundRules(
    name="London (EIP-3529)",
    sstore_clear_refund=sstore_clear_refund_derivation(),
    selfdestruct_refund=0,
    max_refund_quotient=5,
)


class RefundLedger:
    """Accrues refundable events during one transaction, then settles.

    >>> tx = RefundLedger(LONDON)
    >>> tx.clear_slot(3)
    14400
    >>> tx.selfdestruct()
    14400
    >>> tx.accrued
    14400
    >>> tx.refund_for(100_000)
    14400
    >>> tx.net_gas(100_000)
    85600
    """

    def __init__(self, rules: RefundRules) -> None:
        self.rules = rules
        self.accrued = 0
        self.slots_cleared = 0
        self.selfdestructs = 0

    def clear_slot(self, count: int = 1) -> int:
        """Record clearing ``count`` storage slots; return total accrued.

        >>> RefundLedger(LEGACY).clear_slot(2)
        30000
        """
        if count < 0:
            raise ValueError("count cannot be negative")
        self.slots_cleared += count
        self.accrued += count * self.rules.sstore_clear_refund
        return self.accrued

    def selfdestruct(self, count: int = 1) -> int:
        """Record ``count`` SELFDESTRUCTs; return total accrued.

        Worth 24,000 each before London, nothing after:

        >>> RefundLedger(LEGACY).selfdestruct()
        24000
        >>> RefundLedger(LONDON).selfdestruct()
        0
        """
        if count < 0:
            raise ValueError("count cannot be negative")
        self.selfdestructs += count
        self.accrued += count * self.rules.selfdestruct_refund
        return self.accrued

    def refund_for(self, gas_used: int) -> int:
        """Refund actually paid: accrued, capped by the quotient rule.

        >>> tx = RefundLedger(LEGACY)
        >>> tx.clear_slot(10)
        150000
        >>> tx.refund_for(100_000)   # capped at half of gas used
        50000
        >>> tx.unused_refund(100_000)
        100000
        """
        return min(self.accrued, self.rules.max_refund(gas_used))

    def unused_refund(self, gas_used: int) -> int:
        """Accrued refund thrown away by the cap."""
        return self.accrued - self.refund_for(gas_used)

    def net_gas(self, gas_used: int) -> int:
        """Gas actually charged after the refund is applied."""
        return gas_used - self.refund_for(gas_used)


def clears_needed_to_hit_cap(gas_used: int, rules: RefundRules) -> int:
    """Slot clears needed for accrued refund to reach the cap.

    The cap itself shrank 2.5x in London *and* each clear pays ~3.1x
    less, so hitting the cap takes far more clears than before:

    >>> clears_needed_to_hit_cap(100_000, LEGACY)
    4
    >>> clears_needed_to_hit_cap(100_000, LONDON)
    5
    >>> clears_needed_to_hit_cap(0, LONDON)
    0
    """
    cap = rules.max_refund(gas_used)
    if cap == 0:
        return 0
    return ceil(cap / rules.sstore_clear_refund)


def compare(gas_used: int, slots_cleared: int, selfdestructs: int = 0) -> dict:
    """Settle the same transaction under both refund schedules.

    >>> result = compare(200_000, slots_cleared=4, selfdestructs=1)
    >>> result["pre-London"]
    {'accrued': 84000, 'refund': 84000, 'net_gas': 116000}
    >>> result["London (EIP-3529)"]
    {'accrued': 19200, 'refund': 19200, 'net_gas': 180800}
    >>> result["refund_lost"]
    64800
    """
    out = {}
    for rules in (LEGACY, LONDON):
        ledger = RefundLedger(rules)
        ledger.clear_slot(slots_cleared)
        ledger.selfdestruct(selfdestructs)
        out[rules.name] = {
            "accrued": ledger.accrued,
            "refund": ledger.refund_for(gas_used),
            "net_gas": ledger.net_gas(gas_used),
        }
    out["refund_lost"] = out[LEGACY.name]["refund"] - out[LONDON.name]["refund"]
    return out


def gas_token_saving(gas_used: int, tokens_burned: int,
                     rules: RefundRules) -> int:
    """Refund from burning gas tokens (each frees one storage slot).

    This is the arbitrage EIP-3529 killed: the same burn that once
    refunded half a transaction now refunds at most a fifth, at a
    third of the per-slot rate.

    >>> gas_token_saving(100_000, 10, LEGACY)
    50000
    >>> gas_token_saving(100_000, 10, LONDON)
    20000
    >>> gas_token_saving(100_000, 2, LONDON)
    9600
    """
    ledger = RefundLedger(rules)
    ledger.clear_slot(tokens_burned)
    return ledger.refund_for(gas_used)


if __name__ == "__main__":
    demo = compare(200_000, slots_cleared=4, selfdestructs=1)
    for era, figures in demo.items():
        print(era, figures)
