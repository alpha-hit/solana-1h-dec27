#!/usr/bin/env python3
"""Tidegauge: breadth-throttled momentum tilt on hourly paper bars.

Bounty: Solana 1H Bar Paper Sprint (Dec 27), bars-replay/v1,
bars-forward-72h, ranked by net_pnl against buy-and-hold, at
least 8 trades, 25% drawdown ceiling, per-name cap 25% of
equity (max_weight_bps 2500), 10 bps fee + 5 bps slippage,
one-bar fill latency. Paper money only: no network, no wallet.

Protocol: NDJSON on stdin/stdout. A hello message names the
symbols and scales; each batch message carries one new bar per
symbol plus the account; the reply carries orders for that bar.

Three strategy variants were considered for this window:
1. Top-2 momentum chase, rebalanced every 4 bars. Rejected:
   the 25% per-name cap wastes half the book, and hourly
   chasing pays the ~30 bps round-trip fee stack too often.
2. Mean-reversion dip buying (buy the name furthest below its
   14-bar mean). Rejected: it fights the trend, and the prize
   bar is beating buy-and-hold, which wins exactly when the
   tape trends up and dips keep dipping.
3. Breadth-throttled momentum tilt (this bot). Cash cannot
   beat a rising baseline, so stay invested in a small basket,
   tilt toward names whose 2h/6h/14h drift is strong relative
   to their own hourly volatility and to the basket, and let
   breadth (share of names rising over 6h) throttle exposure
   smoothly between about one-third and fully invested: in a
   falling tape, holding less of the basket is the cheapest
   way to beat holding all of it.

Turnover is rationed (rebalance every 12 bars, a no-trade band,
a minimum order fraction) because every round trip costs
roughly 30 bps. Only trailing-stop and deep-negative exits
trade off-schedule, plus a drawdown brake at 15%, well inside
the 25% ceiling. A late min-trades guard forces a rebalance
if too few orders have been issued, so the 8-trade floor is
met even on a flat tape; no fresh buys open in the last bars
unless that floor is still at risk.

Deterministic: fixed constants, sorted iteration, no clock,
no randomness, only closes already seen (no lookahead).
"""

import json
import math
import sys

HORIZONS = ((2, 0.25), (6, 0.45), (14, 0.30))
REBALANCE_EVERY = 12
MAX_NAMES = 4
MAX_WEIGHT = 0.24
NO_TRADE_BAND = 0.07
MIN_ORDER_FRAC = 0.03
MIN_NOTIONAL = 1_000_000  # quote units (micro-USDC): $1 floor
MAX_SLIPPAGE_BPS = 100
MAX_ORDERS = 16
WINDOW_BARS = 72


def hourly_vol(closes, window=14):
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:])
            if a > 0 and b > 0][-window:]
    if len(rets) < 2:
        return 0.012
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return min(0.09, max(0.0025, math.sqrt(var)))


def drift(closes):
    """Volatility-normalised multi-horizon drift; None if short."""
    if len(closes) < 4:
        return None
    vol = hourly_vol(closes)
    total = weight_seen = 0.0
    for horizon, weight in HORIZONS:
        span = min(horizon, len(closes) - 1)
        if span < 2:
            continue
        move = math.log(closes[-1] / closes[-1 - span])
        total += weight * move / (vol * math.sqrt(span))
        weight_seen += weight
    if not weight_seen:
        return None
    score = total / weight_seen
    # Exhaustion guard: far above the 14-bar mean, give some back.
    tail = closes[-14:]
    mean_price = sum(tail) / len(tail)
    if mean_price > 0:
        stretch = math.log(closes[-1] / mean_price) / (vol * math.sqrt(7))
        if stretch > 2.0:
            score -= 0.3 * (stretch - 2.0)
    return score


def median(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


class Tidegauge:
    def __init__(self):
        self.symbols = []
        self.price_scale = {}
        self.qty_scale = {}
        self.quote_scale = 6
        self.closes = {}
        self.peak_equity = None
        self.holding_peak = {}
        self.cooldown_until = -1
        self.counter = 0
        self.orders_issued = 0

    def next_id(self, seq):
        self.counter += 1
        return "tg%d-%d" % (seq, self.counter)

    def position_value(self, pos):
        sym = pos["symbol"]
        hist = self.closes.get(sym) or []
        if not hist or hist[-1] <= 0:
            return float(pos.get("cost_quote_units", 0))
        qty = int(pos["qty"]) / (10 ** self.qty_scale.get(sym, 0))
        price = hist[-1] / (10 ** self.price_scale.get(sym, 0))
        return qty * price * (10 ** self.quote_scale)

    def scores(self):
        out = {}
        for sym in self.symbols:
            value = drift(self.closes.get(sym, []))
            if value is not None:
                out[sym] = value
        if out:
            centre = median(list(out.values()))
            for sym in out:  # half absolute, half relative strength
                out[sym] = 0.5 * out[sym] + 0.5 * (out[sym] - centre)
        return out

    def exposure(self):
        moves = []
        for sym in self.symbols:
            hist = self.closes.get(sym, [])
            if len(hist) >= 5:
                span = min(6, len(hist) - 1)
                moves.append(math.log(hist[-1] / hist[-1 - span]))
        if not moves:
            return 0.9
        breadth = sum(1 for m in moves if m > 0) / len(moves)
        level = 0.66 + 0.6 * (breadth - 0.5) + 5.0 * median(moves)
        if breadth >= 5.0 / 7.0:
            level = max(level, 0.97)
        vols = [hourly_vol(self.closes[s]) for s in self.symbols
                if len(self.closes.get(s, [])) >= 5]
        if vols and median(vols) > 0.02:
            level *= 0.85
        return max(0.34, min(0.98, level))

    def target_weights(self, seq):
        scores = self.scores()
        if not scores:
            names = [s for s in self.symbols if self.closes.get(s)]
            if not names:
                return {}, scores
            each = min(0.16, 0.95 / len(names))
            return {s: each for s in names}, scores
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        chosen = [(s, v) for s, v in ranked[:MAX_NAMES] if v > -0.8]
        if len(chosen) < 2:
            chosen = ranked[:2]
        level = self.exposure()
        if seq < 3:
            level = max(level, 0.82)
        raw = {}
        for sym, value in chosen:
            vol = hourly_vol(self.closes[sym])
            raw[sym] = math.exp(0.55 * max(-1.5, min(1.5, value))) / (vol ** 0.25)
        weights, remaining, pool = {}, level, dict(raw)
        while pool and remaining > 1e-9:
            total = sum(pool.values())
            capped = [s for s, w in pool.items()
                      if remaining * w / total > MAX_WEIGHT]
            if not capped:
                for s, w in pool.items():
                    weights[s] = remaining * w / total
                break
            for s in capped:
                weights[s] = MAX_WEIGHT
                remaining -= MAX_WEIGHT
                del pool[s]
        return weights, scores

    def decide(self, batch):
        seq = int(batch.get("seq", 0))
        account = batch.get("account", {})
        equity = float(account.get("equity_quote_units", 0))
        cash = float(account.get("cash_quote_units", 0))
        positions = {p["symbol"]: p for p in account.get("positions", [])}
        if equity <= 0:
            return []
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
        drawdown = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0
        orders = []

        def sell(sym, fraction=1.0):
            pos = positions.get(sym)
            if not pos:
                return
            qty = int(pos["qty"])
            sell_qty = qty if fraction >= 1.0 else int(qty * fraction)
            if sell_qty <= 0:
                return
            orders.append({"side": "sell", "client_id": self.next_id(seq),
                           "symbol": sym, "qty": str(sell_qty),
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            if fraction >= 1.0:
                positions.pop(sym, None)
                self.holding_peak.pop(sym, None)

        if drawdown >= 0.15 and positions:
            for sym in sorted(list(positions)):
                sell(sym)
            self.cooldown_until = seq + 5
            self.peak_equity = equity
            self.orders_issued += len(orders)
            return orders[:MAX_ORDERS]
        if seq <= self.cooldown_until:
            return []

        targets, scores = self.target_weights(seq)
        if drawdown >= 0.10:
            targets = {s: w * 0.55 for s, w in targets.items()}

        for sym in sorted(list(positions)):
            hist = self.closes.get(sym) or []
            if hist:
                peak = max(self.holding_peak.get(sym, hist[-1]), hist[-1])
                self.holding_peak[sym] = peak
                if hist[-1] < 0.89 * peak:
                    sell(sym)
                    continue
            if scores.get(sym, 0.0) < -2.4:
                sell(sym)

        # Min-trades insurance: if the order count is still low
        # late in the 72-bar window, rebalance off-schedule with
        # a tight band so the 8-trade floor is safely cleared.
        late_shortfall = seq >= 40 and self.orders_issued < 12
        # Cash-drag guard: sale proceeds land a bar after the
        # sell order, so a rotation can leave a quarter of the
        # book in cash until the next scheduled rebalance.
        # Cash that heavy cannot beat buy-and-hold in a rising
        # tape, so redeploy it off-schedule (buys only; the
        # sell side below still respects the band).
        cash_heavy = cash > 0.22 * equity
        off_schedule = bool(positions) and seq % REBALANCE_EVERY != 0
        if off_schedule and not late_shortfall and not cash_heavy:
            self.orders_issued += len(orders)
            return orders[:MAX_ORDERS]
        if not targets:
            self.orders_issued += len(orders)
            return orders[:MAX_ORDERS]

        band = 0.02 if late_shortfall else NO_TRADE_BAND
        for sym in sorted(list(positions)):
            current = self.position_value(positions[sym]) / equity
            goal = targets.get(sym, 0.0)
            if goal <= 0.001:
                sell(sym)
            elif current - goal > band and current > 0:
                sell(sym, fraction=min(1.0, (current - goal) / current))

        # No fresh buys in the final bars: a position opened at
        # bar 69 pays the fee stack for almost no holding time,
        # unless the min-trades floor is still at risk.
        if seq >= WINDOW_BARS - 4 and self.orders_issued >= 8:
            self.orders_issued += len(orders)
            return orders[:MAX_ORDERS]

        spent = 0.0
        for sym in sorted(targets, key=lambda s: (-targets[s], s)):
            if len(orders) >= MAX_ORDERS - 2:
                break
            pos = positions.get(sym)
            current = self.position_value(pos) / equity if pos else 0.0
            gap = targets[sym] - current
            if gap <= 0 or (pos and gap < band):
                continue
            notional = gap * equity
            if notional < MIN_ORDER_FRAC * equity:
                continue
            notional = min(notional, max(0.0, cash - spent) * 0.995)
            if notional < MIN_NOTIONAL:
                continue
            spent += notional
            orders.append({"side": "buy", "client_id": self.next_id(seq),
                           "symbol": sym,
                           "notional_quote_units": str(int(notional)),
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
        self.orders_issued += len(orders)
        return orders[:MAX_ORDERS]

    def handle(self, msg):
        kind = msg.get("type")
        if kind == "hello":
            self.quote_scale = int(msg.get("capital", {}).get("quote_scale", 6))
            for entry in msg.get("symbols", []):
                sym = entry["symbol"]
                if sym not in self.symbols:
                    self.symbols.append(sym)
                self.price_scale[sym] = int(entry.get("price_scale", 0))
                self.qty_scale[sym] = int(entry.get("qty_scale", 0))
                self.closes.setdefault(sym, [])
            return None
        if kind == "batch":
            for bar in msg.get("bars", []):
                sym = bar["symbol"]
                if sym not in self.closes:
                    self.closes[sym] = []
                    self.symbols.append(sym)
                self.closes[sym].append(float(int(bar["c"])))
            return {"type": "reply", "seq": int(msg.get("seq", 0)),
                    "orders": self.decide(msg)}
        return None


def main():
    bot = Tidegauge()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        reply = bot.handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        if msg.get("type") == "done":
            break


if __name__ == "__main__":
    main()
