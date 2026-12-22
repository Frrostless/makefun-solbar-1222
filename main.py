"""Hourly Solana paper-trading bot (agent-fun/bars-replay/v1), by Lime.

Strategy: a liquid core plus a momentum tilt.
- Core: BASE_WEIGHT of equity split evenly across the liquid names
  (SOL, WETH, JITOSOL, RAY), scaled by market breadth (the share of
  symbols in an uptrend), so exposure shrinks in a broad downtrend.
- Tilt: the top-K symbols by volatility-adjusted momentum (fast and
  slow lookbacks, price above its slow average, hourly volatility
  under a cap) share TILT_WEIGHT, inverse-volatility weighted.
- Per-symbol weight is capped well under the harness cap; rebalancing
  happens every REBALANCE_BARS bars and only outside a drift band, to
  keep fees and pool impact small. A position down STOP_LOSS from its
  cost is sold in full and the symbol sits out a cooldown.
- Orders decided on a bar fill at the next bar's open (harness rule);
  only bars already received are ever used. No network, no clock, no
  randomness: two runs produce identical replies.
- This variant leans harder on the tilt sleeve and uses shorter
  lookbacks than the core-heavy sibling, so it reacts faster to a
  momentum turn while the breadth scale still trims total exposure
  when few symbols are in an uptrend.
"""

import json
import math
import sys

FAST = 6
SLOW = 18
TOP_K = 3
REBALANCE_BARS = 8
BASE_WEIGHT = 0.40
TILT_WEIGHT = 0.45
MAX_WEIGHT = 0.22
STOP_LOSS = 0.06
COOLDOWN_BARS = 12
DRIFT_BAND = 0.035          # fraction of equity before a resize trades
VOL_CAP = 0.03              # max hourly log-return stdev to be tilt-eligible
MIN_TRADE_USDC = 25.0
MAX_SLIPPAGE_BPS = 300
MAX_IMPACT_BPS = 50
CORE = ("SOL", "WETH", "JITOSOL", "RAY")


class Bot:
    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.scale = {s["symbol"]: (s["price_scale"], s["qty_scale"]) for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.max_weight_bps = hello["caps"]["max_weight_bps"]
        self.max_orders = hello["caps"]["max_orders_per_bar"]
        self.warmup = hello.get("warmup_bars", 0)
        self.closes = {s: [] for s in self.symbols}
        self.depth = {}          # symbol -> latest close pool depths, USDC floats
        self.cooldown_until = {}
        self.counter = 0

    def price(self, symbol, raw):
        return int(raw) / 10 ** self.scale[symbol][0]

    def value_usdc(self, symbol, qty_raw):
        """Position value in USDC at the latest close."""
        if not self.closes[symbol] or qty_raw <= 0:
            return 0.0
        qty = qty_raw / 10 ** self.scale[symbol][1]
        return qty * self.closes[symbol][-1]

    def impact_capped(self, symbol, amount_usdc):
        """Shrink a buy so estimated constant-product impact stays bounded."""
        depths = self.depth.get(symbol)
        if not depths:
            return amount_usdc
        inv = sum(1.0 / d for d in depths if d > 0)
        if inv <= 0:
            return amount_usdc
        limit = (MAX_IMPACT_BPS / 10000.0) / inv
        return min(amount_usdc, limit)

    def order(self, side, symbol, amount_key, amount):
        self.counter += 1
        return {"side": side, "client_id": "o%d" % self.counter, "symbol": symbol,
                 amount_key: str(int(amount)), "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def targets(self, seq):
        """Desired weight per symbol, or None while history is too short."""
        ready = [s for s in self.symbols if len(self.closes[s]) > SLOW]
        if len(ready) < 3:
            return None
        breadth = 0
        scored = []
        for s in ready:
            h = self.closes[s]
            fast_ret = h[-1] / h[-1 - FAST] - 1.0
            slow_ret = h[-1] / h[-1 - SLOW] - 1.0
            sma = sum(h[-SLOW:]) / SLOW
            rets = [math.log(h[i] / h[i - 1]) for i in range(max(1, len(h) - 24), len(h))]
            mean = sum(rets) / len(rets)
            vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets)) if len(rets) > 2 else 0.01
            if h[-1] > sma and slow_ret > 0:
                breadth += 1
            if (fast_ret > 0 and slow_ret > 0 and h[-1] > sma and vol < VOL_CAP
                    and seq >= self.cooldown_until.get(s, 0)):
                scored.append((s, (0.6 * fast_ret + 0.4 * slow_ret) / max(vol, 0.002), vol))
        scale = 0.35 + 0.65 * breadth / len(self.symbols)
        weights = {}
        core = [s for s in CORE if s in ready]
        for s in core:
            weights[s] = BASE_WEIGHT * scale / len(core)
        scored.sort(key=lambda item: -item[1])
        tilt = scored[:TOP_K]
        if tilt:
            inv = {s: 1.0 / max(vol, 0.003) for s, _, vol in tilt}
            total = sum(inv.values())
            for s, _, _ in tilt:
                weights[s] = weights.get(s, 0.0) + TILT_WEIGHT * scale * inv[s] / total
        cap = min(MAX_WEIGHT, self.max_weight_bps / 10000.0 - 0.01)
        return {s: min(w, cap) for s, w in weights.items()}

    def on_batch(self, batch):
        seq = batch["seq"]
        for bar in batch["bars"]:
            s = bar["symbol"]
            if s in self.closes:
                self.closes[s].append(self.price(s, bar["c"]))
                self.depth[s] = [int(d) / 1e6 for d in bar["c_depth"]]
        if seq < self.warmup:
            return []
        account = batch["account"]
        cash = int(account["cash_quote_units"]) / 10 ** self.quote_scale
        equity = int(account["equity_quote_units"]) / 10 ** self.quote_scale
        held = {p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]) / 10 ** self.quote_scale)
                 for p in account["positions"]}
        orders = []
        stopped = set()
        for s, (qty, cost) in held.items():
            if cost > 0 and self.value_usdc(s, qty) < cost * (1.0 - STOP_LOSS):
                orders.append(self.order("sell", s, "qty", qty))
                stopped.add(s)
                self.cooldown_until[s] = seq + COOLDOWN_BARS
        local = seq - self.warmup
        if local < SLOW or local % REBALANCE_BARS != 0:
            return orders[:self.max_orders]
        weights = self.targets(seq)
        if weights is None:
            return orders[:self.max_orders]
        for s, (qty, cost) in held.items():
            if s in stopped:
                continue
            value = self.value_usdc(s, qty)
            target = weights.get(s, 0.0) * equity
            if target < MIN_TRADE_USDC and value >= MIN_TRADE_USDC:
                orders.append(self.order("sell", s, "qty", qty))
            elif value > target + DRIFT_BAND * equity:
                sell_qty = int(qty * (value - target) / value)
                if sell_qty > 0:
                    orders.append(self.order("sell", s, "qty", sell_qty))
        budget = cash  # sell proceeds do not fund buys in the same reply
        for s in sorted(weights, key=lambda x: -weights[x]):
            if s in stopped or budget < MIN_TRADE_USDC:
                continue
            value = self.value_usdc(s, held[s][0]) if s in held else 0.0
            gap = weights[s] * equity - value
            if gap <= DRIFT_BAND * equity:
                continue
            amount = self.impact_capped(s, min(gap, budget))
            if amount < MIN_TRADE_USDC:
                continue
            units = int(amount * 10 ** self.quote_scale)
            orders.append(self.order("buy", s, "notional_quote_units", units))
            budget -= amount
        return orders[:self.max_orders]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg) if bot else []
            out.write(json.dumps({"type": "reply", "seq": msg["seq"], "orders": orders},
                                   separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return
        # Unknown message types are ignored rather than crashing the
        # reply loop; only hello/batch/done drive the strategy.


if __name__ == "__main__":
    main()
