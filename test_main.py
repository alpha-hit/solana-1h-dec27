#!/usr/bin/env python3
"""Synthetic bars-replay test: protocol, validity, determinism, min trades."""
import json, math, subprocess, sys

SYMS = ["FARTCOIN","JITOSOL","POPCAT","RAY","SOL","WETH","WIF"]

def run(seed_offset=0):
    msgs = [{"type":"hello","capital":{"quote_scale":6},
             "symbols":[{"symbol":s,"price_scale":6,"qty_scale":6} for s in SYMS]}]
    # deterministic synthetic tape: mixed trends + oscillation, 72 bars
    prices = {s: 100.0 + 10*i for i,s in enumerate(SYMS)}
    cash = 10_000_000_000  # $10,000 in micro-USDC
    positions = {}  # sym -> qty (scaled 1e6)
    # We cannot know orders before sending, so drive interactively below.
    proc = subprocess.Popen([sys.executable,"main.py"],stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE,text=True)
    def send(m):
        proc.stdin.write(json.dumps(m)+"\n"); proc.stdin.flush()
    send(msgs[0])
    total_orders = 0
    replies = []
    for seq in range(72):
        bars = []
        for i,s in enumerate(SYMS):
            drift = 0.0015*(i-2) + 0.004*math.sin((seq+seed_offset)/5.0 + i)
            prices[s] *= math.exp(drift)
            bars.append({"symbol":s,"c":str(int(prices[s]*1_000_000))})
        pos_list = [{"symbol":s,"qty":str(q),"cost_quote_units":str(int(q*prices[s]))}
                    for s,q in positions.items() if q>0]
        equity = cash + sum(int(q*prices[s]) for s,q in positions.items())
        send({"type":"batch","seq":seq,"bars":bars,
              "account":{"equity_quote_units":str(equity),
                         "cash_quote_units":str(cash),"positions":pos_list}})
        line = proc.stdout.readline()
        assert line, f"no reply at seq {seq}"
        reply = json.loads(line)
        assert reply["type"]=="reply" and reply["seq"]==seq, reply
        orders = reply["orders"]
        assert len(orders) <= 16, orders
        ids = [o["client_id"] for o in orders]
        assert len(set(ids))==len(ids), ids
        for o in orders:
            assert o["symbol"] in SYMS, o
            if o["side"]=="buy":
                notional = int(o["notional_quote_units"])
                assert notional >= 1_000_000, o
                assert notional <= 0.25*equity + 1, ("weight cap",o,equity)
                spend = min(notional, cash)
                qty = int(spend / prices[o["symbol"]])
                cash -= spend
                positions[o["symbol"]] = positions.get(o["symbol"],0)+qty
            elif o["side"]=="sell":
                qty = int(o["qty"]); assert qty>0, o
                held = positions.get(o["symbol"],0)
                qty = min(qty, held)
                cash += int(qty*prices[o["symbol"]])
                positions[o["symbol"]] = held-qty
            else:
                raise AssertionError(o)
        total_orders += len(orders)
        replies.append(reply)
    send({"type":"done"})
    proc.stdin.close(); proc.wait(timeout=10)
    assert proc.returncode==0, proc.returncode
    return total_orders, replies

if __name__ == "__main__":
    n1, r1 = run()
    n2, r2 = run()
    assert r1 == r2, "not deterministic"
    assert n1 >= 8, f"only {n1} orders, below min_trades 8"
    print(f"PASS orders={n1} deterministic=True")
