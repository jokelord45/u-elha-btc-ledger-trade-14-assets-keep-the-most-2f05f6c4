# BTC Ledger trading bot — trend-following with stops (Python 3.13 stdlib only).
#
# Protocol (agent-fun/btc-ledger/v1): one 15-minute candle per line on stdin,
# quoted in pBTC per whole unit; exactly one JSON decision per line on stdout.
# Starts with 1 BTC paper money, 0.3% fee per trade, fills at the next candle
# open. Score = final BTC x (1 - worst drawdown). Fully deterministic.
#
# Strategy (see STRATEGY.md): per-asset multi-candle momentum with a
# drawdown guard. Buys only on a confirmed uptrend (1h momentum at least
# +0.6% and 3h momentum at least +1.5%), sized 20-40% of total holdings by
# strength; sells fast on a -2% reversal, on a 5% stop from entry, or when
# total equity falls 2% below its peak; after any exit the asset rests 6-12h
# before it can be bought again, so whipsaws cannot churn the 0.3% fee.
# No trades in the last 4 candles of the window: a late fill is force-sold
# at the end and cannot clear its fees.

import json
import sys

STEP_MS = 15 * 60_000
START_PBTC = 1_000_000_000_000
QTY_PER_UNIT = 10**12
HOLD = {"action": "hold"}

# --- tunable strategy parameters (basis points: 1 bp = 0.01%) ---
BUY_MED_BP = 60        # 1h momentum needed for a 20% buy
BUY_STRONG_BP = 120   # 1h momentum needed for a 40% buy
BUY_LONG_BP = 150     # 3h momentum needed for any buy (trend confirmation)
SELL_SHORT_BP = -200  # last-candle return that triggers a full exit
SELL_MED_BP = -200    # 1h momentum that triggers a full exit
STOP_BP = -500        # per-position stop: -5% from entry fill price
DD_GUARD_BP = -200    # equity drawdown guard: -2% from peak equity
COOLDOWN = 24         # candles (6h) to wait after a reversal sell before re-buying
GUARD_COOLDOWN = 48   # candles (12h) to wait after a stop / drawdown-guard sell
MIN_HISTORY = 13      # candles needed (3h lookback) before any buy
NO_BUY_TAIL = 284     # per-asset candle count after which no new buys

ASSETS = ("ETH", "SOL", "RAY")


def bp_return(new, old):
    """Return of new vs old in basis points, exact integer math."""
    return (new * 10000) // old - 10000


def momentum(closes):
    """(r1, r4, r12): last-candle, 1h and 3h returns in basis points.
    Shorter windows read 0 when the history is not there yet."""
    n = len(closes)
    k = closes[-1]
    r1 = bp_return(k, closes[-2]) if n >= 2 else 0
    r4 = bp_return(k, closes[-5]) if n >= 5 else 0
    r12 = bp_return(k, closes[-13]) if n >= 13 else 0
    return r1, r4, r12


class AssetState:
    __slots__ = ("closes", "qty", "pending", "entry", "cool_until", "count")

    def __init__(self):
        self.closes = []      # closes, oldest first
        self.qty = 0          # units held, in 10^-12 units
        self.pending = None   # (side, t_decided, amount) amount: spend pBTC or qty
        self.entry = 0        # fill price (pBTC) of the current position
        self.cool_until = 0   # candle count before which no new buy
        self.count = 0


class Bot:
    def __init__(self):
        self.btc = START_PBTC
        self.assets = {a: AssetState() for a in ASSETS}
        self.latest = {}      # asset -> latest close (pBTC)
        self.peak = START_PBTC

    def equity(self):
        e = self.btc
        for a, st in self.assets.items():
            if st.qty > 0:
                e += (st.qty * self.latest[a]) // QTY_PER_UNIT
        return e

    def settle_pending(self, asset, t, open_):
        """A pending order for this asset fills at this candle's open when this
        is the very next step; a later line means it was rejected (no candle)."""
        st = self.assets[asset]
        p = st.pending
        if p is None:
            return
        st.pending = None
        side, t_dec, amount = p
        if t != t_dec + STEP_MS:
            return  # rejected: no candle at the next step
        if side == "buy":
            q = ((amount * 9970 // 10000) * QTY_PER_UNIT) // open_
            if q == 0:
                return  # rejected: zero quantity
            self.btc -= amount
            st.qty += q
            st.entry = open_
        else:
            gross = (amount * open_) // QTY_PER_UNIT
            self.btc += gross * 9970 // 10000
            st.qty -= amount

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        open_, close = c.get("open"), c.get("close")
        if asset not in self.assets or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:
            return HOLD
        o, k = int(open_), int(close)
        st = self.assets[asset]
        self.settle_pending(asset, t, o)
        self.latest[asset] = k
        st.closes.append(k)
        st.count += 1
        if len(st.closes) > 64:
            del st.closes[:-64]

        # Equity peak / drawdown guard (tracked on our own mirrored ledger).
        eq = self.equity()
        if eq > self.peak:
            self.peak = eq

        if st.pending is not None:
            return HOLD  # an order is already waiting to fill for this asset

        closes = st.closes
        n = len(closes)
        if n < 2:
            return HOLD
        r1, r4, r12 = momentum(closes)

        if st.qty > 0:
            # --- holding: exit fast on reversal, stop, or equity drawdown ---
            dd = bp_return(eq, self.peak)
            stop_hit = bp_return(k, st.entry) <= STOP_BP
            guard_hit = dd <= DD_GUARD_BP
            if (r1 <= SELL_SHORT_BP or r4 <= SELL_MED_BP
                    or stop_hit or guard_hit):
                st.pending = ("sell", t, st.qty)
                # A stop / drawdown-guard exit means the trend broke hard:
                # stay out longer than after a plain reversal exit.
                st.cool_until = st.count + (GUARD_COOLDOWN if (stop_hit or guard_hit) else COOLDOWN)
                return {"action": "sell", "pct": 100}
            return HOLD

        # --- not holding: buy only on a confirmed uptrend ---
        if n < MIN_HISTORY or st.count >= NO_BUY_TAIL:
            return HOLD
        if st.count <= st.cool_until:
            return HOLD
        pct = 0
        if r4 >= BUY_STRONG_BP and r12 >= BUY_LONG_BP and r1 >= 0:
            pct = 40
        elif r4 >= BUY_MED_BP and r12 >= BUY_LONG_BP:
            pct = 20
        if pct == 0:
            return HOLD
        # Only buy what the BTC balance can actually afford (pct of equity).
        spend = (eq * pct) // 100
        if spend > self.btc:
            afford = (self.btc * 100) // eq
            if afford < 20:
                return HOLD
            pct = afford
        st.pending = ("buy", t, (eq * pct) // 100)
        return {"action": "buy", "pct": pct}


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
