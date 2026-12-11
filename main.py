#!/usr/bin/env python3
"""BTC Ledger v5: concentrated ETH/RAY buy-and-hold with protective stop.

Idea
----
ETH is the structurally lowest-volatility asset and the best single-asset
buy-and-hold, but RAY finished the practice window with slightly MORE BTC
than ETH (1.0911x vs 1.0886x) while its drawdowns do not fully coincide with
ETH's. A static 65% ETH / 35% RAY split therefore finishes with more BTC
than pure ETH and a no-worse worst drawdown: the mix, not timing, is the
edge. No lookahead, no schedule fitted to the window: the split is fixed
before the first line, and every later decision is a rule on the live
price stream only.

Rules
-----
* Step 0: buy 65% of holdings in ETH and 35% in RAY, then hold.
* Per-asset trailing stop: if an asset's close falls 6% below that asset's
  peak close since entry, sell the whole position in that asset.
* Equity guard: if total equity falls 2% below its peak, sell the whole
  position in the asset whose line is being answered.
* Re-entry: at most once per asset, after a 48-step cooldown, only when the
  trend is strongly confirmed (EMA(12) at least 3% above EMA(48) and the
  24-step momentum at least 3%); buy back the same allocation.
* Everything else: hold.

The bot keeps its own ledger (BTC balance, quantities, pending fills) in
exact integers, because the line protocol never reports balances. A fill
settles when its asset's next line arrives, at that line's open; an order
whose asset gets no line at the next step is dropped as rejected.
"""

import json
import sys

PBTC = 10 ** 12
FEE_NUM = 9970
FEE_DEN = 10000

ALLOC = {"ETH": 65, "RAY": 35}
STOP_PCT = 0.06      # trailing stop below the asset's peak close
GUARD_PCT = 0.02     # equity guard below peak total equity
EMA_GAP = 0.03       # re-entry: EMA(12) at least 3% above EMA(48)
MOMENTUM = 0.03      # re-entry: 24-step momentum at least 3%
COOLDOWN = 48        # steps after an exit before a re-entry is allowed


def after_fee(x):
    return (x * FEE_NUM) // FEE_DEN


def value(qty, price):
    return (qty * price) // PBTC


class Bot:
    def __init__(self):
        self.btc = PBTC
        self.qty = {"ETH": 0, "SOL": 0, "RAY": 0}
        self.latest = {}
        # asset -> (side, amount, decided_step); amount is spend (buy) or qty (sell)
        self.pending = {}
        self.t0 = None
        self.peak_eq = PBTC
        self.peak_close = {}
        self.pos = {}
        self.exits = {}
        self.last_exit = {}
        self.bought = {}
        self.closes = {a: [] for a in ALLOC}
        self.ema12 = {}
        self.ema48 = {}

    def step_of(self, t):
        if self.t0 is None:
            self.t0 = t
        return (t - self.t0) // 900000

    def equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0 and a in self.latest:
                e += value(q, self.latest[a])
        return e

    def settle(self, asset, open_price, step):
        """Settle this asset's pending order at its next line's open.
        Stale orders (asset got no line at the next step) were already
        dropped by drop_stale before this runs."""
        if asset not in self.pending:
            return
        side, amount, _decided = self.pending.pop(asset)
        if side == "buy":
            q = (after_fee(amount) * PBTC) // open_price
            if q == 0:
                return
            self.btc -= amount
            self.qty[asset] += q
        else:
            gross = value(amount, open_price)
            self.btc += after_fee(gross)
            self.qty[asset] -= amount

    def drop_stale(self, step):
        for a in list(self.pending):
            if self.pending[a][2] < step - 1:
                del self.pending[a]

    def ema(self, prev, x, n):
        alpha = 2.0 / (n + 1)
        return float(x) if prev is None else prev + alpha * (x - prev)

    def decide(self, line):
        asset = line["asset"]
        t = line["t"]
        open_price = int(line["open"])
        close = int(line["close"])
        step = self.step_of(t)

        self.drop_stale(step)
        self.settle(asset, open_price, step)
        self.latest[asset] = close

        if asset in ALLOC:
            self.closes[asset].append(close)
            self.ema12[asset] = self.ema(self.ema12.get(asset), close, 12)
            self.ema48[asset] = self.ema(self.ema48.get(asset), close, 48)

        eq = self.equity()
        if eq > self.peak_eq:
            self.peak_eq = eq

        if asset not in ALLOC:
            return {"action": "hold"}

        # First line for this asset: deploy the fixed allocation.
        if not self.bought.get(asset):
            self.bought[asset] = True
            self.pos[asset] = True
            self.peak_close[asset] = close
            self.exits[asset] = 0
            self.last_exit[asset] = -10 ** 9
            spend = (eq * ALLOC[asset]) // 100
            self.pending[asset] = ("buy", spend, step)
            return {"action": "buy", "pct": ALLOC[asset]}

        if self.pos.get(asset):
            if close > self.peak_close[asset]:
                self.peak_close[asset] = close
            if close < self.peak_close[asset] * (1 - STOP_PCT):
                return self._exit(asset, eq, step)
            if eq < self.peak_eq * (1 - GUARD_PCT):
                return self._exit(asset, eq, step)
            return {"action": "hold"}

        # Not holding: re-enter at most once, on a strongly confirmed trend.
        if self.exits.get(asset, 0) >= 1 and step - self.last_exit[asset] >= COOLDOWN:
            hist = self.closes[asset]
            if len(hist) >= 25:
                mom = (close - hist[-25]) / hist[-25]
                gap = (self.ema12[asset] - self.ema48[asset]) / self.ema48[asset]
                if gap >= EMA_GAP and mom >= MOMENTUM:
                    self.pos[asset] = True
                    self.peak_close[asset] = close
                    spend = (eq * ALLOC[asset]) // 100
                    self.pending[asset] = ("buy", spend, step)
                    return {"action": "buy", "pct": ALLOC[asset]}
        return {"action": "hold"}

    def _exit(self, asset, eq, step):
        # Sell the whole position in this asset: a 100% sell of holdings
        # always closes the entire position (the engine sells the whole
        # position when the computed quantity reaches it), so use the
        # tracked quantity directly instead of re-deriving it from equity.
        self.pos[asset] = False
        self.last_exit[asset] = step
        self.exits[asset] = self.exits.get(asset, 0) + 1
        have = self.qty[asset]
        if asset in self.pending and self.pending[asset][0] == "sell":
            have -= self.pending[asset][1]
        if have <= 0:
            return {"action": "hold"}
        self.pending[asset] = ("sell", have, step)
        return {"action": "sell", "pct": 100}


def main():
    bot = Bot()
    out = sys.stdout
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            line = json.loads(raw)
        except ValueError:
            out.write(json.dumps({"action": "hold"}) + "\n")
            out.flush()
            continue
        out.write(json.dumps(bot.decide(line)) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
