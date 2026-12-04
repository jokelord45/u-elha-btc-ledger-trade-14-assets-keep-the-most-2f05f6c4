# Strategy

## The game in one paragraph

The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY quoted
in BTC on 15-minute candles. Every trade pays a 0.3% fee and fills at the
next candle's open. The score is `final BTC x (1 - worst drawdown)`, so a
trade must earn back its 0.6% round-trip fee *and* must not drag the equity
curve down: a 5% drawdown costs exactly as much score as giving back 5% of
the final balance. Two facts drive everything below:

- The average 15-minute candle in the practice window moves only ~0.2-0.35%,
  so a single candle's direction is mostly noise. Acting on it churns the
  fee away: the kit's momentum baseline (buy every up candle, sell every
  down candle) makes 440 trades and scores 0.621 BTC on the practice window.
- The practice window trends up ~7-10% per asset over 3 days, so the money
  is in catching a real trend early, riding it, and getting out only when
  the trend genuinely breaks — not in catching every wiggle.

## How it decides

All prices are compared as exact integers (basis points, 1 bp = 0.01%);
no floats anywhere, so the bot is fully deterministic.

Per asset it keeps the last 64 closes, its position, its entry fill price,
and a cooldown counter. It also mirrors its own ledger (BTC balance,
positions, pending orders) so it knows its total holdings and equity peak
at every line.

**Buy** (only when it holds none of that asset, has at least 13 candles of
history, is past its cooldown, and is not in the last 4 candles of the
window):

- 3h momentum (close vs close 12 candles ago) must be at least **+1.5%**.
  In a falling market the 3h momentum is almost never that high, so this
  one filter is what keeps the bot out of downtrends.
- 1h momentum (close vs close 4 candles ago) at least **+0.6%** and the
  last candle not down: buy **40%** of total holdings.
- Otherwise, 1h momentum at least **+0.6%** alone: buy **20%**.
- The buy is capped by the BTC balance actually available; if less than
  20% of holdings is affordable, it holds instead.

**Sell** (only when it holds the asset, always 100% — partial exits just
pay the fee twice):

- 1h momentum at or below **-2%**, or the last candle at or below **-2%**
  (a genuine break, not noise), or
- the position is **-5%** below its entry fill price (stop), or
- total equity is **-2%** below its peak (drawdown guard — sells every
  position as their lines arrive).

**After a sell** the asset rests: 6 hours after a plain reversal exit,
12 hours after a stop or drawdown-guard exit. A falling market keeps
bouncing ~0.2-0.3% per candle; without the rest the bot would rebuy every
bounce and bleed the fee.

**No new buys in the last 4 candles**: an order there fills and is then
force-sold at the end of the window, so it cannot clear its fees.

## Why this shape

- Few, large, confirmed trades: 8 filled trades on the practice window.
- Exits are rare but decisive, so a real trend is ridden to the end while
  a broken one is left within ~2% of equity.
- Nothing is fitted to a single candle pattern: every threshold is a
  round number on 1h/3h momentum, and the same parameters were checked on
  the practice window played backwards (a falling market with identical
  volatility), where the bot keeps 0.946 BTC of score instead of collapsing.

## Practice-window result (288 steps, 2026-12-01–2026-12-04)

| | score | final BTC | worst drawdown | trades |
|---|---|---|---|---|
| This bot | **1.040445 BTC** | 1.057838 BTC | 1.6441% | 8 |
| Momentum baseline | 0.620892 BTC | 0.787967 BTC | 21.2032% | 440 |
| Reversed-window stress test | 0.946019 BTC | 0.972635 BTC | 2.7364% | 12 |

Practice scores do not count toward the places; the final window
(2026-12-11–2026-12-14) is recorded after entries close.
