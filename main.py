"""Beta-tilted regime rotation for the 72h hourly Solana bars sprint.

hello -> batch -> orders: every reply is decided from the bars seen so far.
The bot opens a diversified, beta-tilted basket (memes carry more weight
than WETH/SOL, each name capped under the 25% weight limit), then every
12 bars re-scores the seven symbols on volatility-normalised 12h/24h
momentum plus a regime-dependent beta tilt, and sets gross exposure from
the equal-weight index trend with hysteresis: full exposure while the
index rises, roughly half in a confirmed downtrend, near-cash in a crash,
with a crash-only intra-period cut.  A 6% deadband and queued next-bar
buys (sell proceeds cannot fund same-bar buys) keep turnover fee-aware:
round trips cost roughly 50bps once fee, slippage and pool impact are
counted, so the bot trades only on material changes.  A trailing stop
exits a name that retraces 7% from its peak while falling hard, and the
final bars de-risk into a falling tape.  Deterministic: no clock, no
randomness, no environment reads.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOLS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]
BETA = {"SOL": 1.0, "JITOSOL": 1.0, "WETH": 0.85, "RAY": 1.25,
        "WIF": 1.45, "POPCAT": 1.5, "FARTCOIN": 1.55}
HORIZON_BARS = 72          # the scored window: 3 whole UTC days of 1h bars
INIT_GROSS = 0.97
CAP = 0.24                 # stay under the 2500bps max-weight cap
DEADBAND = 0.06            # ignore target changes under 6% of equity
BETA_UP = 1.3              # beta tilt while risk-on
BETA_DOWN = -0.3           # defensive tilt while risk-off
MOM_W = 0.25
STOP_PEAK = 0.07
GROSS_DOWN = 0.60
GROSS_CRASH = 0.15
GROSS_MILD = 0.85
BUY_SLIPPAGE_BPS = 350     # refuse to chase a gap-up fill
SELL_SLIPPAGE_BPS = 10000  # exits always go through

closes = {s: [] for s in SYMBOLS}
peak = {s: 0.0 for s in SYMBOLS}
queued_buys = []           # (symbol, notional_micro) waiting on sell proceeds
state = {"gross": INIT_GROSS, "fills": 0}


def log_ret(symbol, hours):
    series = closes[symbol]
    if len(series) <= hours or series[-1 - hours] <= 0:
        return 0.0
    return math.log(series[-1] / series[-1 - hours])


def index_ret(hours):
    return sum(log_ret(s, hours) for s in SYMBOLS) / len(SYMBOLS)


def capped_weights(raw, gross):
    """Scale raw scores to gross, capping each name and redistributing."""
    total = sum(raw.values())
    if total <= 0:
        return {s: 0.0 for s in SYMBOLS}
    target = {s: gross * raw[s] / total for s in SYMBOLS}
    for _ in range(len(SYMBOLS)):
        over = [s for s in SYMBOLS if target[s] > CAP]
        if not over:
            break
        excess = sum(target[s] - CAP for s in over)
        for s in over:
            target[s] = CAP
        room = [s for s in SYMBOLS if target[s] < CAP - 1e-9]
        room_total = sum(raw[s] for s in room)
        if room_total <= 0:
            break
        for s in room:
            target[s] += excess * raw[s] / room_total
    return target


def buy_order(symbol, notional_micro):
    return {"side": "buy", "symbol": symbol,
            "notional_quote_units": int(notional_micro),
            "max_slippage_bps": BUY_SLIPPAGE_BPS}


def sell_order(symbol, qty):
    return {"side": "sell", "symbol": symbol, "qty": int(qty),
            "max_slippage_bps": SELL_SLIPPAGE_BPS}


def on_batch(bars_state, batch):
    for bar in batch["bars"]:
        symbol = bar["symbol"]
        if symbol in closes:
            scale = bars_state.symbols[symbol]["price_scale"]
            closes[symbol].append(int(bar["c"]) / 10 ** scale)
    for fill in batch.get("fills", []):
        if fill.get("status") == "filled":
            state["fills"] += 1

    seq = bars_state.seq
    equity = bars_state.equity
    if equity <= 0 or bars_state.warming_up:
        return []
    current = {}
    for s in SYMBOLS:
        held = bars_state.positions.get(s)
        current[s] = (bars_state.value(s, held.qty) / equity) if held else 0.0
    bars_left = HORIZON_BARS - seq
    if bars_left < 0:
        bars_left = 999  # longer dev window: late-window rules switch off

    if seq == 0:
        raw = {s: math.exp(BETA_UP * (BETA[s] - 1.2)) for s in SYMBOLS}
        weights = capped_weights(raw, INIT_GROSS)
        return [buy_order(s, equity * weights[s]) for s in SYMBOLS
                if weights[s] > 0.01]

    for s in SYMBOLS:
        if s in bars_state.positions and closes[s]:
            peak[s] = max(peak[s], closes[s][-1])

    # Trailing stop: deep retrace from peak while falling hard.
    stops = []
    for s in SYMBOLS:
        held = bars_state.positions.get(s)
        if held and peak[s] > 0 and closes[s] and closes[s][-1] < peak[s] * (1 - STOP_PEAK):
            if log_ret(s, 6) < -0.03:
                stops.append(sell_order(s, held.qty))
                peak[s] = 0.0

    if seq % 12 != 0:
        # Queued buys spend yesterday's sell proceeds first.
        orders = list(stops)
        if queued_buys and bars_left > 2:
            cash = bars_state.cash
            for symbol, notional in queued_buys:
                amount = min(notional, cash, bars_state.weight_room(symbol))
                if amount >= 25_000_000:  # $25 floor, above the $1 minimum
                    orders.append(buy_order(symbol, amount))
                    cash -= amount
            queued_buys.clear()
            return orders[:16]
        # Crash-only intra-period cut to 20% gross.
        if len(closes["SOL"]) > 6 and index_ret(6) < -0.045:
            cur_gross = sum(current.values())
            if cur_gross > 0.35:
                state["gross"] = 0.2
                for s in SYMBOLS:
                    held = bars_state.positions.get(s)
                    if held and current[s] > 0.03:
                        frac = 1.0 - 0.2 / cur_gross
                        orders.append(sell_order(s, held.qty * frac))
        return orders[:16]

    # 12-bar rebalance: regime gross with hysteresis, then name scores.
    r6, r12 = index_ret(6), index_ret(12)
    breadth = sum(1 for s in SYMBOLS
                  if len(closes[s]) > 12 and closes[s][-1] > closes[s][-13])
    gross = state["gross"]
    if r6 < -0.026 or r12 < -0.045:
        gross = GROSS_CRASH
    elif r12 < -0.013 and r6 < 0:
        gross = GROSS_DOWN
    elif r6 > 0.008 or (r12 > 0.01 and breadth >= 5):
        gross = 0.98
    elif r12 < -0.003 and breadth <= 2:
        gross = min(gross, GROSS_MILD)
    elif r12 > 0.003 and breadth >= 4:
        gross = max(gross, 0.95)
    if bars_left <= 12 and r12 < 0:
        gross = min(gross, 0.5)
    if bars_left <= 6 and r12 < 0.005:
        gross = min(gross, 0.6)
    state["gross"] = gross

    beta_tilt = BETA_UP if gross >= 0.85 else BETA_DOWN
    raw = {}
    for s in SYMBOLS:
        series = closes[s]
        rets = [math.log(series[j] / series[j - 1])
                for j in range(max(1, len(series) - 24), len(series))]
        vol = max(0.0025, (sum(r * r for r in rets) / len(rets)) ** 0.5) if rets else 0.006

        def mom(hours, s=s, vol=vol):
            return log_ret(s, hours) / (vol * math.sqrt(hours))

        score = MOM_W * (0.6 * mom(12) + 0.4 * mom(24)) + beta_tilt * (BETA[s] - 1.2)
        raw[s] = math.exp(max(-1.5, min(1.5, score)))
    target = capped_weights(raw, gross)

    sells, buys = [], []
    for s in sorted(SYMBOLS, key=lambda s: -abs(target[s] - current[s])):
        diff = target[s] - current[s]
        if abs(diff) < DEADBAND:
            continue
        if diff < 0:
            held = bars_state.positions.get(s)
            if held:
                frac = min(1.0, abs(diff) / current[s]) if current[s] > 0 else 1.0
                sells.append(sell_order(s, held.qty * frac))
        elif bars_left > 2:
            buys.append((s, diff * equity))

    # Buys are funded by cash on hand only; the rest queues for next bar.
    cash = bars_state.cash
    funded = []
    for symbol, notional in buys:
        room = bars_state.weight_room(symbol)
        amount = min(notional, room)
        if amount <= cash:
            if amount >= 25_000_000:
                funded.append(buy_order(symbol, amount))
            cash -= amount
        else:
            if cash >= 25_000_000:
                funded.append(buy_order(symbol, min(cash, room)))
            queued_buys.append((symbol, amount - max(cash, 0)))
            cash = 0
    orders = sells + funded

    # Guardrail: at least 8 trades. Top up with a small rotation if short.
    if bars_left <= 8 and state["fills"] + len(orders) < 10:
        biggest = max(SYMBOLS, key=lambda s: current[s])
        smallest = min(SYMBOLS, key=lambda s: current[s])
        held = bars_state.positions.get(biggest)
        if held and current[biggest] > 0:
            frac = min(1.0, 60_000_000 / (current[biggest] * equity))
            orders.append(sell_order(biggest, held.qty * frac))
        if bars_state.cash > 80_000_000:
            orders.append(buy_order(smallest, 60_000_000))
    return orders[:16]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
