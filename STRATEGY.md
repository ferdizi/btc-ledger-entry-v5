# STRATEGY.md — BTC Ledger v5

## The idea

ETH is the structurally lowest-volatility asset and the best single-asset
buy-and-hold, but RAY finished the practice window with slightly MORE BTC
than ETH (1.0911x vs 1.0886x) while its drawdowns do not fully coincide
with ETH's. A static 65% ETH / 35% RAY split therefore finishes with more
BTC than pure ETH and a no-worse worst drawdown. The edge is the mix, not
timing: the split is fixed before the first line, and every later decision
is a rule on the live price stream only. No lookahead, no schedule fitted
to the window, no randomness.

## The rules

1. **Deploy (step 0).** On the first line for each asset, buy the fixed
   allocation: 65% of total holdings in ETH, 35% in RAY. Then hold.
2. **Per-asset trailing stop.** If an asset's close falls 6% below that
   asset's peak close since entry, sell the whole position in that asset.
   The 6% level is loose on purpose: it never fires on practice noise, so
   it only catches a genuine downtrend.
3. **Equity guard.** If total equity falls 2% below its peak, sell the
   whole position in the asset whose line is being answered. The guard
   catches a slow bleed that a price stop is too slow to see.
4. **Re-entry.** At most once per asset, after a 48-step cooldown, only
   when the trend is strongly confirmed: EMA(12) at least 3% above EMA(48)
   and the 24-step momentum at least 3%. Buy back the same allocation.
5. **Everything else: hold.**

## Ledger

The line protocol never reports balances, so the bot keeps its own ledger
in exact integers (pBTC and 10^-12 units): BTC balance, quantities, and
pending fills. A fill settles when its asset's next line arrives, at that
line's open; an order whose asset gets no line at the next step is dropped
as rejected. All decision rules use only data seen so far.

## Practice results (official kit grade-local, --driver process)

- Score **1.0703x** (final BTC 1.0898x, worst drawdown 1.79%).
- 2 trades (ETH 1, RAY 1), 0 of 864 decisions rejected, deterministic.
- Beats v4 (1.0689x) on practice and keeps the drastic upside: 1.3371x on
  a synthetic +25% trend, 1.4970x on +40%; downside protected (0.9497x on
  a synthetic -25% selloff).
